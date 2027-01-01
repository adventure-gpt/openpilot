"""The set speed and the speed limit on the map (WhiskersPilot): one press takes a new limit, or it is taken by itself.

With One Press the map changes nothing by itself. When the limit changes, or WhiskersPilot is turned on, the limit sign offers a set speed for a while,
and a short press toward it (+ for a higher one, - for a lower one) takes it instead of changing the set speed by 1. Any other press is what it always was,
and ends the offer.

Why not by itself: in the recorded drives many changes of the set speed by hand were to a new limit plus about 5 mph, made within seconds of it. But not
all new limits were followed, or not at once, and of 29 limit signs in the road videos for which the map knows a limit, it was 5 mph off at 5.

By itself (WhiskersAutoSetSpeed, which the operator asked for on 2026-12-30): the set speed becomes the limit plus WhiskersLimitOver.
* A higher limit counts from its sign on, also after a place of which the map knows none, a lower one AHEAD_SECONDS before it.
* What the driver sets with the buttons stays until the limit changes, also when they turn WhiskersPilot off and on again in between, and it is back
  if the old limit is back within RETURN_SECONDS: at a crossing the map can take another road for the car's. A higher limit never lowers it either: who
  drives 79 where 55 is allowed doesn't want 70 because it is 65 now.
* When WhiskersPilot is turned on, the limit of here counts, not the next one. A speed taken with Set is the driver's own above the limit, and BELOW_LIMIT
  or more under it: the limit is only offered then. Closer below it, or where Set gives the lowest speed there is to a car that is only starting, the limit is
  taken. In 9.9 hours of drives the driver pressed + up to the limit or more after all eight such starts, and left alone the one that was 13 mph below.
  A speed set with + or - just before the limit is known is their own, as at the end of a ramp: from 30 to 80, and the map would have made it 75 after
  0.4 s, or up to JUST_BEFORE before the map shows a higher one, whose sign they have seen by then. One set longer ago, where the map knows no limit,
  was for that street, and the next limit is taken. Resume brings back
  an old speed, maybe from another road, and that follows the limit.
* One press of - right after the limit has raised what Set just took brings that speed back, and it is their own from then on. On 0x3d, 8:38, Set took
  25 mph after a turn, the limit made it 35 a second later, and it took six presses to get back to 25.
* A lower limit never raises the set speed. And who chose to drive BELOW_LIMIT or more under the limit, in snow or behind somebody, has a reason that
  doesn't end at the next sign: until they press a button for another speed, no limit takes it higher than that by itself, and a higher one is only
  offered. A limit below their speed still counts: 60 chosen where 70 is allowed is no speed for a 45 zone. After it their own speed is back.
* Faster than FAST, a lower limit on another road than before is only offered at first. The map can show a parallel road's for 10 s, and a car that
  brakes from 70 to 50 for it on a highway is a danger. It is taken after SURE_SECONDS, or once the car is slower. The same road's counts at once.
* A much lower one while the car is still fast is only offered, unless the car follows a route. The map takes the road beside a highway for the car's
  now and then, and nobody wants to brake from 70 to 35 there. It is taken once the car is nearly that slow, as at the end of an exit.
* The other way around, too: on the road beside a highway its limit is only offered, and taken once the car is nearly that fast. On four recorded drives all
  five entries of a highway without a route were at 53 mph or more when the limit changed, and less than 20 mph below the new set speed.
  Not if the map had said that this road goes on with that limit: then it is no other road, and nobody has to help the car out of a village or a low zone.
  And a ramp that surely leads there isn't such a road either, see below.
* The low limit of a toll plaza, 65, then 35 for half a mile, then 65 again, is only offered, also on a route. On both recorded drives through one the map
  had it where the cars were speeding up again: the driver went from 48 to 65 mph in it, and the set speed would have been 40 for 35 s. On I 95 it is 65, 25,
  35, 65. Where a highway ends the limit is low, too, but doesn't rise again within the 1500 m that the map tells of.
* Where the map knows no limit, the set speed stays.
* On a ramp onto a highway the higher set speed of the highway is there as soon as the last tight curve is nearly over. The map has no limits for ramps, so
  the street's stayed. On all four such ramps of three recorded drives the driver took over the gas for more than half of the ramp, and pressed + up from
  30 or 35 mph where WhiskersPilot had the speed. The curve itself is the business of the settings that slow down for curves.
"""
from __future__ import annotations

import math

