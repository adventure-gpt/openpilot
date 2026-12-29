#!/usr/bin/env python3
"""A clip for the insurance: one video file of a moment, with the time and speed in the picture, and a note of how it was made.

  python openpilot/tools/whiskers/clip.py last --list                         the drives, and their marked moments
  python openpilot/tools/whiskers/clip.py <drive> --mark 3                    30 s before and after the third mark
  python openpilot/tools/whiskers/clip.py <drive> --start 12:40 --end 13:30   from and to, in the drive's own time
  ... --cabin    also the camera that looks into the car     --metric      km/h
  ... --places   also where the car was

The front camera fills the picture, the wide camera sits in the lower right corner and the cabin, if asked for, in the lower left. Beside
<name>.mp4 is <name>.txt: the file's SHA-256, the SHA-256 of every recording it was made from, and the exact way it was made. It takes the drive from
lab/pull_drives.py (with video). Needs openpilot's Python and ffmpeg.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from openpilot.tools.whiskers import drive_files

FPS = 20
AROUND = 30.0      # seconds on both sides of a mark
MAX_SECONDS = 600
SIZE = (1280, 804)  # the front camera's shape
CAMERAS = {"road": "front", "wide": "wide", "cabin": "cabin"}


@dataclass
class Telemetry:
  speed: list[tuple[float, float]]                 # (seconds into the drive, m/s)
  places: list[tuple[float, float, float]]         # (seconds, latitude, longitude)
  wall: float | None                               # Unix time of second 0, None if the device's clock wasn't set


def read(drive: drive_files.Drive, numbers: range) -> Telemetry:
  """Seconds are counted as the videos count them: minute n starts at 60 n."""
  speed: list[tuple[float, float]] = []
  places: list[tuple[float, float, float]] = []
  wall: float | None = None
  for number in numbers:
    minute = drive.minutes.get(number)
    log = minute.log() if minute else None
    if log is None:
      continue
    first: int | None = None
    for msg in drive_files.messages(log):
      kind = msg.which()
      if kind == "carState":
        first = msg.logMonoTime if first is None else first
        speed.append((number * 60 + (msg.logMonoTime - first) / 1e9, max(msg.carState.vEgo, 0.0)))
      elif first is not None and kind == "clocks" and wall is None and msg.clocks.wallTimeNanos > 1.7e18:
        wall = msg.clocks.wallTimeNanos / 1e9 - (number * 60 + (msg.logMonoTime - first) / 1e9)
      elif first is not None and kind in ("gpsLocationExternal", "gpsLocation"):
        gps = getattr(msg, kind)
        if gps.latitude or gps.longitude:
          places.append((number * 60 + (msg.logMonoTime - first) / 1e9, gps.latitude, gps.longitude))
  return Telemetry(speed, places, wall)


def at(samples: list, t: float, within: float = 2.0):
  """The last sample before t, if it isn't old."""
  found = None
  for sample in samples:
    if sample[0] > t:
      break
    found = sample
  return found if found is not None and t - found[0] <= within else None


def stamp(t: float) -> str:
  ms = round(t * 100)
  return f"{ms // 360000}:{ms // 6000 % 60:02d}:{ms // 100 % 60:02d}.{ms % 100:02d}"


def subtitles(data: Telemetry, start: float, end: float, metric: bool, places: bool) -> str:
  """One line of text a second, as subtitles that ffmpeg draws into the picture."""
  head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {SIZE[0]}", f"PlayResY: {SIZE[1]}", "", "[V4+ Styles]",
          "Format: Name, Fontsize, PrimaryColour, OutlineColour, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV",
          "Style: Default,40,&H00FFFFFF,&H00000000,3,4,0,7,24,24,20", "", "[Events]", "Format: Start, End, Style, Text"]
  events = []
  for second in range(int(end - start + 0.999)):
    t = start + second
    if data.wall is not None:
      when = datetime.datetime.fromtimestamp(data.wall + t).strftime("%Y-%m-%d %H:%M:%S")
    else:
      when = f"clock not set, {int(t // 60)}:{int(t % 60):02d} into the drive"
    sample = at(data.speed, t + 0.5)
    speed = "speed unknown" if sample is None else f"{sample[1] * 3.6:.0f} km/h" if metric else f"{sample[1] * 2.236936:.0f} mph"
    text = f"{when}   {speed}"
    if places and (where := at(data.places, t + 0.5, 5.0)) is not None:
      text += f"\\N{where[1]:.5f}, {where[2]:.5f}"
    # the word that starts a line in this format
    events.append(f"Dialogue: {stamp(second)},{stamp(second + 1)},Default,{text}")  # codespell:ignore dialogue
  return "\n".join(head + events) + "\n"


