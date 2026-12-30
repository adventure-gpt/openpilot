#!/usr/bin/env python3
"""Saves every drive that is kept in WhiskersCloud on this computer, so that it is safe whatever happens to the server. docs/whiskerspilot/CLOUD.md

  python openpilot/tools/whiskers/keep_sync.py                  copy what is new now
  python openpilot/tools/whiskers/keep_sync.py install          do that by itself, every fifteen minutes (Windows)
  python openpilot/tools/whiskers/keep_sync.py uninstall        stop doing that. What was saved stays
  python openpilot/tools/whiskers/keep_sync.py list             what is kept, and what of it is here

Each drive gets a folder in Videos/WhiskersCloud: drive.mp4, the whole drive as one video, and originals, every file as the 3X recorded it. Each file is
compared with its hash before the server is told that it is safe here. Only then may the server give up a kept drive's full-size videos for room.
Nothing here is ever deleted by this program. If the disk has less than 25 GB left it copies no more full-size files, says so, and WhiskersCloud's
Status page shows it. The small ones, which are enough to watch a drive, go on until 5 GB.

It works in the background and pauses while a game or anything else has the whole screen, or while a program named in "quiet_while" of
~/.config/whiskerspilot/cloud.json runs. Only the server's backup, less than a megabyte a day, doesn't wait for that. "kept_folders" there can name
folders on several disks: a new drive goes to the first one that has room for it. Needs only Python, and Tailscale running.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Generator, Iterator
from datetime import datetime
from pathlib import Path

SETTINGS = Path.home() / ".config" / "whiskerspilot"
CONFIG, ACCESS = SETTINGS / "cloud.json", SETTINGS / "cloud-archive.json"
BACKUPS = SETTINGS / "cloud-backups"
DEFAULT_FOLDER = Path.home() / "Videos" / "WhiskersCloud"
PROGRAM = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "WhiskersPilot"
LOG = PROGRAM / "keep_sync.log"
TASK, EVERY = "WhiskersCloud kept drives", 15
KEEP_FREE, KEEP_FREE_SMALL = 25_000_000_000, 5_000_000_000  # for full-size files, and for the others
LARGE = re.compile(r"rlog|hevc")
PACE = 6_000_000  # bytes a second
BLOCK = 1 << 18
TIMEOUT = 60
LOOK = 10  # seconds between looks whether somebody plays
BACKUPS_KEPT = 14
NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DRIVE = re.compile(r"[A-Za-z0-9_-]{1,40}--[A-Za-z0-9_-]{1,40}")
FILE = re.compile(r"(record\.json|report\.json|report\.html|(0|[1-9]\d{0,3})/[a-z]{4,8}(\.zst|\.bz2|\.ts|\.hevc)?)")
BACKUP = re.compile(r"state-\d{8}\.tar\.gz")
ORDER = ("record", "report", "qlog", "qcamera", "fcamera", "rlog", "ecamera", "dcamera")


class Paused(Exception):
  """Somebody wants the computer for themselves. Its message says who."""


class Trouble(Exception):
  """It can't go on, and the operator should know. Its message goes to the Status page."""


def now() -> float:
  return time.time()  # noqa: TID251


def read_json(path: Path, default):
  try:
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, type(default)) else default
  except (OSError, ValueError):
    return default


def write_json(path: Path, value) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  new = path.with_name(path.name + ".new")
  new.write_text(json.dumps(value, indent=1), encoding="utf-8")
  os.replace(new, path)


class Cloud:
  def __init__(self, url: str, token: str):
    self.url, self.token = url.rstrip("/"), token

  def open(self, path: str, body: dict | None = None, start: int = 0):
    headers = {"Authorization": f"Bearer {self.token}", **({"Range": f"bytes={start}-"} if start else {})}
    request = urllib.request.Request(self.url + path, None if body is None else json.dumps(body).encode(), headers)
    return urllib.request.urlopen(request, timeout=TIMEOUT)

  def ask(self, path: str, body: dict | None = None) -> dict:
    with self.open(path, body) as response:
      return json.load(response)


def quiet(names: list) -> str:
  """Whether to leave the computer alone, and because of what."""
  if sys.platform != "win32":
    return ""
  state = ctypes.c_int()
  if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in (2, 3, 4):
    return "paused while something has the whole screen"
  if names:
    try:
      running = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, creationflags=NO_WINDOW,
                               timeout=30).stdout.decode(errors="replace").lower()
    except (OSError, subprocess.SubprocessError):
      return ""
    for name in names:
      if f'"{str(name).lower()}"' in running:
        return f"paused while {name} runs"
  return ""