from openpilot.common.constants import CV
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.car.cruise import IMPERIAL_INCREMENT, V_CRUISE_INITIAL, V_CRUISE_MAX, V_CRUISE_MIN
from openpilot.whiskers import features

PARAM = "WhiskersLimitPress"
AUTO_PARAM, OVER_PARAM = "WhiskersAutoSetSpeed", "WhiskersLimitOver"
OVER = {1: (0, 0), 2: (5, 5)}  # by the setting's value: mph, km/h above the limit
STALE_SECONDS = 3.0      # the map sends once a second
SETTLED_SECONDS = 1.0    # the same limit for this long. At a crossing the map can take another road for the car's for a moment
SHOWN_SECONDS = 20.0     # of driving. In the recorded drives the set speed was changed up to 19 s after the limit
AHEAD_SECONDS = 8.0      # before the next limit. In the recorded drives often as soon as the sign could be seen, up to 20 s early
SEEN_SECONDS = 0.5       # offered for this long when the button goes down: a press that was already on its way means what it always did
LEAST = {True: 5, False: 3}  # by metric: a set speed this close is left alone
JUST_SET = 2 * CV.MPH_TO_KPH         # a set speed this close to the car's as it is turned on comes from Set. Resume brings back an old one
STARTING = 10 * CV.MPH_TO_KPH        # slower than this, the car is starting, and the lowest set speed is only what Set gives. Faster, it may be snow
JUST_SET_SECONDS = 3.0               # that it may take until the limit is known, also after a press of + or -
JUST_BEFORE = 2.0                    # s before the map shows a higher limit: the driver has seen the sign first, and what they set was for it
TURNING_ON = 0.2                     # s in which the set speed changes because it is turned on, not for a button
BELOW_LIMIT = {True: 16, False: 10}  # by metric: a speed of their own that is this much below the limit is meant to be slow
FAST = 55 * CV.MPH_TO_MS             # above this, a lower limit on another road counts after...
OTHER_ROAD_SECONDS = 3.0             # ...this long, only as an offer, and by itself after...
SURE_SECONDS = 12.0                  # ...this long
RETURN_SECONDS = 20.0    # that the driver's own speed for a limit is kept while the map shows another one
MUCH_LOWER = {True: 32, False: 20}  # by metric, than what is set
NEARLY = 10 * CV.MPH_TO_MS          # that the car may be faster than a much lower one when it is taken
HIGHWAY = {True: 90, False: 55}     # by metric: limits from here on, when much higher than what is set, are for a car that is...
ON_IT = 20 * CV.MPH_TO_MS           # ...at most this much slower
TOLL_ROAD = {True: 105, False: 65}  # by metric: a limit from here on, then one at least...
TOLL_ZONE = {True: 30, False: 20}   # ...this much lower, then a higher one again. Real ones go down in steps, and 55 mph roads lead through villages
ANNOUNCED = (30.0, 2.5)  # m, and s at the car's speed: this close to the next limit, the new one is what the map had said
TAKEN_SHOWN = 6.0        # s that the screen says so
UNDO_AFTER_SET = 5.0     # s after Set in which a raise can be taken back with one press...
UNDO_FASTER = 5 * CV.MPH_TO_KPH  # ...while the car is at most this much faster than that speed: it must not brake for it
RAMP_CURVE_LEFT = 30.0   # m of a ramp's last tight curve that may be left. The driver began to speed up 30 to 70 m before its end
RAMP_CURVE_LATERAL = 2.5  # m/s^2 to the side: a curve is tight...
RAMP_CURVE_TIGHT = 0.7   # ...if that is reached below this share of the highway's limit
LIMITS = (15 * CV.MPH_TO_MS, 85 * CV.MPH_TO_MS)