def join(drive: drive_files.Drive, camera: str, numbers: range, target: Path) -> bool:
  """The minutes of one camera in one file; MPEG-TS and raw H.265 can simply be put end to end. False if a minute is missing."""
  parts = [drive.minutes[n].videos.get(camera) if n in drive.minutes else None for n in numbers]
  if not parts or any(part is None for part in parts):
    return False
  with open(target, "wb") as out:
    for part in parts:
      with open(part, "rb") as f:
        shutil.copyfileobj(f, out)
  return True


def command(exe: str, inputs: list[tuple[str, str]], first: float, seconds: float, out: Path) -> list[str]:
  """inputs: (camera, file name in the working folder), the front one first. Every one starts at the same moment and at 20 pictures a second."""
  args = [exe, "-nostdin", "-v", "error", "-y"]  # else ffmpeg takes what is on the input for keys: q ends the clip early, c waits forever
  for _, name in inputs:
    args += ([] if name.endswith(".ts") else ["-framerate", str(FPS)]) + ["-i", name]
  chains = []
  for i, (camera, _) in enumerate(inputs):
    cut = f"[{i}:v]trim=start_frame={round(first * FPS)}:end_frame={round((first + seconds) * FPS)},setpts=N/{FPS}/TB"
    size = f"scale={SIZE[0]}:{SIZE[1]}" if i == 0 else "scale=384:-2" if camera == "wide" else "scale=320:-2"
    chains.append(f"{cut},{size}[v{i}]")
  last = "v0"
  for i, (camera, _) in enumerate(inputs[1:], 1):
    corner = "W-w-16:H-h-16" if camera == "wide" else "16:H-h-16"
    chains.append(f"[{last}][v{i}]overlay={corner}:shortest=1[o{i}]")
    last = f"o{i}"
  chains.append(f"[{last}]ass=overlay.ass[out]")
  return args + ["-filter_complex", ";".join(chains), "-map", "[out]", "-an", "-r", str(FPS), "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]


def sha256(path: Path) -> str:
  with open(path, "rb") as f:
    return hashlib.file_digest(f, "sha256").hexdigest()


def make(drive: drive_files.Drive, start: float, end: float, out: Path, exe: str, cabin: bool = False, metric: bool = False,
         places: bool = False) -> Path:
  length = max(drive.minutes) * 60 + 60 if drive.minutes else 0
  start, end = max(start, 0.0), min(end, length)
  if end - start < 1:
    raise SystemExit("there is nothing between that start and end")
  if end - start > MAX_SECONDS:
    raise SystemExit(f"at most {MAX_SECONDS // 60} minutes")
  numbers = range(int(start // 60), int((end - 0.001) // 60) + 1)
  out = out.resolve()
  out.parent.mkdir(parents=True, exist_ok=True)
  with tempfile.TemporaryDirectory(dir=out.parent) as folder:
    work = Path(folder)
    inputs, sources = [], []
    front = "road" if all(n in drive.minutes and "road" in drive.minutes[n].videos for n in numbers) else "small"
    for camera in [front, "wide", *(["cabin"] if cabin else [])]:
      name = f"{camera}{'.ts' if camera == 'small' else '.hevc'}"
      if join(drive, camera, numbers, work / name):
        inputs.append(("road" if camera == "small" else camera, name))
        sources += [drive.minutes[n].videos[camera] for n in numbers]
      elif camera == front:
        raise SystemExit(f"minutes {numbers.start} to {numbers.stop - 1} of the road camera aren't all here")
      elif camera == "cabin":
        raise SystemExit("there is no cabin video of those minutes")
    data = read(drive, numbers)
    sources += [log for n in numbers if n in drive.minutes and (log := drive.minutes[n].log()) is not None]
    (work / "overlay.ass").write_text(subtitles(data, start, end, metric, places), encoding="utf-8")
    offset = start - numbers.start * 60
    partial = out.with_name(out.stem + ".partial.mp4")
    args = command(exe, inputs, offset, end - start, partial)
    run = subprocess.run(args, cwd=work, capture_output=True, text=True, errors="replace")
    if run.returncode:
      partial.unlink(missing_ok=True)
      raise SystemExit(f"ffmpeg failed: {run.stderr.strip()[-600:]}")
    partial.replace(out)

  cameras = ", ".join(CAMERAS[camera] for camera, _ in inputs) + (" (small recording: the full one isn't here)" if front == "small" else "")
  record = drive.record.get("state", {})
  note = [f"File: {out.name}", f"SHA-256: {sha256(out)}", f"Made: {datetime.datetime.now().astimezone().isoformat(timespec='seconds')}", "",
          f"Drive: {drive.name}", f"From {stamp(start)} to {stamp(end)} of the drive", f"Cameras: {cameras}",
          f"Software on the device: {record.get('forkVersion', 'unknown')}, {record.get('commit', 'unknown')}", "",
          "How it was made: the device's recordings of those minutes were put end to end, cut to the time above at 20 pictures a second, scaled and laid " +
          "over each other, and re-encoded as H.264 with ffmpeg. The sound is left out. The time comes from the device's clock, the speed from the car's " +
          "own wheel speed sensors as WhiskersPilot read them, both once a second" + (", the place from the device's GPS" if places else "") +
          ". Nothing else was changed. The recordings listed below were not changed by making this.", "",
          "Recordings used (SHA-256):", *[f"  {sha256(path)}  {path.parent.name}/{path.name}" for path in sources], "",
          "ffmpeg command:", "  " + " ".join(f'"{a}"' if " " in a or ";" in a else a for a in args)]
  out.with_suffix(".txt").write_text("\n".join(note) + "\n", encoding="utf-8")
  return out


def seconds(text: str) -> float:
  parts = text.split(":")
  value = 0.0
  for part in parts:
    value = value * 60 + float(part)
  return value


def marks(drive: drive_files.Drive) -> list[dict]:
  found = [m for m in drive.record.get("marks", []) if isinstance(m, dict) and isinstance(m.get("seconds"), (int, float)) and m.get("kind")]
  return sorted(found, key=lambda m: m["seconds"])


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("drive", help="its name, or last")
  p.add_argument("--list", action="store_true")
  p.add_argument("--mark", type=int, help="the number --list gives")
  p.add_argument("--start", type=seconds, help="m:ss into the drive")
  p.add_argument("--end", type=seconds)
  p.add_argument("--cabin", action="store_true")
  p.add_argument("--metric", action="store_true")
  p.add_argument("--places", action="store_true")
  p.add_argument("--drives", type=Path, default=drive_files.LAB / "drives")
  p.add_argument("--records", type=Path)
  p.add_argument("-o", "--output", type=Path)
  args = p.parse_args(argv)
  drives = drive_files.find(args.drives, args.records)
  name = max(drives) if args.drive == "last" and drives else args.drive
  if name not in drives:
    raise SystemExit(f"there is no drive {args.drive} in {args.drives}")
  drive = drives[name]
  if args.list:
    for number, mark in enumerate(marks(drive), 1):
      print(f"{number:3d}  {stamp(mark['seconds'])}  {mark['kind']}")
    print(f"{name}: minutes {', '.join(map(str, drive.minutes))}")
    return 0
  if args.mark is not None:
    found = marks(drive)
    if not 1 <= args.mark <= len(found):
      raise SystemExit(f"there is no mark {args.mark}")
    moment = found[args.mark - 1]["seconds"]
    start, end = moment - AROUND, moment + AROUND
  elif args.start is not None and args.end is not None:
    start, end = args.start, args.end
  else:
    raise SystemExit("say --mark, or --start and --end")
  exe = drive_files.ffmpeg()
  if exe is None:
    raise SystemExit("no complete ffmpeg here: install it from ffmpeg.org")
  out = args.output or drive_files.LAB / "clips" / f"{name}_{int(max(start, 0))}s.mp4"
  print(make(drive, start, end, out, exe, args.cabin, args.metric, args.places))
  print(out.with_suffix(".txt"))
  return 0


if __name__ == "__main__":
  sys.exit(main())
