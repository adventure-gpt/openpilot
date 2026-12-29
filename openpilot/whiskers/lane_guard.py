"""Keeps the car's sides between the lane lines (setting WhiskersLaneGuard).

The driving model steers like the people it learned from, and they cut corners: on the first real drives it ran along the inner line of a curve, and
over it when the road has a wide paved shoulder. See docs/whiskerspilot/LANE-GUARD.md for the measurements.

This adds a small, bounded curvature to the model's, always away from a line that the model's own path gets too close to. It is not a second
driver: in the middle of a lane, where most driving happens, it adds nothing, and the model stays in charge of everything else.

* Only lines the model is sure of count, after it has been sure for a moment. Without them, in rain, on worn paint or in a junction, it adds nothing.
  Lines are never guessed, not from the other line, not from the map.
* The road's edge counts where there is no line on that side, with a smaller margin.
* A lane with little room gets a margin that fits, so the two sides never pull against each other.
* With More Room Around Parked Cars (off by default), on a straight road the model may go up to the center line, but not over it. It hardly ever cuts
  there, and when it moves over it is going around something: a parked car, somebody at the edge. It doesn't report those, so nothing here could ask
  what it is. Toward the edge, where those are, the margin stays.
* It is off while the driver steers, signals, or changes lanes, at walking pace and in sharp turns, and it comes and goes gradually.
* It comes before openpilot's own limits on lateral acceleration and jerk (clip_curvature) and panda's on torque, which are as they were.
"""
from __future__ import annotations

import math

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

PARAM = "WhiskersLaneGuard"
ROOM_PARAM = "WhiskersLaneGuardRoom"
CAR = "HYUNDAI_SONATA"      # the margins are this car's, and nobody has measured another one

HALF_WIDTH = 0.93           # m, half of the Sonata, without its mirrors
LINE_MARGIN = 0.45          # m to keep between the car's side and a line...
STRAIGHT_MARGIN = (0.10, 0.45)  # ...and on a straight road with ROOM_PARAM, to the left and to the right line
EDGE_MARGIN = 0.35          # and the road's edge, everywhere
ROOM_SHARE = 0.8            # of what a narrow lane leaves on each side of a centered car

# how sure of a line
LINE_PROB = (0.5, 0.8)
LINE_STD = (0.2, 0.4)
EDGE_STD = (0.3, 0.5)
TRUST_RISE = 0.8            # seconds until a line that is there counts in full...
TRUST_FALL = 0.3            # ...and until one that is gone doesn't at all
JUMP = 0.35                 # m; a line that moves this much from one frame to the next is another line
LANE_WIDTH = (2.3, 5.0)     # m; two lines closer or farther than this aren't one lane

# how straight the road is, by its lines: the model's path bends when it goes around something
ROAD_BEND = (0.0004, 0.0008)  # 1/m, from straight to a bend: a radius of 2500 m, and 1250 m
ROAD_AT = (0.0, 20.0, 40.0, 60.0)  # m ahead, so a bend counts before the car is in it
STRAIGHTER = 1.5            # seconds until the margin of a bend has become a straight road's...
TIGHTER = 0.5               # ...and back

# where to look: the model's path at these times, and no farther than the lines are precise
TIMES = (1.0, 1.5, 2.0, 2.5)  # not sooner: the car answers about half a second late
REACH = 45.0

GAIN = 0.6                  # of the least steady push that keeps the path out of the margin: strong for what is near, weak for what is far
ENOUGH = (0.6, 0.8)         # m of room now, from which it pushes less, and not at all. Half of the lane's room, if that is less
MAX_ACCEL = 0.6             # m/s^2, a fifth of what openpilot itself may use
STRAIGHT = 0.5              # of that on a straight road: there the model may leave the middle for a reason, like somebody on the shoulder
BEND = (0.001, 0.002)       # 1/m, from straight to a curve: a radius of 1000 m, and 500 m
MAX_JERK = 0.8              # m/s^3
SPEED = (5.0, 8.0)          # m/s, from nothing to in full
CURVATURE = (0.025, 0.04)   # 1/m: a radius of 40 m, and 25 m, where a turn at a junction begins
HANDS_OFF = 1.0             # seconds after the driver last steered or signaled

LEFT, RIGHT = 0, 1


class Side:
  """One line or road edge, and how much it can be trusted."""

  def __init__(self):
    self.trust = 0.0
    self.last = math.nan

  def reset(self) -> None:
    self.trust, self.last = 0.0, math.nan

  def update(self, near: float, sure: float) -> None:
    if not math.isfinite(near) or abs(near - self.last) > JUMP:
      sure = self.trust = 0.0
    self.last = near
    step = DT_MDL / (TRUST_RISE if sure > self.trust else TRUST_FALL)
    self.trust += float(np.clip(sure - self.trust, -step, step))