class LimitPress:
  def __init__(self, params, own_cruise: bool = True):
    # with the car's own cruise control the buttons go to the car, and nobody could take what is offered
    self.auto = own_cruise and features.on(params, AUTO_PARAM)
    self.choice = int(features.value(params, PARAM)) if own_cruise else 0
    self.over = (int(features.value(params, OVER_PARAM)),) * 2 if self.auto else OVER.get(self.choice, (0, 0))
    self.own: tuple[int, float] | None = None  # the limit at which the driver chose a speed of their own, and that speed, km/h
    self.own_age = 0.0               # s that the map has shown another limit since
    self.on_for = self.pressed = math.inf  # s since it was turned on, and since the driver changed the set speed where no limit was known...
    self.since_press = math.inf      # s since the driver last changed the set speed, but not by...
    self.took = False                # ...taking an offer: that was for the limit of then
    self.v_on = 0.0                  # ...and how fast the car was then, km/h
    self.old_speed = self.last_on = 0.0  # km/h, the set speed from before it was turned on, and the one while it was on
    self.low = 0.0                   # km/h, a set speed that the driver chose well below the limit. It counts for as long as it is set
    self.asks = False                # what is offered is only for a press
    self.road = ""                   # the road's name where self.limit was last read
    self.doubt = self.much = False   # what waits may be another road's, or is far from the car's speed
    self.kept = False                # and it is still set, because that other limit is a higher one
    self.waits = 0.0                 # km/h, a much lower or higher set speed, to be taken once the car is nearly that slow or fast
    self.taken = math.inf            # s since the last one was taken by itself
    self.by_set = 0.0                # km/h, what Set has just taken, 0: nothing
    self.undo = 0.0                  # km/h, what one press of - brings back, 0: it is an ordinary one
    self.v_now = 0.0                 # km/h
    self.offer = 0.0                 # km/h, the set speed that a press takes, 0: none
    self.up = False                  # with + rather than with -
    self.shown = 0.0                 # s that it has been there, and...
    self.driven = 0.0                # ...s of it while the car moved
    self.age = math.inf              # s since the map last spoke
    self.limit = self.last = 0       # in mph or km/h, as on the sign: the one that counts, and the one just read...
    self.settled = 0.0               # ...and since when, s
    self.here = self.before = 0      # the limit where the car is, and the one before it
    self.toll = False                # and whether it is a toll plaza's
    self.next: tuple[int, float] = (0, 0.0)  # what the map last said comes next, and how far away
    self.announced = False           # it had said so of the one here
    self.set_speed = 0.0             # km/h, a moment ago
    self.engaged = False

  def _read(self, sm, v_ego: float, metric: bool) -> int:
    """The limit here, or the next one shortly before it"""
    unit = CV.MS_TO_KPH if metric else CV.MS_TO_MPH
    self.age = 0.0 if sm.updated['whiskersMapInfo'] else self.age + DT_CTRL
    if self.age > STALE_SECONDS or not sm.valid['whiskersMapInfo']:
      return 0
    road = sm['whiskersMapInfo']
    limit, following = road.speedLimit, road.nextSpeedLimit
    here = round(limit * unit)
    if here and here != self.here:
      if not (self.toll and self._drops(self.before, here, metric)):  # else its next step
        self.before = self.here
      self.here = here
      self.announced = self.next[0] == here and self.next[1] < ANNOUNCED[0] + ANNOUNCED[1] * v_ego
    self.next = (round(following * unit), road.nextSpeedLimitDistance)
    self.toll = self.auto and self.next[0] > self.here and self._drops(self.before, self.here, metric)
    # whether a much lower one is a toll plaza's can only be told once the car is there
    begins = not self.limit and here > 0
    # where the map knows no limit, as in a parking lot, the street's next one mustn't make the car faster before it is on that street.
    # A ramp has none either, but there it should gather speed
    step = 1.0 if metric else IMPERIAL_INCREMENT
    raises = here == 0 and not road.highwayDistance > 0.0 and round(following * unit) + self.over[metric] > round(self.set_speed / step)
    if following > 0.0 and road.nextSpeedLimitDistance < AHEAD_SECONDS * v_ego and \
       not (self.auto and (begins or raises or following > limit > 0.0 or self._drops(here, round(following * unit), metric))):
      limit = following
    if self.auto and self._speeds_up_for(road, metric):
      limit = road.highwayLimit
    return round(limit * unit) if LIMITS[0] <= limit <= LIMITS[1] else 0

  def _speeds_up_for(self, road, metric: bool) -> bool:
    """On a ramp onto a highway that allows more than what is set, with no tight curve left before it"""
    if not road.highwayDistance > 0.0 or not road.highwayLimit > 0.0:
      return False
    unit = 1.0 if metric else IMPERIAL_INCREMENT
    if round(road.highwayLimit * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH)) + self.over[metric] < round(self.set_speed / unit):
      return False
    tight = (RAMP_CURVE_TIGHT * road.highwayLimit) ** 2 / RAMP_CURVE_LATERAL
    return all(c.end <= RAMP_CURVE_LEFT or c.start >= road.highwayDistance or c.radius >= tight for c in road.curves)

  @staticmethod
  def _drops(before: int, after: int, metric: bool) -> bool:
    return before >= TOLL_ROAD[metric] and 0 < after <= before - TOLL_ZONE[metric]

  def update(self, sm, v_ego: float, set_speed: float, enabled: bool, metric: bool) -> float | None:
    """Once a frame, before the buttons. set_speed: km/h, as in carState. Returns the one to take by itself now, or None."""
    if not self.choice and not self.auto:
      return None
    self.taken += DT_CTRL
    self.on_for += DT_CTRL
    self.pressed += DT_CTRL
    self.since_press += DT_CTRL
    self.v_now = v_ego * CV.MS_TO_KPH
    limit = self._read(sm, v_ego, metric)
    self.settled = self.settled + DT_CTRL if limit == self.last else 0.0
    begins, self.last = limit != self.last, limit
    toll_zone = self.toll and limit == self.here
    began, self.engaged = enabled and not self.engaged, enabled
    chosen = enabled and set_speed != self.set_speed  # by the driver
    if not enabled or chosen:
      self.offer = self.waits = self.undo = 0.0
    if began:
      self.limit, self.settled = 0, 0.0  # offer the limit of here, too, once the set speed is there
      self.on_for, self.pressed, self.v_on, self.old_speed = 0.0, math.inf, v_ego * CV.MS_TO_KPH, self.last_on
    if chosen and self.limit:
      self.own, self.own_age, self.kept, self.taken = (self.limit, set_speed), 0.0, False, math.inf
      self._note_low(self.limit, set_speed, metric)
      if limit and limit != self.limit:  # the new one is there and about to count: the press was for it
        self.pressed = 0.0
    elif chosen and self.on_for > TURNING_ON:
      self.pressed = 0.0
    if chosen and self.on_for > TURNING_ON:
      self.since_press, self.took = math.inf if self.took else 0.0, False
    if self.auto and begins and limit > self.limit > 0 and self.since_press < JUST_BEFORE and \
       set_speed < (limit + self.over[metric]) * (1.0 if metric else IMPERIAL_INCREMENT):  # else it isn't raised anyway, and stays theirs for the old one
      self.pressed = 0.0
    self.set_speed = set_speed
    if enabled:
      self.last_on = set_speed
    if limit and limit == self.limit:
      self.pressed, self.road = math.inf, sm['whiskersMapInfo'].roadName
    if self.own is not None and limit and limit != self.own[0]:
      self.own_age += 0.0 if toll_zone else DT_CTRL
      if self.own_age > RETURN_SECONDS:
        self.own = (self.limit, self.own[1]) if self.kept else None
        self.kept = False
    elif limit:
      self.own_age = 0.0
    on_ramp = self.auto and limit > 0 and self._speeds_up_for(sm['whiskersMapInfo'], metric)
    other_road = self.auto and 0 < limit < self.limit and v_ego > FAST and not (self.announced and limit == self.here) and \
                 not (self.road and sm['whiskersMapInfo'].roadName == self.road)
    if enabled and limit and limit != self.limit and self.settled >= (OTHER_ROAD_SECONDS if other_road else SETTLED_SECONDS):
      if self.auto and sm['whiskersMapInfo'].highwayDistance > 0.0:  # what they set a while ago without a known limit was for the street before the ramp
        self.on_for, self.pressed = (math.inf if since >= JUST_SET_SECONDS else since for since in (self.on_for, self.pressed))
      lower, self.limit, self.road = limit < self.limit, limit, sm['whiskersMapInfo'].roadName
      self._make(limit, set_speed, metric)
      if self.auto and self.offer and not self.asks and not (lower and self.up) and not (toll_zone and not self.up):
        away = MUCH_LOWER[metric] * (1.0 if metric else IMPERIAL_INCREMENT)
        much = self.offer < set_speed - away or (self.offer > set_speed + away and limit >= HIGHWAY[metric])
        self.much = much and not (sm['whiskersMapInfo'].onRoute or (self.up and self.announced))
        self.doubt, self.waits = other_road, self.offer
        if self._may_take(v_ego, on_ramp):
          return self._take_by_itself(self.offer)
    elif self.waits and not toll_zone and self._may_take(v_ego, on_ramp) and (limit == self.limit or not (self.up or self.doubt)):
      return self._take_by_itself(self.waits)
    elif self.offer:
      self.shown += DT_CTRL
      self.driven += DT_CTRL if v_ego > 1.0 else 0.0
      if self.driven > SHOWN_SECONDS or not limit:
        self.offer = 0.0
    return None

  def _may_take(self, v_ego: float, on_ramp: bool) -> bool:
    return (not self.much or self._nearly(self.waits, v_ego, on_ramp)) and (not self.doubt or v_ego <= FAST or self.settled >= SURE_SECONDS)

  def _note_low(self, limit: int, set_speed: float, metric: bool) -> None:
    """The driver has just chosen this speed: is it meant to be slower than the road allows?"""
    unit = 1.0 if metric else IMPERIAL_INCREMENT
    self.low = set_speed if round(set_speed / unit) <= min(limit, limit + self.over[metric]) - BELOW_LIMIT[metric] else 0.0

  def _nearly(self, speed: float, v_ego: float, on_ramp: bool) -> bool:
    away = v_ego - speed * CV.KPH_TO_MS
    return on_ramp or away >= -ON_IT if self.up else away <= NEARLY

  def _take_by_itself(self, speed: float) -> float:
    self.undo = self.by_set if speed > self.by_set else 0.0
    self.by_set = 0.0
    self.set_speed = self.last_on = speed  # so that it isn't taken for the driver's
    self.offer = self.waits = self.taken = 0.0
    return speed

  @property
  def by_itself(self) -> bool:
    """For the screen: the set speed has just changed for a new limit."""
    return self.taken < TAKEN_SHOWN

  def _make(self, limit: int, set_speed: float, metric: bool) -> None:
    unit = 1.0 if metric else IMPERIAL_INCREMENT  # the steps of the buttons, so that a long press goes on from there
    # Set takes the car's speed, or the lowest one there is, Resume the old one
    by_set = self.on_for < math.inf and (abs(set_speed - self.v_on) < JUST_SET or set_speed != self.old_speed or set_speed <= V_CRUISE_INITIAL)
    now = round(set_speed / unit)
    lowest = by_set and self.pressed == math.inf and set_speed <= V_CRUISE_INITIAL and self.v_on < STARTING
    self.by_set = set_speed if self.auto and by_set and not lowest and self.on_for < UNDO_AFTER_SET else 0.0
    chose = by_set and not lowest and not 0 <= limit - now < BELOW_LIMIT[metric]
    just_set = self.auto and min(self.pressed, self.on_for if chose else math.inf) < JUST_SET_SECONDS
    if just_set:
      self.own, self.own_age = (limit, set_speed), 0.0
    elif (by_set or self.pressed < math.inf) and self.own is not None and self.own[1] != set_speed:
      self.own, self.kept = None, False  # they have just chosen another one, so the one from before is over
    if just_set or by_set or self.pressed < math.inf:
      self._note_low(limit, set_speed, metric)
      if lowest or min(self.pressed, self.on_for) >= JUST_SET_SECONDS:  # or it was chosen for the street before, of which the map knows no limit
        self.low = 0.0
    self.on_for = self.pressed = math.inf
    wanted = limit + self.over[metric]
    careful = self.auto and 0 < round(self.low / unit) < wanted
    if careful and self.low > set_speed:  # it went down for a lower limit, and goes back to what they chose
      wanted = round(self.low / unit)
    self.asks = just_set or (careful and self.low <= set_speed)
    if self.auto and not self.asks and self.own is not None and self.own[0] == limit:
      wanted = round(self.own[1] / unit)
    wanted = max(min(wanted, int(V_CRUISE_MAX / unit)), math.ceil(V_CRUISE_MIN / unit))
    # only what they set themselves: a set speed that is still there because a much lower limit was only offered is none of their choice
    self.kept = self.auto and not just_set and self.own is not None and self.own[0] < limit and self.own[1] == set_speed and wanted < now
    if self.kept:
      wanted = now
    away = wanted - now
    self.undo = 0.0  # what is offered now comes first
    self.offer = round(wanted * unit, 1) if abs(away) >= (1 if self.auto else LEAST[metric]) else 0.0
    self.waits = 0.0
    self.up = away > 0
    self.shown = self.driven = 0.0

  def take_back(self, up: bool, held: float) -> float | None:
    """What Set had taken, for a press of -, short or held, right after the limit has raised it"""
    if not self.undo or up or self.taken - held >= TAKEN_SHOWN or self.v_now >= self.undo + UNDO_FASTER:
      return None
    back, self.undo = self.undo, 0.0
    return back

  def take(self, up: bool, held: float) -> float | None:
    """The set speed in km/h for a short press that was held for so many seconds, or None if it is an ordinary one."""
    back = self.take_back(up, held)
    if back is not None:
      return back  # their own choice, as any other press
    if not self.offer or up != self.up or self.shown - held < SEEN_SECONDS:
      return None
    taken, self.offer, self.took = self.offer, 0.0, True
    return taken
