"""The set speed and the speed limit on the map (WhiskersPilot): one press takes a new limit, or it is taken by itself.

With One Press the map changes nothing by itself. When the limit changes, or WhiskersPilot is turned on, the limit sign offers a set speed for a while,
and a short press toward it (+ for a higher one, - for a lower one) takes it instead of changing the set speed by 1. Any other press is what it always was,
and ends the offer.

Why not by itself: in the recorded drives many changes of the set speed by hand were to a new limit plus about 5 mph, made within seconds of it. But not
all new limits were followed, or not at once, and of 29 limit signs in the road videos for which the map knows a limit, it was 5 mph off at 5.

By itself (WhiskersAutoSetSpeed, which the operator asked for on 2026-12-30): the set speed becomes the limit plus WhiskersLimitOver.
* A higher limit counts from its sign on, a lower one AHEAD_SECONDS before it.
* What the driver sets with the buttons stays until the limit changes, also when they turn WhiskersPilot off and on again in between, and it is back
  if the old limit is back within RETURN_SECONDS: at a crossing the map can take another road for the car's. A higher limit never lowers it either: who
  drives 79 where 55 is allowed doesn't want 70 because it is 65 now. And a lower limit never raises it: who chose 45 where 65 is allowed doesn't want 60
  because it is 55 now.
* When WhiskersPilot is turned on, the limit of here counts, not the next one, and a speed taken with Set above it is the driver's own. So is one
  set with + or - just before the limit is known, as at the end of a ramp: from 30 to 80, and the map would have made it 75 after 0.4 s. One press of -
  takes the limit then.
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
from openpilot.selfdrive.car.cruise import IMPERIAL_INCREMENT, V_CRUISE_MAX, V_CRUISE_MIN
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
JUST_SET_SECONDS = 3.0               # that it may take until the limit is known, also after a press of + or -
TURNING_ON = 0.2                     # s in which the set speed changes because it is turned on, not for a button
RETURN_SECONDS = 20.0    # that the driver's own speed for a limit is kept while the map shows another one
MUCH_LOWER = {True: 32, False: 20}  # by metric, than what is set
NEARLY = 10 * CV.MPH_TO_MS          # that the car may be faster than a much lower one when it is taken
HIGHWAY = {True: 90, False: 55}     # by metric: limits from here on, when much higher than what is set, are for a car that is...
ON_IT = 20 * CV.MPH_TO_MS           # ...at most this much slower
TOLL_ROAD = {True: 105, False: 65}  # by metric: a limit from here on, then one at least...
TOLL_ZONE = {True: 30, False: 20}   # ...this much lower, then a higher one again. Real ones go down in steps, and 55 mph roads lead through villages
ANNOUNCED = (30.0, 2.5)  # m, and s at the car's speed: this close to the next limit, the new one is what the map had said
TAKEN_SHOWN = 6.0        # s that the screen says so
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
    self.v_on = 0.0                  # ...and how fast the car was then, km/h
    self.asks = False                # what is offered is lower than that, and only for a press
    self.kept = False                # and it is still set: a higher limit would lower it, or a lower one raise it
    self.waits = 0.0                 # km/h, a much lower or higher set speed, to be taken once the car is nearly that slow or fast
    self.taken = math.inf            # s since the last one was taken by itself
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
    if following > 0.0 and road.nextSpeedLimitDistance < AHEAD_SECONDS * v_ego and \
       not (self.auto and (begins or following > limit > 0.0 or self._drops(here, round(following * unit), metric))):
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
    limit = self._read(sm, v_ego, metric)
    self.settled = self.settled + DT_CTRL if limit == self.last else 0.0
    self.last = limit
    toll_zone = self.toll and limit == self.here
    began, self.engaged = enabled and not self.engaged, enabled
    chosen = enabled and set_speed != self.set_speed  # by the driver
    if not enabled or chosen:
      self.offer = self.waits = 0.0
    if began:
      self.limit, self.settled = 0, 0.0  # offer the limit of here, too, once the set speed is there
      self.on_for, self.pressed, self.v_on = 0.0, math.inf, v_ego * CV.MS_TO_KPH
    if chosen and self.limit:
      self.own, self.own_age, self.kept, self.taken = (self.limit, set_speed), 0.0, False, math.inf
    elif chosen and self.on_for > TURNING_ON:
      self.pressed = 0.0
    self.set_speed = set_speed
    if self.own is not None and limit and limit != self.own[0]:
      self.own_age += 0.0 if toll_zone else DT_CTRL
      if self.own_age > RETURN_SECONDS:
        self.own = (self.limit, self.own[1]) if self.kept else None
        self.kept = False
    elif limit:
      self.own_age = 0.0
    on_ramp = self.auto and limit > 0 and self._speeds_up_for(sm['whiskersMapInfo'], metric)
    if enabled and limit and limit != self.limit and self.settled >= SETTLED_SECONDS:
      self.limit = limit
      self._make(limit, set_speed, metric)
      if self.auto and self.offer and not self.asks and not (toll_zone and not self.up):
        away = MUCH_LOWER[metric] * (1.0 if metric else IMPERIAL_INCREMENT)
        much = self.offer < set_speed - away or (self.offer > set_speed + away and limit >= HIGHWAY[metric])
        if not much or sm['whiskersMapInfo'].onRoute or (self.up and self.announced) or self._nearly(self.offer, v_ego, on_ramp):
          return self._take_by_itself(self.offer)
        self.waits = self.offer
    elif self.waits and not toll_zone and self._nearly(self.waits, v_ego, on_ramp) and (limit == self.limit or not self.up):
      return self._take_by_itself(self.waits)
    elif self.offer:
      self.shown += DT_CTRL
      self.driven += DT_CTRL if v_ego > 1.0 else 0.0
      if self.driven > SHOWN_SECONDS or not limit:
        self.offer = 0.0
    return None

  def _nearly(self, speed: float, v_ego: float, on_ramp: bool) -> bool:
    away = v_ego - speed * CV.KPH_TO_MS
    return on_ramp or away >= -ON_IT if self.up else away <= NEARLY

  def _take_by_itself(self, speed: float) -> float:
    self.set_speed = speed  # so that it isn't taken for the driver's
    self.offer = self.waits = self.taken = 0.0
    return speed

  @property
  def by_itself(self) -> bool:
    """For the screen: the set speed has just changed for a new limit."""
    return self.taken < TAKEN_SHOWN

  def _make(self, limit: int, set_speed: float, metric: bool) -> None:
    unit = 1.0 if metric else IMPERIAL_INCREMENT  # the steps of the buttons, so that a long press goes on from there
    wanted = limit + self.over[metric]
    if self.auto and self.own is not None and self.own[0] == limit:
      wanted = round(self.own[1] / unit)
    wanted = max(min(wanted, int(V_CRUISE_MAX / unit)), math.ceil(V_CRUISE_MIN / unit))
    just_set = self.pressed < JUST_SET_SECONDS or (self.on_for < JUST_SET_SECONDS and abs(set_speed - self.v_on) < JUST_SET)
    self.asks = self.auto and just_set and max(wanted, limit) < round(set_speed / unit)
    if self.asks:
      self.own, self.own_age = (limit, set_speed), 0.0
    self.on_for = self.pressed = math.inf
    # only what they set themselves: a set speed that is still there because a much lower limit was only offered is none of their choice
    self.kept = self.auto and self.own is not None and self.own[1] == set_speed and (
      (self.own[0] < limit and wanted < round(set_speed / unit)) or (self.own[0] > limit and wanted > round(set_speed / unit)))
    if self.kept:
      wanted = round(set_speed / unit)
    away = wanted - round(set_speed / unit)
    self.offer = round(wanted * unit, 1) if abs(away) >= (1 if self.auto else LEAST[metric]) else 0.0
    self.waits = 0.0
    self.up = away > 0
    self.shown = self.driven = 0.0

  def take(self, up: bool, held: float) -> float | None:
    """The set speed in km/h for a short press that was held for so many seconds, or None if it is an ordinary one."""
    if not self.offer or up != self.up or self.shown - held < SEEN_SECONDS:
      return None
    taken, self.offer = self.offer, 0.0
    return taken
