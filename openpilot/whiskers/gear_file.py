"""The gear, in a small file in memory, for drive_guard.py, which may not subscribe to carState itself (WhiskersPilot). researchd writes it."""
from __future__ import annotations

import json
import os
import time

from openpilot.common.hardware import PC

PATH = "/dev/shm/whiskers_gear"
EVERY = 0.5  # s between writes while nothing changes
MOVING = 0.3  # m/s


class GearFile:
  def __init__(self, path: str = PATH, clock=time.monotonic):
    self.path, self.clock = path, clock
    self.said: tuple[str, bool] | None = None
    self.at = 0.0

  def update(self, car_states: list) -> None:
    """car_states: the carState messages since the last time, oldest first."""
    if not car_states or (PC and self.path == PATH):
      return
    msg = car_states[-1]
    state = msg.carState
    known = msg.valid and state.canValid
    said = (str(state.gearShifter) if known else "unknown", bool(known and (abs(state.vEgo) > MOVING or not state.standstill)))
    now = self.clock()
    if said == self.said and now - self.at < EVERY:
      return
    try:
      with open(self.path + ".new", "w") as f:
        json.dump({"t": now, "gear": said[0], "moving": said[1]}, f)
      os.replace(self.path + ".new", self.path)
      self.said, self.at = said, now
    except OSError:
      pass  # the guard then doesn't know, and decides what is safe
