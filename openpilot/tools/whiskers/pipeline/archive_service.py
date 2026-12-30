"""The archive for WhiskersCloud's Archive page: while this computer is on, WhiskersCloud's server can ask it what the archive has, and play it.

  pipeline archive start-with-windows     from now on, whenever somebody is signed in to Windows. Also after changing this program
  pipeline archive not-with-windows       ends that
  pipeline archive status                 whether it runs, and what it would show
  pipeline archive serve                  only now, in this window

docs/whiskerspilot/ARCHIVE.md is the guide. The other side is cloud/desktop.py, and `cloud_deploy.py archive on` tells the server where this is.

It only reads. It listens on this computer's Tailscale address and nowhere else, answers only WhiskersCloud's server and this computer, and only with the
token in ~/.config/whiskerspilot/archive-service.json. What can be asked for is the list in cloud/desktop.py: a drive's own files by the names that
loggerd gives them, never a path. archive.py puts the files there; what it hasn't finished copying and compared isn't shown.
"""

from __future__ import annotations

import contextlib
import ctypes
import functools
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import socket
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, OrderedDict
from collections.abc import Callable, Generator, Iterator
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

from openpilot.tools.whiskers.cloud import cut, desktop, media, server
from openpilot.tools.whiskers.cloud.store import DRIVE, Refused, check_drive, file_limit, now, read_json, video_duration, write_json
from openpilot.tools.whiskers.cloud.story import LOGS, Stories
from openpilot.tools.whiskers.pipeline import archive, hosts, store

PORT = 8379
CONFIG = hosts.CONFIG / "archive-service.json"
CACHE = hosts.HOME / "archive-cache"  # where the pictures start in each video, thumbnails, stories. Can be deleted at any time
LOG = hosts.HOME / "archive-service.log"
PROGRAM = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "WhiskersPilot" / "archive"  # its own copy, whatever is checked out
TASK = "WhiskersPilot archive"
FORMAT = 1  # changes when what is remembered about a drive has to be made again
COPYING = 900  # seconds without news after which a half file is only what a broken connection left
PATIENCE = 8.0  # seconds that somebody waits for a video that wasn't looked through yet, before being told how far it is
CUTS, COOKS = 4_000_000_000, 3  # room for pieces in the video formats that somebody asked for, and how many are made at once
KEEP_FREE = 5_000_000_000  # of the disk with the cache
COPY = re.compile(r"\d{1,4}/(?:road|wide|cabin)\.(?:hd|sd)\.h264")
COPIES = tuple(s for s, place in media.SOURCES.items() if place.endswith(".h264"))
ORIGINALS = tuple(s for s in media.SOURCES if s.endswith("original"))
AGAIN = 3  # the exit code for "start me again": the program or its settings are new


# *** what is there ***


def from_the_pipeline() -> dict[str, dict]:
  """When each drive was, how far it went and who drove, as far as drives.db knows."""
  path = hosts.HOME / "drives.db"
  if not path.is_file():
    return {}
  try:
    with contextlib.closing(store.connect(path, read_only=True)) as db:
      rows = db.execute("select d.drive, started, km, engaged_km, driver from drives d left join labels l on l.drive = d.drive").fetchall()
  except sqlite3.Error:
    return {}
  return {r["drive"]: dict(r) for r in rows}


def entries(folder: Path) -> Iterator[tuple[str, os.stat_result]]:
  """The files in a folder and in the folders in it, by name."""
  try:
    with os.scandir(folder) as top:
      for entry in top:
        if entry.is_dir(follow_symlinks=False):
          with os.scandir(entry.path) as inside:
            yield from ((f"{entry.name}/{e.name}", e.stat(follow_symlinks=False)) for e in inside if e.is_file(follow_symlinks=False))
        elif entry.is_file(follow_symlinks=False):
          yield entry.name, entry.stat(follow_symlinks=False)
  except (FileNotFoundError, NotADirectoryError):  # nothing of this kind, or archive.py just made room
    return