def hash_of(path: Path) -> str:
  digest = hashlib.sha256()
  with open(path, "rb") as f:
    while block := f.read(1 << 20):
      digest.update(block)
  return digest.hexdigest()


class Saver:
  def __init__(self, cloud: Cloud, folders: Path | list[Path], say: Callable[[str], None] = print, why_quiet: Callable[[], str] = lambda: "",
               pace: float = PACE, free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free, keep_free: int = KEEP_FREE,
               sleep: Callable[[float], None] = time.sleep):
    self.cloud, self.say, self.why_quiet, self.pace = cloud, say, why_quiet, pace
    self.folders = folders if isinstance(folders, list) else [folders]
    self.free, self.keep_free, self.sleep = free, keep_free, sleep
    self.looked = 0.0

  def place(self, about: dict) -> Path:
    """The folder of a drive stays the one that it got first, also if its time becomes known later."""
    name = about["drive"]
    for folder in self.folders:
      for path in folder.glob(f"*({name})"):
        return path
    began, size = about.get("time") or about.get("added") or now(), sum(f[0] for f in about.get("files", {}).values())
    folder = next((f for f in self.folders if f.is_dir() and self.free(f) - size > self.keep_free), self.folders[0])
    return folder / f"{datetime.fromtimestamp(began):%Y-%m-%d %H.%M} ({name})"

  def check_quiet(self, at_once: bool = False) -> None:
    if at_once or time.monotonic() - self.looked > LOOK:
      self.looked = time.monotonic()
      if why := self.why_quiet():
        raise Paused(why)

  def blocks(self, path: str, start: int = 0, whatever: bool = False) -> Iterator[bytes]:
    """In an even stream, so that nobody else on the connection notices. whatever: also while somebody plays."""
    with self.cloud.open(path, start=start) as response:
      if start and response.status != 206:
        raise OSError("the server can't go on where it stopped")
      expected, got, begin = int(response.headers["Content-Length"]), 0, time.monotonic()
      while block := response.read(BLOCK):
        got += len(block)
        yield block
        if not whatever:
          self.check_quiet()
        ahead = got / self.pace - (time.monotonic() - begin)
        if ahead > 0:
          self.sleep(min(ahead, 5))
      if got != expected:
        raise OSError("the connection broke")

  def room(self, size: int, place: Path, large: bool = False) -> None:
    keep_free = self.keep_free if large else min(self.keep_free, KEEP_FREE_SMALL)
    disk = next(p for p in place.parents if p.is_dir())
    if self.free(disk) - size < keep_free:
      raise Trouble(f"The PC has less than {keep_free / 1e9:.0f} GB free, so not everything that you keep is saved there.")

  def fetch(self, drive: str, rel: str, size: int, sha: str, target: Path) -> bool:
    """Whether it is here now, with the right hash. What a broken connection left behind is used the next time."""
    part = target.with_name(target.name + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    start = part.stat().st_size if part.exists() else 0
    if start > size:
      part.unlink()
      start = 0
    self.room(size - start, target, LARGE.search(rel) is not None)
    if start < size:
      with open(part, "ab") as f:
        for block in self.blocks(f"/files/{drive}/{rel}", start):
          f.write(block)
        f.flush()
        os.fsync(f.fileno())
    if hash_of(part) != sha:
      part.unlink()
      self.say(f"{drive} {rel}: the hash is wrong, once more the next time")
      return False
    os.replace(part, target)
    return True

  def whole(self, drive: str, target: Path) -> None:
    """The small videos of all minutes as one, which every player opens."""
    new = target.with_name("." + target.name)
    with open(new, "wb") as f:
      for block in self.blocks(f"/save/{drive}.mp4"):
        f.write(block)
    os.replace(new, target)

  @staticmethod
  def here(place: Path, known: dict) -> dict:
    """What was saved and is still as it was. A file that was touched since is hashed again."""
    found = {}
    for rel, (size, sha, touched) in known.items():
      path = place / "originals" / rel
      try:
        about = path.stat()
        if about.st_size == size and (about.st_mtime_ns == touched or hash_of(path) == sha):
          found[rel] = [size, sha, about.st_mtime_ns]
      except OSError:
        pass
    return found

  def correct(self, about: dict) -> None:
    """Takes back what the server believes is here and isn't: it may give up its own copy because of that. So this comes before everything else."""
    place = self.place(about)
    files = self.here(place, read_json(place / "saved.json", {}).get("files", {}))
    if any(saved and files.get(rel, [])[:2] != [size, sha] for rel, (size, sha, saved) in about["files"].items()):
      self.cloud.ask("/api/archive/saved", {"drive": about["drive"], "files": {rel: f[1] for rel, f in files.items()}})
      for rel, f in about["files"].items():
        f[2] = files.get(rel, [])[:2] == f[:2]

  def save(self, about: dict, only_small: bool = False) -> int:
    """The number of files that are still missing."""
    drive, place = about["drive"], self.place(about)
    note = read_json(place / "saved.json", {})
    files = self.here(place, note.get("files", {}))
    told = {rel for rel, (_, _, saved) in about["files"].items() if saved}

    def tell() -> None:
      write_json(place / "saved.json", {**note, "drive": drive, "title": about.get("title", ""), "time": about.get("time"), "files": files})
      self.cloud.ask("/api/archive/saved", {"drive": drive, "files": {rel: f[1] for rel, f in files.items()}})

    wanted = [(rel, size, sha) for rel, (size, sha, _) in about["files"].items() if FILE.fullmatch(rel) and files.get(rel, [])[:2] != [size, sha]]
    wanted.sort(key=lambda f: (next((i for i, kind in enumerate(ORDER) if f[0].rsplit("/", 1)[-1].startswith(kind)), len(ORDER)),
                               int(f[0].split("/")[0]) if "/" in f[0] else -1))
    missing = 0
    changed = {rel for rel in files if rel in about["files"]} != told
    try:
      for rel, size, sha in wanted:
        if only_small and LARGE.search(rel):
          missing += 1
          continue
        if self.fetch(drive, rel, size, sha, place / "originals" / rel):
          files[rel] = [size, sha, (place / "originals" / rel).stat().st_mtime_ns]
          changed = True
          if size > 10_000_000:
            tell()
            changed = False
        else:
          missing += 1
      videos = sorted(f[1] for rel, f in files.items() if rel.endswith("qcamera.ts"))
      signature = hashlib.sha256("".join(videos).encode()).hexdigest()
      coming = any(w[0].endswith("qcamera.ts") and w[0] not in files for w in wanted)
      if videos and (note.get("whole") != signature or not (place / "drive.mp4").is_file()) and not coming:
        self.room(3_000_000 * len(videos), place / "drive.mp4")
        self.whole(drive, place / "drive.mp4")
        note["whole"] = signature
        changed = True
    finally:
      if changed and files:
        tell()
    return missing

  def back_up(self, backups: list) -> None:
    """The account and the list of drives, in case the server is lost."""
    for name, size in backups[:BACKUPS_KEPT]:
      target = BACKUPS / name
      if BACKUP.fullmatch(name) and not (target.is_file() and target.stat().st_size == size):
        target.parent.mkdir(parents=True, exist_ok=True)
        new = target.with_name("." + name)
        with open(new, "wb") as f:
          for block in self.blocks(f"/backup/{name}", whatever=True):
            f.write(block)
        os.replace(new, target)
    for old in sorted(BACKUPS.glob("state-*.tar.gz"), reverse=True)[BACKUPS_KEPT:]:
      old.unlink()

  def run(self) -> str:
    """One look at what is kept, and saving it. What stood in the way, or nothing."""
    for folder in self.folders:
      if Path(folder.anchor or ".").exists():
        folder.mkdir(parents=True, exist_ok=True)
    index = self.cloud.ask("/api/archive/index")
    drives = [d for d in index["drives"] if DRIVE.fullmatch(str(d.get("drive")))]
    problem = paused = ""
    waiting = 0
    for about in drives:
      self.correct(about)
    try:
      self.back_up(index.get("backups", []))
      if away := [f for f in self.folders if not Path(f.anchor or ".").exists()]:  # or a drive that is there would be copied once more to another disk
        raise Trouble(f"The disk with {away[0]} isn't there, so nothing that you keep is saved at the moment.")
      self.check_quiet(at_once=True)
      # first the small files of every drive: a day's drives are safe within minutes, and the large ones follow
      for only_small in (True, False):
        for about in sorted(drives, key=lambda d: d.get("time") or d.get("added") or 0, reverse=True):
          try:
            missing = self.save(about, only_small)
          except urllib.error.HTTPError as e:
            if e.code not in (403, 404):  # not kept anymore, or deleted, since it was asked
              raise
            continue
          waiting += 0 if only_small else missing
    except Paused as e:
      paused = str(e)
    except Trouble as e:
      problem = str(e)
    used = sum(p.stat().st_size for folder in self.folders for p in folder.rglob("*") if p.is_file())
    self.cloud.ask("/api/archive/status", {"free": self.free(self.folders[0]), "used": used, "folder": ", ".join(map(str, self.folders)),
                                           "problem": problem, "paused": paused, "waiting": waiting})
    return problem or paused


def access(config: dict) -> tuple:
  """The address and the archive's own token, which can't do anything but read what is kept."""
  known = read_json(ACCESS, {})
  if known.get("url") and known.get("token"):
    return known["url"], known["token"]
  sys.path.insert(0, str(Path(__file__).parent / "cloud"))
  import cloud_deploy  # ty: ignore[import-not-found]
  full = cloud_deploy.load_config()
  token = cloud_deploy.Server(full).tokens().get("archive")
  if not token:
    raise SystemExit("the server has no token for this yet: update it with cloud_deploy.py deploy")
  url = f"http://{full['address']}:{full['port']}"
  write_json(ACCESS, {"url": url, "token": token})
  return url, token


@contextlib.contextmanager
def only_one() -> Generator[None]:
  PROGRAM.mkdir(parents=True, exist_ok=True)
  with open(PROGRAM / "keep_sync.lock", "a+b") as f:
    try:
      if sys.platform == "win32":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
      else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
      raise SystemExit("it is running already") from None
    yield


def log(text: str) -> None:
  try:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > 500_000:
      os.replace(LOG, LOG.with_suffix(".old"))
    with open(LOG, "a", encoding="utf-8") as f:
      f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
  except OSError:
    pass


def gently() -> None:
  if sys.platform == "win32":  # the lowest priority for the processor, the disk and memory
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x00100000)


