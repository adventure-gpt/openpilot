#!/usr/bin/env python3
"""Keeps a copy of the 3X's dashcam on this computer, over the home network and nothing else.

  python openpilot/tools/whiskers/dashcam_sync.py                  copy what is new
  python openpilot/tools/whiskers/dashcam_sync.py --report         also the small logs, and make a page about each drive (report.py)
  python openpilot/tools/whiskers/dashcam_sync.py install          do that by itself, every ten minutes (Windows)
  python openpilot/tools/whiskers/dashcam_sync.py uninstall
  python openpilot/tools/whiskers/dashcam_sync.py list             what is on the 3X, and what of it is here
  python openpilot/tools/whiskers/dashcam_sync.py full last 3 4    the road camera's full resolution, for minutes 3 and 4 of the last drive

Each time it also takes a copy of the 3X's settings, favorites and calibration into ~/.config/whiskerspilot/settings, for
`device.py settings restore` after a reset.

It copies the small recording of the road camera, about 2 MB a minute, newest drives first, to Videos/WhiskersPilot. Never while the car is on. A
copy that was interrupted goes on where it stopped. It takes at most 10 GB here, and makes room by deleting the oldest copies on this computer. It
never deletes anything on the 3X. docs/whiskerspilot/DRIVES.md has the details. Needs only Python and ssh, like device.py, whose settings it shares.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

try:
  from openpilot.tools.whiskers import settings_store
  from openpilot.tools.whiskers.device import CONFIG, NO_WINDOW, Device, Unreachable, connect
except ImportError:  # run as a file, or installed without the rest
  import settings_store  # ty: ignore[import-not-found]
  from device import CONFIG, NO_WINDOW, Device, Unreachable, connect  # ty: ignore[import-not-found]

SERVER = Path(__file__).with_name("dashcam_server.py")
VIDEO = "qcamera.ts"
CAMERAS = {"road": "fcamera.hevc", "wide": "ecamera.hevc"}

LIMIT = 10_000_000_000  # bytes of small recordings, about 80 hours
FULL_LIMIT = 4_000_000_000  # bytes of full resolution, about 50 minutes. Together under the 15 GB that the operator gives this
KEEP_FREE = 15_000_000_000  # never fill the disk further than this

CHUNKS = (64 << 10, 1 << 20)  # bytes at a time: about a second's worth, between these
SLOW = 150_000  # bytes per second. Slower than this for SLOW_FOR seconds, and the Wi-Fi is left alone for a while
SLOW_FOR = 15
PATIENCE = 60  # seconds for one answer
EVERY = 10  # minutes, in the background
LONGEST_BREAK = 160  # minutes

STATE = CONFIG / "dashcam_sync.json"
LOG = CONFIG / "dashcam_sync.log"
TASK = "WhiskersPilot dashcam sync"
PROGRAM = ("dashcam_sync.py", "dashcam_server.py", "device.py", "settings_store.py")
DEFAULT_ARCHIVE = Path.home() / "Videos" / "WhiskersPilot"
FULL_FOLDER = "Full resolution"

FOLDER = re.compile(r"([\w-]+--[\w-]+)--(\d+)")  # on the 3X: a drive and its minute
COPY = re.compile(r"(\d{3,})\.ts")
PART = re.compile(r"(\d{3,})\.ts\.\d+-\d+\.part")
EXTRA = re.compile(r"\d{3,}\.qlog\.zst(\.\d+-\d+\.part)?|record\.json|[\w-]+--[\w-]+\.note-\d+\.wav")  # for report.py
REPORT = Path(__file__).with_name("report.py")
DRIVE_FOLDER = re.compile(r".+ \(([\w-]+--[\w-]+)\)")

# Windows has its own names for time zones, and the 3X the usual ones
WINDOWS_ZONES = {"Eastern Standard Time": "America/New_York", "US Eastern Standard Time": "America/Indiana/Indianapolis",
                 "Central Standard Time": "America/Chicago", "Mountain Standard Time": "America/Denver", "US Mountain Standard Time": "America/Phoenix",
                 "Pacific Standard Time": "America/Los_Angeles", "Alaskan Standard Time": "America/Anchorage", "Hawaiian Standard Time": "Pacific/Honolulu"}

type Minutes = dict[int, tuple[int, int]]  # minute of a drive -> size, modification time in ns


class Stopped(Exception):
  """The sync ended early, and goes on the next time."""


class CarOn(Stopped):
  pass


class TooSlow(Stopped):
  pass


class Lost(Stopped):
  pass


class Gone(Exception):
  """The 3X needed the space, and this recording isn't there anymore."""