def facts(path: Path, default):
  """What archive.py wrote down. While it writes a new one, Windows says for a moment that this may not be read."""
  for _ in range(100):
    try:
      return json.loads(path.read_text(encoding="utf-8"))
    except PermissionError:
      time.sleep(0.01)
    except (FileNotFoundError, NotADirectoryError, ValueError):
      break
  return default


def stamp_of(path: Path) -> list | None:
  try:
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]
  except OSError:
    return None


class Shelf:
  """The archive, looking to WhiskersCloud's code as its Store does there, but only for reading."""

  def __init__(self, cache: Path = CACHE, where: Callable[[], Path] = archive.root, known: Callable[[], dict] = from_the_pipeline):
    self.where, self.cache, self.ask_known = where, cache, known
    self.drives = Path("nowhere")
    self.lock = threading.Lock()
    self._about: dict[str, dict] = {}
    self._lines: dict[str, tuple] = {}
    self._known: tuple = (0.0, {})

  def ready(self) -> Path:
    try:
      self.drives = self.where()
    except archive.NotReady:
      raise Refused(503, "The archive's disk isn't connected.", why="disk") from None
    return self.drives

  def names(self) -> list[str]:
    try:
      return sorted(e.name for e in os.scandir(self.drives) if DRIVE.fullmatch(e.name) and e.is_dir(follow_symlinks=False))
    except OSError:
      raise Refused(503, "The archive's disk isn't connected.", why="disk") from None

  def known(self) -> dict:
    if time.monotonic() - self._known[0] > 30 or not self._known[0]:
      self._known = (time.monotonic(), self.ask_known())
    return self._known[1]

  def stamp(self, drive: str) -> list:
    """Changes whenever archive.py has copied something or made room."""
    place = self.drives / drive
    return [FORMAT, str(self.drives), stamp_of(place / "sha256.json"), stamp_of(place / "files" / "record.json"), stamp_of(self.drives / "pruned.json")]

  def about(self, drive: str) -> dict:
    """files and copies: name -> size. hashes: of those that were compared with their original. lengths: minute -> [size, time, seconds].
    coming: when something was last written to a file that isn't whole yet."""
    stamp = self.stamp(check_drive(drive))
    with self.lock:
      known = self._about.get(drive)
    if known and known["stamp"] == stamp:
      return known
    saved = self.cache / drive / "about.json"
    kept = read_json(saved, {})
    if kept.get("stamp") != stamp:
      try:
        kept = self._look(drive, stamp, kept.get("lengths", {}))
      except OSError:  # half a list must not be remembered as the whole one
        raise Refused(503, "The archive's disk doesn't answer.", why="disk") from None
      if kept["files"]:
        with contextlib.suppress(OSError):
          write_json(saved, kept)
    with self.lock:
      self._about[drive] = kept
    return kept

  def _look(self, drive: str, stamp: list, lengths: dict) -> dict:
    place = self.drives / drive
    # read at once and closed: archive.py can't replace it while somebody has it open, on Windows
    hashes = facts(place / "sha256.json", {})
    files, copies, measured, coming = {}, {}, {}, 0.0
    for rel, stat in entries(place / "files"):
      coming = max(coming, stat.st_mtime if rel.endswith(".partial") else 0)
      try:
        file_limit(rel)
      except Refused:
        continue
      files[rel] = stat.st_size
      if rel.endswith("/qcamera.ts"):
        minute, touched = rel.split("/")[0], [stat.st_size, stat.st_mtime_ns]
        if lengths.get(minute, [])[:2] != touched:
          try:
            touched.append(round(video_duration(place / "files" / rel), 2))
          except OSError:
            continue
          measured[minute] = touched
        else:
          measured[minute] = lengths[minute]
    for rel, stat in entries(place / "view"):
      coming = max(coming, stat.st_mtime if rel.endswith(".partial") else 0)
      if COPY.fullmatch(rel):
        copies[rel] = stat.st_size
    record = read_json(place / "files" / "record.json", {})
    try:
      started = datetime.fromisoformat(record["started"]).timestamp()
    except (KeyError, TypeError, ValueError):
      started = None
    try:
      stat = place.stat()
      added = getattr(stat, "st_birthtime", stat.st_ctime)
    except OSError:
      added = None
    here = {*files, *(f"view/{rel}" for rel in copies)}
    pruned = sum(str(name).startswith(f"{drive}/") for name in facts(self.drives / "pruned.json", []))
    return {"stamp": stamp, "files": files, "copies": copies, "hashes": {rel: str(sha) for rel, sha in hashes.items() if rel in here}, "lengths": measured,
            "started": started, "added": added, "coming": coming, "pruned": pruned}  # fmt: skip

  # *** what WhiskersCloud's code asks its Store ***

  def meta(self, drive: str) -> dict:
    about = self.about(drive)
    if not about["files"]:
      return {}
    started = self.known().get(drive, {}).get("started") or about["started"]
    return {"files": {rel: {"size": size} for rel, size in about["files"].items()}, "durations": {m: s for m, (_, _, s) in about["lengths"].items()},
            "time": started, "added": about["added"]}  # fmt: skip

  def file(self, drive: str, rel: str) -> Path:
    check_drive(drive)
    file_limit(rel)
    path = self.drives / drive / "files" / rel
    if not path.is_file():
      raise Refused(404, "not here")
    return path

  @staticmethod
  def safe(_meta: dict) -> bool:
    return False

  def trim_cache(self) -> None:
    """There is room. Only what drives leave behind goes, in Helper."""

  # *** for the Archive page ***

  def line(self, drive: str) -> dict | None:
    about = self.about(drive)
    if not about["files"]:
      return None
    known = self.known().get(drive, {})
    stamp = (about["stamp"], known.get("started"))
    if self._lines.get(drive, (None,))[0] != stamp:
      line = server.summary(self, drive)  # type: ignore[arg-type]
      for name in ("keep", "title", "note", "saved", "stripped", "saving"):  # the cloud's own
        del line[name]
      line["size"] += sum(about["copies"].values())
      line["counts"] = dict(Counter(rel.rsplit("/", 1)[-1] for rel in about["files"]))
      line.update(checked=len(about["hashes"]), all=len(about["files"]) + len(about["copies"]), pruned=about["pruned"])
      self._lines[drive] = (stamp, line)
    line = {**self._lines[drive][1], "copying": now() - about["coming"] < COPYING}
    if "meters" not in line and known.get("km"):
      line.update(meters=1000 * known["km"], engagedMeters=1000 * (known.get("engaged_km") or 0))
    if known.get("driver"):
      line["driver"] = known["driver"]
    return line

  def lines(self) -> list[dict]:
    found = [line for name in self.names() if (line := self.line(name))]
    return sorted(found, key=lambda d: (d["time"] or d["added"] or 0, d["drive"]), reverse=True)

  def details(self, drive: str, videos: media.Media) -> dict:
    line, about = self.line(drive), self.about(drive)
    if line is None:
      raise Refused(404, "no such drive")
    files = self.drives / drive / "files"
    return {**line, "durations": self.meta(drive)["durations"], "record": read_json(files / "record.json", {}), "files": about["files"],
            "copies": about["copies"], "hashes": about["hashes"], "reportData": read_json(files / "report.json", {}), "views": videos.views(drive)}  # fmt: skip


