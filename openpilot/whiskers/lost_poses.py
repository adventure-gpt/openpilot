"""One lost picture is a hiccup, not a fault (WhiskersPilot).

When modeld loses a picture, it marks the next pose of the camera as not valid. calibrationd and locationd said at once that they were not valid either,
and so did everything after them, for up to a quarter of a second. That is "TAKE CONTROL IMMEDIATELY", for 50 ms without a pose: on 2026-12-30 it came up
at a standstill, the only picture lost in 45 minutes. For the model itself openpilot allows 1% of lost pictures (modeldLagging).

So one pose may be bad, if the one before it was good. Two in a row are a fault, as before, and so is anything else that isn't valid. locationd skips a bad
pose, and goes on with the gyroscope and the accelerometer. calibrationd averages it in with the others, as upstream does.

This does not see a long gap: however many pictures are lost in a row, only the first pose after them is bad. That is for modeldLagging, from three on,
and for selfdrived's check that the model is alive. Whoever loosens the 1% there has to think of this here.
"""
from __future__ import annotations

POSE = 'cameraOdometry'
FAULT = 2  # bad poses in a row


class LostPoses:
  def __init__(self):
    self.bad = FAULT  # none was good so far

  def update(self, sm) -> None:
    """Whenever there may be a new pose."""
    if sm.updated[POSE]:
      self.bad = 0 if sm.valid[POSE] else self.bad + 1

  def all_valid(self, sm) -> bool:
    return self.bad < FAULT and all(valid for service, valid in sm.valid.items() if service != POSE)