class Link:
  """dashcam_server.py on the 3X, over one SSH connection."""

  def __init__(self, device: Device):
    code = SERVER.read_bytes().replace(b"\r\n", b"\n")
    command = device.command(f"exec python3 -uc 'import sys; exec(sys.stdin.buffer.read({len(code)}))'")
    self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    self._send(code)

  def _send(self, data: bytes) -> None:
    assert self.process.stdin is not None
    try:
      self.process.stdin.write(data)
      self.process.stdin.flush()
    except OSError as e:
      raise Lost("the connection to the 3X was lost") from e

  def ask(self, do: str, **details) -> tuple[dict, bytes]:
    assert self.process.stdout is not None
    too_slow = threading.Event()

    def give_up():
      too_slow.set()
      self.process.kill()
    timer = threading.Timer(PATIENCE, give_up)
    timer.start()
    try:
      self._send(json.dumps({"do": do, **details}).encode() + b"\n")
      line = self.process.stdout.readline()
      head = json.loads(line) if line.endswith(b"\n") else {"bytes": -1}
      body = self.process.stdout.read(head["bytes"]) if head["bytes"] > 0 else b""
    finally:
      timer.cancel()
    if len(body) != head["bytes"]:
      raise TooSlow("the 3X takes too long to answer") if too_slow.is_set() else Lost("the connection to the 3X was lost")
    if head.get("error") == "driving":
      raise CarOn("the car is on, or WhiskersPilot isn't running")
    if head.get("error") == "gone":
      raise Gone
    return head, body

  def drives(self, file: str) -> dict[str, Minutes]:
    found: dict[str, Minutes] = {}
    for folder, size, changed in json.loads(self.ask("list", file=file)[1]):
      if m := FOLDER.fullmatch(folder):
        found.setdefault(m[1], {})[int(m[2])] = (size, changed)
    return found

  def close(self) -> None:
    self.process.kill()
    self.process.communicate()


class Pace:
  """Asks for about a second's worth at a time, leaves the Wi-Fi a fifth of the time, and gives up when it is slow."""

  def __init__(self, sleep: Callable[[float], None] = time.sleep):
    self.chunk = 256 << 10
    self._sleep = sleep
    self._recent: deque[tuple[int, float]] = deque()

  def took(self, size: int, seconds: float) -> None:
    self._recent.append((size, max(seconds, 1e-3)))
    while sum(s for _, s in self._recent) - self._recent[0][1] > SLOW_FOR:
      self._recent.popleft()
    total = sum(s for _, s in self._recent)
    rate = sum(n for n, _ in self._recent) / total
    if total >= SLOW_FOR and rate < SLOW:
      raise TooSlow(f"the Wi-Fi is slow, {rate / 1000:.0f} kB/s")
    self.chunk = min(max(int(rate), CHUNKS[0]), CHUNKS[1])
    self._sleep(min(seconds / 4, 2))


def began(minutes: Minutes) -> datetime.datetime:
  """A file is last written when its minute ends. Only the last one can be shorter, so the one before says it best."""
  minute = sorted(minutes)[-2:][0]
  return datetime.datetime.fromtimestamp(max(minutes[minute][1] / 1e9 - 60 * (minute + 1), 86400))  # Windows knows no time before 1970


