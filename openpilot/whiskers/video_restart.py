"""Starts encoderd again when it ended during a drive (WhiskersPilot).

manager starts each process once: one that ends stays ended until the car is switched off. encoderd ends itself when the encoder hardware hangs
(V4LEncoder::nothing_came), and the kernel resets the hardware then. Only the recording depends on it.
"""
from __future__ import annotations

from openpilot.common.swaglog import cloudlog

MOST = 3  # restarts in one drive. If that doesn't help, nothing will, and each one loads the encoder's firmware again


class VideoRestart:
  def __init__(self):
    self.restarts = 0

  def step(self, started: bool, processes) -> None:
    """In manager's loop, before this round's processes are started. It never waits: that would hold up managerState, and with it the driving."""
    if not started:
      self.restarts = 0
      return
    encoderd = next((p for p in processes if p.name == "encoderd"), None)
    if encoderd is None or encoderd.proc is None or encoderd.shutting_down or encoderd.proc.exitcode is None:
      return  # an exit code is there only when the kernel has let go of the hardware, too
    if self.restarts < MOST:
      self.restarts += 1
      cloudlog.event("video encoder restarted", error=True, exitcode=encoderd.proc.exitcode, restarts=self.restarts)
      encoderd.stop()  # it has ended: this only forgets it, so that it is started