# *** playing it ***


class Reels(media.Media):
  """WhiskersCloud's player for what is on the shelf. The server there looks through each video as it arrives. Here that is done by Helper, in the
  background, because a minute of an original takes seconds. Who is faster than that gets it first, and is told how far it is."""

  def __init__(self, shelf: Shelf):
    super().__init__(shelf.cache.parent)
    self.cache, self.drives = shelf.cache, shelf.drives
    self.stories = Stories(self)
    self.changed = threading.Condition()
    self.urgent: OrderedDict[tuple, None] = OrderedDict()  # (drive, minute, source), the source also "story"
    self.unreadable: dict[tuple, float] = {}

  def logs(self, drive: str) -> list[int]:
    folder = self.drives / drive / "files"
    return [m for m in self.every(drive) if any((folder / str(m) / name).is_file() for name in LOGS)]

  def every(self, drive: str) -> list[int]:
    try:
      return sorted(int(p.name) for p in (self.drives / drive / "files").iterdir() if p.name.isdigit())
    except OSError:
      return []

  def do(self, job: tuple) -> None:
    drive, minute, source = job
    found = self.stories.minute(drive, minute) if source == "story" else self.index(drive, minute, source)
    if found is None:
      self.unreadable[job] = time.monotonic()  # deleted just now, or the disk can't read it: nobody has to wait for it

  def lacking(self, jobs: list[tuple]) -> list[tuple]:
    """What of these wasn't looked through yet."""
    found = []
    for job in jobs:
      drive, minute, source = job
      known = self.stories.minute(drive, minute, make=False) if source == "story" else self.index(drive, minute, source, make=False)
      if known is None and time.monotonic() - self.unreadable.get(job, -1e9) > 60:
        found.append(job)
    return found

  def jobs(self, drive: str, sources: tuple) -> list[tuple]:
    """What has to be known to play the first of these sources that each minute has. The timeline is made from the small videos, or what there is instead."""
    have = {source: set(self.minutes(drive, source)) for source in media.SOURCES}
    small = have["small"]
    found = dict.fromkeys((drive, m, "small") for m in sorted(small))
    for m in sorted(set().union(*have.values())):
      for wanted in (sources, () if m in small else tuple(media.SOURCES)):
        source = next((s for s in wanted if m in have[s]), None)
        if source:
          found[drive, m, source] = None
    return list(found)

  def prepare(self, jobs: list[tuple]) -> None:
    """Waits a little for what is missing, or says how much that is."""
    left = self.lacking(jobs)
    if not left:
      return
    end = time.monotonic() + PATIENCE
    with self.changed:
      for job in reversed(left):  # whoever asked last is the one that waits
        self.urgent[job] = None
        self.urgent.move_to_end(job, last=False)
      self.changed.notify_all()
    while (left := self.lacking(left)) and time.monotonic() < end:
      with self.changed:
        self.changed.wait(0.5)
    if left:
      raise Refused(409, "Your PC is still getting this video ready.", preparing=len(left), of=len(jobs))

  def ready(self, drive: str, jobs: list[tuple]) -> None:
    self.prepare(list(dict.fromkeys([*self.jobs(drive, ()), *jobs])))

  def stream(self, drive: str, view: str, quality: str) -> dict:
    self.prepare(self.jobs(drive, media.QUALITIES[view][quality]))
    return super().stream(drive, view, quality)

  def story(self, drive: str) -> dict:
    self.prepare([*self.jobs(drive, ()), *((drive, m, "story") for m in self.logs(drive))])
    return self.stories.story(drive)


