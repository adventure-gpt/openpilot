"""In modeld: whether a turn signal is for a turn or for a lane change (WhiskersPilot).

The operator, 2026-12-30: "Ideally it'd just figure out that i'm approaching a stop/light and know that the signal isn't for lane changing."

64 of the operator's signals on four drives (174 minutes, measured by the longfix session): every lane change was signaled at 35 mph or more, nearly all
above 45. Below 35 mph every signal was for a turn or for pulling in or out, three turns were signaled above it, and all of them slowed down. A stop was
known ahead at only 2 of about 25 turns. So the speed says most, and a stop is a sure sign where there is one:

* A signal while the car is slower than TOWN and slowing down is for a turn, and so is one that is still on when the car has slowed to less than SLOWEST.
* Slower than SLOWEST it is for a lane only where the driving model sees another lane on that side.
* Neither counts on a one-way road, or the traffic jam on a highway would keep everybody in their lane.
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
from openpilot.whiskers.lane_change import LEFT as LEFT_SIDE, RIGHT as RIGHT_SIDE, LaneView
from openpilot.whiskers.route_turn import LEFT, MAP_STALE, NONE, signal_side

PARAM = "WhiskersSignalAtStop"
SIGN = (60.0, 6.0)       # m, or s at the car's speed if that is more
LIGHT = (50.0, 5.0)
TOWN = 35 * CV.MPH_TO_MS
SLOWEST = 20 * CV.MPH_TO_MS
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
    self.was_faster = False   # than SLOWEST, since this signal went on
    self.last = NONE      # the signal in the last frame
    self.lanes = LaneView()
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

  def _slow(self, sm, CS, side: int) -> bool:
    """The speed says that it is for a turn."""
    if (sm.valid['whiskersNavState'] and sm['whiskersNavState'].motorway) or (sm.valid['whiskersRoad'] and sm['whiskersRoad'].oneWay):
      return False
    if CS.vEgo < SLOWEST:
      return self.was_faster or not self.lanes.adjacent(LEFT_SIDE if side == LEFT else RIGHT_SIDE)
    return CS.vEgo < TOWN and (CS.aEgo < SLOWING or CS.brakePressed)

  def update(self, sm, model, for_route_turn: bool, changing: bool) -> bool:
    """With every picture: whether the turn signal is for a turn. changing: a lane change is under way."""
    if not self.on:
      return for_route_turn
    CS = sm['carState']
    self.age = 0.0 if sm.updated['whiskersMapInfo'] else self.age + DT_MDL
    self.plan_age = 0.0 if sm.updated['whiskersSpeedPlan'] else self.plan_age + DT_MDL
    side = signal_side(CS)
    self.lanes.update(model)
    self.was_faster = (self.was_faster and side == self.last) or CS.vEgo >= SLOWEST
    self.last = side
    if side == NONE or side != self.side:
      self.side = NONE
    if side != NONE and not changing and (for_route_turn or self._here(sm, CS) or self._slow(sm, CS, side)):
      self.side = side
    return self.side != NONE or for_route_turn
