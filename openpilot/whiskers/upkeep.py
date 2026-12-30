"""What manager looks after on the side (WhiskersPilot): the failed-start count, the settings backup file, the GPS orbit data
and the video encoder.

tick() is called once a round of manager's loop. It reads a few files now and then, and never raises.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import cloud_settings, features, gps_aid, safe_start
from openpilot.whiskers.video_restart import VideoRestart

BACKUP_EVERY = 10  # seconds. A change is in the file at most this much later, however many there were
AID_EVERY = 60


class Upkeep:
  def __init__(self, params: Params, now=time.monotonic, spawn=subprocess.Popen):
    self.params, self.now, self.spawn = params, now, spawn
    self.watch = safe_start.Watch(params, now)
    self.video = VideoRestart()
    self.backup_due = self.aid_due = now() + BACKUP_EVERY
    self.written: bytes | None = None
    self.fetch: subprocess.Popen | None = None

  def tick(self, started: bool, processes) -> None:
    """Before this round's processes are started."""
    self.watch.step(started, processes)
    try:
      self.video.step(started, processes)
    except Exception:
      cloudlog.exception("couldn't look after the video encoder")
    now = self.now()
    try:
      if now >= self.backup_due:
        self.backup_due = now + BACKUP_EVERY
        self.back_up()
    except Exception:
      cloudlog.exception("couldn't back up the settings")
    try:
      if self.fetch is not None and self.fetch.poll() is not None:
        self.fetch = None
      if now >= self.aid_due and self.fetch is None:
        self.aid_due = now + AID_EVERY
        if gps_aid.wanted(self.params, started):
          # a process of its own, for a few seconds: a download may not hold up manager
          self.fetch = self.spawn([sys.executable, "-m", "openpilot.whiskers.gps_aid", "fetch"])
    except Exception:
      cloudlog.exception("couldn't start the download of GPS data")

  def back_up(self) -> None:
    if not features.on(self.params, "WhiskersSettingsBackup"):
      return
    path = cloud_settings.backup_file()
    data = cloud_settings.encode(cloud_settings.backup(self.params, private=True))
    if self.written is None:
      self.written = path.read_bytes() if path.is_file() else b""
    if data != self.written:
      cloud_settings.write_durably(path, data)
      self.written = data

  def stopping(self) -> None:
    self.watch.stopping()

  def mind_hangups(self) -> None:
    """`systemctl stop comma`, which device.py uses too, closes the terminal that manager runs in: a stop that was asked for, not a failure."""
    manager = os.getpid()

    def hangup(signum, frame) -> None:
      if os.getpid() == manager:
        self.stopping()
      signal.signal(signum, signal.SIG_DFL)
      os.kill(os.getpid(), signum)
    try:
      signal.signal(signal.SIGHUP, hangup)
      # the processes that manager starts simply end by it, as they always did
      os.register_at_fork(after_in_child=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL))
    except (ValueError, OSError):  # not in the main thread
      cloudlog.exception("can't mind hangups")
