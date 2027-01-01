"""Slows down a little before tight bends that the steering can't hold at the car's speed (WhiskersPilot): WhiskersBendSpeed.

One of the sources in slowdowns.py. The Sonata's steering runs out at 2.0 to 2.2 m/s^2 sideways. The driving model takes bends of 40 to 110 m for much wider
ones until it is nearly in them: on five drives it had a third of the map's bend 50 m before 11 of 29, and half of it 20 m before 15. The map was about right
with 29 of 41, 100 m ahead. So on 2026-12-29 the car went into such bends with 32 to 34 mph, ran out of steering, ran wide, braked in the bend and lost up to
15 mph there. The driver's only three shakes of the wheel came seconds after three of them.

* Only for a bend that is on the map and begins to show in the model's path. The more of it is there, the more it may brake.
* Down to what the steering holds there and no further, early and evenly, so that nothing has to be braked in the bend. From its tightest place on the driving
  model decides again, without a leap.
* It can only make the plan slower, never by more than HARDEST.
* A road that is tilted to the outside takes its part of what the steering holds. In 16 places above 28 mph, on five drives, where it gave all it has, it held
  1.8 to 2.9 m/s^2, and 2.0 to 2.3 on all of them once the bank was taken out. One left bend of 90 m with 0.4 to 0.6 m/s^2 of that was driven on two drives with
  32 and 33 mph, without a slowdown, and the steering was at its limit both times. Seconds after one of them the driver shook the wheel. How the road is tilted
  before a bend was a fair sign of how it is in it. One that is tilted to the inside makes nothing faster here: that is known too late.
* Once the car is in the bend the model's path counts, not the map's radius: there the model has it about right. The map had 58 m for a bend
  of 84 to 110 m, and the car was braked with 1.1 m/s^2 in the middle of it for 25 mph.
* And where the model has less of a bend there than the map, a little too fast is worth a little braking: 3 mph too fast in one of 100 m took 1.1 m/s^2 as
  well, and the driver pressed the gas. Where it has as much or more the car needs all of it: in one of 49 m, 56 on the map, the steering was at its limit.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers.steering_torque import TorqueLimit

PARAM = "WhiskersBendSpeed"
SERVICE = 'whiskersMapInfo'

HOLDS = 2.0              # m/s^2 sideways on a flat road, with the usual torque. More of it holds as much more
# ...and this much more in a wider bend, by its radius in m. On 37 bends of seven drives full torque held 1.95 in the median below 70 m and 2.48 above it. Below
# it 14 of 23 need more than there is at today's speed already, above it 1 of 14, and 2 with this. With 2.4 in all it would be 6 of them
WIDER = ((65.0, 80.0), (0.0, 0.17))
MOST_BANK = 0.45         # m/s^2 that a road tilted to the outside may take off that: 2.6 degrees
BANK_OVER = 1.0          # s. The measured bank goes up and down by 0.2 within 20 m, and the brake shouldn't
RADIUS = (40.0, 110.0)   # m. The map is wrong too often about tighter ones, and wider ones need no help
LEAST_HEADING = 20.0     # degrees
SEEN_NEAR = 8.0          # m either side of the map's bend
AGREES = (0.3, 0.6)      # of the map's bend that the model has in its path: from a hint to enough
HARDEST = (0.6, 1.1)     # m/s^2 for that
FAR = 65.0               # m before the bend. What the model shows farther ahead says nothing yet
TIGHTEST = (0.35, 25.0)  # of the bend's length, and m at most, from its start: by then the car should be that slow
IN_BEND = 8.0            # m into the bend, until there the model's radius takes over from the map's. Not before it: there the model often has half of it...
MORE = 1.2               # ...with this much more bend than the model has, as it still has a little less than is driven...
WIDEST = 0.5             # ...and never less than this share of the map's
OVER = ((1.05, 1.2), (0.5, 1.1))  # m/s^2 at most in the bend, by the speed as a share of what it allows...
LESS = (0.85, 1.0)       # ...while the model has only this share of the map's bend: all of that, and nothing
SLOWEST = 7.0            # m/s
MIN_OVER = 1.0           # m/s too fast is no reason to brake
START = 0.35             # m/s^2, begin when slowing down in time takes this much
OUT = 1.0                # m/s^2 at most out of the bend...
AFTER = 2.5              # ...for so many seconds
JERK = (1.0, 1.5)        # m/s^3, on and off
STALE_SECONDS = 3.0      # mapinfod sends once a second
SAME_BEND = 40.0         # m


@dataclass
class Bend:
  start: float           # on the odometer
  end: float
  radius: float
  side: int              # 1 to the right
  begun: bool = False


class BendSpeed:
  hold = False

  def __init__(self, CP, dt: float):
    self.dt = dt
    self.torque = TorqueLimit(CP).at(0.0)
    self.reset()

  def reset(self) -> None:
    self.bends: list[Bend] = []
    self.active: Bend | None = None
    self.accel: float | None = None
    self.odometer = 0.0
    self.age = self.left = math.inf
    self.bank: float | None = None  # m/s^2 to the right
    self.why = ""

  def _read(self, info, valid: bool) -> None:
    old, self.bends = self.bends, []
    for c in info.curves if valid else ():
      if not all(map(math.isfinite, (c.start, c.end, c.radius, c.heading))) or not RADIUS[0] <= c.radius <= RADIUS[1]:
        continue
      if abs(c.heading) < LEAST_HEADING or c.end <= max(c.start, 0.0) or c.start > FAR:
        continue
      bend = Bend(self.odometer + c.start, self.odometer + c.end, c.radius, 1 if c.heading > 0 else -1)
      bend.begun = any(b.begun and abs(b.start - bend.start) < SAME_BEND for b in old)
      self.bends.append(bend)

  def _share(self, model, bend: Bend) -> float:
    """How much of the map's bend the model has in its path"""
    x, speed, rate = model.position.x, model.velocity.x, model.orientationRate.z
    if not len(x) == len(speed) == len(rate) == len(ModelConstants.T_IDXS):
      return 0.0
    near, far = bend.start - self.odometer - SEEN_NEAR, bend.end - self.odometer + SEEN_NEAR
    return max((bend.side * r / max(v, 3.0) for at, v, r in zip(x, speed, rate, strict=True) if near < at < far), default=0.0) * bend.radius

  def _radius(self, bend: Bend, share: float) -> float:
    """m, the map's until the car is there, then what the model has in its path. Never tighter than the map's"""
    near = float(np.interp(self.odometer - bend.start, (0.0, IN_BEND), (0.0, 1.0)))
    return bend.radius / (1.0 + near * (float(np.clip(MORE * share, WIDEST, 1.0)) - 1.0))

  def _tilt(self, sm) -> None:
    roll = sm['vehicleParameters'].roll if sm.valid['vehicleParameters'] else 0.0
    bank = roll * ACCELERATION_DUE_TO_GRAVITY if math.isfinite(roll) else 0.0
    self.bank = bank if self.bank is None else self.bank + (bank - self.bank) * self.dt / BANK_OVER

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    self.odometer += max(v_ego, 0.0) * self.dt
    self.age += self.dt
    if sm.updated[SERVICE]:
      self.age = 0.0
      self._read(sm[SERVICE], sm.valid[SERVICE])
    if self.age > STALE_SECONDS or not sm.valid['modelV2']:
      self.bends = []
    self._tilt(sm)

    wanted, self.active = None, None
    for bend in self.bends:
      ahead = bend.start + min(TIGHTEST[0] * (bend.end - bend.start), TIGHTEST[1]) - self.odometer
      if ahead <= 0 or bend.start - self.odometer > FAR:
        continue
      share = self._share(sm['modelV2'], bend)
      radius = self._radius(bend, share)
      holds = (HOLDS + float(np.interp(radius, *WIDER))) * self.torque - min(max(-bend.side * self.bank, 0.0), MOST_BANK)
      speed = max(math.sqrt(holds * radius), SLOWEST)
      need = (v_ego ** 2 - speed ** 2) / (2 * max(ahead, v_ego / 2, 5.0))
      if not bend.begun and share >= AGREES[0] and v_ego > speed + MIN_OVER and need >= START:
        bend.begun, self.why = True, f"{round(bend.radius)} m bend in {round(bend.start - self.odometer)} m"
      elif bend.begun and share < AGREES[0] / 2:
        bend.begun = False  # the road doesn't go there after all
      if not bend.begun:
        continue
      most = float(np.interp(share, AGREES, HARDEST))
      if bend.start < self.odometer:
        most = float(np.interp(share, LESS, (min(most, float(np.interp(v_ego / speed, *OVER))), most)))
      want = -min(need, most) if need > 0 else min((speed - v_ego) * 0.6, OUT)
      if wanted is None or want < wanted:
        wanted, self.active, self.speed = want, bend, speed
    self.left = 0.0 if self.active is not None else self.left + self.dt

    if wanted is None and self.left < AFTER and planned > OUT:
      wanted = OUT  # out of the bend without a leap
    if wanted is None:
      if self.accel is None:
        return None
      self.accel += JERK[1] * self.dt
      if self.accel >= planned:
        self.accel = None
      return self.accel
    if self.accel is None:
      self.accel = min(planned, max(a_ego, 0.0))
    lowest = min(self.accel, max(planned, wanted)) - JERK[0] * self.dt
    self.accel = float(np.clip(wanted, lowest, self.accel + JERK[1] * self.dt))
    return self.accel

  def fill(self, wish) -> None:
    wish.active, wish.why, wish.accel = self.active is not None, self.why, self.accel if self.accel is not None else 0.0
    if self.active is not None:
      wish.speed, wish.distance = self.speed, max(self.active.start - self.odometer, 0.0)