class LaneGuard:
  def __init__(self, on: bool = True, room: bool = False):
    """room: ROOM_PARAM, up to the center line on a straight road"""
    self.on = on
    self.room = room
    self.straight_margin = STRAIGHT_MARGIN if room else (LINE_MARGIN, LINE_MARGIN)
    self.lines, self.edges = (Side(), Side()), (Side(), Side())
    self.extra = (0.0, 0.0)             # m more to keep from the left and the right line, see learned_road.LearnedMargin
    self.reset()

  def reset(self) -> None:
    for side in (*self.lines, *self.edges):
      side.reset()
    self.accel = 0.0                    # m/s^2 that is added, to the right positive
    self.wanted = 0.0                   # before the limit on its change
    self.gaps = [math.nan, math.nan]    # m between the car's sides and the line or edge now, for the log
    self.since_driver = 0.0
    self.straight = 0.0                 # 1 on a straight road, 0 in a bend and until it is known

  def _see_road(self, model) -> None:
    """How straight the road ahead is, by the lines that count. Without one the margin of a line doesn't matter."""
    sure = [side for side in (LEFT, RIGHT) if self.lines[side].trust > 0]
    straight = 0.0
    if sure:
      y = np.mean([np.interp(ROAD_AT, model.laneLines[1 + side].x, model.laneLines[1 + side].y) for side in sure], axis=0)
      bend = float(np.max(np.abs(np.diff(y, 2)))) / (ROAD_AT[1] - ROAD_AT[0]) ** 2
      straight = float(np.interp(bend, ROAD_BEND, (1, 0))) if math.isfinite(bend) else 0.0
    self.straight += float(np.clip(straight - self.straight, -DT_MDL / TIGHTER, DT_MDL / STRAIGHTER))

  def uses_line(self, side: int) -> bool:
    return self.lines[side].trust >= min(self.edges[side].trust, 0.5)

  def _barrier(self, side: int, model, x: np.ndarray) -> tuple[np.ndarray, float, float]:
    """(where it is at x, how much it counts, the margin to keep) for a side's line, or else the road's edge."""
    if self.uses_line(side):
      shape, trust = model.laneLines[1 + side], self.lines[side].trust
      margin = LINE_MARGIN + (self.straight_margin[side] - LINE_MARGIN) * self.straight + self.extra[side]
    else:
      shape, trust, margin = model.roadEdges[side], self.edges[side].trust, EDGE_MARGIN
    return np.interp(x, shape.x, shape.y), trust, margin

  def _push(self, model) -> float:
    """The lateral acceleration, to the right positive, that keeps the model's path out of the margins, within what this road allows."""
    if not any(side.trust for side in (*self.lines, *self.edges)):
      return 0.0
    path = model.position
    times, path_x = np.array(path.t), np.array(path.x)
    x = np.interp(TIMES, times, path_x)
    seen = x <= REACH
    if not seen.any() or not np.isfinite(x).all():
      return 0.0
    x = x[seen]
    y = np.interp(x, path_x, path.y)
    # sideways to the path, not to the car: the difference matters in a curve
    heading = np.interp((0.0, *np.array(TIMES)[seen]), times, model.orientation.z)
    across = np.cos(heading[1:])
    left, left_trust, left_margin = self._barrier(LEFT, model, x)
    right, right_trust, right_margin = self._barrier(RIGHT, model, x)
    left_gap, right_gap = (y - left) * across - HALF_WIDTH, (right - y) * across - HALF_WIDTH
    if left_trust > 0 and right_trust > 0:
      width = float(np.median(right - left))
      if not LANE_WIDTH[0] < width < LANE_WIDTH[1]:
        return 0.0
      room = np.maximum((left_gap + right_gap) / 2, 0.0) * ROOM_SHARE
      left_margin, right_margin = np.minimum(left_margin, room), np.minimum(right_margin, room)
    need = 2 / np.array(TIMES)[seen] ** 2
    push = [float(np.max(np.maximum(margin - gap, 0.0) * need)) * trust
            for margin, gap, trust in ((left_margin, left_gap, left_trust), (right_margin, right_gap, right_trust))]
    # The model plans its way back to the line for as long as it is pushed, so its path alone would carry the car past the middle
    half = sum(self.gaps) / 2 if left_trust > 0 and right_trust > 0 else math.inf
    for side in (LEFT, RIGHT):
      enough = max(min(ENOUGH[0], half), 0.0)
      push[side] *= float(np.interp(self.gaps[side], (enough, enough + ENOUGH[1] - ENOUGH[0]), (1, 0)))
    bend = float(np.max(np.abs(np.diff(heading)) / np.maximum(np.diff(x, prepend=0.0), 1.0)))
    most = MAX_ACCEL * float(np.interp(bend, BEND, (STRAIGHT, 1)))
    return float(np.clip(GAIN * (push[LEFT] - push[RIGHT]), -most, most))

  def update(self, model, v_ego: float, hands_off: bool) -> float:
    """With every new modelV2. hands_off: WhiskersPilot steers, and the driver neither steers nor signals nor changes lanes.
    Returns the curvature to add to the model's."""
    if not self.on:
      return 0.0
    if len(model.laneLines) != 4 or len(model.roadEdges) != 2 or len(model.position.x) < 2 or len(model.orientation.z) != len(model.position.x):
      self.reset()
      return 0.0
    for side in (LEFT, RIGHT):
      line, edge = model.laneLines[1 + side], model.roadEdges[side]
      sure = np.interp(model.laneLineProbs[1 + side], LINE_PROB, (0, 1)) * np.interp(model.laneLineStds[1 + side], LINE_STD, (1, 0))
      self.lines[side].update(line.y[0], float(sure))
      self.edges[side].update(edge.y[0], float(np.interp(model.roadEdgeStds[side], EDGE_STD, (1, 0))))
    if self.room:                       # otherwise the margin is the same on every road
      self._see_road(model)

    self.since_driver = self.since_driver + DT_MDL if hands_off else 0.0
    curvature = abs(model.action.desiredCurvature)
    if not math.isfinite(v_ego) or not math.isfinite(curvature):
      self.reset()
      return 0.0
    share = float(np.interp(v_ego, SPEED, (0, 1)) * np.interp(curvature, CURVATURE, (1, 0)))
    self.gaps = [(model.laneLines[1 + side] if self.uses_line(side) else model.roadEdges[side]).y[0] * (1 if side else -1) - HALF_WIDTH
                 for side in (LEFT, RIGHT)]
    if self.since_driver < HANDS_OFF or share <= 0.0:
      self.wanted = 0.0
    else:
      push = self._push(model)
      self.wanted = push * share if math.isfinite(push) else 0.0
    # Out of the driver's way quickly. Letting go more slowly than pushing was tried, and it swings more: the model answers a push that comes late
    step = MAX_JERK * DT_MDL * (1.0 if hands_off else 4.0)
    self.accel += float(np.clip(self.wanted - self.accel, -step, step))
    return self.accel / max(v_ego, SPEED[0]) ** 2


