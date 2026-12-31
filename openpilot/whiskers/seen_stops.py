"""Stops for stop signs and red lights (WhiskersPilot). One of the sources in slowdowns.py; what there is to stop for comes from signsd.

  0  off
  1  for what the map has: its stop signs, seen by the camera or not, and its lights while the camera sees them red
  2  also for signs and red lights that only the camera sees

* It only ever makes the plan slower, by at most HARDEST, or ALONE with nothing but the map to go by. More than that is the driving model's and the
  driver's business: a stop that would take more isn't begun, or only if it is nearly enough and map and camera agree, or it is a red light.
  The last meters before a red light may take HARDEST_LIGHT. Stop Ahead Warning speaks up
  then, also while the car brakes as hard as it may here and that isn't enough.
* A stop that approach.py is making, or will make, is left to it: it brakes later and evenly, as the driver does. This one only begins there when that
  isn't enough, or at once when approach.py doesn't mean to stop there anymore.
* The driver's gas pedal ends it, also while the car stands, and the same sign or light doesn't stop the car again.
* A light that turns green lets go of the brakes within half a second, and so does a sign that turns out not to be there. One look that can't tell
  the color doesn't, and once the car is about to stand at the line only green does.
* Once the car stands, it is held until the driver presses the gas. Not in a queue, behind a car that stands before the line: that one goes first. At
  a light that has turned green ours goes on with it, and at a stop sign it moves up to the line. If the light is still red then, it is held.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from openpilot.common.params import Params
from openpilot.whiskers import features

START = 0.9          # m/s^2, begin when stopping in time takes this much...
START_ALONE = 0.8    # ...a little earlier when only one of the two says so, because it may ask for less
START_PLANNED = 2.05  # ...and where approach.py makes the stop: that takes up to 1.8 on the way when all is well
SAME_STOP = (12.0, 0.35)  # m between its place and this one's, or this share of the way there: from 110 m the camera had a sign 20 m too near
HARDEST = 2.2
ALONE = 1.7
TOO_LATE = 1.1       # times the hardest: a stop that takes more isn't begun...
TOO_LATE_BOTH = 1.5  # ...or this, if map and camera agree, or for a red light: from afar the place is often told too near, and crossing slower is better
HARDEST_LIGHT = 3.4  # m/s^2, for a red light that the camera sees, when it is...
LIGHT_NEAR = (40.0, 60.0)  # ...m away: by then its distance is known, and running it is worse than firm brakes
DELAY = 1.0          # ...counting the s at full speed that are lost until the car brakes as hard as it may: half of the ramp, and the car's own delay
JERK_ON, JERK_OFF = 1.5, 2.0  # m/s^3
JERK_ON_RED = 3.0    # before a red light that takes more than HARDEST: with less, a late stop ends in the middle of the junction
SLOW_SPEED = 4.5     # m/s, about 10 mph, past a sign of the map's that the camera doesn't see
AGREED = 0.25        # s that a reason has to last, and...
GONE = 0.45          # ...how long it may be gone
STALE = 1.0          # s without a message
FAST = 27.0          # m/s, 60 mph. From this speed on only for what both know
STANDING = 0.3       # m/s
PASSED = -4.0        # m
CRAWL = 3.0          # m/s. A car that slow at the line, or a little past where it is told to be by now, comes to a stand, and...
AT_IT = 2.0          # m before it, from there on. Only a light that isn't red anymore or the driver ends that, not a place that isn't told anymore
AT_LINE = 8.0        # m, a car that stands this close to the line stands because of it
LAST = 0.7           # m/s^2, at least, once the line is here
UNSURE = 0.15        # share of the way to a light that may be missing: from afar its distance comes from its size, and housings differ by 20 %. Counted...
UNSURE_FROM = (1.0, 1.5)  # ...m/s^2, where the stop already takes that much, so that there is something left when the line turns out to be nearer
QUEUE = 6.0          # m past the line, as told, that a standing car ahead still counts as one before it: the place is often told that much too near
QUEUE_STANDS = 1.0   # m/s, slower than that it stands
QUEUE_GONE = 3.0     # s after that car has gone: a light that is still red by then holds ours. It is seen to turn green a little later than the car goes
MOVE_UP = 0.6        # m/s^2, at most, from there to a stop sign's line, until stopping there takes LAST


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
  sign: bool = False       # a stop sign
  over: bool = False       # told, and there is nothing to stop for
  light: bool = False
  red: bool = False        # a yellow one isn't yet: what can't stop for it without hard braking is through in time


class SeenStops:
  def __init__(self, CP, dt: float, params: Params | None = None):
    self.dt = dt
    self.v = 0.0
    self.level = int(features.value(params if params is not None else Params(), "WhiskersSeenStops"))
    self.odometer = 0.0
    self.age = math.inf
    self.reasons: dict[int, Reason] = {}
    self.dismissed: set[int] = set()   # the driver drove on
    self.accel: float | None = None
    self.active: Reason | None = None
    self.hold = False
    self.why = ""
    self.queued = 0.0  # s left in which the car ahead counts as standing before the line
    self.moving_up = False
    self.planned_stops: tuple[float, ...] = ()  # m to where approach.py means to stand: Slowdowns.update

  def reset(self) -> None:
    """The driver has the speed: with the gas pedal, or because WhiskersPilot is off."""
    if self.active is not None:
      self.dismissed.add(self.active.id)
      self.why = "the driver drives on"
    self.reasons, self.active, self.accel, self.hold = {}, None, None, False
    self.moving_up = False
    self.age = math.inf

  def _allowed(self, stop) -> bool:
    if str(stop.action) == "nothing" or stop.id in self.dismissed or not math.isfinite(stop.distance):
      return False
    return stop.distance >= PASSED and (stop.onMap or self.level >= 2)

  def _almost_stands(self, reason: Reason) -> bool:
    return reason is self.active and reason.target == 0.0 and self.v < CRAWL and reason.place - self.odometer < AT_IT and not reason.over

  def _read(self, message) -> None:
    ended = {stop.id for stop in message.stops if str(stop.action) == "nothing"} - {stop.id for stop in message.stops if str(stop.action) != "nothing"}
    for reason in self.reasons.values():
      reason.listed, reason.over = False, reason.id in ended
    for stop in sorted(filter(self._allowed, message.stops), key=lambda s: s.distance):
      reason = self.reasons.setdefault(stop.id, Reason(stop.id))
      if reason.listed:  # one junction can be told twice, as by the map's point and the camera's. The nearest one ahead was the right one each time
        continue
      reason.both, reason.sign = stop.camera and stop.onMap, str(stop.kind) == "stopSign"
      reason.place = self.odometer + stop.distance
      reason.target = SLOW_SPEED if str(stop.action) == "slow" else 0.0
      reason.start = START if reason.both else START_ALONE
      reason.hardest = HARDEST if stop.camera else ALONE
      reason.listed, reason.light = True, stop.camera and str(stop.kind) == "signal"
      reason.red = reason.light and str(stop.lamp) == "red"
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
      if (reason.gone > GONE or ahead < PASSED) and not self._almost_stands(reason):
        del self.reasons[reason.id]
        continue
      if reason.begun or reason.known < AGREED or (v > FAST and not reason.both):
        continue
      same = [place for place in self.planned_stops if abs(place - ahead) < max(SAME_STOP[0], SAME_STOP[1] * place)] if reason.target == 0.0 else []
      planned = len(same) > 0
      if planned:
        ahead = max(ahead, *same)
      need = self._need(reason, v, ahead)
      # asked again each time: from afar the place may be told too near, or the car slows anyway
      if need >= (START_PLANNED if planned else reason.start) and v > reason.target + 0.5:
        reason.late = self._need(reason, v, ahead - DELAY * v) > (TOO_LATE_BOTH if reason.both or reason.red else TOO_LATE) * reason.hardest
        reason.begun = not reason.late

  @staticmethod
  def _in_a_queue(sm, ahead: float) -> bool:
    """Whether a car stands between ours and the line"""
    if 'radarState' not in sm.updated:  # as where only the signs are replayed
      return False
    lead = sm['radarState'].leadOne
    return lead.present and lead.vLead < QUEUE_STANDS and lead.dRel < max(ahead, 0.0) + QUEUE

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    v = self.v = max(v_ego, 0.0)
    self.odometer += v * self.dt
    self.age += self.dt
    self.queued = max(self.queued - self.dt, 0.0)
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
    if v < STANDING and self._in_a_queue(sm, ahead):
      self.queued = QUEUE_GONE
      self.moving_up = self.active.sign and ahead > AT_IT
    if self.active.target == 0.0 and v < STANDING and ahead < AT_LINE and self.queued <= 0.0:
      self.hold = True
    need = self._need(self.active, v, ahead)
    if self.active.light:
      need = self._need(self.active, v, ahead * (1.0 - UNSURE * float(np.interp(need, UNSURE_FROM, (0.0, 1.0)))))
    if self.active.target == 0.0 and ahead < 1.0:
      need = max(need, LAST)
    elif v < self.active.target:
      need = 0.0
    hardest = self.active.hardest
    if self.active.red:
      hardest = float(np.interp(ahead, LIGHT_NEAR, (HARDEST_LIGHT, hardest)))
    self.moving_up = self.moving_up and self.active.sign and not self.hold and ahead > AT_IT and need < LAST
    wanted = min(planned, MOVE_UP) if self.moving_up else -min(need, hardest)
    if self.accel is None:
      self.accel = min(planned, max(a_ego, -0.5))
    firm = self.active.red and need > self.active.hardest
    step_on, step_off = (JERK_ON_RED if firm else JERK_ON) * self.dt, JERK_OFF * self.dt
    self.accel = float(np.clip(wanted, min(self.accel, max(planned, wanted)) - step_on, self.accel + step_off))
    return self.accel

  def fill(self, wish) -> None:
    wish.active = self.active is not None
    wish.why = self.why
    wish.accel = self.accel if self.accel is not None else 0.0
    if self.active is not None:
      wish.speed, wish.distance = self.active.target, self.active.place - self.odometer
