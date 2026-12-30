"""Smoother last meters of a stop, and a gentler start behind a car (WhiskersPilot). Setting WhiskersSmoothStops, on by default.

It changes only the acceleration that openpilot asks of the car (controlsd, after LongControl), and only in three places:

- Below V_SOFT, while braking: the braking is let off toward SOFT as the car comes to a stop, so the body doesn't nod at the last moment.
- Braking builds no faster than BUILD while the car is below V_SOFT, so letting off isn't followed by a second lurch.
- Starting off: the push builds no faster than START_JERK. This never brakes less, only accelerates later.

Letting off the brake lengthens the stop. What that costs is counted while it happens, and at MAX_EXTRA meters the request is passed through
unchanged for the rest of the stop. It is also passed through, at once, whenever the plan or the request is HARD or more, the forward collision
warning is up, the car ahead is close, or nothing is known about the car ahead. Measured on public Sonata drives (tools/whiskers/simcar_fit.py on
branch whiskerspilot-simcar), openpilot's stops on this car end at a median of 0.6 m/s^2, 0.8 in one of ten.

Written for this fork. Never tried in a car. See docs/whiskerspilot/SMOOTH-STOPS.md.
"""
from __future__ import annotations

import numpy as np

from openpilot.common.realtime import DT_CTRL

V_SOFT = 2.0            # m/s, below this the last part of a stop begins
CAP_BP = [0.0, 0.5, V_SOFT]
CAP_V = [0.4, 0.5, 2.0]  # m/s^2 of braking allowed at these speeds
STOPPED = 0.05          # m/s
MOVING = 3.0            # m/s, above this the stop is over and the next one starts from nothing
HARD = 2.0              # m/s^2 of braking from which on nothing is changed
BUILD = 2.0             # m/s^3, braking builds no faster than this below V_SOFT, and no faster than HOLD_BUILD once standing
HOLD_BUILD = 1.5        # m/s^3
RELEASE_BACK = 3.0      # m/s^3 to get back to the request once the softening has to end
START_JERK = 1.5        # m/s^3, unless the driving mode's setting for pulling off says otherwise (driving_mode.py)
START_SPEED = 5.0       # m/s
MAX_EXTRA = 0.25        # m that the softening may add to the stop, by its own count
MAX_SOFT_TIME = 3.0     # s of softening in one stop
CLOSE = 3.5             # m to the car ahead
CLOSE_BRAKING = 1.5     # m/s^2 that it takes to stay that far away. It was 3 s to contact, and so every stop behind a car ended with full braking


def lead_is_close(distance: float, closing: float) -> bool:
  """closing: m/s by which the gap shrinks"""
  return distance < CLOSE or (closing > 0.0 and closing ** 2 > 2 * CLOSE_BRAKING * (distance - CLOSE))


class SmoothStops:
  def __init__(self, dt: float = DT_CTRL):
    self.dt = dt
    self.reset()

  def reset(self) -> None:
    self.out: float | None = None  # the last request; None: nothing to be smooth against yet
    self.extra_speed = self.extra = self.soft_time = 0.0  # what the softening has cost, m/s and m
    self.off = False    # for the rest of this stop
    self.held = False   # it has come to a stop

  def _new_stop(self) -> None:
    self.extra_speed = self.extra = self.soft_time = 0.0
    self.off = self.held = False

  def _softened(self, v_ego: float, wanted: float, last: float) -> float:
    """The braking to ask for in the last meters, never more braking than wanted and never more than the budget allows"""
    if self.off:
      return max(wanted, last - RELEASE_BACK * self.dt)
    out = max(wanted, -float(np.interp(v_ego, CAP_BP, CAP_V)), last - BUILD * self.dt)
    self.extra_speed += (out - wanted) * self.dt
    self.extra += self.extra_speed * self.dt
    self.soft_time += self.dt * (out > wanted)
    # what is owed already, plus what the extra speed still adds until the car stands
    if self.extra + self.extra_speed * v_ego / max(-wanted, 0.3) >= MAX_EXTRA or self.soft_time >= MAX_SOFT_TIME:
      self.off = True
    return out

  def update(self, v_ego: float, wanted: float, planned: float, fcw: bool, close: bool, start_jerk: float = START_JERK) -> float:
    """wanted: LongControl's acceleration. planned: the plan's. close: the car ahead is close, or isn't known."""
    if v_ego > MOVING:
      self._new_stop()
    elif v_ego < STOPPED:
      self.held = True
    elif v_ego > 1.0:
      self.held = False

    last = wanted if self.out is None else self.out
    emergency = fcw or close or min(wanted, planned) < -HARD
    if emergency:
      self.off = True

    if wanted > 0.0 and v_ego < START_SPEED:
      out = min(wanted, max(last, 0.0) + start_jerk * self.dt)
    elif emergency or wanted >= 0.0 or v_ego >= V_SOFT:
      out = wanted
    elif self.held:
      # standing: the brakes may build to what holds the car. Rolling is not held, so nothing is taken away then
      out = max(wanted, last - HOLD_BUILD * self.dt) if v_ego < STOPPED else wanted
    else:
      out = self._softened(v_ego, wanted, last)
    self.out = out
    return out
