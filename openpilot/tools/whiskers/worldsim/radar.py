"""A radar as untidy as the Sonata's (99110-L0000), for --real-radar. The numbers are from 93 public minutes with its object reports, 112 km above 27 mph:

- A standing car is reported from 62 to 164 m on, 104 m in the middle. A moving one a little earlier.
- Things that stand in line with the lane without being a car, such as bridges and signs: 6 to 10 in a km, from 90 to 165 m away until 0 to 145 m, 1.7 s in
  the middle.
- An object keeps its number for 6 s in the middle, then the same car goes on under a new one.
- The distance comes in steps of 0.1 m, the side is off by 0.1 to 0.2 m, the speed by 0.05 m/s."""
from dataclasses import dataclass

import numpy as np

THINGS_IN_A_KM = 8.0
KEEPS_NUMBER = 6.0     # s
STANDS = 1.0           # m/s


@dataclass
class Thing:
  s: float      # where along the road
  first: float  # m, seen from this distance on
  last: float   # until this one
  side: float   # m right of the car's path when it is seen first
  drift: float  # m further to the side by the time it is gone


class RealRadar:
  def __init__(self, seed: int, start: float, length: float):
    self.rng = np.random.default_rng([seed, 99110])
    self.first: dict[int, float] = {}
    self.numbers: dict[object, int] = {}
    self.given = 0
    rng, self.things = self.rng, []
    for s in np.sort(rng.uniform(start, start + length, rng.poisson(THINGS_IN_A_KM * length / 1000))):
      first = rng.uniform(90.0, 165.0)
      self.things.append(Thing(s, first, rng.uniform(0.0, 0.85 * first), rng.uniform(-0.9, 0.9), rng.normal(0.0, 2.0)))

  def _number(self, key: object, dt: float) -> int:
    if key not in self.numbers or self.rng.random() < dt / KEEPS_NUMBER * np.log(2):
      self.given = self.given % 250 + 1
      self.numbers[key] = self.given
    return self.numbers[key]

  def _point(self, key: object, ahead: float, right: float, v: float, dt: float) -> tuple[int, float, float, float]:
    e = self.rng.normal(size=3)
    return self._number(key, dt), round(float(ahead + 0.05 * e[0]), 1), float(right + 0.12 * e[1]), float(v + 0.05 * e[2])

  def points(self, cars: list[tuple[int, float, float, float]], s: float, v_ego: float, far: float, dt: float) -> list[tuple[int, float, float, float]]:
    """cars: number, m ahead of the bumper, m to the right, relative speed, for the exact radar"""
    out, there = [], set()
    for k, ahead, right, v in cars:
      if k not in self.first:
        self.first[k] = self.rng.triangular(60.0, 104.0, 165.0) if v + v_ego < STANDS else self.rng.uniform(100.0, 168.0)
      if ahead < min(self.first[k], far):
        there.add(k)
        out.append(self._point(k, ahead, right, v, dt))
    for i, x in enumerate(self.things):
      ahead = x.s - s
      if x.last < ahead < min(x.first, far):
        there.add(("thing", i))
        out.append(self._point(("thing", i), ahead, x.side + x.drift * (x.first - ahead) / max(x.first - x.last, 1.0), -v_ego, dt))
    self.numbers = {k: n for k, n in self.numbers.items() if k in there}
    return out
