"""What is known about each recorded drive, next to the recordings (WhiskersPilot).

loggerd writes a drive as folders under log_root(). This keeps a few small files per drive in a folder beside it, so that finding out how a
drive was driven doesn't take reading its logs, and so that it is still known after the video had to make room:

  <drive>.json   the mode it was driven in, what changed on the way, its marks and what is missing. Written by researchd, and only by it
  <drive>.keep   exists: the deleter takes this drive last. From the preset, or from tools/whiskers/research.py
  <drive>.comma  exists: comma's servers may get this drive. Only there if they were allowed from its first to its last second
  <drive>.lost   what the deleter took from a kept drive
  <drive>.auto   the minutes with a hard moment, one number a line, which the deleter holds on to for a while. Written by researchd
  <drive>.note-<seconds>.wav   a spoken note after a bookmark, see bookmark_notes.py
  comma.jsonl    everything that was sent to comma, see comma_ledger.py

Separate files, so that nothing has to be locked: each has one writer, or is only created and removed.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.common.utils import atomic_write

SEGMENT_NAME = re.compile(r"(.+--.+)--(\d+)")  # as in drives.py
DRIVE_NAME = re.compile(r"[\w-]+--[\w-]+", re.ASCII)
FULL_VIDEO = ("fcamera.hevc", "ecamera.hevc", "dcamera.hevc")


def folder() -> Path:
  root = Path(Paths.log_root())
  return root.with_name(root.name + "_records")


def split(segment_folder: str) -> tuple[str, int] | None:
  """The drive and the minute that a folder of loggerd belongs to. None for others, such as boot and crash."""
  m = SEGMENT_NAME.fullmatch(segment_folder)
  return (m[1], int(m[2])) if m else None


def segments(drive: str) -> dict[int, Path]:
  """The folders of a drive that are still there, by minute."""
  found = {}
  try:
    with os.scandir(Paths.log_root()) as entries:
      for entry in entries:
        if (part := split(entry.name)) and part[0] == drive and entry.is_dir():
          found[part[1]] = Path(entry.path)
  except OSError:
    pass
  return dict(sorted(found.items()))


def _file(drive: str, kind: str) -> Path:
  if not DRIVE_NAME.fullmatch(drive):  # it becomes part of a path
    raise ValueError(f"not a drive: {drive!r}")
  return folder() / f"{drive}.{kind}"


# *** the record ***

def write(drive: str, record: dict) -> None:
  path = _file(drive, "json")
  path.parent.mkdir(parents=True, exist_ok=True)
  with atomic_write(str(path), overwrite=True) as f:
    json.dump(record, f, indent=1)
    f.flush()
    os.fsync(f.fileno())  # or a power cut can leave an empty file in the place of the old one
  _sync_folder()


def _sync_folder() -> None:
  """So that a new name in it is still there after a power cut."""
  if os.name != "posix":
    return
  try:
    handle = os.open(folder(), os.O_RDONLY)
    try:
      os.fsync(handle)
    finally:
      os.close(handle)
  except OSError:
    cloudlog.exception("couldn't sync the drive records")


def read(drive: str) -> dict:
  """Empty for drives from before there were records, and for one that a power cut spoiled."""
  try:
    record = json.loads(_file(drive, "json").read_text())
    return record if isinstance(record, dict) else {}
  except (OSError, ValueError):
    return {}


def recorded() -> list[str]:
  """Every drive with a record, also those whose recordings are gone, oldest first."""
  return sorted(path.stem for path in folder().glob("*--*.json"))


# *** keeping ***

def _set(drive: str, kind: str, on: bool) -> None:
  path = _file(drive, kind)
  if on:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
  else:
    path.unlink(missing_ok=True)
  _sync_folder()


def keep(drive: str, on: bool = True) -> None:
  _set(drive, "keep", on)


def kept() -> set[str]:
  return {path.stem for path in folder().glob("*.keep")}


def note_lost(segment_folder: str, what: str) -> None:
  part = split(segment_folder)
  if part is None:
    return
  try:
    folder().mkdir(parents=True, exist_ok=True)
    with open(_file(part[0], "lost"), "a") as f:
      f.write(f"{part[1]} {what}\n")
  except (OSError, ValueError):
    cloudlog.exception("couldn't note what was deleted")


def lost(drive: str) -> list[str]:
  try:
    return _file(drive, "lost").read_text().splitlines()
  except (OSError, ValueError):
    return []


def auto_keep(drive: str, minute: int) -> None:
  path = _file(drive, "auto")
  path.parent.mkdir(parents=True, exist_ok=True)
  with open(path, "a") as f:
    f.write(f"{int(minute)}\n")


def auto_kept(drive: str) -> set[int]:
  """Lines that a power cut spoiled are left out."""
  try:
    return {int(line) for line in _file(drive, "auto").read_text(errors="replace").splitlines() if line.strip().isdigit()}
  except (OSError, ValueError):
    return set()


# *** comma's servers ***

def allow_comma(drive: str, on: bool = True) -> None:
  _set(drive, "comma", on)


def may_go_to_comma(path: str) -> bool:
  """Whether comma's servers may get a file or folder, given relative to log_root(). For recordings of drives only.

  No is the answer unless the drive says otherwise: a drive from before the setting was turned on, one that was driven without driver
  monitoring in the meantime, or one that was withheld with research.py stays here whatever asks for it.
  """
  part = split(os.path.normpath(path).split(os.sep)[0])
  if part is None:
    return False
  try:
    return _file(part[0], "comma").exists()
  except ValueError:
    return False