class Archive:
  """The copies on this computer. Only files that this program named are counted or deleted; anything else in the folders is left alone."""

  def __init__(self, root: Path):
    self.root = root
    self.folders: dict[str, Path] = {}
    self.drives: dict[str, Minutes] = {}
    self._parts: dict[Path, int] = {}
    self._extras: dict[str, dict[Path, int]] = {}
    for folder in root.iterdir() if root.is_dir() else ():
      if not (m := DRIVE_FOLDER.fullmatch(folder.name)) or not folder.is_dir():
        continue
      self.folders[m[1]] = folder
      minutes = self.drives.setdefault(m[1], {})
      for file in folder.iterdir():
        stat = file.stat()
        if copy := COPY.fullmatch(file.name):
          minutes[int(copy[1])] = (stat.st_size, stat.st_mtime_ns)
        elif PART.fullmatch(file.name):
          self._parts[file] = stat.st_size
        elif EXTRA.fullmatch(file.name):
          self._extras.setdefault(m[1], {})[file] = stat.st_size

  @property
  def used(self) -> int:
    return (sum(size for minutes in self.drives.values() for size, _ in minutes.values()) + sum(self._parts.values())
            + sum(size for files in self._extras.values() for size in files.values()))

  def has(self, drive: str, minute: int, size: int) -> bool:
    return self.drives.get(drive, {}).get(minute, (None,))[0] == size

  def folder(self, drive: str, minutes: Minutes) -> Path:
    if drive not in self.folders:
      start = began(minutes)
      day = f"{start:%Y-%m-%d %H.%M}" if start.year >= 2025 else "Unknown date"
      self.folders[drive] = self.root / f"{day} ({drive})"
    self.folders[drive].mkdir(parents=True, exist_ok=True)
    return self.folders[drive]

  def newest_that_fit(self, remote: dict[str, Minutes], limit: int) -> list[str]:
    """The newest drives of both places, as many as fit completely."""
    everything = {drive: self.drives.get(drive, {}) | remote.get(drive, {}) for drive in self.drives.keys() | remote.keys()}
    kept, total = [], 0
    for drive in sorted((d for d in everything if everything[d]), key=lambda d: (max(changed for _, changed in everything[d].values()), d), reverse=True):
      total += sum(size for size, _ in everything[drive].values())
      if total > limit:
        break
      kept.append(drive)
    return kept

  def make_room(self, size: int, limit: int, keep: list[str], say: Callable[[str], None], growing: Path | None = None) -> None:
    """For a file of this size, some of which may be here already. Deletes whole drives, oldest first, and none of those to keep."""
    size -= self._parts.get(growing, 0) if growing else 0
    if self.used + size > limit:
      for part in [p for p in self._parts if p != growing]:  # what is left of copies that were never finished
        part.unlink(missing_ok=True)
        del self._parts[part]
    old = sorted((d for d in self.drives if d not in keep), key=lambda d: max((changed for _, changed in self.drives[d].values()), default=0))
    while self.used + size > limit and old:
      drive = old.pop(0)
      say(f"making room: deleting the copy of {self.folders[drive].name} on this computer")
      try:
        self._delete(drive)
      except OSError as e:  # Windows doesn't delete what is open in a player
        say(f"couldn't: {e}")
    if self.used + size > limit:
      raise Stopped(f"the copies here are at the limit of {limit / 1e9:.0f} GB, and the oldest can't be deleted")

  def _delete(self, drive: str) -> None:
    folder = self.folders[drive]
    for minute in sorted(self.drives[drive]):
      (folder / f"{minute:03d}.ts").unlink(missing_ok=True)
      del self.drives[drive][minute]
    for extra in self._extras.pop(drive, {}):
      extra.unlink(missing_ok=True)
    (folder / "play.m3u").unlink(missing_ok=True)
    if not any(folder.iterdir()):
      folder.rmdir()
    del self.folders[drive], self.drives[drive]

  def grew(self, part: Path, size: int) -> None:
    self._parts[part] = size

  def finished(self, drive: str, minute: int, part: Path, size: int, changed: int) -> None:
    self._parts.pop(part, None)
    self.drives.setdefault(drive, {})[minute] = (size, changed)

  def write_playlist(self, drive: str) -> None:
    """One file to open for the whole drive."""
    if minutes := sorted(self.drives.get(drive, {})):
      lines = ["#EXTM3U"] + [line for n in minutes for line in (f"#EXTINF:60,Minute {n}", f"{n:03d}.ts")]
      (self.folders[drive] / "play.m3u").write_text("\n".join(lines) + "\n")


def part_path(target: Path, size: int, changed: int) -> Path:
  """Where a copy grows. Its name says what it is a copy of, so it only ever goes on with the same recording."""
  return target.with_name(f"{target.name}.{size}-{changed}.part")


