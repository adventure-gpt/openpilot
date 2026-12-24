"""Keeps this build's recordings off comma's servers after other software is installed (WhiskersPilot).

Stock openpilot uploads every drive it finds on the device that isn't marked as uploaded, whoever recorded it, and forwards the system
logs. So everything recorded here is marked, with openpilot's own marks, as soon as it exists. While comma's servers get drives, that goes for
the ones they may not get.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.system.loggerd.uploader import UPLOAD_ATTR_NAME, UPLOAD_ATTR_VALUE
from openpilot.whiskers import drive_records
from openpilot.whiskers.policy import COMMA_DRIVES, comma_allowed

FORWARDED = int.to_bytes(2147483647, 4, sys.byteorder)  # athenad's LOG_ATTR_VALUE_MAX_UNIX_TIME: this log was received


class NeverUpload:
  def __init__(self):
    self._scanned: dict[str, tuple[int, int]] = {}  # folder -> (modification time, scans since)

  def step(self) -> bool:
    """Whether everything that has to be marked is."""
    if not hasattr(os, "setxattr"):
      return False
    comma = comma_allowed(COMMA_DRIVES)
    try:
      folders = {str(folder): UPLOAD_ATTR_VALUE for folder in Path(Paths.log_root()).iterdir()
                 if folder.is_dir() and not (comma and self._left_to_comma(folder))}
    except FileNotFoundError:
      folders = {}
    except OSError:
      cloudlog.exception("couldn't list the recordings")
      return False
    if not comma and os.path.isdir(Paths.swaglog_root()):
      folders[Paths.swaglog_root()] = FORWARDED
    self._scanned = {folder: scan for folder, scan in self._scanned.items() if folder in folders}
    done = True
    for folder, value in folders.items():
      try:
        self._mark(folder, value)
      except FileNotFoundError:  # the deleter got there first
        pass
      except OSError:
        cloudlog.exception(f"couldn't mark the files in {folder}")
        done = False
    return done

  @staticmethod
  def _left_to_comma(folder: Path) -> bool:
    """While comma's servers get drives: what they may get, and what is still being recorded, which is decided when it is finished."""
    return drive_records.split(folder.name) is None or drive_records.may_go_to_comma(folder.name) or any(folder.glob("*.lock"))

  def _mark(self, folder: str, value: bytes) -> None:
    modified = os.stat(folder).st_mtime_ns
    previous, scans = self._scanned.get(folder, (0, 0))
    if modified != previous:
      scans = 0
    if scans == 2:  # twice: a file can appear within the clock's resolution of the first scan
      return
    with os.scandir(folder) as files:
      for file in files:
        if file.is_file(follow_symlinks=False) and not marked(file.path, value):
          os.setxattr(file.path, UPLOAD_ATTR_NAME, value)
    self._scanned[folder] = (modified, scans + 1)


def marked(path: str, value: bytes) -> bool:
  try:
    return os.getxattr(path, UPLOAD_ATTR_NAME) == value
  except OSError:
    return False
