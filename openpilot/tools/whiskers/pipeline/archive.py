"""The raw drives, for good, on a large disk of this computer: every log, every camera, whatever the settings or the mode were.

  archive init E:\\WhiskersArchive     once, when the disk is there
  archive run                         what isn't in it yet. Can be stopped at any time
  archive copies                      compressed copies of the full-size videos that have none yet, made here
  archive keep-all | make-room        whether the oldest full-size videos may go when the disk is full. They may not, until make-room was said

It copies from WhiskersCloud's server first, which is quick, and from the 3X what only that has. Logs of all drives come first, then the small video, then the
compressed copies that the server made, then the full-size video. Each file is compared by SHA-256 with its original before it counts. Nothing is ever
deleted on the 3X or the server.

When the disk gets full, new full-size video isn't copied anymore. After make-room the oldest full-size videos make room by themselves, only in this archive
(Room, below), and only for what the archive itself has grown, never for what others put on the disk. A minute in which something happened stays longer than a
plain one. Never deleted: logs, small videos, compressed copies, bookmarked minutes, drives that are kept in WhiskersCloud, and anything of the
last two weeks. The last 60 GB are for logs and small videos only, so that these still come when nothing is left to delete. health() says how it is going.
The layout is WhiskersCloud's, <drive>/files/<minute>/<file> and <drive>/view/<minute>/<copy>, so signals.py reads it as it is, and archive_service.py plays it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import tarfile
import threading
import time
from collections.abc import Callable, Generator
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import subprocess

from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.collect import watched
from openpilot.tools.whiskers.pipeline.hosts import Host, Unreachable

GB = 1_000_000_000
MARKER = ".whiskers-archive"  # without it a folder isn't the archive: a disk that isn't plugged in must not become a folder on C:
SMALLEST_DISK = 500 * GB
FLOOR = 60 * GB
DAY = 86400.0
DRIVING = 257_000_000  # bytes a minute with all cameras and their copies, measured on 267 minutes. 216 MB of it are full-size video
SOON = 20.0  # hours of driving. When there is room for less and nothing will make more, Health says so
CONFIG = hosts.HOME / "archive.json"
COPIES = tuple(f"{view}.{size}.h264" for view in ("road", "wide", "cabin") for size in ("hd", "sd"))  # WhiskersCloud's encode.py makes them
STAGES = (("rlog.zst", "qlog.zst", "record.json", "report.json", "report.html"), ("qcamera.ts",), COPIES, ("fcamera.hevc", "ecamera.hevc", "dcamera.hevc"))
FULL_VIDEO = STAGES[3]  # in the order in which they come from the 3X
RAN = hosts.HOME / "collected.json"  # written at the beginning of each half-hourly run
BATCH = {"oracle": 400_000_000, "3x": 40_000_000}  # bytes: over the 3X's Wi-Fi a batch must not take hours
AGAIN = 15.0  # seconds after a copy from the 3X broke off. Each try asks there first whether it is still parked and its battery good enough
AGAIN_FOR = 25 * 60.0  # seconds from a run's beginning: the next one begins after half an hour, and new drives are looked at after the copying
NOTHING_CAME = 5  # tries in a row, then it is left to the next run
SAFE = re.compile(r"[\w-]+--[\w-]+/(files/(\d+/)?[\w.]+|view/\d+/(road|wide|cabin)\.(hd|sd)\.h264)")
FIRST = datetime(2026, 12, 1).timestamp()  # the 3X arrived after that: a drive before it had a wrong clock
CHOSEN = ("bookmark", "mark")  # somebody pressed a button for it
HAPPENED = ("stop", "rolling_stop", "hard_brake", "jolt", "closing_fast", "close_following", "car_aeb", "car_collision_warning", "warning_collision",
            "disengaged")  # fmt: skip


class Limits(NamedTuple):
  """Bytes and seconds."""

  logs: int = FLOOR  # stays free for logs and small videos. Nothing larger is copied into it
  last: int = 5 * GB  # here those stop as well: a disk without any room can't even take the list of what is on it
  spare: int = 20 * GB  # how much more than what is needed goes at once, about 80 minutes of driving
  young: float = 14 * DAY  # whatever else fills the disk, the last two weeks stay
  longer: float = 60 * DAY  # so much later than a plain minute goes one in which something happened, or of a labeled drive


LIMITS = Limits()


class NotReady(Exception):
  pass


def init(root: Path, small: bool = False) -> None:
  root = root.resolve()
  if hosts.REPO in root.parents or root == hosts.REPO:
    raise NotReady("not inside the repository: these are private")
  root.mkdir(parents=True, exist_ok=True)
  if shutil.disk_usage(root).total < SMALLEST_DISK and not small:
    raise NotReady("that disk is smaller than 500 GB. --small if it is meant")
  if Path(root.anchor) == Path(Path.home().anchor) and not small:
    raise NotReady(f"that is the system's disk ({root.anchor}). Give a folder on the new one, or --small if it is meant")
  (root / MARKER).write_text("WhiskersPilot drive archive\n", encoding="utf-8")
  CONFIG.parent.mkdir(parents=True, exist_ok=True)
  CONFIG.write_text(json.dumps(read(CONFIG, {}) | {"root": str(root)}), encoding="utf-8")


def read(path: Path, default):
  """What was written down. Something else in its place counts as nothing."""
  for _ in range(100):
    try:
      found = json.loads(path.read_text(encoding="utf-8"))
      return found if isinstance(found, type(default)) else default
    except PermissionError:  # Windows, while it is being replaced
      time.sleep(0.01)
    except (OSError, ValueError):
      break
  return default


def write(path: Path, value) -> None:
  """In one step: after a crash it is the old one or the new one. Two at once don't take each other's file away: the last one stays."""
  new = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.partial")
  try:
    new.write_text(json.dumps(value), encoding="utf-8")
    patiently(lambda: os.replace(new, path))
  except BaseException:
    with contextlib.suppress(OSError):
      new.unlink()
    raise


def root() -> Path:
  try:
    where = Path(read(CONFIG, {})["root"])
  except (KeyError, TypeError):
    raise NotReady("no archive yet: archive init FOLDER, on the new disk") from None
  if not (where / MARKER).is_file():
    raise NotReady(f"{where} isn't there. Is the disk connected?")
  return where


@contextlib.contextmanager
def only_one(where: Path) -> Generator[None]:
  """Two at once would each write down only their own files as compared."""
  with open(where / ".lock", "a+b") as f:
    try:
      if sys.platform == "win32":
        import msvcrt

        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
      else:
        import fcntl

        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
      raise NotReady("something else is copying into the archive already") from None
    yield


def patiently(act: Callable[[], object], seconds: float = 20) -> None:
  """Windows doesn't let go of a file while somebody reads it, as archive_service.py does for a moment, or a virus scanner."""
  end = time.monotonic() + seconds
  while True:
    try:
      act()
      return
    except PermissionError:
      if time.monotonic() > end:
        raise
      time.sleep(0.1)


