"""Does the wheel swing by itself while it is steered by angle, and at what speed? For WhiskersSpasResult, it changes nothing about the driving (WhiskersPilot).

A wobble: the wheel goes back and forth SWINGS times in a row, each within a second, by more than it does with the usual torque. How much that is comes from
recorded drives with torque and no hand on the wheel: with these limits it finds none in 141 minutes at 30 to 45 mph, none faster than that, and 7 in 28 minutes
below 25 mph. None on the first drive by angle either (0x42, up to 18 mph).

For every 5 mph there is also how much the wheel, the angle asked for and the torque sensor swing around their mean of one second (rms), wobble or not.
"""
import math
from collections import deque

import numpy as np

from opendbc.car import DT_CTRL

SPEEDS, DEGREES = (15.0, 25.0), (2.0, 0.75)  # mph, to either side
SWINGS = 4
LONGEST = round(1.0 / DT_CTRL)
MIDDLE = round(0.5 / DT_CTRL)
NAMES = ("wheelRms", "askedRms", "torqueRms")


class Wobble:
  def __init__(self):
    self.speeds: dict[str, dict] = {}
    self.sums: dict[str, list[float]] = {}
    self.first: float | None = None  # the lowest mph at which it wobbled
    self.worst: dict | None = None
    self.reset()

  def reset(self) -> None:
    """It doesn't steer by angle any more"""
    self.window: deque[tuple[float, ...]] = deque(maxlen=2 * MIDDLE + 1)
    self.total = [0.0, 0.0, 0.0]
    self.seen: deque[tuple[float, ...]] = deque(maxlen=SWINGS * LONGEST)
    self.step = self.swings = self.turned_at = self.far_at = 0
    self.begins = 0                  # step of the first of these swings
    self.side = 0                    # where the wheel goes: 1 or -1, 0 if it isn't known yet
    self.far: float | None = None    # how far it has come to that side
    self.other, self.other_at = 0.0, 0  # and to the other one, until the side is known
    self.wobbles = False

  def update(self, mph: float, wheel: float, asked: float, torque: float) -> dict | None:
    """Every 10 ms while it steers by angle. Returns what is to be noted when a wobble begins"""
    self.step += 1
    mph = max(float(mph), 0.0)
    now = (float(wheel), float(asked), float(torque))
    self.seen.append(now)
    self.around_the_mean(mph, now)
    back = self.goes_back(now[0], 2 * float(np.interp(mph, SPEEDS, DEGREES)))
    if self.step - self.turned_at > 2 * LONGEST:  # a swing is only known when the wheel has come back from it
      self.swings, self.wobbles = 0, False
    if self.wobbles:
      s = self.bucket(mph)
      s["wobbleSeconds"] = round(s["wobbleSeconds"] + DT_CTRL, 2)
      self.first = min(self.first, round(mph, 1))
    if not back or self.swings < SWINGS:
      return None
    steps = self.turned_at - self.begins
    half = [round((max(x) - min(x)) / 2, 1) for x in zip(*list(self.seen)[-(self.step - self.begins):], strict=True)]
    found = {"mph": round(mph, 1), "degrees": half[0], "asked": half[1], "torque": half[2], "hz": round((self.swings - 1) / (2 * max(steps, 1) * DT_CTRL), 1)}
    if self.worst is None or found["degrees"] > self.worst["degrees"]:
      self.worst = found
    self.first = found["mph"] if self.first is None else min(self.first, found["mph"])
    begun, self.wobbles = not self.wobbles, True
    return found if begun else None

  def goes_back(self, wheel: float, enough: float) -> bool:
    """Whether the wheel has just turned round and come back by enough"""
    if self.far is None:
      self.far, self.far_at = self.other, self.other_at = wheel, self.step
    if self.side == 0:
      if wheel > self.far:
        self.far, self.far_at = wheel, self.step
      elif wheel < self.other:
        self.other, self.other_at = wheel, self.step
      if self.far - self.other < enough:
        return False
      self.side = 1 if self.far_at > self.other_at else -1
      self.turned_at = min(self.far_at, self.other_at)
      self.far, self.far_at = wheel, self.step
    if (wheel - self.far) * self.side > 0:
      self.far, self.far_at = wheel, self.step
    if (self.far - wheel) * self.side < enough:
      return False
    if self.swings == 0 or self.far_at - self.turned_at > LONGEST:
      self.swings, self.begins = 0, self.far_at
    self.swings += 1
    self.turned_at, self.side = self.far_at, -self.side
    self.far, self.far_at = wheel, self.step
    return True

  def around_the_mean(self, mph: float, now: tuple[float, ...]) -> None:
    if len(self.window) == self.window.maxlen:
      self.total = [t - x for t, x in zip(self.total, self.window[0][1:], strict=True)]
    self.window.append((mph, *now))
    self.total = [t + x for t, x in zip(self.total, now, strict=True)]
    if len(self.window) < self.window.maxlen:
      return
    at, *middle = self.window[MIDDLE]
    s = self.bucket(at)
    sums = self.sums[self.name(at)]
    sums[0] += 1
    for i, (x, total) in enumerate(zip(middle, self.total, strict=True)):
      sums[i + 1] += (x - total / len(self.window)) ** 2
      s[NAMES[i]] = round(math.sqrt(sums[i + 1] / sums[0]), 2)

  @staticmethod
  def name(mph: float) -> str:
    low = int(mph // 5 * 5)
    return f"{low}-{low + 5}"

  def bucket(self, mph: float) -> dict:
    self.sums.setdefault(self.name(mph), [0.0] * 4)
    return self.speeds.setdefault(self.name(mph), {**dict.fromkeys(NAMES, 0.0), "wobbleSeconds": 0.0})

  def result(self) -> dict:
    """fromMph: the lowest speed at which it wobbled, None: it never did"""
    return {"fromMph": self.first, "worst": self.worst}
