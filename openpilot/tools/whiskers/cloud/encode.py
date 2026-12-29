#!/usr/bin/env python3
"""Makes the compressed copies of the full-size videos: what a phone can play, several cameras at once, at a quarter of the room.

  view/<minute>/<road|wide|cabin>.hd.h264   1280 wide
  view/<minute>/<wide|cabin>.sd.h264        640 wide, for a slow connection. The road has qcamera.ts for that

A service of its own, whiskers-cloud-encode, so that it can never take the time that the pages and videos need. It has the lowest priority, waits while
the machine is busy with something else, and only reads what the 3X sent. It also has the kitchen of cut.py, which makes the pieces of video in other
formats that the pages ask for; copies wait for those. A copy appears when it is complete and has as many pictures as the original.
The originals stay until their room is needed (store.py). Python 3.8 and ffmpeg.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
  from openpilot.tools.whiskers.cloud import cut, media, story
  from openpilot.tools.whiskers.cloud.store import DRIVE, GB, now, read_json, write_json
except ImportError:  # on the server, where this folder is all there is
  import cut  # ty: ignore[import-not-found]
  import media  # ty: ignore[import-not-found]
  import story  # ty: ignore[import-not-found]
  from store import DRIVE, GB, now, read_json, write_json  # ty: ignore[import-not-found]

SIZES = {"hd": (1280, 25), "sd": (640, 26)}  # width, and x264's quality: lower is better
GROUP = 60  # pictures from keyframe to keyframe
AT_ONCE = 2
BUSY = 2.0  # processors that others use, while this waits
LONGEST = 1800  # seconds for one minute of one camera
REST = 12  # seconds that it stands still after somebody waited for a piece of a video (cut.py)
GENTLY: int = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)  # on Windows, for the archive on the PC
STATE = "encoder.json"


def copies(view: str) -> tuple:
  return ("hd",) if view == "road" else ("hd", "sd")


def missing(drives: Path, drive: str) -> list:
  """(minute, view, the original) of what has no copy yet."""
  found = []
  for folder in (drives / drive / "files").glob("[0-9]*"):
    if folder.name.isdigit():
      made = drives / drive / "view" / folder.name
      for view, name in media.VIEWS.items():
        if (folder / name).is_file() and not (made / f"{view}.failed").is_file() and not all((made / f"{view}.{size}.h264").is_file() for size in copies(view)):
          found.append((int(folder.name), view, folder / name))
  return sorted(found)


def newest(drives: Path) -> list:
  try:
    names = [p.name for p in drives.iterdir() if DRIVE.fullmatch(p.name)]
  except OSError:
    return []

  def when(name: str) -> float:
    meta = read_json(drives / name / "meta.json", {})
    return meta.get("time") or meta.get("added") or 0
  return sorted(names, key=when, reverse=True)


def todo(drives: Path) -> list:
  """The newest drive first, and of each minute the road first."""
  return [(name, *what) for name in newest(drives) for what in missing(drives, name)]


def command(ffmpeg: str, source: Path, view: str, size: tuple, folder: Path) -> list:
  sizes = copies(view)
  width, height = size
  chain, last, outputs = [], "0:v", []
  for i, name in enumerate(sizes):
    wide = min(width, SIZES[name][0]) // 2 * 2
    high = round(height * wide / width / 2) * 2
    more = i + 1 < len(sizes)
    chain.append(f"[{last}]scale={wide}:{high}:flags=bilinear,format=yuv420p" + (f",split[o{i}][n{i}]" if more else f"[o{i}]"))
    last = f"n{i}"
    outputs += ["-map", f"[o{i}]", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(SIZES[name][1]), "-bf", "0", "-g", str(GROUP), "-sc_threshold", "0",
                "-threads", "1", "-f", "h264", str(folder / f".{view}.{name}.h264")]
  return [*cut.gently(), ffmpeg, "-nostdin", "-v", "error", "-y", "-threads", "1", "-r", str(media.FPS), "-f", "hevc", "-i", str(source), "-filter_complex",
          ";".join(chain), *outputs]


def encode(root: Path, drive: str, minute: int, view: str, source: Path, ffmpeg: str, drives: Path | None = None, processes: set | None = None,
           still=lambda: False) -> str:
  """Empty if it worked, else what went wrong. Nothing is left behind of a try that failed. drives: if they aren't in root/drives. processes: where the
  running ffmpeg is noted. still: whether it stands still at the moment, which isn't its fault."""
  drives, folder = drives or root / "drives", root / "encoding" / f"{drive}--{minute}--{view}"
  shutil.rmtree(folder, ignore_errors=True)
  folder.mkdir(parents=True, mode=0o700)
  try:
    about = media.index_raw(source, True)
    arguments = command(ffmpeg, source, view, (about["width"], about["height"]), folder)
    with subprocess.Popen(arguments, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=GENTLY) as process:
      if processes is not None:
        processes.add(process)
      try:
        said, left = None, LONGEST / 5
        while said is None:
          try:
            said = process.communicate(timeout=5)[1]
          except subprocess.TimeoutExpired:
            left -= not still()
            if left <= 0:
              raise
      except BaseException:
        process.kill()
        raise
      finally:
        if processes is not None:
          processes.discard(process)
    if process.returncode:
      raise subprocess.CalledProcessError(process.returncode, arguments[0], stderr=said)
    for size in copies(view):
      made = media.index_raw(folder / f".{view}.{size}.h264", False)
      if len(made["sizes"]) != len(about["sizes"]):  # it would run away from the other cameras, and something would be lost with the original
        return f"{len(made['sizes'])} of {len(about['sizes'])} pictures"
    if not (drives / drive / "files").is_dir():
      return ""  # deleted in the meantime
    target = drives / drive / "view" / str(minute)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    for size in copies(view):
      new = folder / f".{view}.{size}.h264"
      with open(new, "rb+") as f:
        os.fsync(f.fileno())
      os.replace(new, target / f"{view}.{size}.h264")
    return ""
  except FileNotFoundError:
    return "" if not source.exists() else "a file is missing"
  except (media.Bad, OSError, subprocess.SubprocessError) as e:
    return (getattr(e, "stderr", None) or str(e).encode()).decode(errors="replace").strip()[-300:] or type(e).__name__
  finally:
    shutil.rmtree(folder, ignore_errors=True)