def compared(where: Path, manifest: dict[str, dict[str, str]]) -> None:
  """Writes down the hashes of what is safely here: {drive: {name below files/, or view/...: hash}}."""
  for drive, files in manifest.items():
    sums = where / drive / "sha256.json"
    old = json.loads(sums.read_text(encoding="utf-8")) if sums.is_file() else {}
    sums.with_suffix(".partial").write_text(json.dumps(old | files, indent=0, sort_keys=True), encoding="utf-8")
    patiently(lambda sums=sums: os.replace(sums.with_suffix(".partial"), sums))


def listing(host: Host) -> dict[str, tuple[int, str]]:
  """{name in the archive: (size, path there)} of every recorded file that is finished."""
  text = host.run(f"{host.reader}find {host.drives} -type f -printf '%s %P\\n'", timeout=120)
  found, open_minutes = {}, set()
  for line in text.splitlines():
    size, _, path = line.partition(" ")
    parts = path.split("/")
    if host.name == "3x" and len(parts) == 2 and parts[0].count("--") == 2:
      drive, minute = parts[0].rsplit("--", 1)
      if parts[1].endswith(".lock"):
        open_minutes.add(f"{drive}/files/{minute}/")
      name = f"{drive}/files/{minute}/{parts[1]}"
    else:
      name = path
    if SAFE.fullmatch(name) and int(size) and any(name.endswith("/" + n) for stage in STAGES for n in stage):
      found[name] = int(size), path
  return {n: x for n, x in found.items() if not any(n.startswith(o) for o in open_minutes)}


def cellular(host: Host) -> bool:
  """Whether the 3X is on its SIM card, or on a phone's hotspot, as openpilot itself sees it. An evening of driving is 50 GB there."""
  return host.name == "3x" and host.run("cat /data/params/d/NetworkMetered 2>/dev/null || true", timeout=30).strip() == "1"


