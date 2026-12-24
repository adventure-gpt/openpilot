"""In which order drives make room for new ones (WhiskersPilot).

Upstream deletes the oldest first, and holds on to the five newest bookmarked minutes. Here, drives kept for research and minutes in which
something happened go last. When nothing else is left, they still have to make room: WhiskersPilot doesn't start with a full storage. Then a
kept drive first loses what takes nearly all of its space, the full-size video; the small video and the logs, with every CAN message, stay.
Whatever a kept drive loses is written down, and the home screen says that it happens.

The newest hour of everyday drives counts as kept too. Otherwise a storage full of kept drives would lose each new minute right after it was
recorded, without a word.
"""
from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
from openpilot.whiskers import drive_records

ORDINARY, KEPT, KEPT_WITHOUT_VIDEO, EVIDENCE = range(4)  # in this order
RECENT = 60  # minutes in drives that aren't kept: about 10 GB
EVIDENCE_LIMIT = {False: 40, True: 120}  # minutes, by whether the drive is kept
ALERT = "Offroad_WhiskersStorage"

# marks that make a minute worth holding on to. Hard braking alone only does in a drive kept for research
STRONG = {"bookmark", "factoryBraking", "factoryWarning", "factoryAebLost", "openpilotWarning"}


class Records:
  """The marks of each drive. Remembers them, because the deleter asks ten times a second while the storage is full."""

  def __init__(self):
    self._marks: dict[str, tuple[int, list]] = {}  # drive -> modification time, (kind, minute)

  def marks(self, drive: str) -> list[tuple[str, int]]:
    try:
      changed = (drive_records.folder() / f"{drive}.json").stat().st_mtime_ns
    except OSError:
      return []
    if drive not in self._marks or self._marks[drive][0] != changed:
      found = []
      for mark in drive_records.read(drive).get("marks", []):
        try:
          found.append((str(mark["kind"]), int(mark["segment"])))
        except (KeyError, TypeError, ValueError):
          pass
      self._marks[drive] = changed, found
    return self._marks[drive][1]


class Order:
  def __init__(self, folders: Iterable[str], records: Records):
    self.kept = drive_records.kept()
    self.evidence: set[str] = set()
    self.recent: set[str] = set()
    parts = [(folder, part) for folder in folders if (part := drive_records.split(folder))]
    left = dict(EVIDENCE_LIMIT)
    for folder, (drive, minute) in reversed(parts):  # the newest first
      kept = drive in self.kept
      near = any(abs(at - minute) <= 1 for kind, at in records.marks(drive) if kept or kind in STRONG)  # with the minutes around it
      if near and left[kept] > 0:
        self.evidence.add(folder)
        left[kept] -= 1
      elif not kept and len(self.recent) < RECENT:
        self.recent.add(folder)

  def rank(self, folder: str) -> int:
    part = drive_records.split(folder)
    if folder in self.evidence:
      return EVIDENCE
    if part is None or part[0] not in self.kept:
      return KEPT if folder in self.recent else ORDINARY  # as old as it is: the video of older kept drives goes before it
    return KEPT if full_video(folder) else KEPT_WITHOUT_VIDEO


def full_video(folder: str) -> list[Path]:
  return [path for name in drive_records.FULL_VIDEO if (path := Path(Paths.log_root()) / folder / name).exists()]


def make_room(folder: str, rank: int) -> bool:
  """Called before a folder is deleted. True if it made room in another way, and the folder has to stay for now."""
  part = drive_records.split(folder)
  if part is None or part[0] not in drive_records.kept():
    return False
  set_offroad_alert(ALERT, True)
  if rank != KEPT:
    drive_records.note_lost(folder, "everything")
    return False
  videos = full_video(folder)
  for video in videos:
    cloudlog.warning(f"deleting {video}, in a kept drive")
    os.unlink(video)
  drive_records.note_lost(folder, "full-size video")
  return bool(videos)


def clear_alert_if_released(params: Params) -> None:
  """Nothing is kept anymore, so nothing kept can be lost."""
  if params.get(ALERT) is not None and not drive_records.kept():
    set_offroad_alert(ALERT, False)
