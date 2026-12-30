"""No "Steer Left to Start Lane Change Once Safe" right after a lane change (WhiskersPilot).

The driving model is done with a lane change a moment before the driver switches the turn signal off, and with the signal on, openpilot asks for the next
lane change at once. In four drives of 2026-12-30 that came after 18 of 42 lane changes, from a flash up to 5 s, and only one of them was followed by
another one. So the text waits a little. Nothing else does: whoever steers for a second lane change gets it, and a car in the blind spot is still said.
"""
from __future__ import annotations

from openpilot.cereal import log

WAIT_SECONDS = 5.0

State = log.LaneChangeState


class LaneChangePrompt:
  def __init__(self):
    self.changed_at = -WAIT_SECONDS
    self.direction = log.LaneChangeDirection.none
    self.signal_on = False

  def hidden(self, now: float, state, direction) -> bool:
    """Once a frame. Whether the text asking to steer is left out, because the signal is still the last lane change's"""
    if state in (State.laneChangeStarting, State.laneChangeFinishing):
      self.changed_at, self.direction, self.signal_on = now, direction, True
    elif state != State.preLaneChange or direction != self.direction:
      self.signal_on = False  # off in between: the driver asks for another one
    return self.signal_on and now - self.changed_at < WAIT_SECONDS