def wanted(there: dict[str, tuple[int, str]], where: Path, oldest_first: bool = False) -> list[str]:
  """What is missing here: by stage, the newest drives first in each. From the 3X the oldest: those it deletes first. And of the full video from there the
  road before the cabin: on 2026-12-31 its Wi-Fi was so bad that no file came in a whole run, and all others waited for one of the cabin."""

  def order(name: str) -> tuple:
    parts = name.split("/")
    return (FULL_VIDEO.index(parts[-1]) if parts[-1] in FULL_VIDEO else 0, parts[0], int(parts[2]) if len(parts) == 4 and parts[2].isdigit() else -1)

  out = []
  for stage in STAGES:
    names = [n for n, (size, _) in there.items() if n.rsplit("/", 1)[1] in stage and not ((where / n).is_file() and (where / n).stat().st_size == size)]
    out += sorted(sorted(names), key=order) if oldest_first else sorted(sorted(names), key=lambda n: n.split("/")[0], reverse=True)
  return out


def together(name: str) -> tuple:
  """What may be in one batch: things for which the same room counts, and of the full video only one drive."""
  drive, file = name.split("/", 1)[0], name.rsplit("/", 1)[1]
  return (2, drive) if file in FULL_VIDEO else (1,) if file in COPIES else (0,)


def batches(names: list[str], there: dict, limit: int):
  batch, size = [], 0
  for name in names:
    if batch and (size + there[name][0] > limit or together(name) != together(batch[0])):
      yield batch
      batch, size = [], 0
    batch.append(name)
    size += there[name][0]
  if batch:
    yield batch


def begun(host: Host, names: list[str], there: dict[str, tuple[int, str]], where: Path) -> int:
  """The bytes that are here already of a single file whose copy broke off. A video of the road has 75 MB: over a bad Wi-Fi it never came in one piece."""
  if host.name != "3x" or len(names) != 1:
    return 0
  partial = (where / names[0]).with_name(Path(names[0]).name + ".partial")
  size = partial.stat().st_size if partial.is_file() else 0
  return size if size <= there[names[0]][0] else 0


