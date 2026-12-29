"""Keeps to the right on two-way roads without lane lines (setting WhiskersKeepRight).

Without lines the driving model drives down the middle of the pavement: on a 7 m wide road it leaves 1.7 m free at the right and has its left side over the
road's middle half of the time (measured on the operator's drives, docs/whiskerspilot/LANE-GUARD.md). Stay Between the Lines has nothing to go by there. This
adds a little to the model's steering, by the road's edges as the model reports them, so that the car sits about where it does on a road with a center line.

* Only where the model sees no line at either side of the car, and both edges well enough, a road's width apart.
* It is weak: at most 0.3 m/s^2, a third of what the wheel feels in an ordinary curve. That can't take the car much farther than a meter from where the
  model alone would drive, also if the edges are wrong.
* It lets go for the driver, for a turn signal, next to a car in the right blind spot, in turns at junctions, on a one-way road if the map says so, and
  when the model's path goes around something. It doesn't push into right curves.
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
from openpilot.whiskers.lane_guard import CAR

PARAM = "WhiskersKeepRight"
HALF_WIDTH = 0.93           # m, half of the Sonata, without its mirrors

# where the car belongs: its right side this far from the road's right edge
ROOM_SHARE = 0.65           # of what the right half of the road leaves beside the car
GAP = (0.8, 1.4)            # m, at least and at most: people walk and ride there

# when it is a road without lines
NO_LINE = (0.3, 0.45)       # how sure the model is of the surer line beside the car: from no line to a line
UNMARKED_RISE = 1.5         # seconds without lines until this counts in full...
UNMARKED_FALL = 0.5         # ...and with them until it doesn't at all
ROAD_WIDTH = (4.6, 5.4, 9.0, 10.5)  # m: too narrow for two cars, a road, and too wide to be sure what it is

# the road's edges, put together from many pictures
LOOK = (6.0, 9.0, 12.0, 15.0, 18.0, 22.0, 26.0)  # m ahead, where they are taken from each picture
EVERY = 2                   # pictures
KEEP = 20                   # of those: two seconds
EDGE_STD = (1.4, 2.4)       # m; right and left, less sure ones are left out
NEAR = 2.5                  # m along the road: what counts for a place
FEWEST = 6                  # points for a place
SPREAD = ((0.35, 0.7), (0.7, 1.4))  # m between them: from in full to not at all, right and left

TIMES = (1.0, 1.5, 2.0)     # seconds ahead on the model's path: where the room is looked at
BULGE = 0.25                # m that the right edge may be farther out than before, at once...
WIDEN = 0.1                 # ...and m/s after that: the mouth of a driveway or a parking bay isn't followed

# How hard it steers. The driving model goes back to its own place in the road with about 0.15 m/s^2 for each meter that it is away from it. And when the car
# moves over by a meter, the model sees the right edge come only 0.3 m closer and the left one go 0.6 m away. So steering until the edges are where they
# should be would go on past the place. This much for each meter that is missing at first ends up there, and can't end up far beyond.
GAIN = 0.3                  # 1/s^2
MOST_OFF = 1.0              # m
TOO_CLOSE = 0.8             # m beside the right edge, as the model sees it, which is often too far out: closer than this it steers back
MAX_JERK = 0.3              # m/s^3
SPEED = (4.0, 6.0, 18.0, 22.0)  # m/s
CURVATURE = (0.035, 0.05)   # 1/m, turns at junctions
# 1/m, now or in the next AHEAD seconds. In right curves the model drives closer to the right edge by itself, and reports that edge up to a meter farther out
# than it is (measured on a drawn road with a radius of 200 m), so there is no push toward it
RIGHT_CURVE = (0.002, 0.005)
HANDS_OFF = 1.0             # seconds after the driver has steered...
AFTER_LEFT = 10.0           # ...and to the left: they want more room at the right than this keeps
RISE, FALL = 1.5, 0.5       # seconds

# The model reports no parked car, cyclist or person beside the road, but its path goes around them: away from the right edge and toward the left one.
# Then this lets go. Little of that is the model's answer to being steered over: about 0.1 m, and up to 0.4 m now and then, with the full push and the car a
# meter from where the model alone would drive
AROUND = 0.3                # m, within...
AHEAD = 3.0                 # seconds
CUT = 0.15                  # of how far the road bends to the left in that time: the model cuts such curves over the middle of the road by about that much
OWN = 0.5                   # m for each m/s^2 that this steers: that answer
AROUND_LAG = 0.5            # seconds
GIVE_WAY = 6.0              # seconds after that...
BEND = 1.0                  # ...unless both edges have since turned out to go this many m to the left, and the path no farther: it was a curve, which the
IN_A_BEND = 1.5             # path knew before the edges did. Then it is these seconds

WITHIN = np.array((0.16, 0.5, 0.84))  # where an ordinary spread begins, its middle, and where it ends


class Edges:
  """The road's edges as points from the last pictures, moved along with the car."""

  def __init__(self):
    self.reset()

  def reset(self) -> None:
    self.points = np.zeros((2, 0, 2))
    self.weights = np.zeros((2, 0))
    self.turn = 0

  def move(self, distance: float, angle: float) -> None:
    if self.points.shape[1]:
      c, s = math.cos(angle), math.sin(angle)
      x, y = self.points[..., 0] - distance * math.cos(angle / 2), self.points[..., 1] - distance * math.sin(angle / 2)
      self.points = np.stack((c * x + s * y, c * y - s * x), axis=-1)

  def add(self, model) -> None:
    self.turn = (self.turn + 1) % EVERY
    if self.turn:
      return
    n = len(LOOK) * (KEEP - 1)
    new = np.stack([np.stack((LOOK, np.interp(LOOK, e.x, e.y)), axis=1) for e in model.roadEdges])
    far = 1 + (np.array(LOOK) / 15) ** 2
    weight = np.stack([(1 / (max(std, 0.25) ** 2 * far) if std < most else 0 * far) for std, most in zip(model.roadEdgeStds, EDGE_STD[::-1], strict=True)])
    self.points = np.concatenate((self.points[:, -n:], new), axis=1)
    self.weights = np.concatenate((self.weights[:, -n:], weight), axis=1)

  def beside(self, side: int, x: np.ndarray, y: np.ndarray, heading: np.ndarray) -> list[tuple[float, float] | None]:
    """For places on the road: (m from there to the edge, across the direction of driving, and how far the pictures disagree), or None without enough
    of them."""
    c, s = np.cos(heading)[:, None], np.sin(heading)[:, None]
    px, py = self.points[side, :, 0] - x[:, None], self.points[side, :, 1] - y[:, None]
    near, across = (np.abs(c * px + s * py) < NEAR) & (self.weights[side] > 0), (c * py - s * px) * (1 if side else -1)
    out: list[tuple[float, float] | None] = []
    for here, distance in zip(near, across, strict=True):
      i = here.nonzero()[0]
      if len(i) < FEWEST:
        out.append(None)
        continue
      distance = distance[i]
      order = distance.argsort()
      share = self.weights[side][i][order].cumsum()
      low, middle, high = distance[order][share.searchsorted(share[-1] * WITHIN)]
      out.append((float(middle), float(high - low) / 2))
    return out