def background(on: bool) -> None:
  """This thread: the processor and the disk only when nobody else wants them."""
  if sys.platform == "win32":
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentThread.restype = ctypes.c_void_p
    kernel.SetThreadPriority(ctypes.c_void_p(kernel.GetCurrentThread()), 0x00010000 if on else 0x00020000)


def gaming() -> bool:
  from openpilot.tools.whiskers.pipeline import gate

  return gate.gaming()


class Helper(threading.Thread):
  """Looks through the videos: first what somebody waits for, then everything else, so that nobody has to. That part rests while Bryan plays."""

  def __init__(self, shelf: Shelf, reels: Reels, videos: server.Videos, stop: threading.Event, playing: Callable[[], bool] = gaming, say=print):
    super().__init__(daemon=True)
    self.shelf, self.reels, self.videos, self.stopping, self.playing, self.say = shelf, reels, videos, stop, playing, say
    self.finished: dict[str, list] = {}
    self.left: int | None = None  # not counted yet, as when a game runs from the beginning
    self.paused, self.looked = False, 0.0

  def chores(self) -> Iterator[Callable]:
    """The most useful first: what a drive needs to open at all, then the compressed copies, then the originals."""
    order = [d["drive"] for d in self.shelf.lines()]
    remembered = {p.name for p in self.shelf.cache.iterdir() if DRIVE.fullmatch(p.name)} if self.shelf.cache.is_dir() else set()
    for gone in remembered - set(self.shelf.names()):
      yield functools.partial(shutil.rmtree, self.shelf.cache / gone, ignore_errors=True)
    stamps = {drive: self.shelf.about(drive)["stamp"] for drive in order}
    order = [d for d in order if self.finished.get(d) != stamps[d]]
    reels, stages = self.reels, []
    for sources in (("small", "story"), COPIES, ORIGINALS):
      for drive in order:
        jobs = [(drive, m, s) for s in sources for m in (reels.logs(drive) if s == "story" else reels.minutes(drive, s))]
        stages.append((drive, sources, reels.lacking(jobs)))
    self.left = sum(len(jobs) for _, _, jobs in stages)
    for drive, sources, jobs in stages:
      for job in jobs:
        yield functools.partial(reels.do, job)
        self.left = max(0, (self.left or 0) - 1)
      if "small" in sources and not (self.shelf.cache / drive / "thumb.jpg").is_file():
        yield functools.partial(self.videos.thumbnail, drive)
    self.finished.update({d: stamps[d] for d in order})

  def rest(self, seconds: float) -> None:
    with self.reels.changed:
      if not self.reels.urgent and not self.stopping.is_set():
        self.reels.changed.wait(seconds)

  def first(self) -> tuple | None:
    with self.reels.changed:
      return self.reels.urgent.popitem(last=False)[0] if self.reels.urgent else None

  def may(self) -> bool:
    if time.monotonic() - self.looked > 60 or not self.looked:
      self.looked, self.paused = time.monotonic(), self.playing()
    return not self.paused

  def run(self) -> None:
    chores = None
    while not self.stopping.is_set():
      try:
        if job := self.first():
          self.reels.do(job)
          with self.reels.changed:
            self.reels.changed.notify_all()
          continue
        self.reels.drives = self.shelf.ready()
        if not self.may() or shutil.disk_usage(self.shelf.cache.parent).free < KEEP_FREE:
          self.rest(10)
          continue
        chores = chores or self.chores()
        chore = next(chores, None)
        if chore is None:
          chores, self.left = None, 0
          self.rest(60)
          continue
        began = time.monotonic()
        background(True)
        try:
          chore()
        finally:
          background(False)
        self.rest(min(10.0, max(0.05, time.monotonic() - began)))  # half of the time at most
      except (Refused, OSError) as e:  # the disk isn't there, or a video that ffmpeg can't read
        if getattr(e, "status", 0) != 500:
          chores = None
          self.rest(30)
      except Exception as e:  # a strange file must not end this
        self.say(f"helper: {type(e).__name__}: {e}")
        chores = None
        self.rest(60)


