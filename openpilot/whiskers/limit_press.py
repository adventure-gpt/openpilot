"""One press of the set speed button takes a new speed limit (WhiskersPilot).

The map changes nothing by itself. When the limit changes, or WhiskersPilot is turned on, the limit sign offers a set speed for a while, and a short press
toward it (+ for a higher one, - for a lower one) takes it instead of changing the set speed by 1. Any other press is what it always was, and
ends the offer.

Why not by itself: in the recorded drives many changes of the set speed by hand were to a new limit plus about 5 mph, made within seconds of it. But not
all new limits were followed, or not at once, and of 29 limit signs in the road videos for which the map knows a limit, it was 5 mph off at 5.
"""
from __future__ import annotations

import math

from openpilot.common.constants import CV
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.car.cruise import IMPERIAL_INCREMENT
from openpilot.whiskers import features

PARAM = "WhiskersLimitPress"
OVER = {1: (0, 0), 2: (5, 5)}  # by the setting's value: mph, km/h above the limit
STALE_SECONDS = 3.0      # the map sends once a second
SETTLED_SECONDS = 1.0    # the same limit for this long. At a crossing the map can take another road for the car's for a moment
SHOWN_SECONDS = 20.0     # of driving. In the recorded drives the set speed was changed up to 19 s after the limit
AHEAD_SECONDS = 8.0      # before the next limit. In the recorded drives often as soon as the sign could be seen, up to 20 s early
SEEN_SECONDS = 0.5       # offered for this long when the button goes down: a press that was already on its way means what it always did
LEAST = {True: 5, False: 3}  # by metric: a set speed this close is left alone
LIMITS = (15 * CV.MPH_TO_MS, 85 * CV.MPH_TO_MS)


class LimitPress:
  def __init__(self, params, own_cruise: bool = True):
    # with the car's own cruise control the buttons go to the car, and nobody could take what is offered
    self.choice = int(features.value(params, PARAM)) if own_cruise else 0
    self.offer = 0.0                 # km/h, the set speed that a press takes, 0: none
    self.up = False                  # with + rather than with -
    self.shown = 0.0                 # s that it has been there, and...
    self.driven = 0.0                # ...s of it while the car moved
    self.age = math.inf              # s since the map last spoke
    self.limit = self.last = 0       # in mph or km/h, as on the sign: the one that counts, and the one just read...
    self.settled = 0.0               # ...and since when, s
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
    if following > 0.0 and road.nextSpeedLimitDistance < AHEAD_SECONDS * v_ego:
      limit = following
    return round(limit * unit) if LIMITS[0] <= limit <= LIMITS[1] else 0

  def update(self, sm, v_ego: float, set_speed: float, enabled: bool, metric: bool) -> None:
    """Once a frame, before the buttons. set_speed: km/h, as in carState."""
    if not self.choice:
      return
    limit = self._read(sm, v_ego, metric)
    self.settled = self.settled + DT_CTRL if limit == self.last else 0.0
    self.last = limit
    began, self.engaged = enabled and not self.engaged, enabled
    if self.offer and (not enabled or set_speed != self.set_speed):  # the driver chose something
      self.offer = 0.0
    self.set_speed = set_speed
    if began:
      self.limit, self.settled = 0, 0.0  # offer the limit of here, too, once the set speed is there
    if enabled and limit and limit != self.limit and self.settled >= SETTLED_SECONDS:
      self.limit = limit
      self._make(limit, set_speed, metric)
    elif self.offer:
      self.shown += DT_CTRL
      self.driven += DT_CTRL if v_ego > 1.0 else 0.0
      if self.driven > SHOWN_SECONDS or not limit:
        self.offer = 0.0

  def _make(self, limit: int, set_speed: float, metric: bool) -> None:
    unit = 1.0 if metric else IMPERIAL_INCREMENT  # the steps of the buttons, so that a long press goes on from there
    wanted = limit + OVER[self.choice][metric]
    away = wanted - round(set_speed / unit)
    self.offer = round(wanted * unit, 1) if abs(away) >= LEAST[metric] else 0.0
    self.up = away > 0
    self.shown = self.driven = 0.0

  def take(self, up: bool, held: float) -> float | None:
    """The set speed in km/h for a short press that was held for so many seconds, or None if it is an ordinary one."""
    if not self.offer or up != self.up or self.shown - held < SEEN_SECONDS:
      return None
    taken, self.offer = self.offer, 0.0
    return taken