def copy(link: Link, folder: str, file: str, target: Path, size: int, changed: int, pace: Pace,
         grew: Callable[[Path, int], None] = lambda part, size: None) -> None:
  part = part_path(target, size, changed)
  for other in target.parent.glob(f"{target.name}.*.part"):
    if other != part:
      other.unlink()
  have = part.stat().st_size if part.is_file() else 0
  with open(part, "ab") as f:
    while have < size:
      start = time.monotonic()
      data = link.ask("read", folder=folder, file=file, offset=have, length=min(pace.chunk, size - have))[1]
      if not data:
        raise Gone
      f.write(data)
      f.flush()
      have += len(data)
      grew(part, have)
      pace.took(len(data), time.monotonic() - start)
    os.fsync(f.fileno())  # before it counts as done, or a power cut could leave an empty file of the right size
  with open(part, "rb") as f:
    same = hashlib.file_digest(f, "sha256").hexdigest() == link.ask("sha256", folder=folder, file=file)[0]["sha256"]
  if not same:
    part.unlink()
    raise Stopped(f"the copy of {folder} was damaged on the way, it starts over the next time")
  os.utime(part, ns=(changed, changed))
  os.replace(part, target)


def sync(link: Link, root: Path, say: Callable[[str], None], limit: int = LIMIT, pace: Pace | None = None,
         free: Callable[[Path], int] = lambda root: shutil.disk_usage(root).free) -> int:
  """How many minutes were copied."""
  if zone := time_zone():
    link.ask("time zone", zone=zone)
  if settings := link.ask("settings")[1]:
    if saved := settings_store.save(settings):
      say(f"settings copied to {saved.name}")
  remote = link.drives(VIDEO)
  root.mkdir(parents=True, exist_ok=True)
  archive, pace, count = Archive(root), pace or Pace(), 0
  keep = archive.newest_that_fit(remote, limit)
  for drive in keep:
    missing = [(n, size, changed) for n, (size, changed) in sorted(remote.get(drive, {}).items()) if not archive.has(drive, n, size)]
    if not missing:
      continue
    folder = archive.folder(drive, remote[drive])
    say(f"{folder.name}: {len(missing)} minutes, {sum(size for _, size, _ in missing) / 1e6:.0f} MB")
    try:
      for minute, size, changed in missing:
        target = folder / f"{minute:03d}.ts"
        part = part_path(target, size, changed)
        archive.make_room(size, limit, keep, say, part)
        if free(root) - size < KEEP_FREE:
          raise Stopped(f"this computer's disk has less than {KEEP_FREE / 1e9:.0f} GB free")
        try:
          copy(link, f"{drive}--{minute}", VIDEO, target, size, changed, pace, archive.grew)
        except Gone:
          continue
        archive.finished(drive, minute, part, size, changed)
        count += 1
    finally:
      archive.write_playlist(drive)
  archive.make_room(0, limit, keep, say)
  link.ask("copied")
  return count


def copy_extras(link: Link, root: Path, say: Callable[[str], None], pace: Pace) -> int:
  """The thinned-out logs, records and spoken notes of the drives that are here, for report.py. They stay on this computer like the video."""
  logs, archive, count = link.drives("qlog.zst"), Archive(root), 0
  for drive, folder in archive.folders.items():
    for minute, (size, changed) in sorted(logs.get(drive, {}).items()):
      target = folder / f"{minute:03d}.qlog.zst"
      if target.is_file() and target.stat().st_size == size:
        continue
      if shutil.disk_usage(root).free - size < KEEP_FREE:
        raise Stopped(f"this computer's disk has less than {KEEP_FREE / 1e9:.0f} GB free")
      try:
        copy(link, f"{drive}--{minute}", "qlog.zst", target, size, changed, pace)
        count += 1
      except Gone:
        continue
    for name, size in json.loads(link.ask("records", drive=drive)[1]):
      target = folder / ("record.json" if name == f"{drive}.json" else name)
      if not EXTRA.fullmatch(target.name) or (target.is_file() and target.stat().st_size == size and name.endswith(".wav")):
        continue
      try:
        target.write_bytes(link.ask("record", name=name)[1])
      except Gone:
        continue
  if count:
    say(f"copied {count} minutes of logs")
  return count


def report(tool: Path, root: Path, say: Callable[[str], None]) -> None:
  """Runs report.py on the copies. It needs openpilot's Python; without it, the copies are there anyway."""
  run = subprocess.run([sys.executable, str(tool), "--drives", str(root), "--out", str(root / "Reports"), "--new"], capture_output=True, text=True,
                       timeout=1800, creationflags=NO_WINDOW, cwd=tool.parents[3], env=os.environ | {"PYTHONPATH": str(tool.parents[3])})
  if run.returncode:
    say(f"no report: {(run.stderr.strip() or run.stdout.strip()).splitlines()[-1:]}. report.py needs WhiskersPilot's Python")


