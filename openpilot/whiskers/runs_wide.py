"""Whether the car is really about to leave its place in a bend that takes all the steering has (WhiskersPilot): WhiskersRunsWide, for selfdrived.

openpilot says "Take Control, Turn Exceeds Steering Limit" as soon as the steering motor gives all it can and the car turns a fifth less than the model
asks. On the drives of 2026-12-29 that came four times. Twice the car never came nearer than 34 cm to the line on the outside of the bend, and once the text
stayed for two seconds after the car had caught up. So the alert now also waits for this: with the wheel as it is, the car would be over that line in AHEAD
seconds. Twice it would have been, and there the alert still comes.

* Where that line isn't seen, the model's own path takes its place: the car has to get OFF_PATH away from it within a second.
* Below 22 mph openpilot never looks, and a corner can be too tight for the steering motor there. When it has given its most for SLOW_SECONDS and the car
  still turns much less than the model asks, the alert comes too, because then the turn won't work without a hand. On eight recorded drives that is once,
  half a second before the driver took the wheel.
* Nor below 15 mph where the road goes straight on, since 2027-01-02: at 00000054 3:33 the driver had finished a turn and let go, the car was half a meter
  beside the middle, and the model pulled it back with all the motor has. Its path turned by 3 degrees in the next 20 m. In 79 real turns as slow as that
  it turned by less than STRAIGHT in 1 % of the pictures between a tenth and 85 % of the turn. The alert still comes if the car gets off that path,
  or if the path isn't known, and the time at the limit goes on counting, so that a turn that begins then is told at once.
* Not while a hand pushes against the motor, nor right after. At 00000051 3:32, where the road had no lines, the model's path cut in and the driver held the
  wheel back with 100 to 250, mostly just under what counts as a hand. The motor gave all it had, against him, and "Take Control" came twice.
* If anything here fails, the alert is openpilot's own for the rest of the drive.
"""
from __future__ import annotations

import math

import numpy as np

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

PARAM = "WhiskersRunsWide"

AHEAD = 0.7             # s
HALF_WIDTH = 0.93       # m, the Sonata's
LINE_SEEN = 0.4         # the model's certainty of a line
OFF_PATH = 0.5          # m, after a second
SLOW = (1.5, 10.0)      # m/s; faster it is openpilot's rule and this one
SLOW_SECONDS = 0.6
STRAIGHT_BELOW = 15 * CV.MPH_TO_MS
STRAIGHT, STRAIGHT_FOR = 5.0, 20.0  # degrees that the model's path turns at most, to the side it asks for, and over how many meters
ASKED = 0.012            # 1/m, at least: unwinding the wheel after a turn is no turn
AT_MOST = 0.97          # of the usual most torque
SHORT_OF = (0.008, 0.2)  # 1/m that the car turns less than asked, and the share of it
HAND_AGAINST = 100.0     # of the steering torque sensor, the other way than the model asks. 150 is a hand for openpilot
HAND_FOR = 1.0           # s after it


def off_path(model, curvature: float) -> float:
  """How far beside the model's path the car is in a second with the wheel as it is, m. Positive: it turns less than it should."""
  path = model.position
  if len(path.t) < 2 or len(path.x) != len(path.t):
    return 0.0
  x, y = float(np.interp(1.0, path.t, path.x)), float(np.interp(1.0, path.t, path.y))
  side = 1.0 if model.action.desiredCurvature > 0 else -1.0
  return side * (y - curvature * x ** 2 / 2)


def room_ahead(model, v_ego: float, curvature: float) -> float | None:
  """Meters between the car's side and the line on the outside of the bend in AHEAD seconds, with the wheel as it is. None if that line isn't seen."""
  side = 1.0 if model.action.desiredCurvature > 0 else -1.0  # to the right positive, and then the left line is the one outside
  if len(model.laneLines) != 4 or len(model.laneLineProbs) != 4:
    return None
  which = 1 if side > 0 else 2
  line = model.laneLines[which]
  if model.laneLineProbs[which] < LINE_SEEN or len(line.x) < 2:
    return None
  x = v_ego * AHEAD
  return side * (curvature * x ** 2 / 2 - float(np.interp(x, line.x, line.y))) - HALF_WIDTH


def straight_on(model) -> bool:
  """Whether the road doesn't turn to the side that is asked for: the model only wants to move the car over a little. False if that isn't known"""
  x, turned = model.position.x, model.orientation.z
  if len(x) < 2 or len(turned) != len(x):
    return False
  side = 1.0 if model.action.desiredCurvature > 0 else -1.0
  near = [side * z for at, z in zip(x, turned, strict=True) if at <= STRAIGHT_FOR]
  return math.degrees(max(*near, side * float(np.interp(STRAIGHT_FOR, x, turned)), 0.0)) < STRAIGHT


class RunsWide:
  def __init__(self, params: Params | None = None):
    self.on = features.on(params if params is not None else Params(), PARAM)
    self.slow = 0.0
    self.against = 0.0  # s left in which a hand that pushed against the motor counts

  def _failed(self) -> None:
    cloudlog.exception("runs_wide failed, and the alert is upstream's own for this drive")
    self.on = False

  def hand(self, torque: float, asked: float) -> None:
    """With every step. torque: of the driver's hand, to the left positive. asked: the curvature that the model wants, to the right positive"""
    self.against = HAND_FOR if torque * (1.0 if asked > 0 else -1.0) > HAND_AGAINST else max(self.against - DT_CTRL, 0.0)

  def leaving(self, model, v_ego: float, curvature: float) -> bool:
    """Asked when openpilot would show its alert: whether it is worth it."""
    if not self.on:
      return True
    if self.against > 0.0:
      return False
    try:
      room = room_ahead(model, v_ego, curvature)
      return room < 0.0 if room is not None else off_path(model, curvature) > OFF_PATH
    except Exception:
      self._failed()
      return True

  def slow_turn(self, model, v_ego: float, curvature: float, output: float, steering: bool) -> bool:
    """Asked with every step: whether the motor can't make a turn at a corner. output: of the steering controller. steering: it steers, and no hand does."""
    if not self.on:
      return False
    try:
      asked = model.action.desiredCurvature
      short = (asked - curvature) * (1.0 if asked > 0 else -1.0)
      missing = (steering and SLOW[0] < v_ego < SLOW[1] and abs(output) >= AT_MOST and abs(asked) > ASKED and
                 short > max(SHORT_OF[0], SHORT_OF[1] * abs(asked)) and self.against <= 0.0)
      self.slow = self.slow + DT_CTRL if missing else 0.0
      if self.slow < SLOW_SECONDS:
        return False
      return v_ego >= STRAIGHT_BELOW or off_path(model, curvature) > OFF_PATH or not straight_on(model)
    except Exception:
      self._failed()
      return False