def install(folder: Path) -> None:
  if sys.platform != "win32":
    raise SystemExit("this sets up a Windows task, so run it with Windows' own Python")
  PROGRAM.mkdir(parents=True, exist_ok=True)
  program = PROGRAM / "keep_sync.py"  # its own copy, so that it works whatever the source folder has checked out
  shutil.copyfile(__file__, program)
  windowless = Path(sys.executable).with_name("pythonw.exe")
  command = f'"{windowless}" "{program}" --background --to "{folder}"'
  subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "MINUTE", "/MO", str(EVERY), "/TR", command], check=True)
  subprocess.run(["schtasks", "/Run", "/TN", TASK], check=True)
  print(f"Kept drives are saved in {folder}, and its log is {LOG}")


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("command", nargs="?", default="run", choices=("run", "install", "uninstall", "list"))
  parser.add_argument("--to", type=Path, default=DEFAULT_FOLDER, help=f"the folder, normally {DEFAULT_FOLDER}")
  parser.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
  args = parser.parse_args()
  if args.command == "uninstall":
    if sys.platform != "win32":
      raise SystemExit("this removes a Windows task, so run it with Windows' own Python")
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], check=True)
    return 0
  config = read_json(CONFIG, {})
  cloud = Cloud(*access(config))
  if args.command == "install":
    install(args.to)
    return 0
  if args.command == "list":
    for about in cloud.ask("/api/archive/index")["drives"]:
      files = about["files"].values()
      done, size = sum(saved for _, _, saved in files), sum(size for size, _, _ in files) / 1e9
      print(f"{about['drive']}  {done} of {len(files)} files saved, {size:.1f} GB  {about.get('title', '')}")
    return 0
  names = config.get("quiet_while") or []
  with only_one():
    gently()
    folders = [Path(f).expanduser() for f in config.get("kept_folders") or ()] or [args.to]
    saver = Saver(cloud, folders, log if args.background else print, (lambda: quiet(names)) if args.background else lambda: "",
                  float(config.get("archive_mb_s", PACE / 1e6)) * 1e6)
    try:
      stood = saver.run()
    except (OSError, ValueError, KeyError) as e:  # no connection, mostly: the next time then
      stood = f"stopped: {e}"
    if stood:
      saver.say(stood)
  return 0


if __name__ == "__main__":
  sys.exit(main())
