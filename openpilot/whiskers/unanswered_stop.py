"""Brings the car to a stop when nobody answers a take-over alert (WhiskersPilot).

selfdrived decides when (attention.py) and says so in whiskersAttention. This class, one of plannerd's slowdowns, only brakes: gently, in the lane
openpilot is steering, and then keeps the car standing. Without a current message that says to stop, it asks for nothing.
"""
from __future__ import annotations

STOP_ACCEL = -1.2    # m/s^2
JERK = 0.8           # m/s^3, how fast the braking comes in
STANDING = 0.3       # m/s; below this the car is held


class UnansweredStop:
  hold = False

  def __init__(self, CP, dt: float):
    self.dt = dt
    self.accel: float | None = None

  def reset(self) -> None:
    self.accel, self.hold = None, False

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    state = str(sm['whiskersAttention'].state) if sm.alive['whiskersAttention'] and sm.valid['whiskersAttention'] else "fine"
    if state not in ("stopping", "stopped") or sm['carState'].gasPressed:  # never with the driver on the gas
      self.reset()
      return None
    if self.accel is None:
      self.accel = min(max(float(planned), STOP_ACCEL), 0.0)
    self.accel = max(self.accel - JERK * self.dt, STOP_ACCEL)
    self.hold = state == "stopped" or v_ego < STANDING
    return self.accel

  def fill(self, wish) -> None:
    wish.active = self.accel is not None
    if self.accel is not None:
      wish.accel, wish.why = self.accel, "nobody answered"
