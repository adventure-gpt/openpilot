"""Makes room where our own lane ends and a car is beside us (WhiskersPilot): WhiskersLaneEnds.

One of the sources in slowdowns.py. On 2026-12-30 the right one of three lanes ended at 65 mph. It narrowed from 3.9 to 2.5 m within 10 s, with both
of its lines certain nearly all the time, while a van came past in the blind spot. Neither the driving model nor any rule did something about it: the model
draws the lane as wide 60 m ahead as it is here, the radar only sees the van once it is in front, and the lead planner has no car to follow. The driver
braked, let it past and went in behind.

* Our lane has become clearly narrower than it was a few seconds ago, steadily, with both lines certain. A lane change or a line that jumps doesn't count.
* The car's own blind spot sensors see somebody on either side. Not one that we are passing: slowing down would keep it there.
* Then the car eases off, no more than GENTLE and no more than SHED slower altogether, until the other one is past. It never brakes harder, and never steers.

Counted on 464 recorded minutes, 182 of them over 35 mph: a lane narrowed like that 4 times, and once a car was beside ours. That was this van. With looser
numbers (0.4 m narrower, under 3.2 m) it is 20 times, and still only this one with a car beside us.
"""
from __future__ import annotations

import math
from collections import deque

import numpy as np

from openpilot.common.realtime import DT_MDL

PARAM = "WhiskersLaneEnds"
SIDES = ("left", "right")

SURE = 0.85              # of both lines
EVERY = 0.25             # s between two looks at the lane
LOOKS_BACK = 10.0        # s
WAS_BEFORE = 1.5         # s, what the lane was like is older than this...
WAS_FOR = 2.0            # ...and at least so many s of it are known
NARROWER = 0.6           # m than it was
NARROW = 3.1             # m. American highways have 3.7
JUMP = 0.6               # m from one look to the next: another line, or we change lanes
GAP = 1.0                # s without certain lines, after which everything begins anew
LASTS = 8.0              # s that it counts after the last narrow look. Where a lane ends its paint often does so first
MIN_SPEED = 15.6         # m/s, 35 mph

THERE = 0.2              # s that the blind spot sensor has to report somebody
GONE = 1.2               # s after which somebody who has left the blind spot is in front of us, where radar and camera see him
PASSING = -1.0           # m/s: a car beside us that is this much slower falls back by itself...
PASSED = 6.0             # ...if the radar has seen it like that less than so many s ago
BESIDE = (2.0, 5.5)      # m to the side, and at most
CLOSE = 12.0             # m ahead

GENTLE = 0.6             # m/s^2
SHED = 2.2               # m/s, 5 mph as that driver did. From then on it only doesn't speed up
PATIENCE = 8.0           # s for one lane end
JERK = (0.8, 1.0)        # m/s^3, on and off


class Narrowing:
  """Does our lane end? By how wide it was and is"""
  def __init__(self):
    self.reset()

  def reset(self) -> None:
    self.looks: deque[tuple[float, float, float]] = deque()  # time, left and right line, left positive
    self.now = 0.0
    self.since = math.inf  # s since it was last seen narrow
    self.was = self.width = 0.0

  def update(self, dt: float, left: float, right: float, sure: float) -> bool:
    self.now += dt
    self.since += dt
    if self.looks and self.now - self.looks[-1][0] < EVERY - dt / 2:
      return self.since < LASTS
    if self.looks and self.now - self.looks[-1][0] > GAP:
      self.looks.clear()
    if sure < SURE or not (math.isfinite(left) and math.isfinite(right)):
      return self.since < LASTS
    if self.looks and max(abs(left - self.looks[-1][1]), abs(right - self.looks[-1][2])) > JUMP:
      self.looks.clear()
      self.since = math.inf
    self.looks.append((self.now, left, right))
    while self.now - self.looks[0][0] > LOOKS_BACK:
      self.looks.popleft()
    before = [l - r for t, l, r in self.looks if self.now - t > WAS_BEFORE]
    if len(before) * EVERY >= WAS_FOR:
      self.was = float(np.percentile(before, 70))
      self.width = float(np.median([l - r for _, l, r in list(self.looks)[-3:]]))
      if self.width < NARROW and self.was - self.width > NARROWER:
        self.since = 0.0
    return self.since < LASTS