def choose(drives: dict[str, Minutes], wanted: str) -> str:
  if wanted == "last" and drives:
    return max(drives, key=lambda d: max(changed for _, changed in drives[d].values()))
  found = [drive for drive in drives if wanted in drive]
  if len(found) != 1:
    raise SystemExit(f"{len(found)} drives on the 3X match {wanted}. `list` shows them")
  return found[0]


def fetch_full(link: Link, root: Path, wanted: str, minutes: list[int], camera: str, say: Callable[[str], None], limit: int = FULL_LIMIT) -> None:
  remote = link.drives(CAMERAS[camera])
  drive = choose(remote, wanted)
  if missing := [n for n in minutes if n not in remote[drive]]:
    raise SystemExit(f"{drive} has no minute {missing[0]}. It has {min(remote[drive])} to {max(remote[drive])}")
  folder = Archive(root).folders.get(drive, Path(f"{began(remote[drive]):%Y-%m-%d %H.%M} ({drive})")).name
  folder = root / FULL_FOLDER / folder
  folder.mkdir(parents=True, exist_ok=True)
  pace = Pace()
  for minute in minutes or sorted(remote[drive]):
    size, changed = remote[drive][minute]
    target = folder / f"{minute:03d} {camera}.hevc"
    if target.is_file() and target.stat().st_size == size:
      continue
    used = sum(file.stat().st_size for file in (root / FULL_FOLDER).rglob("*") if file.is_file())
    if used + size > limit:
      raise SystemExit(f"{root / FULL_FOLDER} is full: it may take {limit / 1e9:.0f} GB. Delete what you don't need there")
    if shutil.disk_usage(root).free - size < KEEP_FREE:
      raise SystemExit(f"this computer's disk has less than {KEEP_FREE / 1e9:.0f} GB free")
    say(f"{folder.name}, minute {minute}: {size / 1e6:.0f} MB")
    copy(link, f"{drive}--{minute}", CAMERAS[camera], target, size, changed, pace)
  say(f"in {folder}")


def show(link: Link, root: Path) -> None:
  remote, archive = link.drives(VIDEO), Archive(root)
  drives = {drive: archive.drives.get(drive, {}) | remote.get(drive, {}) for drive in archive.drives.keys() | remote.keys()}
  for drive, minutes in sorted(drives.items(), key=lambda item: max((changed for _, changed in item[1].values()), default=0), reverse=True):
    if minutes:
      print(f"{began(minutes):%Y-%m-%d %H:%M}  {drive}  {len(remote.get(drive, {})):4d} min on the 3X, {len(archive.drives.get(drive, {})):4d} min here")
  print(f"{archive.used / 1e9:.1f} of {LIMIT / 1e9:.0f} GB used in {root}")


def time_zone() -> str | None:
  """This computer's, for the 3X: its clock runs in UTC."""
  if sys.platform == "win32":
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation") as key:
      return WINDOWS_ZONES.get(winreg.QueryValueEx(key, "TimeZoneKeyName")[0].split("\0")[0])
  _, found, zone = os.path.realpath("/etc/localtime").partition("/zoneinfo/")
  return zone if found and "/" in zone else None


@contextmanager
def only_one() -> Generator[None]:
  CONFIG.mkdir(parents=True, exist_ok=True)
  with open(CONFIG / "dashcam_sync.lock", "a+") as f:
    try:
      if sys.platform == "win32":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
      else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
      raise SystemExit("a sync is already running") from None
    yield


def log(text: str) -> None:
  CONFIG.mkdir(parents=True, exist_ok=True)
  if LOG.is_file() and LOG.stat().st_size > 200_000:
    LOG.write_text("".join(LOG.read_text(errors="replace").splitlines(keepends=True)[-500:]))
  with open(LOG, "a") as f:
    f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")