# *** answering ***


class Handler(server.Handler):
  server_version = "WhiskersArchive"
  etag = ""

  @property
  def app(self) -> ArchiveServer:
    return self.server  # type: ignore[return-value]

  def log_message(self, format, *args):  # noqa: A002
    path, status = self.path.partition("?")[0], str(args[1]) if len(args) > 1 else ""
    if status != "200" or not path.endswith((".m4s", "/init.mp4")):  # a drive is hundreds of pieces
      self.app.say(f"{self.client()} {self.command} {ascii(path)[1:-1][:200]} {status}")  # no query, and no headers: the token is in one

  def security(self, csp: str = server.CSP):
    super().security(csp)
    if self.etag:
      self.send_header("ETag", f'"{self.etag}"')

  def answer(self, method: str, path: str, query: dict):
    self.etag = ""
    if self.client() not in self.app.clients:
      self.close_connection = True
      raise Refused(403, "only for WhiskersCloud's server")
    given = self.headers.get("Authorization", "")
    if not given.startswith("Bearer ") or not server.same(given[7:].strip(), self.app.token):
      self.close_connection = True
      raise Refused(401, "a token is needed")
    if method != "GET":
      raise Refused(405, "only for reading")
    shelf, reels, parts = self.app.shelf, self.app.media, path.strip("/").split("/")
    if path != "/api/drives" and not desktop.ASKED.fullmatch(path):
      raise Refused(404, "no such thing")
    reels.drives = shelf.ready()
    if path == "/api/drives":
      disk = shutil.disk_usage(shelf.drives)
      return self.json({"drives": shelf.lines(), "free": disk.free, "total": disk.total, "floor": archive.FLOOR, "preparing": self.app.helper.left,
                        "health": archive.health(shelf.drives, now() - self.app.started), "version": self.app.version, "now": now()})  # fmt: skip
    drive = check_drive(parts[2] if parts[0] == "api" else parts[1].removesuffix(".jpg").removesuffix(".mp4") if len(parts) == 2 else parts[1])
    if not shelf.about(drive)["files"]:
      raise Refused(404, "no such drive")
    if parts[:2] == ["api", "drives"]:
      return self.json(shelf.details(drive, reels))
    if parts[:2] == ["api", "story"]:
      return self.json(reels.story(drive))
    if parts[0] == "files":
      self.etag = shelf.about(drive)["hashes"].get("/".join(parts[2:]), "")
    self.viewer_request(method, path, query)