class LaneGuardControl:
  """The guard in controlsd: once per picture, only for the car it was made for, and gone for the rest of the drive if it fails."""

  def __init__(self, CP, params: Params):
    self.guard: LaneGuard | None = None
    self.curvature = 0.0
    self.new = self.ready = False
    try:
      if CP.carFingerprint == CAR and features.on(params, PARAM):
        self.guard = LaneGuard(room=features.on(params, ROOM_PARAM))
    except Exception:
      cloudlog.exception("the lane guard has no setting, and is off for this drive")

  def update(self, sm, lat_active: bool) -> float:
    """The curvature to add to the model's. Called with every step of controlsd, engaged or not."""
    if self.guard is None:
      return 0.0
    try:
      CS, model = sm['carState'], sm['modelV2']
      self.ready = bool(lat_active and not (CS.steeringPressed or CS.leftBlinker or CS.rightBlinker) and
                        model.meta.laneChangeState == log.LaneChangeState.off)
      if not lat_active:
        self.guard.accel = self.curvature = 0.0
      if sm.updated['modelV2']:
        curvature = self.guard.update(model, CS.vEgo, self.ready)
        self.curvature = curvature if math.isfinite(curvature) else 0.0
        self.new = True
      return self.curvature if lat_active else 0.0
    except Exception:
      cloudlog.exception("the lane guard failed, and is off for this drive")
      self.guard = None
      return 0.0

  def send(self, pm) -> None:
    if self.guard is None or not self.new:
      return
    self.new = False
    msg = messaging.new_message('whiskersLaneGuard', valid=True)
    state = msg.whiskersLaneGuard
    state.accel, state.wanted, state.ready = self.guard.accel, self.guard.wanted, self.ready
    for side, out in ((LEFT, state.left), (RIGHT, state.right)):
      line, edge = self.guard.lines[side].trust, self.guard.edges[side].trust
      out.edge = not self.guard.uses_line(side)
      out.trust = edge if out.edge else line
      out.gap = self.guard.gaps[side] if math.isfinite(self.guard.gaps[side]) else 0.0
    pm.send('whiskersLaneGuard', msg)