def median(values) -> float:
  """Of a few numbers, much faster than numpy's."""
  values, n = sorted(values), len(values)
  return (values[n // 2] + values[(n - 1) // 2]) / 2


def going_around(model) -> tuple[float, float]:
  """How far the model's path goes from the right edge toward the left one, without cutting a curve, and how far the road bends to the left. Where only one
  of the edges comes or goes, it is the road that changes."""
  path, (left, right) = model.position, model.roadEdges
  x, y = np.interp(AHEAD, path.t, path.x), np.interp(AHEAD, path.t, path.y)
  bend_right, bend_left = np.interp(x, right.x, right.y) - right.y[0], np.interp(x, left.x, left.y) - left.y[0]
  bend = max(-max(bend_right, bend_left), 0.0)
  return float(min(bend_right, bend_left) - y - CUT * bend), float(bend)


class KeepRight:
  def __init__(self):
    self.edges = Edges()
    self.wait = HANDS_OFF               # seconds
    self.reset()

  def reset(self) -> None:
    self.edges.reset()
    self.unmarked = self.share = 0.0
    self.width = self.gap = self.room = 0.0
    self.right = math.nan
    self.accel = self.wanted = 0.0
    self.around = 0.0                   # m that the model's path goes over to the left
    self.yielding = 0.0                 # seconds that this still gives way

  def _road(self, model) -> list[tuple[float, float, float, float]]:
    """(m to the right edge, its spread, m to the left edge, its spread) for the places on the model's path where both are known."""
    path = model.position
    t = np.array(path.t)
    places = tuple(np.interp(TIMES, t, v) for v in (path.x, path.y, model.orientation.z))
    return [(*right, *left) for right, left in zip(self.edges.beside(1, *places), self.edges.beside(0, *places), strict=True) if right and left]

  def update(self, model, v_ego: float, curvature: float, hands_off: bool, to_the_left: bool = False) -> float:
    """With every new modelV2. curvature: what the car drives now. hands_off: WhiskersPilot steers, and nothing speaks against moving over.
    to_the_left: the driver steers that way. Returns the curvature to add to the model's."""
    self.wait = max(self.wait - DT_MDL, 0.0) if hands_off else max(self.wait, AFTER_LEFT if to_the_left else HANDS_OFF)
    if len(model.laneLineProbs) != 4 or len(model.roadEdges) != 2 or len(model.position.x) < 2 or len(model.orientation.z) != len(model.position.x) or \
       not all(math.isfinite(v) for v in (v_ego, curvature, model.action.desiredCurvature, *model.roadEdgeStds, *model.laneLineProbs)):
      self.reset()
      return 0.0
    bare = min(max((NO_LINE[1] - max(model.laneLineProbs[1], model.laneLineProbs[2])) / (NO_LINE[1] - NO_LINE[0]), 0.0), 1.0)
    if not bare and not self.unmarked and not self.accel:  # a road with lines: nearly all the time
      if self.edges.points.shape[1]:
        self.reset()
      return 0.0
    around, bend = going_around(model)
    if not (math.isfinite(around) and math.isfinite(bend)):
      self.reset()
      return 0.0
    self.edges.move(v_ego * DT_MDL, v_ego * curvature * DT_MDL)
    self.edges.add(model)
    self.unmarked += min(max(bare - self.unmarked, -DT_MDL / UNMARKED_FALL), DT_MDL / UNMARKED_RISE)

    share, push = 0.0, 0.0
    road = self._road(model) if self.unmarked > 0 and v_ego > SPEED[0] else []
    if road:
      rights, right_spreads, lefts, left_spreads = zip(*road, strict=True)
      width, step = median([right + left for right, left in zip(rights, lefts, strict=True)]), WIDEN * DT_MDL
      if not self.width:
        self.width, self.right = width, median(rights)
      self.width += min(max(width - self.width, -3 * step), 3 * step)
      # Farther out than it was, and that isn't the car moving over: the road has become wider
      right = median([min(right, max(self.right, self.width - left) + BULGE) for right, left in zip(rights, lefts, strict=True)])
      self.right = min(self.right + step, right)
      self.gap = min(max(ROOM_SHARE * (self.width / 2 - 2 * HALF_WIDTH), GAP[0]), GAP[1])
      self.room = room = right - HALF_WIDTH
      path = model.position
      bend_right = max(model.action.desiredCurvature, float(np.interp(AHEAD, path.t, model.orientation.z)) / max(v_ego * AHEAD, 1.0))
      missing = max(room - self.gap, 0.0) * float(np.interp(bend_right, RIGHT_CURVE, (1, 0)))
      push = GAIN * min(max(missing + min(room - TOO_CLOSE, 0.0), -MOST_OFF), MOST_OFF)
      share = float(np.interp(median(right_spreads), SPREAD[0], (1, 0)) * np.interp(median(left_spreads), SPREAD[1], (1, 0)) *
                    np.interp(self.width, ROAD_WIDTH, (0, 1, 1, 0)))
    else:
      self.width = self.gap = self.room = 0.0
    self.share += min(max(share - self.share, -DT_MDL / FALL), DT_MDL / RISE)
    use = self.share * self.unmarked * float(np.interp(v_ego, SPEED, (0, 1, 1, 0)) * np.interp(abs(model.action.desiredCurvature), CURVATURE, (1, 0)))
    self.around += (around - self.around) * DT_MDL / AROUND_LAG
    self.yielding = GIVE_WAY if self.around - OWN * self.accel > AROUND else max(self.yielding - DT_MDL, 0.0)
    if bend > BEND and around < 0:
      self.yielding = min(self.yielding, IN_A_BEND)
    self.wanted = push * use if not self.wait and not self.yielding and math.isfinite(push * use) else 0.0
    step = MAX_JERK * DT_MDL * (1.0 if hands_off else 4.0)
    self.accel += min(max(self.wanted - self.accel, -step), step)
    return self.accel / max(v_ego, SPEED[1]) ** 2


class KeepRightControl:
  """Keeping right in controlsd: once per picture, only for the car it was made for, and gone for the rest of the drive if it fails."""

  def __init__(self, CP, params: Params):
    self.keeper: KeepRight | None = None
    self.curvature = 0.0
    self.new = self.ready = False
    try:
      if CP.carFingerprint == CAR and features.on(params, PARAM):
        self.keeper = KeepRight()
    except Exception:
      cloudlog.exception("keeping right has no setting, and is off for this drive")

  @property
  def services(self) -> list[str]:
    return [] if self.keeper is None else ['whiskersRoad']

  def update(self, sm, lat_active: bool, curvature: float) -> float:
    """The curvature to add to the model's. Called with every step of controlsd, engaged or not. curvature: what the car drives now."""
    if self.keeper is None:
      return 0.0
    try:
      CS, model = sm['carState'], sm['modelV2']
      if not lat_active:
        self.keeper.accel = self.curvature = 0.0
      if sm.updated['modelV2']:
        one_way = sm.alive['whiskersRoad'] and sm.valid['whiskersRoad'] and sm['whiskersRoad'].oneWay
        self.ready = bool(lat_active and not (CS.steeringPressed or CS.leftBlinker or CS.rightBlinker or CS.rightBlindspot or one_way) and
                          model.meta.laneChangeState == log.LaneChangeState.off)
        # carState's steering torque is positive to the left
        added = self.keeper.update(model, CS.vEgo, curvature, self.ready, bool(lat_active and CS.steeringPressed and CS.steeringTorque > 0))
        self.curvature = added if math.isfinite(added) else 0.0
        self.new = True
      return self.curvature if lat_active else 0.0
    except Exception:
      cloudlog.exception("keeping right failed, and is off for this drive")
      self.keeper = None
      return 0.0

  def send(self, pm) -> None:
    if self.keeper is None or not self.new:
      return
    self.new = False
    msg = messaging.new_message('whiskersKeepRight', valid=True)
    state, keeper = msg.whiskersKeepRight, self.keeper
    state.accel, state.wanted, state.ready = keeper.accel, keeper.wanted, self.ready
    state.unmarked, state.trust, state.width, state.target = keeper.unmarked, keeper.share, keeper.width, keeper.gap
    state.gap = keeper.room
    state.givingWay = keeper.yielding > 0
    pm.send('whiskersKeepRight', msg)
