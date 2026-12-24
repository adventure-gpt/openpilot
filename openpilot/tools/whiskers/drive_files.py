"""Copied drives on this computer: where their logs, videos and records are, for report.py, takeovers.py and clip.py.

It reads both layouts: lab/pull_drives.py (<drive>--<minute>/ with the files by their names, records in drives_records/ beside it) and the dashcam
sync's ("<date> (<drive>)"/NNN.ts, NNN.qlog.zst, record.json).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

LAB = Path(os.environ.get("WHISKERS_LAB", Path.home() / "whiskers-lab"))
SEGMENT = re.compile(r"([\w-]+--[\w-]+)--(\d+)")
DASHCAM = re.compile(r".+ \(([\w-]+--[\w-]+)\)")
DASHCAM_FILE = re.compile(r"(\d{3,})\.(ts|qlog\.zst|rlog\.zst)")
VIDEOS = {"small": "qcamera.ts", "road": "fcamera.hevc", "wide": "ecamera.hevc", "cabin": "dcamera.hevc"}


@dataclass
class Minute:
  number: int
  qlog: Path | None = None
  rlog: Path | None = None
  videos: dict[str, Path] = field(default_factory=dict)

  def log(self, full: bool = False) -> Path | None:
    """The thinned-out log is enough to look at a drive, and much quicker."""
    return (self.rlog or self.qlog) if full else (self.qlog or self.rlog)


@dataclass
class Drive:
  name: str
  minutes: dict[int, Minute] = field(default_factory=dict)
  record: dict = field(default_factory=dict)
  notes: list[Path] = field(default_factory=list)


def read_json(path: Path) -> dict:
  """Empty for a file that is missing, cut off or not what it should be."""
  try:
    value = json.loads(path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return {}
  return value if isinstance(value, dict) else {}


def _nonempty(path: Path) -> bool:
  try:
    return path.is_file() and path.stat().st_size > 0
  except OSError:
    return False


def find(root: Path, records: Path | None = None) -> dict[str, Drive]:
  """Every drive under root, by name. Anything that isn't a drive is left alone."""
  drives: dict[str, Drive] = {}

  def minute(name: str, number: int) -> Minute:
    drive = drives.setdefault(name, Drive(name))
    return drive.minutes.setdefault(number, Minute(number))

  folders = [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
  for folder in folders:
    if m := SEGMENT.fullmatch(folder.name):
      found = minute(m[1], int(m[2]))
      for attribute in ("qlog", "rlog"):
        if _nonempty(path := folder / f"{attribute}.zst"):
          setattr(found, attribute, path)
      found.videos.update({kind: folder / file for kind, file in VIDEOS.items() if _nonempty(folder / file)})
    elif m := DASHCAM.fullmatch(folder.name):
      for path in folder.iterdir():
        if (f := DASHCAM_FILE.fullmatch(path.name)) and _nonempty(path):
          found = minute(m[1], int(f[1]))
          if f[2] == "ts":
            found.videos["small"] = path
          else:
            setattr(found, f[2].split(".")[0], path)
      if m[1] in drives:
        drives[m[1]].record = read_json(folder / "record.json")
        drives[m[1]].notes += sorted(folder.glob("*.note-*.wav"))

  places = [records] if records else [root.parent / "drives_records", root / "drives_records"]
  for name, drive in drives.items():
    for place in places:
      drive.record = read_json(place / f"{name}.json") or drive.record
      drive.notes += sorted(place.glob(f"{name}.note-*.wav"))
    drive.minutes = dict(sorted(drive.minutes.items()))
  return dict(sorted(drives.items()))


def messages(path: Path) -> list:
  """In the order they were sent. Empty for a log that can't be read, such as one cut off by a power loss."""
  from openpilot.tools.lib.logreader import LogReader
  try:
    return list(LogReader(str(path), sort_by_time=True))
  except Exception as e:  # zstd and capnp have their own kinds
    print(f"can't read {path}: {e}")
    return []


def ffmpeg() -> str | None:
  """A complete one, or None. The small one that comes first in WhiskersPilot's own Python environment can't cut a video or write on it."""
  for folder in os.get_exec_path():
    exe = shutil.which("ffmpeg", path=folder)
    if exe is None:
      continue
    try:
      filters = subprocess.run([exe, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
      continue
    if {"setpts", "ass"} <= set(filters.split()):
      return exe
  return None
