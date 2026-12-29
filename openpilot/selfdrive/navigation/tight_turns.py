"""How far the steering wheel has to turn for the turns on the route (WhiskersPilot).

The map has the middle lines of roads, and at an intersection those meet in a sharp corner that no car follows. What cars do there was
measured on public drives of the 2020 to 2023 Sonata: 395 turns by 37 cars. Whatever the angle between the roads, people spread it over about
the same length of road, 18 m to the near side and 23 m across the other direction's lanes (both medians). So the tightest part of a turn is
the change of the road's direction within that length, divided by it. For a curve that is longer, that is simply the curve's own radius.

It is an estimate. Half of those drivers turned the wheel to within about 35 degrees of it, one in ten 90 degrees further, one in ten 70 less.
The limit it is compared with is a setting, see angle_limit(). Nothing here steers or brakes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE, cumulative_distance

LIMIT_PARAM = "WhiskersTightTurnAngle"
# degrees at the wheel, the same as in params_keys.h. The operator's choice after the first drives: at 90, where the Sonata's power steering reports a
# fault when it is asked for torque for longer, nearly every corner in town was announced
DEFAULT_LIMIT = 135
LIMIT_RANGE = (45, 450)

NEAR_SIDE = 18.0       # meters of road that a turn is spread over: to the right where people drive on the right...
FAR_SIDE = 23.0        # ...and to the left
CHORD = 10.0           # meters over which the road's direction is taken; jogs in the map's lines shorter than this are smoothed out
STEP = 1.0             # meters between two looks at the road
TIGHTEST_RADIUS = 5.0  # meters; the car can't turn in less, whatever the map says
WORTH_SAYING = 45.0    # degrees at the wheel; turns that need less aren't listed
SAME_TURN = 4.0        # meters between two parts of one turn

HORIZON = 1000.0       # meters ahead worth publishing
MAX_TURNS = 8


@dataclass(frozen=True)
class CarShape:
  """The Sonata's, unless the car says otherwise."""
  wheelbase: float = 2.84
  steer_ratio: float = 15.3

  @staticmethod
  def read(params: Params) -> CarShape:
    data = params.get("CarParamsPersistent")
    if not data:
      return CarShape()
    try:
      CP = messaging.log_from_bytes(data, car.CarParams)
    except Exception:
      cloudlog.exception("tight_turns: unreadable CarParams")
      return CarShape()
    known = 1.0 < CP.wheelbase < 10.0 and 5.0 < CP.steerRatio < 30.0  # neither is set for a car that wasn't recognized
    return CarShape(CP.wheelbase, CP.steerRatio) if known else CarShape()

  def wheel_angle(self, radius: float) -> float:
    """Degrees at the steering wheel for a circle this big, driven slowly."""
    return math.degrees(math.atan(self.wheelbase / max(radius, TIGHTEST_RADIUS))) * self.steer_ratio

  def radius(self, wheel_angle: float) -> float:
    return self.wheelbase / math.tan(math.radians(wheel_angle / self.steer_ratio))


@dataclass(frozen=True)
class Turn:
  start: float    # meters along the route, to where the wheel starts to turn
  end: float
  radius: float   # meters, where it is tightest
  heading: float  # degrees the road turns by, to the right positive
  angle: float    # degrees at the steering wheel


def angle_limit(params: Params) -> float:
  """Degrees at the steering wheel that the car is trusted with, 0 when the warning is off."""
  limit = params.get(LIMIT_PARAM)
  if limit is None:
    return float(DEFAULT_LIMIT)
  return float(min(max(limit, LIMIT_RANGE[0]), LIMIT_RANGE[1])) if limit > 0 else 0.0


def find_turns(path: np.ndarray, shape: CarShape = CarShape(), near_side: str = 'right') -> list[Turn]:
  """The turns along a (longitude, latitude) path that need a good part of the steering wheel, in order."""
  path = np.asarray(path, dtype=np.float64).reshape((-1, 2))
  if len(path) < 2 or not np.isfinite(path).all():
    return []
  steps = np.diff(path, axis=0) * METERS_PER_DEGREE
  steps[:, 0] *= np.cos(np.radians((path[:-1, 1] + path[1:, 1]) / 2))  # each at its own latitude, so that a long route isn't skewed
  length = np.linalg.norm(steps, axis=1)
  steps, length = steps[length > 0.01], length[length > 0.01]
  if not len(steps):
    return []
  # both ends go on straight, for as far as is looked at around a point
  margin = (CHORD + max(NEAR_SIDE, FAR_SIDE)) / 2 + STEP
  steps = np.concatenate((steps[:1] / length[0] * margin, steps, steps[-1:] / length[-1] * margin))
  points = np.r_[np.zeros((1, 2)), np.cumsum(steps, axis=0)]
  distance = np.r_[0.0, np.cumsum(np.linalg.norm(steps, axis=1))] - margin

  def heading(at: np.ndarray) -> np.ndarray:
    """Radians, clockwise, continuous: a full loop adds a full turn."""
    east, north = (np.interp(at + CHORD / 2, distance, points[:, axis]) - np.interp(at - CHORD / 2, distance, points[:, axis]) for axis in (0, 1))
    return np.unwrap(np.arctan2(east, north))

  at = np.arange(0.0, distance[-1] - margin + STEP, STEP)
  # one array for all three lookups keeps their full turns the same
  grid = np.arange(-FAR_SIDE / 2 - STEP, at[-1] + FAR_SIDE / 2 + 2 * STEP, STEP / 2)
  headings = heading(np.clip(grid, distance[0] + CHORD / 2, distance[-1] - CHORD / 2))
  curvature = {}
  for side, spread in (('near', NEAR_SIDE), ('far', FAR_SIDE)):
    curvature[side] = (np.interp(at + spread / 2, grid, headings) - np.interp(at - spread / 2, grid, headings)) / spread
  right, left = ('near', 'far') if near_side == 'right' else ('far', 'near')
  tight = 1.0 / shape.radius(WORTH_SAYING)

  turns = []
  for sign, values in ((1.0, curvature[right]), (-1.0, -curvature[left])):
    inside = np.flatnonzero(values > tight)
    if not len(inside):
      continue
    for part in np.split(inside, np.flatnonzero(np.diff(inside) * STEP > SAME_TURN) + 1):
      start, end = at[part[0]], at[part[-1]]
      radius = max(1.0 / float(values[part].max()), TIGHTEST_RADIUS)
      change = np.interp(end + CHORD, grid, headings) - np.interp(start - CHORD, grid, headings)
      turns.append(Turn(float(start), float(end), radius, math.degrees(sign * abs(change)), shape.wheel_angle(radius)))
  return sorted(turns, key=lambda turn: turn.start)


class RouteTurns:
  """The turns of a whole route, as seen from a place on it."""

  def __init__(self, steps: list[dict], geometry: list[np.ndarray], shape: CarShape = CarShape()):
    path = np.concatenate(geometry)
    near_side = next((step['driving_side'] for step in steps if step.get('driving_side') in ('left', 'right')), 'right')
    self.turns = find_turns(path, shape, near_side)
    starts = np.cumsum([0] + [len(g) for g in geometry[:-1]])
    self.step_start = cumulative_distance(path)[starts]

  def ahead(self, step: int, along: float) -> list[Turn]:
    """The turns in front of the car or around it, nearest first. Their start and end are meters from the car."""
    here = float(self.step_start[step]) + along
    return [Turn(turn.start - here, turn.end - here, turn.radius, turn.heading, turn.angle)
            for turn in self.turns if here < turn.end and turn.start < here + HORIZON][:MAX_TURNS]
