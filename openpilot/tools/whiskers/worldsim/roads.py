"""The road as the simulator knows it: a middle line with a lane around it, measured along (s) and to the right (d)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

LANE = 3.6


@dataclass(frozen=True)
class Ramp:
  """An on-ramp from the right: a road that comes nearer, then a lane beside ours, which narrows away at its end. m along the road, and to the right of
  our outer line."""
  start: float     # where it has reached ours
  end: float       # up to where its lane is a full one
  lane: float
  APPROACH = 150.0
  TAPER = 70.0
  APART = 9.0      # between the two roads where it comes into sight
  SHOULDER = 1.5

  def inner(self, s):
    return self.APART * np.clip((self.start - np.asarray(s, dtype=np.float64)) / self.APPROACH, 0, 1) ** 1.5

  def outer(self, s):
    return self.inner(s) + self.lane * np.interp(s, [self.end, self.end + self.TAPER], [1.0, 0.0])

  def middle(self, s):
    return self.inner(s) + self.lane / 2

  def there(self, s) -> np.ndarray:
    return (np.asarray(s) > self.start - self.APPROACH) & (np.asarray(s) < self.end + self.TAPER)


@dataclass
class Track:
  """The middle of the car's lane, every half meter or so. Other lanes are beside it."""
  s: np.ndarray                 # m along
  xy: np.ndarray                # (n, 2)
  yaw: np.ndarray               # unwrapped
  left: np.ndarray              # m from the middle to the lane's left line, positive
  right: np.ndarray             # and to its right line
  lanes_left: int = 0           # further lanes in our direction
  lanes_right: int = 0
  oncoming: bool = True         # the next one to the left of those is for oncoming traffic
  known: np.ndarray | None = None  # whether the lines are known there
  curvature: np.ndarray = field(init=False)

  def __post_init__(self):
    self.curvature = np.gradient(self.yaw, np.maximum(self.s, np.arange(len(self.s)) * 1e-6))

  @property
  def length(self) -> float:
    return float(self.s[-1])

  def heading(self, s: float) -> float:
    return float(np.interp(s, self.s, self.yaw))

  def at(self, s, d=0.0) -> np.ndarray:
    """Ground points s along and d to the right. Goes straight on before the start and after the end."""
    s, d = np.asarray(s, dtype=np.float64), np.asarray(d, dtype=np.float64)
    inside = np.clip(s, self.s[0], self.s[-1])
    x, y, h = (np.interp(inside, self.s, v) for v in (self.xy[:, 0], self.xy[:, 1], self.yaw))
    over = s - inside
    return np.stack((x + np.cos(h) * over - np.sin(h) * d, y + np.sin(h) * over + np.cos(h) * d), axis=-1)

  def locate(self, x: float, y: float, near: float, reach: float = 40.0) -> tuple[float, float]:
    """(s, d) of a point, looking around `near`."""
    a, b = np.searchsorted(self.s, (near - reach, near + reach))
    a, b = max(int(a) - 1, 0), min(int(b) + 1, len(self.s))
    i = a + int(np.argmin((self.xy[a:b, 0] - x) ** 2 + (self.xy[a:b, 1] - y) ** 2))
    h = self.yaw[i]
    dx, dy = x - self.xy[i, 0], y - self.xy[i, 1]
    return float(self.s[i] + math.cos(h) * dx + math.sin(h) * dy), float(-math.sin(h) * dx + math.cos(h) * dy)

  def lines(self, s: float) -> tuple[float, float]:
    """How far the lane reaches to the left and to the right of its middle."""
    return float(np.interp(s, self.s, self.left)), float(np.interp(s, self.s, self.right))

  def lines_known(self, s: float) -> bool:
    return self.known is None or bool(self.known[min(int(np.searchsorted(self.s, s)), len(self.s) - 1)])

  def lane_middle(self, lane: int, s: float) -> float:
    """d of the middle of another lane: -1 is the next one to the left."""
    left, right = self.lines(s)
    return lane * (left + right)


def even(s: np.ndarray, *columns: np.ndarray, step: float = 0.5) -> tuple[np.ndarray, ...]:
  """The same path with one point every `step` meters, without the places where the car stood."""
  keep = np.r_[True, np.diff(np.maximum.accumulate(s)) > 1e-3]
  s0 = s[keep]
  out = np.arange(s0[0], max(s0[-1], s0[0] + step), step)
  return out, *(np.interp(out, s0, c[keep]) if c.ndim == 1 else np.stack([np.interp(out, s0, c[keep, k]) for k in range(c.shape[1])], axis=1) for c in columns)


def made(curves: list[tuple[float, float]], width: float = LANE, ramp: float = 50.0, step: float = 0.5, **more) -> Track:
  """A road from (length, radius) pieces, radius 0 for straight and positive for a curve to the right, with an easement before each."""
  curvature: list[float] = []
  for length, radius in curves:
    target, start = (1.0 / radius if radius else 0.0), curvature[-1] if curvature else 0.0
    n = max(round(length / step), 1)
    k = min(round(ramp / step), n) if target != start else 0
    curvature += [*np.linspace(start, target, k), *np.full(n - k, target)]
  yaw = np.concatenate(([0.0], np.cumsum(curvature) * step))[:-1]
  xy = np.stack((np.cumsum(np.cos(yaw)), np.cumsum(np.sin(yaw))), axis=1) * step
  s = np.arange(len(yaw)) * step
  half = np.full(len(s), width / 2)
  return Track(s, xy - xy[0], yaw, half, half.copy(), **more)
