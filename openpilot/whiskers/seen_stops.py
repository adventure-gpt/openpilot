"""Stops for stop signs and red lights (WhiskersPilot). One of the sources in slowdowns.py; what there is to stop for comes from signsd.

  0  off
  1  for what the map has: its stop signs, seen by the camera or not, and its lights while the camera sees them red
  2  also for signs and red lights that only the camera sees

* It only ever makes the plan slower, by at most HARDEST, or ALONE with nothing but the camera or nothing but the map to go by. More than that is
  the driving model's and the driver's business: a stop that would take more when it is first known isn't begun. Stop Ahead Warning speaks up instead.
* The driver's gas pedal ends it, also while the car stands, and the same sign or light doesn't stop the car again.
* A light that turns green, or a sign that turns out not to be there, lets go of the brakes within half a second.
* Once the car stands, it is held until the driver presses the gas.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from openpilot.common.params import Params
from openpilot.whiskers import features

START = 0.9          # m/s^2, begin when stopping in time takes this much...
START_ALONE = 0.8    # ...a little earlier when only one of the two says so, because it may ask for less
HARDEST = 2.2
ALONE = 1.7
TOO_LATE = 1.3       # times the hardest: a stop that takes more when it is first known isn't begun
JERK_ON, JERK_OFF = 1.5, 2.0  # m/s^3
SLOW_SPEED = 4.5     # m/s, about 10 mph, past a sign of the map's that the camera doesn't see
AGREED = 0.25        # s that a reason has to last, and...
GONE = 0.45          # ...how long it may be gone
STALE = 1.0          # s without a message
FAST = 27.0          # m/s, 60 mph. From this speed on only for what both know
STANDING = 0.3       # m/s
PASSED = -4.0        # m
AT_LINE = 8.0        # m, a car that stands this close to the line stands because of it
LAST = 0.7           # m/s^2, at least, once the line is here


@dataclass
class Reason:
  id: int
  place: float = 0.0       # on the odometer
  target: float = 0.0      # m/s to be reached there
  hardest: float = HARDEST
  start: float = START
  both: bool = True
  known: float = 0.0       # s in a row
  gone: float = 0.0
  begun: bool = False
  late: bool = False
  listed: bool = False


class SeenStops:
  def __init__(self, CP, dt: float, params: Params | None = None):
    self.dt = dt
    self.level = int(features.value(params if params is not None else Params(), "WhiskersSeenStops"))
    self.odometer = 0.0
    self.age = math.inf
    self.reasons: dict[int, Reason] = {}
    self.dismissed: set[int] = set()   # the driver drove on
    self.accel: float | None = None
    self.active: Reason | None = None
    self.hold = False
    self.why = ""

  def reset(self) -> None:
    """The driver has the speed: with the gas pedal, or because WhiskersPilot is off."""
    if self.active is not None:
      self.dismissed.add(self.active.id)
      self.why = "the driver drives on"
    self.reasons, self.active, self.accel, self.hold = {}, None, None, False
    self.age = math.inf

  def _allowed(self, stop) -> bool:
    if str(stop.action) == "nothing" or stop.id in self.dismissed or not math.isfinite(stop.distance):
      return False
    return stop.distance >= PASSED and (stop.onMap or self.level >= 2)

  def _read(self, message) -> None:
    for reason in self.reasons.values():
      reason.listed = False
    for stop in sorted(filter(self._allowed, message.stops), key=lambda s: s.distance):
      reason = self.reasons.setdefault(stop.id, Reason(stop.id))
      if reason.listed:  # one junction can be told twice, as by the map's point and the camera's. The nearest one ahead was the right one each time
        continue
      reason.both = stop.camera and stop.onMap
      reason.place = self.odometer + stop.distance
      reason.target = SLOW_SPEED if str(stop.action) == "slow" else 0.0
      reason.hardest, reason.start = (HARDEST, START) if reason.both else (ALONE, START_ALONE)
      reason.listed = True
      self.why = f"{stop.kind}: {stop.why}" if reason is self.active else self.why

  @staticmethod
  def _need(reason: Reason, v: float, ahead: float) -> float:
    return max(v ** 2 - reason.target ** 2, 0.0) / (2 * max(ahead, 0.5))

  def _follow(self, v: float) -> None:
    for reason in list(self.reasons.values()):
      ahead = reason.place - self.odometer
      if reason.listed:
        reason.known, reason.gone = reason.known + self.dt, 0.0
      else:
        reason.gone += self.dt
      if reason.gone > GONE or ahead < PASSED:
        del self.reasons[reason.id]
        continue
      if reason.begun or reason.late or reason.known < AGREED or (v > FAST and not reason.both):
        continue
      need = self._need(reason, v, ahead)
      if need >= reason.start and v > reason.target + 0.5:
        reason.late = need > TOO_LATE * reason.hardest
        reason.begun = not reason.late

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    v = max(v_ego, 0.0)
    self.odometer += v * self.dt
    self.age += self.dt
    if sm.updated['whiskersRoadSigns'] and sm.valid['whiskersRoadSigns']:
      self.age = 0.0
      self._read(sm['whiskersRoadSigns'])
    if self.age > STALE:
      for reason in self.reasons.values():
        reason.listed = False
    if self.hold:  # until the gas pedal, which comes as reset()
      self.accel = -LAST
      return min(self.accel, planned)
    self._follow(v)

    begun = [r for r in self.reasons.values() if r.begun]
    before, self.active = self.active, min(begun, key=lambda r: r.place, default=None)
    if self.active is None:
      if self.accel is None:
        return None
      if before is not None:
        self.why = "no reason to stop anymore"
      self.accel += JERK_OFF * self.dt
      if self.accel >= planned:
        self.accel = None
      return self.accel

    ahead = self.active.place - self.odometer
    if self.active.target == 0.0 and v < STANDING and ahead < AT_LINE:
      self.hold = True
    need = self._need(self.active, v, ahead)
    if self.active.target == 0.0 and ahead < 1.0:
      need = max(need, LAST)
    elif v < self.active.target:
      need = 0.0
    wanted = -min(need, self.active.hardest)
    if self.accel is None:
      self.accel = min(planned, max(a_ego, -0.5))
    step_on, step_off = JERK_ON * self.dt, JERK_OFF * self.dt
    self.accel = float(np.clip(wanted, min(self.accel, max(planned, wanted)) - step_on, self.accel + step_off))
    return self.accel

  def fill(self, wish) -> None:
    wish.active = self.active is not None
    wish.why = self.why
    wish.accel = self.accel if self.accel is not None else 0.0
    if self.active is not None:
      wish.speed, wish.distance = self.active.target, self.active.place - self.odometer
