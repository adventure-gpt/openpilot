"""The raw drives, for good, on a large disk of this computer: every log, every camera, whatever the settings or the mode were.

  archive init E:\\WhiskersArchive     once, when the disk is there
  archive run                         what isn't in it yet. Can be stopped at any time
  archive copies                      compressed copies of the full-size videos that have none yet, made here

It copies from WhiskersCloud's server first, which is quick, and from the 3X what only that has. Logs of all drives come first, then the small video, then the
compressed copies that the server made, then the full-size video. Each file is compared by SHA-256 with its original before it counts. Nothing is ever
deleted on the 3X or the server.

When the disk is nearly full it stops and says so. `archive prune` then removes the oldest full-size video, never a log, a small video, a compressed copy,
a labeled or kept drive, or a minute in which something happened, and only from this archive.
The layout is WhiskersCloud's, <drive>/files/<minute>/<file> and <drive>/view/<minute>/<copy>, so signals.py reads it as it is, and archive_service.py plays it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import time
from collections.abc import Callable, Generator
from pathlib import Path

import subprocess

from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.collect import watched
from openpilot.tools.whiskers.pipeline.hosts import Host, Unreachable

GB = 1_000_000_000
MARKER = ".whiskers-archive"  # without it a folder isn't the archive: a disk that isn't plugged in must not become a folder on C:
SMALLEST_DISK = 500 * GB
FLOOR = 60 * GB
CONFIG = hosts.HOME / "archive.json"
COPIES = tuple(f"{view}.{size}.h264" for view in ("road", "wide", "cabin") for size in ("hd", "sd"))  # WhiskersCloud's encode.py makes them
STAGES = (("rlog.zst", "qlog.zst", "record.json", "report.json", "report.html"), ("qcamera.ts",), COPIES, ("fcamera.hevc", "ecamera.hevc", "dcamera.hevc"))
FULL_VIDEO = STAGES[3]
BATCH = {"oracle": 400_000_000, "3x": 40_000_000}  # bytes: over the 3X's Wi-Fi a batch must not take hours
SAFE = re.compile(r"[\w-]+--[\w-]+/(files/(\d+/)?[\w.]+|view/\d+/(road|wide|cabin)\.(hd|sd)\.h264)")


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
  CONFIG.write_text(json.dumps({"root": str(root)}), encoding="utf-8")


def root() -> Path:
  try:
    where = Path(json.loads(CONFIG.read_text(encoding="utf-8"))["root"])
  except (OSError, ValueError, KeyError):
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


def wanted(there: dict[str, tuple[int, str]], where: Path) -> list[str]:
  """What is missing here: by stage, the newest drives first in each."""
  out = []
  for stage in STAGES:
    names = [n for n, (size, _) in there.items() if n.rsplit("/", 1)[1] in stage and not ((where / n).is_file() and (where / n).stat().st_size == size)]
    out += sorted(sorted(names), key=lambda n: n.split("/")[0], reverse=True)
  return out


def batches(names: list[str], there: dict, limit: int):
  batch, size = [], 0
  for name in names:
    if batch and size + there[name][0] > limit:
      yield batch
      batch, size = [], 0
    batch.append(name)
    size += there[name][0]
  if batch:
    yield batch


def copy(host: Host, names: list[str], there: dict[str, tuple[int, str]], where: Path) -> tuple[int, list[str]]:
  """One batch. Gives back the bytes that are now safely here, and what arrived differently."""
  paths = {there[n][1]: n for n in names}
  asked = "\0".join(paths).encode()
  command = f"{host.reader}nice -n 19 tar cf - -C {host.drives} --null --verbatim-files-from -T -"
  if host.name == "3x":
    command = watched(command)
  hashes: dict[str, str] = {}
  broke = ""
  process = subprocess.Popen([*host.ssh, command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=hosts.NO_WINDOW)
  assert process.stdin is not None and process.stdout is not None
  try:
    process.stdin.write(asked)
    process.stdin.close()
    with tarfile.open(fileobj=process.stdout, mode="r|") as tar:
      for member in tar:
        name = paths.get(member.name.removeprefix("./"))
        if name is None or not member.isfile() or (source := tar.extractfile(member)) is None:
          continue
        target = where / name
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with open(target.with_name(target.name + ".partial"), "wb") as f:
          while chunk := source.read(1 << 20):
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


def run(only: list[str] | None = None, limit: int = 0, floor: int = FLOOR, minutes: float = 0, say=print) -> dict:
  with only_one(root()):
    return _run(only, limit, floor, minutes, say)


def _run(only: list[str] | None, limit: int, floor: int, minutes: float, say) -> dict:
  where, began = root(), time.monotonic()
  result: dict = {"copied": 0, "files": 0, "wrong": [], "left": 0, "stopped": ""}
  for host in (hosts.oracle(), hosts.threex()):
    if host is None:
      continue
    try:
      there = listing(host)
      names = [n for n in wanted(there, where) if (not only or n.split("/")[0] in only) and not removed(where, n)]
      for batch in batches(names, there, BATCH[host.name]):
        size = sum(there[n][0] for n in batch)
        if shutil.disk_usage(where).free - size < floor:
          result["stopped"] = "the archive's disk is nearly full: see archive prune"
          break
        if minutes and time.monotonic() - began > minutes * 60:
          result["stopped"] = "the time for this run is over"
          break
        if limit and result["copied"] + size > limit:
          result["stopped"] = "as much as was asked for"
          break
        done, wrong = copy(host, batch, there, where)
        result["copied"] += done
        result["files"] += len(batch) - len(wrong)
        result["wrong"] += wrong
        names = names[len(batch) :]
        say(f"{host.name}: {done / GB:.2f} GB, {len(names)} files left")
      result["left"] += len(names)
    except (Unreachable, RuntimeError) as e:
      result.setdefault("errors", []).append(str(e))
      say(str(e))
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
        result["stopped"] = "the archive's disk is nearly full: see archive prune"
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


def removed(where: Path, name: str) -> bool:
  """What prune took isn't fetched again."""
  try:
    return name in json.loads((where / "pruned.json").read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return False


def prune(db, need: int, really: bool = False) -> list[str]:
  """The oldest full-size video that nothing speaks for, until so many bytes are free. Without really, only what it would take."""
  where = root()
  held = {r[0] for r in db.execute("select drive from labels")}
  happened = {
    (r[0], str(r[1]))
    for r in db.execute("""select distinct drive, minute from events where kind in
    ('bookmark','mark','stop','rolling_stop','hard_brake','jolt','closing_fast','close_following','car_aeb','car_collision_warning','warning_collision','disengaged')""")
  }
  chosen, free = [], shutil.disk_usage(where).free
  known = {r[0] for r in db.execute("select drive from drives")}
  for path in sorted(where.glob("*/files/*/*.hevc")):
    if free >= need:
      break
    drive, minute = path.parts[-4], path.parts[-2]
    if path.name in FULL_VIDEO and drive in known and drive not in held and (drive, minute) not in happened:
      chosen.append(path.relative_to(where).as_posix())
      free += path.stat().st_size
  if really and chosen:
    with only_one(where):
      note = where / "pruned.json"
      old = json.loads(note.read_text(encoding="utf-8")) if note.is_file() else []
      note.with_suffix(".partial").write_text(json.dumps(sorted({*old, *chosen})), encoding="utf-8")
      patiently(lambda: os.replace(note.with_suffix(".partial"), note))
      for name in list(chosen):
        try:
          (where / name).unlink()
        except PermissionError:  # somebody is watching it. It goes the next time
          chosen.remove(name)
  return chosen
