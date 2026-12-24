#!/usr/bin/env python3
"""Copy drives from the 3X to this computer over SSH. Works from Windows, macOS and Linux; needs only `ssh`.

  python openpilot/tools/whiskers/lab/pull_drives.py --host 192.168.1.50              # the newest drive, logs and video
  python openpilot/tools/whiskers/lab/pull_drives.py --host 192.168.1.50 --drives 5 --logs-only
  python openpilot/tools/whiskers/lab/pull_drives.py --host 192.168.1.50 --list

Drives land in $WHISKERS_LAB/drives/<drive>--<segment>/ (default ~/whiskers-lab). Nothing is deleted from the device,
and files that are already here are skipped, so it can be stopped and run again. What the device wrote down about each drive, such as the mode
it was driven in, lands in drives_records/, where tools/whiskers/research.py --folder finds it.
"""
import argparse
import io
import os
import subprocess
import sys
import tarfile
from collections import defaultdict
from pathlib import Path

KEY = Path.home() / ".ssh" / "whiskerspilot_3x"  # used if it exists, else ssh's own choice
LAB = Path(os.environ.get("WHISKERS_LAB", Path.home() / "whiskers-lab"))
REMOTE = "/data/media/0/realdata"
LOGS = ("rlog.zst", "qlog.zst")
VIDEO = ("fcamera.hevc", "ecamera.hevc", "dcamera.hevc")


def ssh(args) -> list[str]:
  key = ["-i", str(KEY)] if KEY.is_file() else []
  return ["ssh", *key, "-o", "ConnectTimeout=10", "-p", str(args.port), f"{args.user}@{args.host}"]


def parse_listing(text: str) -> dict[str, dict[str, int]]:
  """`find -printf '%s %P'` output to {segment: {file: size}}, skipping segments still being recorded."""
  segments: dict[str, dict[str, int]] = defaultdict(dict)
  recording = set()
  for line in text.splitlines():
    size, _, path = line.partition(" ")
    segment, _, file = path.partition("/")
    if not file or not size.isdigit() or "--" not in segment:
      continue
    if file.endswith(".lock"):
      recording.add(segment)
    segments[segment][file] = int(size)
  return {s: files for s, files in segments.items() if s not in recording}


def newest_drives(segments: dict, count: int) -> list[str]:
  """Drive names, newest first. Names start with a counter ("0000002b--...") or a date, and both sort by age."""
  return sorted({s.rsplit("--", 1)[0] for s in segments}, reverse=True)[:count]


def missing(segments: dict, drives: list[str], wanted: tuple[str, ...], folder: Path) -> list[tuple[str, int]]:
  out = []
  for segment, files in sorted(segments.items(), key=lambda kv: (kv[0].rsplit("--", 1)[0], int(kv[0].rsplit("--", 1)[1]))):
    if segment.rsplit("--", 1)[0] in drives:
      for file in wanted:
        if file in files:
          here = folder / segment / file
          if not here.is_file() or here.stat().st_size != files[file]:
            out.append((f"{segment}/{file}", files[file]))
  return out


def receive(stream, folder: Path, total: int) -> int:
  """Unpack a tar stream, writing each file under a temporary name until it is complete."""
  done = 0
  with tarfile.open(fileobj=stream, mode="r|") as tar:
    for member in tar:
      parts = Path(member.name).parts
      if not member.isfile() or len(parts) != 2 or ".." in parts or Path(member.name).is_absolute():
        continue
      target = folder / parts[0] / parts[1]
      target.parent.mkdir(parents=True, exist_ok=True)
      partial = target.with_name(target.name + ".partial")
      source = tar.extractfile(member)
      with open(partial, "wb") as f:
        while chunk := source.read(1 << 20):
          f.write(chunk)
      if partial.stat().st_size != member.size:
        raise OSError(f"{member.name} is incomplete")
      partial.replace(target)
      done += member.size
      print(f"\r{done / 1e6:.0f} / {total / 1e6:.0f} MB", end="", flush=True)
  print()
  return done


def receive_records(archive: bytes, folder: Path) -> int:
  """The small files about the drives. They change, so they are always copied anew."""
  count = 0
  with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
    for member in tar:
      parts = Path(member.name).parts
      if member.isfile() and len(parts) == 2 and ".." not in parts:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / parts[1]).write_bytes(tar.extractfile(member).read())
        count += 1
  return count


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--host", required=True, help="the 3X's address (Settings, Network)")
  p.add_argument("--user", default="comma")
  p.add_argument("--port", type=int, default=22)
  p.add_argument("--drives", type=int, default=1, help="how many of the newest drives")
  p.add_argument("--logs-only", action="store_true", help="skip video (about 1 MB instead of 80 MB per minute)")
  p.add_argument("--list", action="store_true")
  args = p.parse_args()

  listing = subprocess.run([*ssh(args), f"cd {REMOTE} && find . -mindepth 2 -maxdepth 2 -type f -printf '%s %P\\n'"], capture_output=True, text=True)
  if listing.returncode:
    print(listing.stderr.strip() or "ssh failed")
    print("Is SSH on (Settings, Developer) with your GitHub username added, and is this computer's key on GitHub?")
    return 1
  segments = parse_listing(listing.stdout)
  if args.list:
    for drive in newest_drives(segments, 10 ** 6):
      sizes = [sum(files.values()) for s, files in segments.items() if s.rsplit("--", 1)[0] == drive]
      print(f"{drive}  {len(sizes):3d} min  {sum(sizes) / 1e6:6.0f} MB")
    return 0

  folder = LAB / "drives"
  parent, name = REMOTE.rsplit("/", 1)
  records = subprocess.run([*ssh(args), f"cd {parent} && tar cf - {name}_records"], capture_output=True)
  if records.returncode == 0:  # there are none before the first drive with this version
    receive_records(records.stdout, folder.with_name("drives_records"))
  wanted = missing(segments, newest_drives(segments, args.drives), LOGS if args.logs_only else LOGS + VIDEO, folder)
  if not wanted:
    print("nothing new")
    return 0
  total = sum(size for _, size in wanted)
  print(f"{len(wanted)} files, {total / 1e6:.0f} MB -> {folder}")
  proc = subprocess.Popen([*ssh(args), f"cd {REMOTE} && tar cf - -T -"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
  proc.stdin.write("\n".join(name for name, _ in wanted).encode())
  proc.stdin.close()
  receive(proc.stdout, folder, total)
  if proc.wait():
    print("the copy stopped early; run it again to continue")
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
