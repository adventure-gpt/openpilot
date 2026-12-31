"""The set speed as the car's own speedometer shows it (WhiskersPilot): WhiskersDashSpeed, on by default, read when the drive starts.

The speedometer shows more than the wheels measure, as in most cars: 1.4 mph more at 70 mph on the Sonata, and by GPS it still is 0.8 too much. The set speed
was held by the wheels. So on a free highway, set to 70 to 80, the dash and the driving screen showed 1 mph more than that half of the time and 2 more
for nearly all the rest (four drives, 6 minutes of holding the speed).

* How much more the speedometer shows is learned while driving, on or off, from the average: it only shows whole numbers.
* The speed to hold becomes that much lower. The number on the screen stays the one that the driver has set.
* It can only make the car slower, by MOST at most. A speedometer that shows too little changes nothing.
"""
from __future__ import annotations

import math

from openpilot.common.constants import CV

LEARN_FROM = 13.0   # m/s. Below it one whole number more or less is too large a share
STEADY = 0.6        # m/s^2, the speedometer lags behind while the speed changes
FORGET = 60.0       # s that the average goes back...
DOUBT = 8.0         # ...and as much as this many seconds without any difference, when the drive starts. So it comes gently
MOST = 0.05         # a speedometer may show more than this in some countries, but a wrong number isn't believed that far
NONSENSE = 0.12     # farther apart than this, one of the two is wrong


class DashSpeed:
  def __init__(self, on: bool, metric: bool, dt: float):
    self.on, self.dt = on, dt
    self.unit = CV.KPH_TO_MS if metric else CV.MPH_TO_MS
    self.more, self.seconds = 0.0, DOUBT  # the share that the speedometer shows more

  def update(self, CS, v_cruise: float) -> float:
    """The speed to hold, m/s, for the set one"""
    v, shown = CS.vEgo, CS.vEgoCluster
    if v > LEARN_FROM and abs(CS.aEgo) < STEADY and math.isfinite(shown) and abs(shown / v - 1.0) < NONSENSE:
      self.seconds = min(self.seconds + self.dt, FORGET)
      self.more += (shown / v - 1.0 - self.more) * self.dt / self.seconds
    if not self.on or v_cruise <= 0.0:
      return v_cruise
    share = min(max(self.more, 0.0), MOST)
    if share == 0.0:
      return v_cruise
    # 70 mph on the screen are 112 km/h or 69.6 mph inside, because a press is 1.6 km/h: what is shown counts, but it never gets faster by that
    return min(round(v_cruise / self.unit) * self.unit / (1.0 + share), v_cruise)
