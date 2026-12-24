"""How the simulated Sonata's brakes, engine and steering answer: "simple", the few numbers the simulator has always used, or
"fitted", what simcar_fit.py found in public logs (sonata_fit.json). A seed draws one car from the spread between the cars in those logs.

Simple stays the default: on stops of cars the fit hadn't seen, it predicted the speed as well as the fitted one.
"""
import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FIT = Path(__file__).with_name("sonata_fit.json")
KINDS = ("simple", "fitted")
REGIMES = ("brake", "accel")
MEASURED_BRAKING = 4.0  # m/s^2. Public logs have no harder requests, so what the car does beyond is assumed, not measured


@dataclass(frozen=True)
class Response:
  delay: float                 # s
  tau: float                   # s, first-order lag
  gain: tuple[float, ...]      # by speed bin
  bias: tuple[float, ...]      # m/s^2 by speed bin


@dataclass(frozen=True)
class Longitudinal:
  brake: Response
  accel: Response
  speeds: tuple[float, ...]    # edges of the speed bins, m/s

  def regime(self, request: float) -> Response:
    return self.brake if request < 0 else self.accel

  def target(self, request: float, v: float) -> float:
    """What the car accelerates to, once the lag is over"""
    r = self.regime(request)
    b = int(np.clip(np.searchsorted(self.speeds, v, side="right") - 1, 0, len(r.gain) - 1))
    return r.gain[b] * request + r.bias[b]


@dataclass(frozen=True)
class Steering:
  delay: float
  tau: float
  factor: tuple[float, ...]    # lat accel at full torque, by speed bin
  speeds: tuple[float, ...]

  def lat_accel(self, torque: float, v: float) -> float:
    b = int(np.clip(np.searchsorted(self.speeds, v, side="right") - 1, 0, len(self.factor) - 1))
    return torque * self.factor[b]


def draw(rng: np.random.Generator | None, middle: float, spread: list[float]) -> float:
  """One car's value: the fit, scaled or shifted as far as the drawn car is from the middle one (spread: 10th, 50th, 90th percentile)"""
  if rng is None:
    return middle
  low, mid, high = spread
  return float(middle + np.interp(rng.uniform(), [0.0, 0.5, 1.0], [low - mid, 0.0, high - mid]))


def fitted(seed: int | None = None, path: Path = FIT) -> tuple[Longitudinal, Steering]:
  data = json.loads(path.read_text())
  rng = None if seed is None else np.random.default_rng(seed)
  responses = {}
  for name in REGIMES:
    r = data["long"][name]
    gain = draw(rng, r["spread"]["gain"][1], r["spread"]["gain"]) / r["spread"]["gain"][1]
    responses[name] = Response(max(draw(rng, r["delay"], r["spread"]["delay"]), 0.0), max(draw(rng, r["tau"], r["spread"]["tau"]), 0.02),
                               tuple(g * gain for g in r["gain"]), tuple(r["bias"]))
  s = data["steer"]
  scale = draw(rng, s["spread"]["factor"][1], s["spread"]["factor"]) / s["spread"]["factor"][1]
  steering = Steering(max(draw(rng, s["delay"], s["spread"]["delay"]), 0.0), max(draw(rng, s["tau"], s["spread"]["tau"]), 0.02),
                      tuple(f * scale for f in s["factor"]), tuple(s["speed_bins"]))
  return Longitudinal(responses["brake"], responses["accel"], tuple(data["speed_bins"])), steering


class Brakes:
  """The fitted car's brakes and engine, stepped every dt with what the controller asks"""

  def __init__(self, model: Longitudinal, dt: float):
    self.model, self.dt = model, dt
    self.history: deque[float] = deque([0.0] * (self.steps(model.brake) + self.steps(model.accel) + 1), maxlen=200)
    self.beyond_measured = False

  def steps(self, r: Response) -> int:
    return round(r.delay / self.dt)

  def step(self, request: float, v: float) -> tuple[float, float]:
    """(acceleration to move towards, lag in s)"""
    self.history.append(request)
    delayed = self.history[-1 - self.steps(self.model.regime(request))]
    self.beyond_measured |= delayed < -MEASURED_BRAKING
    return self.model.target(delayed, v), self.model.regime(delayed).tau
