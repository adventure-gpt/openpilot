"""In modeld: a turn signal in front of a stop sign or a traffic light is for turning there, not for a lane change (WhiskersPilot).

The operator, 2026-12-30: "Ideally it'd just figure out that i'm approaching a stop/light and know that the signal isn't for lane changing."

* A stop sign for the car's direction counts from SIGN on. Nobody changes lanes in the last meters before one.
* A light counts from LIGHT on, but only while the car is slow or slowing down: on a wide road with a light at every block, people do change lanes in
  front of a green one.
* Any stop that the planner is making, for what the camera sees or the driving model wants, counts from SIGN on: that has the lights that no map has.
* Once a signal is for a turn it stays that until it goes out, also behind the corner. The same goes for the turn of a route, which route_turn.py knows.
* A lane change that is under way goes on.
"""
from __future__ import annotations

import math

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features
from openpilot.whiskers.route_turn import MAP_STALE, NONE, signal_side

PARAM = "WhiskersSignalAtStop"
SIGN = (60.0, 6.0)       # m, or s at the car's speed if that is more
LIGHT = (50.0, 5.0)
SLOW = 25 * CV.MPH_TO_MS
SLOWING = -0.7           # m/s^2
PASSED = -5.0            # m
PLAN_STALE = 0.5         # s


class SignalAtStop:
  def __init__(self, params: Params):
    self.on = False
    try:
      self.on = features.on(params, PARAM)
    except Exception:
      cloudlog.exception("signal_at_stop: no setting, and off for this drive")
    self.age = math.inf   # s since the map last spoke
    self.plan_age = math.inf  # and the planner
    self.side = NONE      # the signal that is for a turn

  def _planned(self, sm, v: float) -> bool:
    if self.plan_age > PLAN_STALE or not sm.valid['whiskersSpeedPlan']:
      return False
    plan, near = sm['whiskersSpeedPlan'], max(SIGN[0], SIGN[1] * v)
    approach, seen = plan.approach, plan.seenStop
    return approach.holding or (approach.stopping and approach.stopDistance < near) or (seen.active and seen.distance < near)

  def _here(self, sm, CS) -> bool:
    if self._planned(sm, max(CS.vEgo, 0.0)):
      return True
    if self.age > MAP_STALE or not sm.valid['whiskersMapInfo']:
      return False
    v = max(CS.vEgo, 0.0)
    slow = v < SLOW or CS.aEgo < SLOWING or CS.brakePressed
    for stop in sm['whiskersMapInfo'].stops:
      near = {'stopSign': SIGN, 'signal': LIGHT if slow else None}.get(str(stop.kind))
      if near is not None and (stop.facesUs or stop.roadEnds) and PASSED < stop.distance - v * self.age < max(near[0], near[1] * v):
        return True
    return False

  def update(self, sm, for_route_turn: bool, changing: bool) -> bool:
    """With every picture: whether the turn signal is for a turn. changing: a lane change is under way."""
    if not self.on:
      return for_route_turn
    CS = sm['carState']
    self.age = 0.0 if sm.updated['whiskersMapInfo'] else self.age + DT_MDL
    self.plan_age = 0.0 if sm.updated['whiskersSpeedPlan'] else self.plan_age + DT_MDL
    side = signal_side(CS)
    if side == NONE or side != self.side:
      self.side = NONE
    if side != NONE and not changing and (for_route_turn or self._here(sm, CS)):
      self.side = side
    return self.side != NONE or for_route_turn
