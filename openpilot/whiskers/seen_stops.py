"""Stops for stop signs and red lights (WhiskersPilot). One of the sources in slowdowns.py; what there is to stop for comes from signsd.

  0  off
  1  for what the map has: its stop signs, seen by the camera or not, and its lights while the camera sees them red
  2  also for signs and red lights that only the camera sees

* It only ever makes the plan slower, by at most HARDEST, or ALONE with nothing but the map to go by. More than that is the driving model's and the
  driver's business: a stop that would take more isn't begun, or only if it is nearly enough and map and camera agree, or the camera sees a red light or
  a stop sign. The last meters before those may take HARDEST_LIGHT and HARDEST_SIGN. Stop Ahead Warning speaks up
  then, also while the car brakes as hard as it may here and that isn't enough.
* However hard a stop is, the brakes ease off at walking pace, so that it doesn't end with a jolt.
* A stop that approach.py is making, or will make, is left to it: it brakes later and evenly, as the driver does. This one only begins there when that
  isn't enough, or at once when approach.py doesn't mean to stop there anymore.
* The driver's gas pedal ends it, also while the car stands, and the same sign or light doesn't stop the car again. Only a short tap on the way to the
  line leaves the stop as it is, as in approach.py: where map and camera agree, for a light that the camera has seen red for a while, and close to the
  line. Who taps there wants to stand farther on.
  That goes for a stop that approach.py makes, too: this one, which had nothing to do there, stopped the car again 2 m past the line (simulated).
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
from openpilot.whiskers.road_signs import MAP_LIGHT_TO_LINE
from openpilot.whiskers.approach import TAP_NEAR, TAP_SPEED, tap_time

START = 0.9          # m/s^2, begin when stopping in time takes this much...
START_ALONE = 0.8    # ...a little earlier when only one of the two says so, because it may ask for less
START_PLANNED = 2.05  # ...and where approach.py makes the stop: that takes up to 1.8 on the way when all is well
SAME_STOP = (12.0, 0.35)  # m between its place and this one's, or this share of the way there: from 110 m the camera had a sign 20 m too near
HARDEST = 2.2
ALONE = 1.7
TOO_LATE = 1.1       # times the hardest: a stop that takes more isn't begun...
TOO_LATE_BOTH = 1.5  # ...or this, if map and camera agree, or for a red light or a sign that it sees: from afar the place is often told too near
HARDEST_LIGHT = 3.4  # m/s^2, for a red light that the camera sees, when it is...
NEAR = (40.0, 60.0)  # ...m away: by then its distance is known, and running it is worse than firm brakes
TOO_LATE_YELLOW = 1.4  # ...for one that turned yellow, at any distance: it was looked at for a while as it was green, and there is no time to lose
YELLOW_MAP = 5.0     # m that the line of a yellow light on the map may be passed, as told: of two places the nearer one is told, up to 9 m too near...
YELLOW_ALONE = 0.1   # ...and the share of the way that may be missing to one that only the camera sees
YELLOW_SEEN = 0.7    # s that it has been yellow when that is told first
YELLOW_LEAST, YELLOW_REACTS, YELLOW_BRAKES = 3.0, 1.0, 3.05  # s, s, m/s^2: how long it lasts, by the formula that road engineers use
HARDEST_SIGN = 3.0   # m/s^2, the same for a stop sign that the camera sees. Known 70 m ahead at 40 mph, HARDEST took the car over the line at 11 mph
ENDS = ((0.0, 4.0), (0.9, 3.4))  # m/s, m/s^2 at most: a stop with 3 m/s^2 up to the end threw everybody back in the seat. This takes 0.1 m more
ENDS_SOON = 0.3      # s that the brakes need to follow
JERK_OFF_END = 4.0   # m/s^3
DELAY = 1.0          # ...counting the s at full speed that are lost until the car brakes as hard as it may: half of the ramp, and the car's own delay
JERK_ON, JERK_OFF = 1.5, 2.0  # m/s^3
JERK_ON_LATE = 3.0   # before a red light or a sign that takes more than HARDEST: with less, a late stop ends in the middle of the junction
SLOW_SPEED = 4.5     # m/s, about 10 mph, past a sign of the map's that the camera doesn't see
SAME_PLACE = (8.0, 0.15)  # m between two signs or lights that the driver drives on for at once, or this share of the way there. The camera often has
                     # one sign as two, or there is one on each side: after a short tap of the gas the car stopped again for the second
AGREED = 0.25        # s that a reason has to last, and...
GONE = 0.45          # ...how long it may be gone
SAME_LIGHT = 40.0    # m between the places of one light, as told before and after the camera lost it
# A stop sign that the map only expects, as where the road ends, and that the camera saw there: both agree, and a bend, a hill or a tree hides it again. Once
# the car brakes for it, the place stays for as long as the map expects one there. On 2027-01-01 the camera lost one for good 98 m (0x4c, 6:31) and 79 m
# (0x4f, 7:26) before it. The brakes let go after half a second, and approach.py braked once more, later: there the driver had to, with 4 m/s^2
GONE_YELLOW = 6.0    # ...while the car brakes for a light that was yellow: it can only be red next. The camera lost some 120 m ahead for 4 s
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
SURELY_RED = 1.5     # s that the camera has to have told of a red light that isn't on the map, before a tap leaves that stop as it is, too
AFTER_TAP = 0.5      # s until openpilot has the speed again after a tap of the gas. Longer than that, and it was turned off
# A car that stands just before a light's line on the map, and far beyond where the camera has that line: the place is behind that car, not where the size of
# the lamps seemed to put it. On 2027-01-01 (0x4d, 0:49) that was 10 m ahead, with a car standing at 35 m and the map's line at 38: it braked with 2.7
LIGHT_QUEUE = 6.0    # m past the map's line, at most: then ours stands no more than 2 m past it
LIGHT_QUEUE_FOR = 0.3  # s in a row that it stands
LIGHT_QUEUE_GONE = 1.0  # s that the radar may lose it
LIGHT_QUEUE_GAP = 4.0  # m behind it
LIGHT_QUEUE_MAP = 60.0  # m between the camera's place and the map's light, at most
LINE_NEAR = 10.0     # m before a stop sign: from here on, where the camera shows room, approach.py's place counts if it is farther than the sign's...
LINE_FARTHER = 1.2   # ...by this much at most. At 0000003d 6:21 this rule had begun first, and the car stood 0.9 m before the model's place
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
  latest: float = 0.0      # m/s^2, hardest near the line, for a red light, a yellow one that will be red by then, or a sign that the camera sees
  yellow: bool = False     # turned yellow, not red yet
  turned: bool = False     # that, or red since then
  green: bool = False      # it is green after all


class SeenStops:
  def __init__(self, CP, dt: float, params: Params | None = None):
    self.dt = dt
    self.v = 0.0
    self.level = int(features.value(params if params is not None else Params(), "WhiskersSeenStops"))
    self.stands: float | None = None  # m to where approach.py stands with the room that the camera shows: Slowdowns.update
    self.odometer = 0.0
    self.age = math.inf
    self.reasons: dict[int, Reason] = {}
    self.dismissed: set[int] = set()   # the driver drove on
    self.accel: float | None = None
    self.active: Reason | None = None
    self.hold = False
    self.why = ""
    self.yellow: dict[int, float] = {}  # s since each light was first told yellow
    self.queued = 0.0  # s left in which the car ahead counts as standing before the line
    self.moving_up = False
    self.gas_for = 0.0  # s that the driver has pressed the gas pedal
    self.tap = False    # and so far that is only a tap, which leaves the stop as it is
    self.after_tap = 0.0  # s since then in which WhiskersPilot didn't have the speed back yet
    self.leaves: float | None = None    # on the odometer, the stop that approach.py makes and that this press of the gas is for
    self.from_standing = False
    self.waved = -math.inf              # on the odometer: up to here the driver has driven on
    self.map_lights: tuple[float, ...] = ()  # the lights on the map, on the odometer
    self.queue_end: float | None = None     # on the odometer, the back of a car that stands ahead
    self.queue_for = self.queue_gone = 0.0  # s
    self.behind_car = False             # the car stands, or stood last, behind another one before the line: that wasn't our turn yet
    self.expected: float | None = None  # m to a sign that approach.py slows down for, though the map isn't sure of it: Slowdowns.update
    self.planned_stops: tuple[float, ...] = ()  # m to where approach.py means to stand: Slowdowns.update

  def watch(self, sm, v_ego: float) -> None:
    """Before each reset()"""
    v, gas = max(v_ego, 0.0), sm['carState'].gasPressed
    self.odometer += v * self.dt
    self.age += self.dt
    self._see_queue(sm)
    self.gas_for = self.gas_for + self.dt if gas else 0.0
    self.after_tap = 0.0 if gas else self.after_tap + self.dt
    if not gas:
      self.leaves = None
    elif self.gas_for <= self.dt:
      self.leaves, self.from_standing = self._made_by_approach(v), v < STANDING
    if self.leaves is not None and (self.from_standing or self.gas_for >= tap_time(v, self.leaves - self.odometer)):
      self.waved, self.leaves = self.leaves + SAME_PLACE[0], None
    limit = tap_time(v, self.active.place - self.odometer) if self.active is not None else 0.0
    self.tap = (self.gas_for < limit if gas else self.tap and self.after_tap < AFTER_TAP) and self._only_a_tap(v)

  def _made_by_approach(self, v: float) -> float | None:
    """The place, on the odometer, of a stop that is told here and that approach.py makes, or None"""
    if self.active is not None or self.behind_car:
      return None
    for reason in sorted(self.reasons.values(), key=lambda r: r.place):
      ahead = reason.place - self.odometer
      if reason.target == 0.0 and ahead > PASSED and (self._planned(ahead) or (v < CRAWL and ahead < AT_LINE)):
        return reason.place
    return None

  def _planned(self, ahead: float) -> list[float]:
    """Those of approach.py's stops that are this one"""
    return [place for place in self.planned_stops if abs(place - ahead) < max(SAME_STOP[0], SAME_STOP[1] * place)]

  def _only_a_tap(self, v: float) -> bool:
    """Whether a short press of the gas pedal leaves the stop as it is"""
    if self.active is None or self.active.target > 0.0 or self.hold or v < STANDING:
      return False
    ahead = self.active.place - self.odometer
    red = self.active.light and self.active.latest > 0.0 and self.active.known >= SURELY_RED
    return ahead > 0.0 and (self.active.both or red or (v < TAP_SPEED and ahead < TAP_NEAR))  # what else only the camera sees may be a mistake

  def reset(self) -> None:
    """The driver has the speed: with the gas pedal, or because WhiskersPilot is off."""
    if self.tap:
      self.accel, self.moving_up = None, False
      return
    if self.active is not None:
      near = max(SAME_PLACE[0], SAME_PLACE[1] * (self.active.place - self.odometer))
      self.dismissed |= {self.active.id} | {reason.id for reason in self.reasons.values() if abs(reason.place - self.active.place) < near}
      self.why = "the driver drives on"
    self.reasons, self.active, self.accel, self.hold = {}, None, None, False
    self.moving_up = False
    self.age = math.inf

  def _allowed(self, stop) -> bool:
    if str(stop.action) == "nothing" or stop.id in self.dismissed or not math.isfinite(stop.distance):
      return False
    return stop.distance >= PASSED and self.odometer + stop.distance > self.waved and (stop.onMap or self.level >= 2)

  def _almost_stands(self, reason: Reason) -> bool:
    return reason is self.active and reason.target == 0.0 and self.v < CRAWL and reason.place - self.odometer < AT_IT and not reason.over

  def _read(self, message) -> None:
    ended = {stop.id for stop in message.stops if str(stop.action) == "nothing"} - {stop.id for stop in message.stops if str(stop.action) != "nothing"}
    for reason in self.reasons.values():
      reason.listed, reason.over = False, reason.id in ended
    self.yellow = {stop.id: self.yellow.get(stop.id, YELLOW_SEEN) for stop in message.stops if str(stop.lamp) == "yellow"}
    green = {stop.id: self.odometer + stop.distance for stop in message.stops if str(stop.lamp) == "green"}
    told = {stop.id for stop in message.stops}
    for reason in self.reasons.values():
      # one that the camera lost comes back under another number, if it isn't on the map
      reason.green = reason.id in green or (reason.id not in told and any(abs(place - reason.place) < SAME_LIGHT for place in green.values()))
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
      reason.latest = 0.0
      reason.yellow = reason.light and stop.id in self.yellow
      reason.turned = reason.turned or reason.yellow
      if reason.light and (str(stop.lamp) == "red" or reason.yellow):
        reason.latest = HARDEST_LIGHT
      elif reason.sign and stop.camera and reason.target == 0.0:
        reason.latest = HARDEST_SIGN
      self.why = f"{stop.kind}: {stop.why}" if reason is self.active else self.why

  @staticmethod
  def _need(reason: Reason, v: float, ahead: float) -> float:
    return max(v ** 2 - reason.target ** 2, 0.0) / (2 * max(ahead, 0.5))

  def _red_by_then(self, reason: Reason, v: float, ahead: float) -> bool:
    """Whether a yellow light will be red when a car that drives on gets to the line"""
    return self.yellow.get(reason.id, YELLOW_SEEN) + ahead / max(v, 1.0) > max(YELLOW_REACTS + v / (2.0 * YELLOW_BRAKES), YELLOW_LEAST)

  def _follow(self, v: float) -> None:
    for reason in list(self.reasons.values()):
      ahead = self._ahead(reason)
      if reason.listed:
        reason.known, reason.gone = reason.known + self.dt, 0.0
      else:
        reason.gone += self.dt
      may_be_gone = GONE_YELLOW if reason.turned and reason.begun else math.inf if self._still_expected(reason, ahead) else GONE
      if (reason.gone > may_be_gone or (reason.turned and reason.green) or ahead < PASSED) and not self._almost_stands(reason):
        del self.reasons[reason.id]
        continue
      if reason.begun or reason.known < (0.0 if reason.yellow else AGREED) or (v > FAST and not reason.both):
        continue
      same = self._planned(ahead) if reason.target == 0.0 else []
      planned = len(same) > 0
      if planned:
        ahead = max(ahead, *same)
      start = START_PLANNED if planned else reason.start
      need = self._need(reason, v, ahead)
      # asked again each time: from afar the place may be told too near, or the car slows anyway
      if need >= start and v > reason.target + 0.5:
        if reason.yellow:
          ahead = ahead + YELLOW_MAP if reason.both else ahead * (1.0 - YELLOW_ALONE)
        limit = TOO_LATE_YELLOW if reason.yellow else TOO_LATE_BOTH if reason.both or reason.latest else TOO_LATE
        reason.late = self._need(reason, v, ahead - DELAY * v) > limit * reason.hardest
        if reason.yellow and not self._red_by_then(reason, v, reason.place - self.odometer):
          reason.late = True  # it is through in time: nobody brakes for that
        reason.begun = not reason.late

  def _still_expected(self, reason: Reason, ahead: float) -> bool:
    """Whether the car brakes for a sign that map and camera had together, and the map still expects it there"""
    return reason.begun and reason.sign and reason.both and self.expected is not None and \
           abs(self.expected - ahead) < max(SAME_STOP[0], SAME_STOP[1] * self.expected)

  def _see_queue(self, sm) -> None:
    """The car that stands ahead, and the map's lights"""
    if 'radarState' not in sm.updated or 'whiskersMapInfo' not in sm.updated:  # as where only the signs are replayed
      return
    if sm.updated['whiskersMapInfo'] and sm.valid['whiskersMapInfo']:
      self.map_lights = tuple(self.odometer + s.distance for s in sm['whiskersMapInfo'].stops if str(s.kind) == 'signal' and math.isfinite(s.distance))
    lead = sm['radarState'].leadOne
    if lead.present and abs(lead.vLead) < QUEUE_STANDS:
      self.queue_end, self.queue_for, self.queue_gone = self.odometer + lead.dRel, self.queue_for + self.dt, 0.0
    else:
      self.queue_gone += self.dt
      if self.queue_gone > LIGHT_QUEUE_GONE or lead.present:
        self.queue_end, self.queue_for = None, 0.0

  def _ahead(self, reason: Reason) -> float:
    """m to where the car has to stand for it"""
    ahead = reason.place - self.odometer
    if not (reason.light and reason.both) or reason.target > 0.0 or self.queue_end is None or self.queue_for < LIGHT_QUEUE_FOR:
      return ahead
    light = min(self.map_lights, key=lambda place: abs(place - MAP_LIGHT_TO_LINE - reason.place), default=math.inf)
    if reason.place + QUEUE < self.queue_end <= light - MAP_LIGHT_TO_LINE + LIGHT_QUEUE and light - reason.place < LIGHT_QUEUE_MAP:
      return max(ahead, self.queue_end - LIGHT_QUEUE_GAP - self.odometer)
    return ahead

  @staticmethod
  def _in_a_queue(sm, ahead: float) -> bool:
    """Whether a car stands between ours and the line"""
    if 'radarState' not in sm.updated:  # as where only the signs are replayed
      return False
    lead = sm['radarState'].leadOne
    return lead.present and lead.vLead < QUEUE_STANDS and lead.dRel < max(ahead, 0.0) + QUEUE

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    v = self.v = max(v_ego, 0.0)
    self.gas_for, self.tap = 0.0, False
    self.odometer += v * self.dt
    self.age += self.dt
    self.yellow = {stop: seconds + self.dt for stop, seconds in self.yellow.items()}
    self.queued = max(self.queued - self.dt, 0.0)
    if sm.updated['whiskersRoadSigns'] and sm.valid['whiskersRoadSigns']:
      self.age = 0.0
      self._read(sm['whiskersRoadSigns'])
    if self.age > STALE:
      for reason in self.reasons.values():
        reason.listed = False
    if v < STANDING:
      first = min((r.place for r in self.reasons.values() if r.target == 0.0), default=math.inf)
      self.behind_car = math.isfinite(first) and (self._in_a_queue(sm, first - self.odometer) or self.behind_car)
    elif v > CRAWL:
      self.behind_car = False
    if self.hold:  # until the gas pedal, which comes as reset()
      self.accel = -LAST
      return min(self.accel, planned)
    self._see_queue(sm)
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

    ahead = self._ahead(self.active)
    if self.stands is not None and self.active.sign and self.active.target == 0.0 and ahead < LINE_NEAR:
      ahead = max(ahead, min(self.stands, ahead + LINE_FARTHER))
    if v < STANDING and self._in_a_queue(sm, ahead):
      self.queued = QUEUE_GONE
      self.moving_up = self.active.sign and ahead > AT_IT
    if self.active.target == 0.0 and v < STANDING and ahead < AT_LINE and self.queued <= 0.0:
      self.hold = True
    need = self._need(self.active, v, ahead)
    if self.active.light or self.active.latest:
      need = self._need(self.active, v, ahead * (1.0 - UNSURE * float(np.interp(need, UNSURE_FROM, (0.0, 1.0)))))
    if self.active.target == 0.0 and ahead < 1.0:
      need = max(need, LAST)
    elif v < self.active.target:
      need = 0.0
    hardest = self.active.hardest
    if self.active.latest:
      known = self.active.light and (self.active.turned or self.active.both)  # from afar, too: at 55 mph HARDEST isn't enough, and it only gets harder
      hardest = self.active.latest if known else float(np.interp(ahead, NEAR, (self.active.latest, hardest)))
    if self.active.target == 0.0:
      hardest = min(hardest, float(np.interp(v + min(a_ego, 0.0) * ENDS_SOON, *ENDS)))
    self.moving_up = self.moving_up and self.active.sign and not self.hold and ahead > AT_IT and need < LAST
    wanted = min(planned, MOVE_UP) if self.moving_up else -min(need, hardest)
    if self.accel is None:
      self.accel = min(planned, max(a_ego, -0.5))
    firm = self.active.latest > 0.0 and need > self.active.hardest
    ending = self.active.target == 0.0 and v < ENDS[0][-1] and wanted < 0.0
    step_on, step_off = (JERK_ON_LATE if firm else JERK_ON) * self.dt, (JERK_OFF_END if ending else JERK_OFF) * self.dt
    self.accel = float(np.clip(wanted, min(self.accel, max(planned, wanted)) - step_on, self.accel + step_off))
    return self.accel

  def fill(self, wish) -> None:
    wish.active = self.active is not None
    wish.why = self.why
    wish.accel = self.accel if self.accel is not None else 0.0
    if self.active is not None:
      wish.speed, wish.distance = self.active.target, self.active.place - self.odometer
