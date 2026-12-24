"""The drives recorded on this device, for its own screen (WhiskersPilot). It only reads: nothing here changes or deletes a recording.

loggerd writes a drive as one folder a minute: <drive>--0, <drive>--1 and so on. Each has the full-resolution videos, the logs, and qcamera.ts, the
road camera at 526x330, which is what the screen plays.
"""
from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.time_helpers import min_date
from openpilot.system.loggerd.config import CAMERA_FPS, SEGMENT_LENGTH

VIDEO, FULL_VIDEO = "qcamera.ts", "fcamera.hevc"
SEGMENT_NAME = re.compile(r"(.+--.+)--(\d+)")

PACKET = 188  # bytes, of an MPEG transport stream
PTS_CLOCK = 90000  # per second
PTS_WRAP = 1 << 33  # it counts from the device's start, and over after 26.5 hours
EDGE = 340 * PACKET  # enough of either end of a file to have a picture in it


@dataclass(frozen=True)
class Segment:
  path: str
  start: float  # seconds into the drive
  duration: float

  @property
  def end(self) -> float:
    return self.start + self.duration


@dataclass(frozen=True)
class Drive:
  name: str
  segments: tuple[Segment, ...]  # those with a video, which may not be all
  size: int  # everything recorded, the full resolution included
  began: float | None  # None if the device's clock wasn't set during the drive
  full: bool  # every minute still has the road camera's full resolution

  @property
  def duration(self) -> float:
    return self.segments[-1].end if self.segments else 0.0


def picture_times(data: bytes) -> Iterator[int]:
  """When the pictures that start in this piece of a transport stream are due."""
  for i in range(0, len(data) - PACKET + 1, PACKET):
    if data[i] != 0x47 or not data[i + 1] & 0x40:  # not a packet, as after a power cut, or not the first of a picture
      continue
    start = i + 4 + (1 + data[i + 4] if data[i + 3] & 0x20 else 0)
    head = data[start:min(start + 14, i + PACKET)]
    if len(head) == 14 and head[:3] == b"\0\0\1" and head[3] & 0xF0 == 0xE0 and head[7] & 0x80:  # video, with a time
      yield (head[9] >> 1 & 7) << 30 | head[10] << 22 | (head[11] >> 1) << 15 | head[12] << 7 | head[13] >> 1


def video_duration(path: str) -> float:
  """In seconds, from both ends of the file. 0 if there is no picture in it."""
  with open(path, "rb") as f:
    size = os.fstat(f.fileno()).st_size
    first = next(picture_times(f.read(EDGE)), None)
    f.seek(max(0, size // PACKET * PACKET - EDGE))
    last = max(picture_times(f.read(EDGE)), key=lambda t: (t - (first or 0)) % PTS_WRAP, default=None)
  if first is None or last is None:
    return 0.0
  return (last - first) % PTS_WRAP / PTS_CLOCK + 1 / CAMERA_FPS


def count_drives() -> int:
  try:
    return len({m[1] for name in os.listdir(Paths.log_root()) if (m := SEGMENT_NAME.fullmatch(name))})
  except OSError:
    return 0


class Library:
  """What is recorded, newest first. Remembers how long each video is, so that looking again is cheap."""

  def __init__(self):
    self._durations: dict[str, tuple[int, int, float]] = {}  # path -> size, modification time, seconds

  def scan(self) -> list[Drive]:
    folders: dict[str, list[tuple[int, str]]] = {}
    try:
      with os.scandir(Paths.log_root()) as entries:
        for entry in entries:
          if (m := SEGMENT_NAME.fullmatch(entry.name)) and entry.is_dir():
            folders.setdefault(m[1], []).append((int(m[2]), entry.path))
    except OSError:
      return []

    known, self._durations = self._durations, {}
    found = [self._drive(name, sorted(parts), known) for name, parts in folders.items()]
    found.sort(key=lambda d: (d[0], d[1].name), reverse=True)
    return [drive for _, drive in found]

  def _drive(self, name: str, parts: list[tuple[int, str]], known: dict[str, tuple[int, int, float]]) -> tuple[float, Drive]:
    segments, size, position, last_change, began, full = [], 0, 0.0, 0.0, None, True
    for _, folder in parts:
      video = os.path.join(folder, VIDEO)
      try:
        with os.scandir(folder) as files:
          stats = {file.path: file.stat() for file in files if file.is_file()}
      except OSError:  # the deleter got there first
        continue
      full &= os.path.join(folder, FULL_VIDEO) in stats
      size += sum(s.st_size for s in stats.values())
      last_change = max([last_change, *(s.st_mtime for s in stats.values())])
      if (stat := stats.get(video)) is None:
        continue
      saved = known.get(video)
      if saved is None or saved[:2] != (stat.st_size, stat.st_mtime_ns):
        try:
          saved = (stat.st_size, stat.st_mtime_ns, min(video_duration(video), 2. * SEGMENT_LENGTH))
        except OSError:
          continue
      self._durations[video] = saved
      if saved[2] > 0:
        segments.append(Segment(video, position, saved[2]))
        position = segments[-1].end
        # a video is last written when it ends. The clock may only have been set in the middle of the drive, so the last one counts
        began = stat.st_mtime - position if stat.st_mtime > min_date().timestamp() else began
    return last_change, Drive(name, tuple(segments), size, began, full)


def apply_time_zone(params: Params) -> None:
  """The device's clock runs in UTC, and nothing on the device knows where it is. dashcam_sync.py tells it the time zone of the operator's computer."""
  zone = params.get("WhiskersTimeZone")
  if zone and zone != os.environ.get("TZ") and re.fullmatch(r"[\w+-]+(/[\w+-]+)*", zone) and (Path("/usr/share/zoneinfo") / zone).is_file():
    os.environ["TZ"] = zone
    time.tzset()
