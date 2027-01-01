"""Finds the painted line to stop at, close ahead in the road camera's picture (WhiskersPilot). docs/whiskerspilot/ROAD-SIGNS.md

No network: the road is looked at from above, and a stop line or the edge of a crosswalk is a bright band across our lane, as wide as such lines are.
On the recorded drives they can be made out from some 9 to 17 m on, and only where there is paint: at most stop signs there was none. So a line never
makes the car stop. It only says where, for a stop that is already known. Farther than planned only through seen_line.py, and by little.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from openpilot.whiskers.road_signs import Eye

NEAREST, FARTHEST = 7.5, 25.0    # m ahead. By the time it is nearer, its place is known
STEP = 0.1                       # m
SEEN = 5.0                       # m of it that the picture has to show
HALF_LANE = 1.3                  # m to either side of the car's path that a line has to cross
WIDTHS = (0.3, 0.5, 0.7)         # m from edge to edge
BESIDE = 0.4                     # m before and behind it that have to be darker
CONTRAST = 0.10                  # of the road's brightness, and
LEAST = 7.0                      # this much of 255
ACROSS = 0.8                     # share of the width that has to have it
MAYBE = 0.6                      # with this share it may be a line, enough to not drive on over it
EVEN = 0.35                      # how much the road's brightness may vary beside the line: more is a shadow, a reflection or a car
SAME = 1.6                       # m between two looks at the same line: the car's nose dips when it brakes
LOOKS = 2
NEWEST = 0.5                     # share of the newest look, which is the closest one: at 00000007 2:17 the place came from 5.9 to 3.6 m nearer with each
SURELY = 0.6                     # of the looks at it
SIDES = 0.2                      # of its contrast, that the road before and behind a painted line may differ. At four real ones it was up to 0.15. At a
                                 # seam in the asphalt with the sun on one side it was 0.2 to 0.4, and that was taken for a line (0000003d 1:21, 2026-12-31)
SHOWN_TO = 10.5                  # m: farther away even a good line doesn't show. Three bright ones first did at 10 to 12 m (00000007 2:17, 6:27, 0000000d 0:49)
SHOWN_OF = 2.0                   # m of it, at least
SHOWN_LEAST = 40.0               # of 255, darker than this it is night or shade
SHOWN_EVEN = 0.9                 # share of the road that has to be even enough for a line to stand out


def from_above(rows: np.ndarray, first_row: int, eye: Eye, side: Callable[[np.ndarray], np.ndarray]) -> np.ndarray:
  """The road's brightness, every STEP m from NEAREST to FARTHEST ahead and across the lane. rows: the camera's picture from first_row on, where
  eye.cx and eye.cy are the full picture's. side(x): m to the right of straight ahead where the car will be"""
  x = np.arange(NEAREST, FARTHEST, STEP)
  y = np.arange(-HALF_LANE, HALF_LANE + 0.01, STEP)
  ahead = np.repeat(x[:, None], len(y), 1)
  point = np.stack([ahead, y[None] + np.asarray(side(x))[:, None], np.full_like(ahead, eye.height)], -1) @ eye.road_from_view
  u = eye.cx + eye.focal * point[..., 0] / point[..., 2]
  v = eye.cy + eye.focal * point[..., 1] / point[..., 2] - first_row
  left, top = np.floor(u).astype(int), np.floor(v).astype(int)
  inside = (left >= 0) & (top >= 0) & (left < rows.shape[1] - 1) & (top < rows.shape[0] - 1)
  left, top, right, down = np.where(inside, left, 0), np.where(inside, top, 0), u - left, v - top
  picture = rows.astype(np.float32, copy=False) if rows.dtype != np.uint8 else rows
  value = ((picture[top, left] * (1 - right) + picture[top, left + 1] * right) * (1 - down) +
           (picture[top + 1, left] * (1 - right) + picture[top + 1, left + 1] * right) * down)
  return np.where(inside, value, np.nan)


