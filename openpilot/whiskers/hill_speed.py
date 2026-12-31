"""Holds the speed where the slope of the road changes (WhiskersPilot).

This car finds the gas for a slope by itself, but about 1.2 s late: until then it is slower than asked as a rise begins, and faster as it ends. On hilly
roads it was more than 0.25 m/s^2 off for 10 to 20 % of the time, and on 0x3a, 2026-12-31, it stayed 2 to 4 mph under the set speed there. Twelve drives
agree: what is missing is 1.2 s times the change of the slope per second, and on a steady slope next to nothing. So that much is added while the slope
changes, and nothing after it. It never takes away from firm braking, and does nothing at walking pace.
"""
from __future__ import annotations

import math

from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY

NOISE = 0.15           # s, the measured slope is smoothed over this
CAR = 1.2              # s that the car takes to find the gas for a slope
EARLY = 0.3            # s that it is given ahead, since the engine answers late, too
SHARE = 0.8            # of what the measurements say, so that it can't be too much
SMALL = 0.03           # m/s^2 less than that: on flat roads there is nothing to gain, only bumps to follow
MOST = 0.5             # m/s^2
JERK = 1.0             # m/s^3
SPEEDS = (4.0, 8.0)    # m/s, from nothing to all of it
BRAKES = (-1.0, -0.4)  # m/s^2 asked for: braking is made weaker by nothing at the first, by all of it at the second
GAS = 1.5              # m/s^2, it asks for no more than this


def _share(x: float, low: float, high: float) -> float:
  return min(max((x - low) / (high - low), 0.0), 1.0)


class HillSpeed:
  def __init__(self, dt: float):
    self.dt = dt
    self.slope: float | None = None  # m/s^2 along the road, uphill is positive
    self.car = 0.0                   # what the car has found the gas for
    self.extra = 0.0

  def update(self, v_ego: float, wanted: float, active: bool, pitch: float) -> float:
    """What to ask the car for. pitch: rad, uphill is positive, exactly 0 as long as it isn't known. Every frame, also while the driver has the pedals"""
    if pitch == 0.0 or not math.isfinite(pitch):
      self.slope, self.extra = None, 0.0
      return wanted
    now = ACCELERATION_DUE_TO_GRAVITY * math.sin(pitch)
    if self.slope is None:
      self.slope = self.car = now
    before = self.slope
    self.slope += (now - self.slope) * self.dt / (NOISE + self.dt)
    self.car += (self.slope - self.car) * self.dt / (CAR + self.dt)
    if not active:
      self.extra = 0.0
      return wanted

    missing = SHARE * (self.slope - self.car + EARLY * (self.slope - before) / self.dt) * _share(v_ego, *SPEEDS)
    missing = math.copysign(min(max(abs(missing) - SMALL, 0.0), MOST), missing)
    self.extra += min(max(missing - self.extra, -JERK * self.dt), JERK * self.dt)
    self.extra = min(self.extra, MOST * _share(wanted, *BRAKES))  # at once, not with JERK: braking doesn't wait
    return max(wanted, min(wanted + self.extra, GAS)) if self.extra > 0.0 else wanted + self.extra