class ArchiveServer(server.Server):
  allow_reuse_address = sys.platform != "win32"  # there it would let any other program take the same port, and the token with it

  def __init__(self, address: str, port: int, shelf: Shelf, token: str, clients: set[str], say=print, playing: Callable[[], bool] = gaming, ffmpeg: str = ""):
    ThreadingHTTPServer.__init__(self, (address, port), Handler)
    self.store = self.shelf = shelf  # type: ignore[assignment]
    self.token, self.clients, self.say, self.version = token, clients, say, version()
    self.media = Reels(shelf)
    self.stories = self.media.stories
    self.videos = server.Videos(shelf)  # type: ignore[arg-type]
    self.videos.ffmpeg = ffmpeg or self.videos.ffmpeg
    self.started, self.failures = now(), 0
    self.stopping = threading.Event()
    self.helper = Helper(shelf, self.media, self.videos, self.stopping, playing, say)
    # the video formats that somebody asks for: beside a game one after the other, which it doesn't notice
    kitchen = cut.Kitchen(self.media, self.videos.ffmpeg, lambda: 1 if self.helper.paused else COOKS)
    self.cutter = cut.Cutter(self.media, kitchen, CUTS, self.stories)
    self.connected: set[socket.socket] = set()

  def process_request(self, request, client_address):
    self.connected.add(request)
    super().process_request(request, client_address)

  def shutdown_request(self, request):
    self.connected.discard(request)
    super().shutdown_request(request)

  def server_bind(self):
    if sys.platform == "win32":
      self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    socketserver.TCPServer.server_bind(self)  # without looking up this computer's name, which can take seconds
    self.server_name, self.server_port = self.server_address[:2]  # type: ignore[assignment, misc]

  def start(self) -> None:
    self.helper.start()
    threading.Thread(target=self.serve_forever, daemon=True).start()

  def end(self) -> None:
    self.stopping.set()
    with self.media.changed:
      self.media.changed.notify_all()
    self.shutdown()
    self.server_close()
    for request in list(self.connected):  # or what is connected could go on asking, also with a token that isn't valid anymore
      with contextlib.suppress(OSError):
        request.shutdown(socket.SHUT_RDWR)


# *** running ***


def settings() -> dict:
  """The token is made here, once."""
  found = read_json(CONFIG, {})
  if len(str(found.get("token", ""))) < 32:
    found = {"port": PORT, **found, "token": secrets.token_urlsafe(32)}
    write_json(CONFIG, found)
    if sys.platform != "win32":  # there the folder above is only for this person already
      CONFIG.chmod(0o600)
  return found


def version() -> str:
  """Of the program that runs here."""
  try:
    return (hosts.REPO / "VERSION").read_text(encoding="utf-8").strip()
  except OSError:
    return "not installed"


def mine(address: str) -> bool:
  """Whether this computer has the address now. Tailscale can be off."""
  try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
      s.bind((address, 0))
    return True
  except OSError:
    return False


