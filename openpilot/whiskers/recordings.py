"""Keeps this build's recordings off comma's servers after other software is installed (WhiskersPilot).

Stock openpilot uploads every drive it finds on the device that isn't marked as uploaded, whoever recorded it, and forwards the system
logs. So everything recorded here is marked, with WhiskersPilot's own marks, as soon as it exists.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.system.loggerd.uploader import UPLOAD_ATTR_NAME, UPLOAD_ATTR_VALUE
from openpilot.whiskers.policy import comma_servers_allowed

FORWARDED = int.to_bytes(2147483647, 4, sys.byteorder)  # athenad's LOG_ATTR_VALUE_MAX_UNIX_TIME: this log was received


class NeverUpload:
  def __init__(self):
    self._scanned: dict[str, tuple[int, int]] = {}  # folder -> (modification time, scans since)

  def step(self) -> None:
    if comma_servers_allowed() or not hasattr(os, "setxattr"):
      return
    try:
      folders = {str(folder): UPLOAD_ATTR_VALUE for folder in Path(Paths.log_root()).iterdir() if folder.is_dir()}
    except OSError:
      folders = {}
    folders[Paths.swaglog_root()] = FORWARDED
    self._scanned = {folder: scan for folder, scan in self._scanned.items() if folder in folders}
    for folder, value in folders.items():
      try:
        self._mark(folder, value)
      except FileNotFoundError:  # the deleter got there first
        pass
      except OSError:
        cloudlog.exception(f"couldn't mark the files in {folder}")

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
