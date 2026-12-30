"""Keeps to the right on two-way roads without lane lines (setting WhiskersKeepRight).

Without lines the driving model drives down the middle of the pavement: on the operator's road it has its left side over the middle a third of the time
outside tight curves (measured, docs/whiskerspilot/LANE-GUARD.md). Stay Between the Lines has nothing to go by there. This adds a little to the model's
steering, by the road's edges as the model reports them, so that the car sits about where it does on a road with a center line.

* Only where the model sees no line at either side of the car, and both edges well enough, a road's width apart.
* It is weak: at most 0.3 m/s^2, a third of what the wheel feels in an ordinary curve. That can't take the car much farther than a meter from where the
  model alone would drive, also if the edges are wrong.
* It lets go for the driver, for a turn signal, next to a car in the right blind spot, in turns at junctions, on a one-way road if the map says so, and
  when the model's path goes around something. It doesn't push to the right in tight curves.
* It takes on some of the driver's own place: each time they steer to the left there and let go, it asks for half of what they have more at the right, for the
  rest of the drive. On 2026-12-29 the driver did that at seven places on such roads. At four of them this hadn't steered at all.
* With the route model it steers half as much. That model turns a push into a swing: with all of it the car went up to 2.7 m to the right on a recorded winding
  road, where it stays within 0.8 m when nobody pushes it.
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from itertools import accumulate, pairwise

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers import features
from openpilot.whiskers.lane_guard import CAR
from openpilot.whiskers.models import ROUTE_MODELS, STOCK

PARAM = "WhiskersKeepRight"
HALF_WIDTH = 0.93           # m, half of the Sonata, without its mirrors

# where the car belongs: its right side this far from the road's right edge
ROOM_SHARE = 0.65           # of what the right half of the road leaves beside the car
GAP = (0.8, 1.4)            # m, at least and at most: people walk and ride there
MORE = 0.6                  # m that the driver can add to that at most, and never so much that the car's left side is over the road's middle
NUDGE = 0.3                 # s: shorter isn't steering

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
# The model takes gravel and leaves beside the pavement for road. Against the pavement's real end in the pictures of three drives, the right edge was 0.03 m too
# far out where the model called itself sure to 0.35 m, 0.3 m at 0.65 and 0.7 m at 1.1 and more, half of the time by more than that. So it counts as nearer:
OUT = (0.35, 1.2, 1.2)      # by this much for each meter that the model is less sure than this, and at most by so many m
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
ROUTE_GAIN = 0.15           # with the route model
MOST_OFF = 1.0              # m
TOO_CLOSE = 0.5             # m beside the right edge: closer than this it steers back
MAX_JERK = 0.3              # m/s^3
SPEED = (4.0, 6.0, 18.0, 22.0)  # m/s
CURVATURE = (0.035, 0.05)   # 1/m, turns at junctions
# 1/m, now or in the next AHEAD seconds: no push toward the right edge in tight curves. In right ones the model drives closer to it by itself. In left ones it
# reports that edge up to 1.4 m farther out than the pavement ends, and drives within 0.2 m of that end without being pushed
RIGHT_CURVE = (0.002, 0.005)
LEFT_CURVE = (0.004, 0.0075)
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

WITHIN = (0.16, 0.5, 0.84)  # where an ordinary spread begins, its middle, and where it ends


def at(x: float, xs, ys) -> float:
  """np.interp for one number, with its arithmetic. Much faster for lists as short as these."""
  k = bisect_right(xs, x)
  if k == 0:
    return ys[0]
  if k == len(xs) or xs[k - 1] == x:
    return ys[k - 1]
  return (ys[k] - ys[k - 1]) / (xs[k] - xs[k - 1]) * (x - xs[k - 1]) + ys[k - 1]


T_GRID, X_GRID = (np.float32(grid).tolist() for grid in (ModelConstants.T_IDXS, ModelConstants.X_IDXS))  # as they come in a modelV2, in every one


def spots(places, xs) -> list[tuple[int, float, float]]:
  """For values at these places, from the model's lists of 33: at(place, xs, ys) is of(spot, ys), and that is most of the work done once."""
  found = [bisect_right(xs, place) for place in places]
  return [(k, xs[k] - xs[k - 1], place - xs[k - 1]) for place, k in zip(places, found, strict=True)]