def in_background(run: Callable[[], int], now: Callable[[], float] = time.time) -> None:  # noqa: TID251
  """Runs every few minutes, mostly for nothing: the car is away, or everything is copied. Says so only when it changes."""
  try:
    state = json.loads(STATE.read_text())
  except (OSError, ValueError):
    state = {}
  if now() < state.get("not_before", 0):
    return
  slow, pause = state.get("slow", 0), 0  # how many times in a row, and minutes
  try:
    count = run()
    slow, text = 0, f"copied {count} minutes" if count else "up to date"
  except TooSlow as e:
    slow += 1
    pause = min(EVERY * 2 ** slow, LONGEST_BREAK)
    text = f"{e}. Trying again in {pause} minutes"
  except (Stopped, SystemExit, Unreachable) as e:
    text = str(e)
  except Exception:  # nobody sees it otherwise
    text = traceback.format_exc()
  if text != state.get("text") or text.startswith("copied"):
    log(text)
  STATE.write_text(json.dumps({"text": text, "slow": slow, "not_before": now() + pause * 60}))


def install(archive: Path, with_report: bool = False) -> None:
  if sys.platform != "win32":
    raise SystemExit("this sets up a Windows task, so run it with Windows' own Python")
  program = Path(os.environ["LOCALAPPDATA"]) / "WhiskersPilot"  # its own copy, so that it works whatever the source folder has checked out
  program.mkdir(parents=True, exist_ok=True)
  for file in PROGRAM:
    shutil.copyfile(Path(__file__).with_name(file), program / file)
  windowless = Path(sys.executable).with_name("pythonw.exe")
  command = f'"{windowless}" "{program / "dashcam_sync.py"}" --background --to "{archive}"'
  if with_report:  # the report stays with the source: it imports openpilot
    command += f' --report --report-tool "{REPORT.resolve()}"'
  subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "MINUTE", "/MO", str(EVERY), "/TR", command], check=True)
  subprocess.run(["schtasks", "/Run", "/TN", TASK], check=True)
  print(f"It copies to {archive}, and its log is {LOG}")


def uninstall() -> None:
  if sys.platform != "win32":
    raise SystemExit("this removes a Windows task, so run it with Windows' own Python")
  subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], check=True)
  shutil.rmtree(Path(os.environ["LOCALAPPDATA"]) / "WhiskersPilot", ignore_errors=True)
  print("The copied drives are still there")


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--host", help="address of the 3X. It is remembered, and shared with device.py")
  parser.add_argument("--port", type=int, default=22)
  parser.add_argument("--key", help="private SSH key, normally ~/.ssh/whiskerspilot_3x")
  parser.add_argument("--to", type=Path, default=DEFAULT_ARCHIVE, help=f"the folder for the copies, normally {DEFAULT_ARCHIVE}")
  parser.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
  parser.add_argument("--report", action="store_true", help="also copy the small logs and make a page about each drive")
  parser.add_argument("--report-tool", type=Path, default=REPORT, help=argparse.SUPPRESS)
  commands = parser.add_subparsers(dest="command")
  for name in ("sync", "install", "uninstall", "list"):
    commands.add_parser(name)
  full = commands.add_parser("full")
  full.add_argument("drive", help="its name or a part of it, or last")
  full.add_argument("minutes", type=int, nargs="*", help="which minutes, counted from 0. Without any: all of them")
  full.add_argument("--camera", choices=CAMERAS, default="road")
  args = parser.parse_args()

  def with_link(run: Callable[[Link], int | None]) -> int:
    link = Link(connect(args))
    try:
      return run(link) or 0
    finally:
      link.close()

  def run_sync(link: Link, say: Callable[[str], None]) -> int:
    count = sync(link, args.to, say)
    if args.report:
      copy_extras(link, args.to, say, Pace())
      report(args.report_tool, args.to, say)
    return count

  if args.command == "install":
    install(args.to, args.report)
  elif args.command == "uninstall":
    uninstall()
  elif args.background:
    with only_one():
      in_background(lambda: with_link(lambda link: run_sync(link, log)))
  else:
    try:
      if args.command == "list":
        with_link(lambda link: show(link, args.to))
      elif args.command == "full":
        with_link(lambda link: fetch_full(link, args.to, args.drive, args.minutes, args.camera, print))
      else:
        with only_one():
          print(f"{with_link(lambda link: run_sync(link, print))} minutes copied to {args.to}")
    except Stopped as e:
      raise SystemExit(f"{e}. What is copied stays, and the next time goes on from there") from None
  return 0


if __name__ == "__main__":
  sys.exit(main())