def find(road: np.ndarray, sure: bool = True) -> float | None:
  """m ahead of the nearest edge of the nearest line, None without one. road: from from_above. sure: False also takes what may be a seam"""
  seen = np.flatnonzero(np.isfinite(road).all(1))
  if len(seen) < SEEN / STEP or seen[-1] - seen[0] != len(seen) - 1:
    return None
  road = road[seen[0]:seen[-1] + 1]  # what is nearest may be below the picture
  nearest = NEAREST + float(seen[0]) * STEP
  total = np.vstack([np.zeros(road.shape[1]), np.cumsum(road, 0)])
  beside = round(BESIDE / STEP)
  best: tuple[float, float] | None = None
  for width in WIDTHS:
    w = round(width / STEP)
    start = np.arange(beside + 1, len(road) - w - beside - 1)
    line = (total[start + w] - total[start]) / w
    before = (total[start - 1] - total[start - 1 - beside]) / beside
    behind = (total[start + w + 1 + beside] - total[start + w + 1]) / beside
    around = np.maximum(before, behind)
    level = np.median(before, axis=1, keepdims=True)
    contrast = line - around
    share = (contrast > np.maximum(CONTRAST * around, LEAST)).mean(1)
    uneven = np.std(before, axis=1) / np.maximum(level[:, 0], 1.0)
    alike = np.abs(np.median(before, 1) - np.median(behind, 1)) <= SIDES * np.median(line - (before + behind) / 2, 1)
    good = np.flatnonzero((share >= (ACROSS if sure else MAYBE)) & (uneven < EVEN) & (alike | (not sure)))
    if len(good):
      # the best fit within half a meter of the nearest one
      near = good[good < good[0] + round(0.5 / STEP)]
      i = near[np.argmax(np.median(contrast[near], 1))]
      found = nearest + float(start[i]) * STEP, float(np.median(contrast[i]))
      if best is None or found[0] < best[0] - 0.5 or (found[1] > best[1] and found[0] < best[0] + 0.5):
        best = found
  return None if best is None else best[0]


def shown(road: np.ndarray) -> tuple[float, float]:
  """m ahead from where to where the picture shows the road so well that a line would have been found, (0, 0) if it doesn't"""
  road = road[:round((SHOWN_TO - NEAREST) / STEP)]
  seen = np.flatnonzero(np.isfinite(road).all(1))
  if len(seen) < SHOWN_OF / STEP or seen[-1] - seen[0] != len(seen) - 1:
    return 0.0, 0.0
  road = road[seen]
  level = np.median(road, 1)
  if np.median(level) < SHOWN_LEAST or (np.std(road, 1) < EVEN * np.maximum(level, 1.0)).mean() < SHOWN_EVEN:
    return 0.0, 0.0
  return NEAREST + float(seen[0]) * STEP, NEAREST + float(seen[-1]) * STEP


@dataclass
class _Line:
  place: float
  looks: int = 1
  sure: int = 1


class StopLine:
  """The line over several pictures. Places are on the odometer."""
  def __init__(self):
    self.lines: list[_Line] = []

  def look(self, distance: float | None, at: float, sure: bool = True) -> None:
    """sure: False for what may be a seam"""
    self.lines = [n for n in self.lines if n.place > at]
    if distance is None or not math.isfinite(distance):
      return
    place = at + distance
    same = next((n for n in self.lines if abs(n.place - place) < SAME), None)
    if same is None:
      self.lines.append(_Line(place, sure=int(sure)))
    else:
      same.looks += 1
      same.sure += sure
      same.place += (place - same.place) * max(1 / same.looks, NEWEST)

  @property
  def place(self) -> float | None:
    """The nearest one that was seen often enough, and most of the time surely"""
    return min((n.place for n in self.lines if n.sure >= LOOKS and n.sure >= SURELY * n.looks), default=None)