def of(spot: tuple[int, float, float], ys: list[float]) -> float:
  k, step, off = spot
  return (ys[k] - ys[k - 1]) / step * off + ys[k - 1]


LATER, SOON, OUT_THERE = spots([AHEAD], T_GRID)[0], spots(TIMES, T_GRID), spots(LOOK, X_GRID)
POINTS = KEEP * len(LOOK)
FAR = 1 + (np.array(LOOK) / 15) ** 2
GROUPS = np.arange(1, 2 * len(TIMES)) * POINTS  # where each place of each side begins, in one row of all


class Picture:
  """What this needs of a modelV2, as lists. Reading one from a message takes longer than anything done with it here, so each is read once."""

  def __init__(self, model):
    self.x, self.y, self.heading = list(model.position.x), list(model.position.y), list(model.orientation.z)
    self.edges = [list(edge.y) for edge in model.roadEdges]
    self.whole = len(self.edges) == 2 and all(len(values) == len(T_GRID) for values in (self.x, self.y, self.heading, *self.edges))


class Edges:
  """The road's edges as points from the last pictures, moved along with the car."""

  def __init__(self):
    self.reset()

  def reset(self) -> None:
    self.x = np.zeros((2, POINTS))          # left and right edge, m ahead of the car and m to its right
    self.y = np.zeros((2, POINTS))
    self.weights = np.zeros((2, POINTS))    # 0: no point
    self.each = np.zeros(2 * len(TIMES) * POINTS)  # the same, once for each of the places that are looked at
    self.counts = self.weights[:, None] > 0
    self.turn = self.next = 0
    self.empty = True

  def move(self, distance: float, angle: float) -> None:
    if not self.empty:
      c, s, x, y = math.cos(angle), math.sin(angle), self.x, self.y
      x -= distance * math.cos(angle / 2)
      y -= distance * math.sin(angle / 2)
      aside = s * x
      x *= c
      x += s * y
      y *= c
      y -= aside

  def add(self, picture: Picture, stds: list[float]) -> None:
    self.turn = (self.turn + 1) % EVERY
    if self.turn:
      return
    new = slice(self.next, self.next + len(LOOK))
    self.next = new.stop % POINTS
    self.empty = False
    self.x[:, new] = LOOK
    for side, (std, most) in enumerate(zip(stds, EDGE_STD[::-1], strict=True)):  # left and right, as the model has them
      std_ = max(std, 0.25)
      self.y[side, new] = [of(spot, picture.edges[side]) for spot in OUT_THERE]
      if side:
        self.y[side, new] -= min(max(std - OUT[0], 0.0) * OUT[1], OUT[2])
      self.weights[side, new] = 1 / (std_ * std_ * FAR) if std < most else 0.0
    self.counts = self.weights[:, None] > 0
    self.each = np.repeat(self.weights, len(TIMES), axis=0).ravel()

  def beside(self, x: np.ndarray, y: np.ndarray, heading: np.ndarray) -> list[list[tuple[float, float] | None]]:
    """For places on the road, to the left and to the right edge: (m from there to it, across the direction of driving, and how far the pictures disagree),
    or None without enough of them."""
    c, s = np.cos(heading)[:, None], np.sin(heading)[:, None]
    px, py = self.x[:, None] - x[:, None], self.y[:, None] - y[:, None]
    along = c * px
    along += s * py
    near = np.flatnonzero((np.abs(along, out=along) < NEAR) & self.counts)
    py *= c
    px *= s
    py -= px
    begin = [0, *np.searchsorted(near, GROUPS).tolist(), len(near)]
    distance = py.ravel()[near]
    distance[:begin[len(TIMES)]] *= -1      # to the left
    distance, weights = distance.tolist(), self.each[near].tolist()
    middles = [self._middle(distance[a:b], weights[a:b]) for a, b in pairwise(begin)]
    return [middles[:len(TIMES)], middles[len(TIMES):]]

  @staticmethod
  def _middle(distance: list[float], weights: list[float]) -> tuple[float, float] | None:
    if len(distance) < FEWEST:
      return None
    points = sorted(zip(distance, weights, strict=True))
    share = list(accumulate([w for _, w in points]))
    low, middle, high = [points[bisect_left(share, share[-1] * part)][0] for part in WITHIN]
    return middle, (high - low) / 2