def copy(host: Host, names: list[str], there: dict[str, tuple[int, str]], where: Path) -> tuple[int, list[str]]:
  """One batch. Gives back the bytes that are now safely here, and what arrived differently."""
  paths = {there[n][1]: n for n in names}
  asked = "\0".join(paths).encode()
  command = f"{host.reader}nice -n 19 tar cf - -C {host.drives} --null --verbatim-files-from -T -"
  have = begun(host, names, there, where)
  if have:  # the rest of it. The sums below are of the whole file, so a beginning that was wrong is thrown away then
    asked, command = b"", f"{host.reader}nice -n 19 tail -c +{have + 1} {shlex.quote(f'{host.drives}/{there[names[0]][1]}')}"
  if host.name == "3x":
    command = watched(command)
  hashes: dict[str, str] = {}
  broke = ""
  # two minutes without an answer, not half a one: over a bad Wi-Fi a new connection takes longer than waiting for this one
  ssh = [host.ssh[0], "-oServerAliveCountMax=24", *host.ssh[1:]] if host.name == "3x" else host.ssh
  process = subprocess.Popen([*ssh, command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)
  assert process.stdin is not None and process.stdout is not None
  try:
    process.stdin.write(asked)
    process.stdin.close()
    if have:
      partial, digest = (where / names[0]).with_name(Path(names[0]).name + ".partial"), hashlib.sha256()
      with open(partial, "r+b") as f:
        while chunk := f.read(1 << 20):
          digest.update(chunk)
        while chunk := process.stdout.read(1 << 16):
          digest.update(chunk)
          f.write(chunk)
      if partial.stat().st_size < there[names[0]][0]:
        raise tarfile.ReadError("unexpected end of data")
      hashes[names[0]] = digest.hexdigest()
    with tarfile.open(fileobj=process.stdout, mode="r|") if not have else contextlib.nullcontext([]) as tar:
      for member in tar:
        name = paths.get(member.name.removeprefix("./"))
        if name is None or not member.isfile() or (source := tar.extractfile(member)) is None:
          continue
        target = where / name
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with open(target.with_name(target.name + ".partial"), "wb") as f:
          while chunk := source.read(1 << 16):  # the last one is lost when it breaks off
            digest.update(chunk)
            f.write(chunk)
        hashes[name] = digest.hexdigest()
  except (tarfile.TarError, OSError) as e:
    broke = f"{host.name}: the copy stopped early ({type(e).__name__}); the next run goes on"
  finally:
    process.kill()
    process.wait()
  if broke:  # what arrived whole before that still counts
    paths = {p: n for p, n in paths.items() if n in hashes}
    if not paths:
      raise Unreachable(broke)
  said = host.run(
    f"cd {host.drives if host.name == '3x' else '/'} && {host.reader}nice -n 19 xargs -0 sha256sum",
    "\0".join(p if host.name == "3x" else f"{host.drives}/{p}" for p in paths).encode(),
    timeout=600,
  )
  original = {line[66:].removeprefix(host.drives + "/"): line[:64] for line in said.splitlines()}
  done, wrong = 0, []
  manifest: dict[str, dict] = {}
  for path, name in paths.items():
    partial = (where / name).with_name(Path(name).name + ".partial")
    if hashes.get(name) and hashes[name] == original.get(path):
      patiently(lambda partial=partial, name=name: os.replace(partial, where / name))
      done += (where / name).stat().st_size
      manifest.setdefault(name.split("/")[0], {})[name.split("/", 1)[1].removeprefix("files/")] = hashes[name]
    else:
      partial.unlink(missing_ok=True)
      wrong.append(name)
  compared(where, manifest)
  if broke:
    raise Unreachable(broke)
  return done, wrong


def came(names: list[str], there: dict[str, tuple[int, str]], where: Path) -> tuple[list[str], int]:
  """Which of them are here, and the bytes of what isn't whole yet."""
  whole = [n for n in names if (where / n).is_file() and (where / n).stat().st_size == there[n][0]]
  partial = [(where / n).with_name(Path(n).name + ".partial") for n in names if n not in whole]
  return whole, sum(p.stat().st_size for p in partial if p.is_file())


def patient(host: Host, names: list[str], there: dict[str, tuple[int, str]], where: Path, until: float, say) -> tuple[int, list[str]]:
  """copy(), and from the 3X again and again until then, as long as something comes. One break used to end the whole run, and the next came half an hour
  later: on 2026-12-31 that was one try and not one file."""
  done, nothing = 0, 0
  while True:
    _, had = came(names, there, where)
    try:
      more, wrong = copy(host, names, there, where)
      return done + more, wrong
    except Unreachable as e:
      whole, size = came(names, there, where)
      nothing = 0 if whole or size > had else nothing + 1
      if host.name != "3x" or nothing >= NOTHING_CAME or time.monotonic() + AGAIN > until:
        raise
      done += sum(there[n][0] for n in whole)
      names = [n for n in names if n not in whole]
      if not names:
        return done, []
      say(f"{e}: in {AGAIN:.0f} s, {size / 1e6:.0f} MB of this file are here")
      time.sleep(AGAIN)


def run(only: list[str] | None = None, limit: int = 0, minutes: float = 0, say=print, db=None, limits: Limits = LIMITS, paid: bool = False) -> dict:
  """With db, which knows what happened in the drives, the oldest full-size videos make room. Without it nothing is deleted. paid: also over the 3X's SIM
  card. Otherwise what is only on the 3X waits for Wi-Fi."""
  with only_one(root()):
    return _run(only, limit, minutes, say, db, limits, paid)


def _run(only: list[str] | None, limit: int, minutes: float, say, db, limits: Limits, paid: bool) -> dict:
  where, began = root(), time.monotonic()
  result: dict = {"copied": 0, "files": 0, "wrong": [], "left": 0, "stopped": "", "deleted": 0, "too_old": 0}
  room, asked = Room(where, db, limits, say), False
  for host in (hosts.oracle(), hosts.threex()):
    if host is None:
      continue
    left = bytes_left = 0
    try:
      there = listing(host)
      if host.name == "oracle":
        asked = True
        try:
          room.keep(kept(host))
        except RuntimeError as e:  # then what it said the last time counts
          say(f"which drives are kept isn't known: {e}")
      gone = {n for n in pruned(where) if n.split("/", 1)[0] not in room.kept()}  # one that was kept since may come back
      names = [n for n in wanted(there, where, host.name == "3x") if (not only or n.split("/")[0] in only) and n not in gone]
      left, bytes_left = len(names), sum(there[n][0] for n in names)
      if host.name == "3x":
        room.note["waits"] = bytes_left
      for batch in batches(names, there, BATCH[host.name]):
        size, sort = sum(there[n][0] for n in batch), together(batch[0])[0]
        if minutes and time.monotonic() - began > minutes * 60:
          result["stopped"] = "the time for this run is over"
          break
        if limit and result["copied"] + size > limit:
          result["stopped"] = "as much as was asked for"
          break
        if not paid and cellular(host):  # asked again for each: the car may drive off, and with it goes the Wi-Fi
          result["stopped"] = "the 3X is on cellular, this waits for Wi-Fi"
          say(f"{host.name}: {bytes_left / GB:.1f} GB wait for Wi-Fi")
          break
        fits = room.make(size, sort, batch[0].split("/")[0])
        if fits == "older":  # than everything that could go for it
          room.forget(batch)
          result["too_old"] += len(batch)
          left, bytes_left = left - len(batch), bytes_left - size
          if host.name == "3x":
            room.note["waits"] = bytes_left
          continue
        if not fits:
          result["stopped"] = "the archive's disk is full"
          break
        done, wrong = patient(host, batch, there, where, began + min(AGAIN_FOR, minutes * 60), say)
        room.came(done)
        result["copied"] += done
        result["files"] += len(batch) - len(wrong)
        result["wrong"] += wrong
        left, bytes_left = left - len(batch), bytes_left - size
        if host.name == "3x":
          room.note["waits"] = bytes_left
        say(f"{host.name}: {done / GB:.2f} GB, {left} files left")
    except (Unreachable, RuntimeError) as e:
      result.setdefault("errors", []).append(str(e))
      say(str(e))
    result["left"] += left  # also after a copy that broke off: on 2026-12-31 it said 0 while 32 minutes of video were only on the 3X
  room.make(0)  # the logs' room, also when nothing came
  result["deleted"] = len(room.gone)
  room.done(asked or hosts.oracle() is None)
  return result


def copies(minutes: float = 0, quiet: Callable[[], bool] = lambda: False, floor: int = FLOOR, say=print) -> dict:
  """What WhiskersCloud's server does for its drives: an HD and a small copy of each full-size video that has none, for phones and for several cameras
  at once. One at a time, with one thread for reading and one for each copy, and not while quiet() says that somebody wants the computer."""
  from openpilot.tools.whiskers.cloud import encode

  where, began = root(), time.monotonic()
  result: dict = {"made": 0, "failed": [], "left": 0, "stopped": ""}
  ffmpeg = shutil.which("ffmpeg")
  if ffmpeg is None:
    raise NotReady("there is no ffmpeg on this computer")
  with only_one(where):
    jobs = [(drive.name, *job) for drive in sorted(where.glob("*--*"), reverse=True) for job in encode.missing(where, drive.name)]
    for i, (drive, minute, view, source) in enumerate(jobs):
      result["left"] = len(jobs) - i
      if quiet():
        result["stopped"] = "the game is running"
      elif shutil.disk_usage(where).free < floor:
        result["stopped"] = "the archive's disk is nearly full"
      elif minutes and time.monotonic() - began > minutes * 60:
        result["stopped"] = "the time for this run is over"
      if result["stopped"]:
        break
      problem = encode.encode(where, drive, minute, view, source, ffmpeg, drives=where)
      if problem:
        result["failed"].append(f"{drive} minute {minute} {view}: {problem}")
        (where / drive / "view" / str(minute)).mkdir(parents=True, exist_ok=True)
        (where / drive / "view" / str(minute) / f"{view}.failed").write_text(json.dumps({"why": problem}), encoding="utf-8")
      else:
        made = [f"view/{minute}/{view}.{size}.h264" for size in encode.copies(view)]
        compared(where, {drive: {name: hashlib.sha256((where / drive / name).read_bytes()).hexdigest() for name in made}})
        result["made"] += 1
      say(f"{drive} minute {minute} {view}: {problem or 'done'}, {len(jobs) - i - 1} left")
    else:
      result["left"] = 0
    shutil.rmtree(where / "encoding", ignore_errors=True)
  return result


# *** room ***


def pruned(where: Path) -> set[str]:
  """What was deleted to make room, or was too old to come when there was none. It isn't fetched again."""
  return set(read(where / "pruned.json", []))


def own(where: Path) -> int:
  """The bytes of all drives in the archive. What else is on the disk belongs to somebody else."""
  total, folders = 0, [str(where)]
  while folders:
    with contextlib.suppress(OSError), os.scandir(folders.pop()) as entries:
      for entry in entries:
        if entry.is_dir(follow_symlinks=False):
          folders.append(entry.path)
        elif SAFE.fullmatch(Path(entry.path).relative_to(where).as_posix()):
          total += entry.stat(follow_symlinks=False).st_size
  return total


def allowed() -> int | None:
  """The bytes that others had on the disk when somebody turned deleting on (archive make-room), or None: nobody did, so nothing is ever deleted."""
  config = read(CONFIG, {})
  others = config.get("others")
  return int(others) if isinstance(others, int | float) and not config.get("keep_all") else None


def kept(server: Host) -> list[str]:
  """The drives that somebody keeps, in WhiskersCloud or on the 3X, which tells it."""
  text = server.run(f"{server.reader}grep -rlE --include=meta.json '\"keep\": *true' {server.drives}; test $? -le 1", timeout=120)
  return sorted(line.removeprefix(f"{server.drives}/").split("/")[0] for line in text.splitlines() if line.startswith(f"{server.drives}/"))


class Video(NamedTuple):
  name: str
  size: int
  when: float  # it was driven
  goes: float  # its turn: the smallest first


def videos(db, where: Path, held: set[str], limits: Limits) -> list[Video]:
  """The full-size videos that may be deleted, in the order in which they go: the oldest first, and what tells something later. A drive that the
  pipeline hasn't looked at isn't among them, because nobody knows yet what happened in it."""
  known = {r[0]: r[1] or 0 for r in db.execute("select drive, started from drives")}
  labeled = {r[0] for r in db.execute("select drive from labels")}
  chosen, happened = set(), set()
  for drive, minute, second, kind in db.execute("select drive, minute, second, kind from events"):
    if kind in CHOSEN:
      chosen |= {(drive, minute)} | ({(drive, minute - 1)} if (second or 0) < 20 else set())  # what it was pressed for came before it
    elif kind in HAPPENED:
      happened.add((drive, minute))
  now, found = time.time(), []  # noqa: TID251
  for path in where.glob("*/files/*/*camera.hevc"):
    name = path.relative_to(where).as_posix()
    drive, _, minute, file = name.split("/")
    if file not in FULL_VIDEO or not SAFE.fullmatch(name) or drive not in known or drive in held or (drive, int(minute)) in chosen:
      continue
    try:
      stat = path.lstat()
    except OSError:
      continue
    # with a wrong clock a new drive must not look like the oldest one: then it counts when it was copied
    when = known[drive] if known[drive] > FIRST else stat.st_mtime
    if now - when >= limits.young:
      tells = drive in labeled or (drive, int(minute)) in happened
      found.append(Video(name, stat.st_size, when, when + (limits.longer if tells else 0)))
  return sorted(found, key=lambda v: (v.goes, v.name))


class Room:
  """How much is free on the archive's disk, and what goes when that isn't enough. Only for who has the archive for himself: only_one.

  Videos go only after somebody turned that on, and only for what the archive itself has grown. Whatever others put on the disk since then never costs a
  drive: then new full-size video isn't copied anymore, and Health says why.

  room.json has what health() tells: when the server was last asked, how much was deleted, what doesn't fit, what others have on the disk, and which
  drives are kept."""

  def __init__(self, where: Path, db=None, limits: Limits = LIMITS, say=print):
    self.where, self.db, self.limits, self.say = where, db, limits, say
    self.note = read(where / "room.json", {})
    if hosts.oracle() is None:  # there is no cloud, so nothing is kept in it
      self.note.setdefault("kept", [])
    self.gone: set[str] = set()  # what this run deleted
    self.newest = 0.0  # of it
    self.full = self.stuck = ""
    self._videos: list[Video] | None = None
    self._own: int | None = None

  def free(self) -> int:
    return shutil.disk_usage(self.where).free

  def others(self) -> int:
    """The bytes that aren't the archive's. It is read once what the archive has: nobody else writes to it during a run."""
    if self._own is None:
      self._own = own(self.where)
    disk = shutil.disk_usage(self.where)
    return max(0, disk.total - disk.free - self._own)

  def came(self, size: int) -> None:
    if self._own is not None:
      self._own += size

  def keep(self, drives: list[str]) -> None:
    if drives != self.note.get("kept"):
      self.note["kept"], self._videos = drives, None
      write(self.where / "room.json", self.note)  # before anything is deleted: the next run may not reach the server

  def knows(self) -> bool:
    """Whether it was ever told which drives are kept. Before that, nothing is deleted."""
    return isinstance(self.note.get("kept"), list)

  def kept(self) -> set[str]:
    return set(self.note["kept"]) if self.knows() else set()

  def videos(self) -> list[Video]:
    if self._videos is None:
      may = self.db is not None and self.knows() and allowed() is not None
      self._videos = videos(self.db, self.where, self.kept(), self.limits) if may else []
    return self._videos

  def when(self, drive: str) -> float:
    """When a drive was, for what is still to come. One that nobody knows yet counts as new, and so does one with something that is never deleted."""
    row = self.db.execute("select started from drives where drive=?", (drive,)).fetchone() if self.db is not None else None
    if row is None or (row[0] or 0) <= FIRST or drive in self.kept():
      return time.time()  # noqa: TID251
    kinds = {r[0] for r in self.db.execute("select distinct kind from events where drive=?", (drive,))}
    return time.time() if kinds & set(CHOSEN) else row[0]  # noqa: TID251

  def make(self, size: int, sort: int = 0, drive: str = "") -> str:
    """Room for so many bytes. sort: 0 for logs and small videos, 1 for compressed copies, 2 for full-size video of a drive, for which only older video goes.
    Gives back "fits", "older" if the disk has only newer full-size video, or nothing: it is full."""
    mine = self.when(drive) if sort == 2 else float("inf")
    if mine < self.newest:
      return "older"
    lacking = self.limits.logs + size - self.free()
    if lacking > 0 and not self.stuck and (others := allowed()) is not None:
      lacking -= max(0, self.others() - others)  # that much is lacking because of somebody else
    if lacking > 0 and not self.stuck:
      going, total = [], 0
      for video in self.videos():
        if total >= lacking + self.limits.spare:
          break
        if video.when < mine:
          going.append(video)
          total += video.size
      if going and (sort != 2 or total >= lacking):  # a full-size video that doesn't fit all the same isn't worth any of them
        self.delete(going)
    left = self.free() - size
    if left < self.limits.logs and not self.full and sort != 2:  # the logs' room is in use already
      self.full = "video"
    if left >= (self.limits.logs if sort else self.limits.last):
      return "fits"
    if sort == 2 and any(v.when >= mine for v in self.videos()):
      return "older"
    self.full = "video" if sort else "logs"
    return ""

  def forget(self, names: list[str]) -> None:
    write(self.where / "pruned.json", sorted(pruned(self.where) | set(names)))

  def delete(self, going: list[Video]) -> None:
    """First it is written down, then it goes: what is gone without a note would be fetched again."""
    if not (self.where / MARKER).is_file():
      raise NotReady(f"{self.where} isn't there anymore")
    inside, before, deleted = self.where.resolve(), self.free(), []
    self.forget([v.name for v in going])
    for video in going:
      path = self.where / video.name
      if path.is_symlink() or inside not in path.resolve().parents:  # a link out of the archive
        continue
      try:
        path.unlink()
      except FileNotFoundError:
        continue
      except PermissionError:  # somebody is watching it. It goes the next time
        continue
      deleted.append(video)
    self.gone |= {v.name for v in deleted}
    self._videos = [v for v in self.videos() if v.name not in {g.name for g in going}]
    if not deleted:
      return
    self.newest = max(self.newest, *(v.when for v in deleted))
    size, total = sum(v.size for v in deleted), self.deleted(self.note)
    self.came(-size)
    self.note["deleted"] = {"files": total["files"] + len(deleted), "bytes": total["bytes"] + size, "last": time.time()}  # noqa: TID251
    write(self.where / "room.json", self.note)
    self.say(f"the archive's disk is getting full: {len(deleted)} of the oldest full-size videos went, {size / GB:.1f} GB")
    if self.free() - before < size / 2:  # something else fills the disk as fast, or keeps what was deleted. Deleting more wouldn't help
      self.stuck = "stuck"

  @staticmethod
  def deleted(note: dict) -> dict:
    """How much went so far, also if somebody wrote something strange into the file."""
    found = note.get("deleted")
    whole = isinstance(found, dict) and all(isinstance(found.get(k), int | float) for k in ("files", "bytes", "last"))
    return found if whole and found else {"files": 0, "bytes": 0, "last": 0.0}

  def done(self, asked: bool) -> None:
    self.note.update(full=self.full, stuck=bool(self.stuck), others=self.others())
    if asked:
      self.note["asked"] = time.time()  # noqa: TID251
    write(self.where / "room.json", self.note)


def keep_all(on: bool) -> None:
  """Whether nothing is deleted by itself, also when the disk is full. That is so until somebody turns it off, and then what others have on the disk at
  that moment is theirs."""
  where = root()
  config = {k: v for k, v in read(CONFIG, {}).items() if k != "others"} | {"keep_all": on}
  write(CONFIG, config if on else config | {"others": Room(where).others()})


def prune(db, need: int, really: bool = False) -> list[str]:
  """By hand: the oldest full-size videos, in the same order but also of the last two weeks, until so many bytes are free. Without really, only what
  would go."""
  where = root()
  with only_one(where) if really else contextlib.nullcontext():
    room = Room(where, db, LIMITS._replace(young=0), say=lambda _: None)
    if not room.knows():
      raise NotReady("it doesn't know yet which drives are kept: archive run, once")
    going, free = [], room.free()
    for video in videos(db, where, room.kept(), room.limits):
      if free >= need:
        break
      going.append(video)
      free += video.size
    if really and going:
      room.delete(going)
      return [v.name for v in going if v.name in room.gone]
  return [v.name for v in going]


def day(t: float) -> str:
  return f"{datetime.fromtimestamp(t):%B} {datetime.fromtimestamp(t).day}"


def health(where: Path | None = None, up: float = DAY) -> dict:
  """How the archive is doing, in a few words for a person. problem: somebody should look. up: seconds since this computer began to look after it; after
  it was off for days, the first copy takes a while."""
  try:
    where = where or root()
    note, disk = read(where / "room.json", {}), shutil.disk_usage(where)
  except (NotReady, OSError):
    return {"problem": True, "text": "The archive's disk isn't connected."}
  others, deleted, asked = note.get("others"), Room.deleted(note), note.get("asked")
  others, may = others if isinstance(others, int | float) else 0, allowed()
  theirs = may is not None and others - may > GB  # they took more since, and for that nothing is deleted
  stops = may is None or theirs
  text, problem = [f"{disk.free / GB:,.0f} of {disk.total / GB:,.0f} GB free."], True
  if others >= 50 * GB:
    text.append(f"Other files take {others / GB:,.0f} GB.")
  hours = max(0, disk.free - FLOOR) / DRIVING / 60
  if note.get("full") == "logs":
    text.append("It is full. Nothing is saved anymore, not even logs.")
  elif note.get("stuck"):
    text.append("Old videos were deleted, but that didn't make room. Something else fills the disk.")
  elif note.get("full"):
    why = "deleting old videos is turned off" if may is None else "no drive is deleted for other files" if theirs else "no old video is left that may go"
    text.append(f"It is full, and {why}. New full-size videos aren't saved. Logs still are.")
  elif isinstance(asked, int | float) and time.time() - asked > DAY and up > DAY / 12:  # noqa: TID251
    text.append(f"Nothing new was copied since {day(asked)}.")
  elif isinstance(ran := read(RAN, {}).get("at"), int | float) and time.time() - ran > DAY / 8 and up > DAY / 8:  # noqa: TID251
    text.append(f"The PC hasn't looked for new drives since {datetime.fromtimestamp(ran):%H:%M on %b} {datetime.fromtimestamp(ran).day}.")
  elif stops and hours < SOON:
    text.append(f"It is full soon: after about {hours:,.0f} hours of driving no more videos are saved. Nothing is deleted.")
  else:
    problem = False
  if deleted["files"]:
    text.append(f"The oldest full-size videos make room: {deleted['files']:,} went so far, the last on {day(deleted['last'])}. Logs and small videos stay.")
  elif not problem:
    text.append(f"That is about {hours:,.0f} hours of driving. Then {'no more videos are saved' if stops else 'the oldest full-size videos make room'}.")
  if isinstance(waits := note.get("waits"), int | float) and waits >= GB / 10:
    text.append(f"{waits / GB:,.1f} GB of full-size recordings are only on the 3X. They are copied while it is online. A full 3X deletes its oldest.")
  return {"problem": problem, "text": " ".join(text)}