class Others:
  """How many processors everything else keeps busy, since the last time it was asked. The kernel counts what runs at a low priority, as ffmpeg here
  does, apart from the rest. The load average doesn't, and remembers the last video for minutes: this would wait for itself."""

  def __init__(self, stat: Path = Path("/proc/stat"), every: float = 3):
    self.stat, self.every = stat, every
    self.before, self.at, self.found = self.count(), time.monotonic(), 0.0

  def count(self) -> tuple:
    try:
      lines = self.stat.read_text().splitlines()
      user, _nice, system, _idle, _wait, irq, softirq, stolen = map(int, lines[0].split()[1:9])
      return user + system + irq + softirq + stolen, sum(map(int, lines[0].split()[1:9])), sum(line[:3] == "cpu" for line in lines) - 1
    except (OSError, ValueError, IndexError):
      return 0, 0, 0

  def __call__(self) -> float:
    if time.monotonic() - self.at >= self.every:
      after = self.count()
      if after[1] > self.before[1]:
        self.found = (after[0] - self.before[0]) / (after[1] - self.before[1]) * after[2]
      self.before, self.at = after, time.monotonic()
    return self.found


class Encoder:
  def __init__(self, root: Path, floor: int, load=None):
    self.root, self.floor, self.ffmpeg = root, floor, shutil.which("ffmpeg")
    self.lock, self.running, self.done, self.seconds = threading.Lock(), {}, 0, 0.0
    self.media = media.Media(root)
    self.stories = story.Stories(self.media)
    self.looked: set = set()
    self.load = load or Others()
    self.kitchen = cut.Kitchen(self.media, self.ffmpeg, lambda: AT_ONCE)
    self.processes: set = set()
    self.still = False

  def busy(self) -> bool:
    return self.load() > BUSY or self.kitchen.running > 0 or self.still

  def give_way(self) -> None:
    """Somebody who watches a video while it is made needs all processors: the copies stand still until then. They are for later, and one takes minutes."""
    still = time.monotonic() - self.kitchen.watching < REST
    if hasattr(signal, "SIGSTOP") and (still or self.still):
      for process in list(self.processes):
        try:
          process.send_signal(signal.SIGSTOP if still else signal.SIGCONT)
        except OSError:
          pass  # it is done
    self.still = still

  def note(self, left: int, state: str) -> None:
    write_json(self.root / STATE,
               {"left": left, "state": state, "now": sorted(self.running), "made": self.done, "average": round(self.seconds / max(1, self.done), 1),
                "at": now()})

  def look(self, seconds: float = 20) -> bool:
    """Works out where the pictures are in everything new, and what happened, so that opening a drive doesn't wait for it. Whether that is all."""
    until = time.monotonic() + seconds
    seen = set()
    for drive in newest(self.root / "drives"):
      for source in media.SOURCES:
        for minute in self.media.minutes(drive, source):
          what = (drive, minute, source)
          seen.add(what)
          if what in self.looked:
            continue
          if time.monotonic() > until:
            return False
          self.media.index(*what)
          if source == "small":
            self.stories.minute(drive, minute)
          self.looked.add(what)
    self.looked &= seen
    return True

  def step(self) -> bool:
    """Starts what can be started now. Whether there is anything left to do."""
    jobs = todo(self.root / "drives")
    waits = "waiting for the machine" if self.busy() else "waiting for room" if shutil.disk_usage(self.root).free < self.floor else ""
    with self.lock:
      if not waits:
        for job in jobs:
          name = f"{job[0]}--{job[1]}--{job[2]}"
          if len(self.running) >= AT_ONCE:
            break
          if name not in self.running:
            self.running[name] = threading.Thread(target=self.work, args=(name, job), daemon=True)
            self.running[name].start()
      self.note(len(jobs), waits or ("working" if self.running else "done"))
    return bool(jobs)

  def work(self, name: str, job: tuple) -> None:
    begin = time.monotonic()
    try:
      problem = encode(self.root, *job, self.ffmpeg, processes=self.processes, still=lambda: self.still)
      if problem:
        print(f"{name}: {problem}", file=sys.stderr, flush=True)
        mark = self.root / "drives" / job[0] / "view" / str(job[1]) / f"{job[2]}.failed"  # so that it isn't tried for ever
        if (self.root / "drives" / job[0]).is_dir():
          mark.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
          mark.write_text(json.dumps({"why": problem, "at": now()}))
    except OSError as e:
      print(f"{name}: {e}", file=sys.stderr, flush=True)
      time.sleep(30)
    finally:
      with self.lock:
        self.running.pop(name, None)
        self.done += 1
        self.seconds += time.monotonic() - begin


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--data", type=Path, default=Path("/var/lib/whiskers-cloud"))
  parser.add_argument("--floor-gb", type=float, default=10.0)
  parser.add_argument("--once", action="store_true", help="stop when everything is made")
  args = parser.parse_args()
  os.umask(0o077)
  shutil.rmtree(args.data / "encoding", ignore_errors=True)  # what a restart interrupted
  encoder = Encoder(args.data, int(args.floor_gb * GB))
  if encoder.ffmpeg is None:
    raise SystemExit("there is no ffmpeg")
  if not args.once and hasattr(socket, "AF_UNIX"):
    threading.Thread(target=cut.serve(encoder.kitchen, args.data / cut.SOCKET).serve_forever, daemon=True).start()

  def watch():
    while True:
      encoder.give_way()
      time.sleep(0.5)
  threading.Thread(target=watch, daemon=True).start()
  while True:
    left, looked = encoder.step(), False
    try:
      looked = encoder.look()
    except OSError as e:
      print(f"looking: {e}", file=sys.stderr, flush=True)
    if args.once and looked and not left and not encoder.running:
      return
    if looked:
      time.sleep(2 if left else 30)


if __name__ == "__main__":
  main()