def median(values) -> float:
  """Of a few numbers, much faster than numpy's."""
  values, n = sorted(values), len(values)
  return (values[n // 2] + values[(n - 1) // 2]) / 2


def going_around(picture: Picture) -> tuple[float, float]:
  """How far the model's path goes from the right edge toward the left one, without cutting a curve, and how far the road bends to the left. Where only one
  of the edges comes or goes, it is the road that changes."""
  left, right = picture.edges
  x, y = of(LATER, picture.x), of(LATER, picture.y)
  bend_right, bend_left = at(x, X_GRID, right) - right[0], at(x, X_GRID, left) - left[0]
  bend = max(-max(bend_right, bend_left), 0.0)
  return min(bend_right, bend_left) - y - CUT * bend, bend


class KeepRight:
  def __init__(self):
    self.edges = Edges()
    self.wait = HANDS_OFF               # seconds
    self.gain = GAIN
    self.more = 0.0                     # m that the driver wants more at the right than this would keep. For the whole drive
    self.reset()

  def reset(self) -> None:
    self.edges.reset()
    self.hand = [0.0, 0.0]              # seconds that the driver has been steering now, to the left and to the right
    self.unmarked = self.share = 0.0
    self.width = self.gap = self.room = 0.0
    self.right = math.nan
    self.accel = self.wanted = 0.0
    self.around = 0.0                   # m that the model's path goes over to the left
    self.yielding = 0.0                 # seconds that this still gives way

  def _road(self, picture: Picture) -> list[tuple[float, float, float, float]]:
    """(m to the right edge, its spread, m to the left edge, its spread) for the places on the model's path where both are known."""
    lefts, rights = self.edges.beside(*(np.array([of(spot, values) for spot in SOON]) for values in (picture.x, picture.y, picture.heading)))
    return [(*right, *left) for right, left in zip(rights, lefts, strict=True) if right and left]

  def _follow_the_driver(self, to_the_left: bool, to_the_right: bool, usual: float) -> None:
    """usual: the room at the right that this would keep, m. When the driver lets go of the wheel, the room there is now is where they wanted the car."""
    if to_the_left or to_the_right:
      self.hand[0 if to_the_left else 1] += DT_MDL
      return
    left, right = self.hand
    self.hand = [0.0, 0.0]
    if max(left, right) < NUDGE:
      return
    chosen = min(max(self.room - usual, 0.0), MORE, max(self.width / 2 - 2 * HALF_WIDTH - usual, 0.0))
    if (left > right) == (chosen > self.more):  # what they did and where the car is now tell the same
      self.more += (chosen - self.more) / 2

  def update(self, model, v_ego: float, curvature: float, hands_off: bool, to_the_left: bool = False, to_the_right: bool = False) -> float:
    """With every new modelV2. curvature: what the car drives now. hands_off: WhiskersPilot steers, and nothing speaks against moving over.
    to_the_left, to_the_right: the driver steers that way. Returns the curvature to add to the model's."""
    self.wait = max(self.wait - DT_MDL, 0.0) if hands_off else max(self.wait, AFTER_LEFT if to_the_left else HANDS_OFF)
    lines, stds, wanted = list(model.laneLineProbs), list(model.roadEdgeStds), model.action.desiredCurvature
    if len(lines) != 4 or len(stds) != 2 or not all(map(math.isfinite, (v_ego, curvature, wanted, *stds, *lines))):
      self.reset()
      return 0.0
    bare = min(max((NO_LINE[1] - max(lines[1], lines[2])) / (NO_LINE[1] - NO_LINE[0]), 0.0), 1.0)
    if not bare and not self.unmarked and not self.accel:  # a road with lines: nearly all the time
      if not self.edges.empty:
        self.reset()
      return 0.0
    picture = Picture(model)
    around, bend = going_around(picture) if picture.whole else (math.nan, 0.0)
    if not (math.isfinite(around) and math.isfinite(bend)):
      self.reset()
      return 0.0
    self.edges.move(v_ego * DT_MDL, v_ego * curvature * DT_MDL)
    self.edges.add(picture, stds)
    self.unmarked += min(max(bare - self.unmarked, -DT_MDL / UNMARKED_FALL), DT_MDL / UNMARKED_RISE)

    share, push = 0.0, 0.0
    road = self._road(picture) if self.unmarked > 0 and v_ego > SPEED[0] else []
    if road:
      rights, right_spreads, lefts, left_spreads = zip(*road, strict=True)
      width, step = median([right + left for right, left in zip(rights, lefts, strict=True)]), WIDEN * DT_MDL
      if not self.width:
        self.width, self.right = width, median(rights)
      self.width += min(max(width - self.width, -3 * step), 3 * step)
      # Farther out than it was, and that isn't the car moving over: the road has become wider
      right = median([min(right, max(self.right, self.width - left) + BULGE) for right, left in zip(rights, lefts, strict=True)])
      self.right = min(self.right + step, right)
      usual = min(max(ROOM_SHARE * (self.width / 2 - 2 * HALF_WIDTH), GAP[0]), GAP[1])
      self.room = room = right - HALF_WIDTH
      if self.unmarked >= 1.0:
        self._follow_the_driver(to_the_left, to_the_right, usual)
      self.gap = usual + min(self.more, max(self.width / 2 - 2 * HALF_WIDTH - usual, 0.0))
      coming = of(LATER, picture.heading) / max(v_ego * AHEAD, 1.0)
      missing = max(room - self.gap, 0.0) * at(max(wanted, coming), RIGHT_CURVE, (1.0, 0.0)) * at(max(-wanted, -coming), LEFT_CURVE, (1.0, 0.0))
      push = self.gain * min(max(missing + min(room - TOO_CLOSE, 0.0), -MOST_OFF), MOST_OFF)
      share = at(median(right_spreads), SPREAD[0], (1.0, 0.0)) * at(median(left_spreads), SPREAD[1], (1.0, 0.0))
      share *= at(self.width, ROAD_WIDTH, (0.0, 1.0, 1.0, 0.0))
    else:
      self.width = self.gap = self.room = 0.0
      self.hand = [0.0, 0.0]
    self.share += min(max(share - self.share, -DT_MDL / FALL), DT_MDL / RISE)
    use = self.share * self.unmarked * (at(v_ego, SPEED, (0.0, 1.0, 1.0, 0.0)) * at(abs(wanted), CURVATURE, (1.0, 0.0)))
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
    return [] if self.keeper is None else ['whiskersRoad', 'whiskersModelState']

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
        active = sm['whiskersModelState'].activeModel if sm.alive['whiskersModelState'] and sm.valid['whiskersModelState'] else ""
        self.keeper.gain = GAIN if active == STOCK else ROUTE_GAIN
        signals = CS.leftBlinker or CS.rightBlinker or CS.rightBlindspot
        self.ready = bool(lat_active and (active == STOCK or active in ROUTE_MODELS) and not (CS.steeringPressed or signals or one_way) and
                          model.meta.laneChangeState == log.LaneChangeState.off)
        # carState's steering torque is positive to the left
        hand = lat_active and CS.steeringPressed
        added = self.keeper.update(model, CS.vEgo, curvature, self.ready, bool(hand and CS.steeringTorque > 0), bool(hand and CS.steeringTorque < 0))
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
