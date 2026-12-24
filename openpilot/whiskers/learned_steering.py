"""A learned correction to the Sonata's steering feedforward (setting WhiskersLearnedSteering, off by default).

openpilot takes steering torque to be proportional to lateral acceleration, plus friction. learned_steering.json is sunnypilot's small
net for this car: neural_network_lateral_control/HYUNDAI_SONATA.json from github.com/sunnypilot/neural-network-data at commit
03cac2d30e111e0689c0429cb8c1fe6cb5a905af, unchanged, MIT (learned_steering.LICENSE). The code that reads it is WhiskersPilot's own.

On public drives it predicted the torque a low-speed curve takes clearly better than the proportional model (docs/whiskerspilot/SIMULATED-CAR.md).
Only what openpilot/tools/whiskers/simcar_fit.py measured is used here: no past or future values, made odd (a left turn mirrors a right
turn, so nothing is added on a straight flat road), added to the feedforward only, and never more than BOUND from the proportional model.
The feedback is untouched.

Anything unexpected (another car, a damaged file, a number that isn't one) gives no correction, which is upstream's behavior.
Never tried in a car.
"""
import itertools
import json
import math
from pathlib import Path

import numpy as np

from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

PARAM = "WhiskersLearnedSteering"
MODEL = Path(__file__).with_name("learned_steering.json")
CAR = "HYUNDAI_SONATA"
# m/s^2, about the car's own steering friction: the feedback can always undo it. With it, no speed came out more than 2% worse on public drives
BOUND = 0.25
JERK_SHARE, JERK_THRESHOLD = 0.3, 0.2  # as latcontrol_torque.py weighs the jerk for friction


class Net:
  """Fully connected layers from the model file: 18 inputs (speed, lat accel, jerk, roll, then past and future lat accel and roll) to torque"""

  def __init__(self, data: dict):
    self.mean = np.array(data["input_mean"], np.float32).reshape(-1)
    self.std = np.array(data["input_std"], np.float32).reshape(-1)
    self.layers = []
    for layer in data["layers"]:
      w = np.array(layer[next(k for k in layer if k.endswith("_W"))], np.float32).T
      b = np.array(layer[next(k for k in layer if k.endswith("_b"))], np.float32).reshape(-1)
      if layer["activation"] not in ("σ", "identity") or not (np.isfinite(w).all() and np.isfinite(b).all()):
        raise ValueError("not a steering model")
      self.layers.append((w, b, layer["activation"] == "σ"))
    shapes = [w.shape for w, _, _ in self.layers]
    sizes = [18] + [len(b) for _, b, _ in self.layers]
    if len(self.mean) != 18 or len(self.std) != 18 or sizes[-1] != 1 or shapes != list(itertools.pairwise(sizes)) or not (self.std > 0).all():
      raise ValueError("not a steering model")

  def __call__(self, x: np.ndarray) -> np.ndarray:
    x = (x - self.mean) / self.std
    for w, b, sigmoid in self.layers:
      x = x @ w + b
      if sigmoid:
        x = 1 / (1 + np.exp(-np.clip(x, -50, 50)))
    return x[:, 0]


def inputs(v: float, lat_accel: float, jerk: float, roll: float) -> np.ndarray:
  """Two rows, the turn and its mirror image. Past and future are taken to be as now"""
  rows = [[v, s * lat_accel, s * JERK_SHARE * jerk, s * roll] + [s * lat_accel] * 7 + [s * roll] * 7 for s in (1.0, -1.0)]
  return np.array(rows, np.float32)


class LearnedSteering:
  """One per lateral controller, so the setting is read once a drive. add() is its only hook"""

  def __init__(self, CP, params: Params | None = None, path: Path = MODEL):
    self.net: Net | None = None
    try:
      if CP.carFingerprint == CAR and (params or Params()).get_bool(PARAM):
        self.net = Net(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
      cloudlog.exception("learned steering: not used")

  def add(self, feedforward: float, v: float, lat_accel: float, jerk: float, roll: float, torque_params) -> float:
    """The feedforward (m/s^2) with the correction, or exactly as given while the setting is off or anything is wrong"""
    if self.net is None:
      return feedforward
    try:
      factor, friction = float(torque_params.latAccelFactor), float(torque_params.friction)
      if not all(math.isfinite(x) for x in (v, lat_accel, jerk, roll, factor, friction)) or factor <= 0:
        return feedforward
      torque = self.net(inputs(v, lat_accel, jerk, roll))
      learned = float(torque[0] - torque[1]) / 2 * factor
      proportional = lat_accel - roll * ACCELERATION_DUE_TO_GRAVITY + float(np.clip(JERK_SHARE * jerk / JERK_THRESHOLD, -1, 1)) * friction * factor
      correction = float(np.clip(learned - proportional, -BOUND, BOUND))
      return feedforward + correction if math.isfinite(correction) else feedforward
    except Exception:
      cloudlog.exception("learned steering: stopped")
      self.net = None
      return feedforward