def own_address(known: str = "") -> str | None:
  if known and mine(known):
    return server.tailnet_address(known)
  program = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
  try:
    done = subprocess.run([program, "ip", "-4"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)
    address = server.tailnet_address(done.stdout.split()[0])
  except (OSError, subprocess.SubprocessError, IndexError):
    return None
  return address if mine(address) else None


def clients(address: str) -> set[str]:
  """WhiskersCloud's server, and this computer."""
  cloud = str(read_json(hosts.CONFIG / "cloud.json", {}).get("address", ""))
  return {address, *([cloud] if cloud else [])}


class Log(io.TextIOBase):
  """Everything that is said, with the time, in a file that doesn't grow for ever."""

  def __init__(self, path: Path, most: int = 1_000_000):
    self.path, self.most, self.lock = path, most, threading.Lock()
    path.parent.mkdir(parents=True, exist_ok=True)

  def write(self, text: str) -> int:
    if text.strip():
      with self.lock, contextlib.suppress(OSError):
        if self.path.is_file() and self.path.stat().st_size > self.most:
          os.replace(self.path, self.path.with_suffix(".old.log"))
        with open(self.path, "a", encoding="utf-8") as f:
          f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text.rstrip()}\n")
    return len(text)


@contextlib.contextmanager
def only_one(path: Path) -> Generator[bool]:
  path.parent.mkdir(parents=True, exist_ok=True)
  with open(path, "a+b") as f:
    try:
      if sys.platform == "win32":
        import msvcrt

        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
      else:
        import fcntl

        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
      yield False
      return
    yield True


def answers(address: str, port: int) -> bool:
  try:
    with socket.create_connection((address, port), 5):
      return True
  except OSError:
    return False


def serve() -> int:
  """Until it is told to stop. It waits for Tailscale, and starts anew when Tailscale, the settings or the program change."""
  installed, began = hosts.REPO == PROGRAM, version()
  with only_one(PROGRAM.with_suffix(".lock")) as alone:
    if not alone:
      print("it runs already")
      return 0
    shelf, waiting = Shelf(), False
    while True:
      config, stamp = settings(), stamp_of(CONFIG)
      address, port = own_address(str(config.get("address", ""))), int(config.get("port", PORT))
      web = None
      if address:
        try:
          web = ArchiveServer(address, port, shelf, config["token"], clients(address), ffmpeg=str(config.get("ffmpeg", "")))
        except OSError as e:
          print(f"can't listen on {address}:{port}: {e}")
      if web:
        web.start()
        print(f"the archive is on {address}:{port}, for {', '.join(sorted(web.clients - {address})) or 'nobody else'} ({began})")
        waiting = False
      elif not waiting:
        print("waiting for Tailscale")
        waiting = True
      failed, checked = 0, time.monotonic()
      while True:
        time.sleep(10)
        if installed and version() != began:
          print("a new version" if version() != "not installed" else "not installed anymore")
          if web:
            web.end()
          return AGAIN if version() != "not installed" else 0
        if web is None or address is None or stamp_of(CONFIG) != stamp or not mine(address):
          break
        if time.monotonic() - checked > 60:
          checked = time.monotonic()
          failed = 0 if answers(address, port) else failed + 1
          if failed > 1:
            print("it doesn't answer itself")
            break
      if web:
        web.end()


# *** Windows ***


def put_program(where: Path = PROGRAM) -> Path:
  """A copy of the program that no checkout can change: for this service, and for the scheduled `pipeline update`, which also needs what the logs are
  read with on the server and the 3X. A service that runs sees the new VERSION, and starts anew."""
  if hosts.REPO.resolve() == where.resolve():  # started from the copy itself
    return where
  tools = Path("openpilot") / "tools" / "whiskers"
  wanted = [Path("openpilot/__init__.py"), Path("openpilot/tools/__init__.py"), tools / "__init__.py",
            Path("openpilot/whiskers/__init__.py"), Path("openpilot/whiskers/road_memory.py"),
            *(Path("openpilot/selfdrive/navigation") / name for name in ("map_details.py", "road_ahead.py")),  # the road memory asks the maps with them
            *(Path(folder) / name for name, folder in hosts.SCHEMA.items()),
            *(p.relative_to(hosts.REPO) for folder in ("cloud", "pipeline") for p in sorted((hosts.REPO / tools / folder).glob("*.py")))]  # fmt: skip
  digest = hashlib.sha256()
  for rel in wanted:
    content = (hosts.REPO / rel).read_bytes()
    digest.update(content)
    target = where / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file() or target.read_bytes() != content:
      target.with_suffix(".new").write_bytes(content)
      os.replace(target.with_suffix(".new"), target)
  for old in (where / tools).rglob("*.py"):
    if old.relative_to(where) not in wanted:
      old.unlink()
  (where / "VERSION").write_text(f"{digest.hexdigest()[:12]}\n", encoding="utf-8")  # last
  return where