class LaneEnds:
  hold = False

  def __init__(self, CP, dt: float = DT_MDL):
    self.dt = dt
    self.lane = Narrowing()
    self.there = dict.fromkeys(SIDES, 0.0)         # s in the blind spot without a break
    self.gone = dict.fromkeys(SIDES, math.inf)     # s since somebody was there
    self.passing = dict.fromkeys(SIDES, math.inf)  # s since the radar saw a slower car next to us
    self.ours = dict.fromkeys(SIDES, False)        # it is one that we pass
    self.why = ""
    self.reset()

  def reset(self) -> None:
    self.accel: float | None = None
    self.active = False
    self.began_at = 0.0    # m/s
    self.spent = 0.0       # s of easing off for this lane end

  def watch(self, sm, v_ego: float = 0.0) -> tuple[bool, str | None]:
    """Whether our lane ends, and the side somebody is on. Also called while the driver has the speed: on 2026-12-30 the gas was pressed while it narrowed"""
    model, ends = sm['modelV2'], False
    if sm.valid['modelV2'] and len(model.laneLines) == 4 and all(len(line.y) for line in model.laneLines) and len(model.laneLineProbs) == 4:
      ends = self.lane.update(self.dt, -model.laneLines[1].y[0], -model.laneLines[2].y[0], min(model.laneLineProbs[1], model.laneLineProbs[2]))
    return ends, self._beside(sm)

  def _beside(self, sm) -> str | None:
    CS = sm['carState']
    for side in self.passing:
      self.passing[side] += self.dt
    if sm.updated['radarTracks'] and sm.valid['radarTracks']:
      for point in sm['radarTracks'].points:
        if point.dRel < CLOSE and BESIDE[0] < abs(point.yRel) < BESIDE[1] and point.vRel < PASSING and CS.vEgo + point.vRel > MIN_SPEED / 2:
          self.passing["left" if point.yRel > 0 else "right"] = 0.0
    for side, seen in (("left", CS.leftBlindspot), ("right", CS.rightBlindspot)):
      if seen and self.there[side] == 0.0 and self.gone[side] > GONE:
        self.ours[side] = self.passing[side] < PASSED
      self.there[side] = self.there[side] + self.dt if seen else 0.0
      if self.there[side] >= THERE:
        self.gone[side] = 0.0
      else:
        self.gone[side] += self.dt
    return next((side for side in self.gone if self.gone[side] < GONE and not self.ours[side]), None)

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    ends, side = self.watch(sm)
    if not ends or v_ego < MIN_SPEED:
      self.spent, self.active = 0.0, False
    elif side is None or self.spent > PATIENCE:
      self.active = False
    else:
      if not self.active and self.spent == 0.0:
        self.began_at, self.why = v_ego, f"lane {self.lane.was:.1f} -> {self.lane.width:.1f} m, car on the {side}"
      self.active = True
      self.spent += self.dt

    if not self.active:
      if self.accel is None:
        return None
      self.accel += JERK[1] * self.dt
      if self.accel >= planned:
        self.accel = None
      return self.accel
    wanted = -GENTLE if v_ego > self.began_at - SHED else 0.0
    if self.accel is None:
      self.accel = min(planned, max(a_ego, 0.0))
    self.accel = float(np.clip(wanted, self.accel - JERK[0] * self.dt, self.accel + JERK[1] * self.dt))
    return self.accel

  def fill(self, wish) -> None:
    wish.active, wish.why, wish.accel = self.active, self.why, self.accel if self.accel is not None else 0.0
    if self.active:
      wish.speed = max(self.began_at - SHED, 0.0)
