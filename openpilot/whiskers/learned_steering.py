"""A small learned correction to the Sonata's steering feedforward (setting WhiskersLearnedSteering, off by default).

openpilot takes steering torque to be proportional to lateral acceleration, plus friction. learned_steering.json holds what a small net,
fitted to public drives of this car (openpilot/tools/whiskers/simcar_fit.py), found on top of that: a correction in m/s^2 from speed,
lat accel, lat jerk and road roll. It is added to the feedforward only, and never more than its bound; the feedback is untouched.
It is made odd (a left turn mirrors a right turn), so on a straight flat road it adds nothing and the car's own torque offset stays torqued's job.

Anything unexpected (another car, a damaged file, a number that isn't one) gives no correction, which is upstream's behavior.
Never tried in a car.
"""
import itertools
import json
import math
from pathlib import Path

import numpy as np

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

PARAM = "WhiskersLearnedSteering"
MODEL = Path(__file__).with_name("learned_steering.json")
MAX_BOUND = 0.6    # m/s^2, whatever the file says: a fifth of what full torque does, so the feedback can always undo it
CHECK_EVERY = 100  # calls, which is once a second in controlsd


class Net:
  def __init__(self, data: dict):
    self.shift, self.scale = np.array(data["shift"], np.float32), np.array(data["scale"], np.float32)
    self.weights = [np.array(w, np.float32) for w in data["weights"]]
    self.biases = [np.array(b, np.float32) for b in data["biases"]]
    self.bound = min(float(data["bound"]), MAX_BOUND)
    self.roll_sign = float(data["roll_sign"])
    self.car = str(data["car"])
    sizes = [len(self.shift)] + [len(b) for b in self.biases]
    if (sizes[0] != 4 or sizes[-1] != 1 or [w.shape for w in self.weights] != list(itertools.pairwise(sizes)) or
        not 0.0 <= self.bound or self.roll_sign not in (-1.0, 1.0) or
        not all(np.isfinite(x).all() for x in (self.shift, self.scale, *self.weights, *self.biases)) or (self.scale == 0).any()):
      raise ValueError("not a steering correction model")

  def __call__(self, v: float, lat_accel: float, jerk: float, roll: float) -> float:
    roll *= self.roll_sign
    x = (np.array([[v, lat_accel, jerk, roll], [v, -lat_accel, -jerk, -roll]], np.float32) - self.shift) / self.scale
    for w, b in zip(self.weights[:-1], self.biases[:-1], strict=True):
      x = np.tanh(x @ w + b)
    y = x @ self.weights[-1] + self.biases[-1]
    return float(np.clip((y[0, 0] - y[1, 0]) / 2, -self.bound, self.bound))


class LearnedSteering:
  """One per lateral controller. add() is its only hook"""

  def __init__(self, CP, params: Params | None = None, path: Path = MODEL):
    self.net: Net | None = None
    self.enabled, self.calls = False, 0
    try:
      self.params = params or Params()
      net = Net(json.loads(path.read_text()))
      if CP.carFingerprint == net.car:
        self.net = net
    except Exception:
      cloudlog.exception("learned steering: not used")

  def add(self, feedforward: float, v: float, lat_accel: float, jerk: float, roll: float) -> float:
    """The feedforward with the correction, or exactly as given while the setting is off or anything is wrong"""
    if self.net is None:
      return feedforward
    try:
      if self.calls % CHECK_EVERY == 0:
        self.enabled = self.params.get_bool(PARAM)
      self.calls += 1
      if not self.enabled or not all(math.isfinite(x) for x in (v, lat_accel, jerk, roll)):
        return feedforward
      correction = self.net(v, lat_accel, jerk, roll)
      return feedforward + correction if math.isfinite(correction) else feedforward
    except Exception:
      cloudlog.exception("learned steering: stopped")
      self.net = None
      return feedforward