def install() -> int:
  """Its own copy of the program, and a task that keeps it running. Without an administrator's rights."""
  if sys.platform != "win32":
    raise SystemExit("this sets up a Windows task, so run it with Windows' own Python")
  try:
    archive.root()
  except archive.NotReady as e:
    print(f"note: {e}")
  config = settings()
  address = own_address()
  write_json(CONFIG, {**config, **({"address": address} if address else {}), "ffmpeg": shutil.which("ffmpeg") or config.get("ffmpeg", "")})
  python = Path(sys.base_prefix)
  launcher = PROGRAM / "archive.pyw"
  launcher.write_text(
    f"""# Keeps the archive's service running. Made by: pipeline archive start-with-windows
import os, subprocess, sys, time
while True:
  code = subprocess.run([r"{python / 'python.exe'}", "-W", "ignore", "-m", "openpilot.tools.whiskers.pipeline.archive_service", "--background"],
                        cwd=r"{PROGRAM.parent}", env=os.environ | {{"PYTHONPATH": r"{PROGRAM}", "PYTHONUTF8": "1"}}, stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS).returncode
  if code == 0:
    sys.exit()
  if code != {AGAIN}:
    time.sleep(20)
""",
    encoding="utf-8",
  )
  put_program()
  script = f"""$ErrorActionPreference = 'Stop'
$a = New-ScheduledTaskAction -Execute '{python / "pythonw.exe"}' -Argument '"{launcher}"'
$t = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
$s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit 0 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Settings $s -Force | Out-Null
Start-ScheduledTask -TaskName '{TASK}'"""
  code = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], creationflags=hosts.NO_WINDOW).returncode
  if code == 0:
    print(f"The archive's service runs, and starts within five minutes of signing in to Windows. Log: {LOG}\n"
          + "Once, so that WhiskersCloud knows about it: python openpilot/tools/whiskers/cloud/cloud_deploy.py archive on")  # fmt: skip
  return code


def uninstall() -> int:
  if sys.platform != "win32":
    raise SystemExit("this removes a Windows task, so run it with Windows' own Python")
  (PROGRAM / "VERSION").unlink(missing_ok=True)  # the running one sees that within ten seconds, and ends
  return subprocess.run(["schtasks", "/delete", "/tn", TASK, "/f"], creationflags=hosts.NO_WINDOW).returncode


def status() -> int:
  config = settings()
  address, port = own_address(str(config.get("address", ""))), int(config.get("port", PORT))
  if address is None:
    print("Tailscale isn't running here, so WhiskersCloud can't reach this computer")
    return 1
  request = urllib.request.Request(f"http://{address}:{port}/api/drives", headers={"Authorization": f"Bearer {config['token']}"})
  try:
    with urllib.request.urlopen(request, timeout=30) as answer:
      said = json.load(answer)
  except urllib.error.HTTPError as e:
    print(f"it runs on {address}:{port}, but says {e.code}: {json.load(e).get('error', '')}")
    return 1
  except OSError as e:
    print(f"it doesn't run ({e}). Log: {LOG}")
    return 1
  drives, left = said["drives"], said["preparing"]
  print(f"it runs on {address}:{port}, version {said['version']}")
  print(f"{len(drives)} drives, {sum(d['size'] for d in drives) / 1e9:.1f} GB, {said['free'] / 1e9:.0f} of {said['total'] / 1e9:.0f} GB free")
  print(said["health"]["text"])
  print(f"{sum(d['checked'] for d in drives)} of {sum(d['all'] for d in drives)} files compared with their original")
  print("looking through the videos waits until the game is over" if left is None else f"{left} videos still to be looked through")
  return 0


if __name__ == "__main__":
  if "--background" in sys.argv:
    sys.stdout = sys.stderr = Log(LOG)  # type: ignore[assignment]
  sys.exit(serve())
