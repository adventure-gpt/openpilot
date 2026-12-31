"""Makes room for a car that comes from an on-ramp on the right (WhiskersPilot): WhiskersMergeRoom.

One of the sources in slowdowns.py. On 2026-12-30 (drive 00000020) the driver braked twice on the highway for a car on a ramp while ours did nothing
(22:27 and 74:50), and once ours braked with 1.85 m/s^2 when such a car was in front (57:47), although the radar had it for 3.5 s by then. The lead planner
only knows cars in our lane.

* A lane has just begun on our right: the edge of the road was next to our lane, a shoulder away at most, and is suddenly further out.
* The radar has a car there, ahead of us and slower. It came from further out and is getting nearer, and it isn't slowing down.
* Then ours eases off so that it is GAP behind when that car is in: never harder than MOST, and no more than SHED slower altogether. It ends when that car
  is the one we follow, moves away again, is passed, brakes to let us go, or after PATIENCE. Not for one that we would pass anyway or that is beside us
  already, and not while we pass another one: ours would stay beside that one just when it comes over.

Counted in the full logs of four drives, 199 min above 40 mph: see docs/whiskerspilot/APPROACH.md. Never tried in a car.
"""
from __future__ import annotations

import math
from collections import deque

import numpy as np

from openpilot.common.realtime import DT_MDL

PARAM = "WhiskersMergeRoom"

MIN_SPEED = 17.9         # m/s, 40 mph
EVERY = 0.25             # s between two looks at the edge of the road
LOOKS_BACK = 10.0        # s
WAS_BEFORE = 2.5         # s, what the edge was like is older than this...
WAS_FOR = 2.0            # ...and at least so many s of it are known
SHOULDER = 4.0           # m from our line to the edge at most: no lane on our right
OPENS = 1.3              # m further out than it was
LASTS = 16.0             # s that the ramp counts after it was last seen to open
SURE = 0.5               # of our right line

SIDE = (2.0, 7.5)        # m to the right of our path
AHEAD = 75.0             # m at most...
AHEAD_TIME = 0.9         # ...and s at least: nearer than that it is beside us before anything helps
PASSES = 3.5             # s in which we would be past it: then we go first
SEEN_FOR = 0.4           # s
FROM = 4.0               # m to the right where it was first seen, at least
NEARER = 0.35            # m that it has come nearer since
AWAY = 0.8               # m that it may move back out
SLOWER = 1.5             # m/s than we are
SLOWS = 1.0              # m/s that it may have lost: a car that brakes there wants to leave or lets us go
STAYS = 3.0              # m to the right: still on its own lane. If it has lost...
LETS_GO = 1.5            # ...so many m/s since it was fastest, it waits for a gap, and ours goes on
OUT = 13.0               # m to the right up to which another one counts that is nearer: it is still on the ramp...
OUT_FOR = 0.2            # s
COMES = 0.15             # ...and has come nearer by so many m
CLEAR = 13.0             # m that we drive from its rear bumper to a gap behind us: two cars and 3 m
PASSING = 6.0            # s in which we would have passed it. If it takes longer, easing off lets both go first
GAINS = 1.0              # m/s^2 at most that it is taken to speed up with...
GAINS_FOR = 2.0          # ...for so many s
SMOOTH = 0.15            # of a new report

GAP = 1.5                # s behind it, at its speed
SPARE = 2.0              # m
LEAST, MOST = 0.4, 1.5   # m/s^2
SHED = 5.0               # m/s, 11 mph. That driver took off 5 to 10 mph
PATIENCE = 10.0          # s for one car
LOST = 0.5               # s without a report
JERK = (1.5, 1.2)        # m/s^3, on and off


class Ramp:
  """Has a lane begun on our right? By how far the road's edge is from our line"""
  def __init__(self):
    self.looks: deque[tuple[float, float]] = deque()
    self.now = 0.0
    self.since = math.inf

  def update(self, dt: float, line: float, edge: float, sure: float) -> bool:
    self.now += dt
    self.since += dt
    if sure > SURE and math.isfinite(line + edge) and (not self.looks or self.now - self.looks[-1][0] >= EVERY - dt / 2):
      self.looks.append((self.now, edge - line))
      while self.now - self.looks[0][0] > LOOKS_BACK:
        self.looks.popleft()
      before = [w for t, w in self.looks if self.now - t > WAS_BEFORE][-round(3.0 / EVERY):]
      if len(before) * EVERY >= WAS_FOR and len(self.looks) >= 3:
        was, width = float(np.median(before)), float(np.median([w for _, w in list(self.looks)[-3:]]))
        if was < SHOULDER and width - was > OPENS:
          self.since = 0.0
    return self.since < LASTS


class Car:
  """One of the radar's objects on our right"""
  def __init__(self, right: float, speed: float):
    self.right = self.first = self.nearest = right
    self.speed = self.speed_first = self.fastest = speed
    self.ahead = 0.0
    self.age = self.missed = 0.0

  def update(self, dt: float, ahead: float, right: float, speed: float) -> None:
    self.age += dt
    self.missed = 0.0
    self.ahead = ahead
    self.right += SMOOTH * (right - self.right)
    self.speed += SMOOTH * (speed - self.speed)
    if self.age < 0.2:  # where it began, without the first report's noise
      self.first = self.nearest = self.right
      self.speed_first = self.fastest = self.speed
    self.fastest = max(self.fastest, self.speed)
    self.nearest = min(self.nearest, self.right)

  def comes(self) -> bool:
    return self.age >= SEEN_FOR and self.first >= FROM and self.right < self.first - NEARER and self.right < self.nearest + AWAY and \
           self.speed > self.speed_first - SLOWS

  def lets_go(self) -> bool:
    return self.right > STAYS and self.speed < self.fastest - LETS_GO


class Merging:
  """Which car to make room for, and the braking that takes. Without messages, so that recorded drives can be put through it"""
  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.ramp = Ramp()
    self.cars: dict[int, Car] = {}
    self.near: dict[int, Car] = {}  # the same ones and those further out
    self.passes = 0.0  # s until we are past one of them. The radar loses it once it is beside us
    self.reset()

  def reset(self) -> None:
    self.track: int | None = None  # the car it makes room for
    self.spent = self.began_at = 0.0
    self.done: set[int] = set()

  def watch(self, v_ego: float, line: float, edge: float, sure: float, points: list[tuple[int, float, float, float]] | None) -> bool:
    """points: track, m ahead, m to the right of our path, m/s. None: no new report. Also while the driver has the speed"""
    ramp = self.ramp.update(self.dt, line, edge, sure)
    for car in (*self.cars.values(), *self.near.values()):
      car.missed += self.dt
    for track, ahead, right, speed in points or ():
      if 0.0 < ahead < AHEAD + 15.0 and -SIDE[0] < right < OUT and speed > MIN_SPEED / 2:
        for cars in (self.cars, self.near) if right < SIDE[1] + 2.0 or track in self.cars else (self.near,):
          cars.setdefault(track, Car(right, speed)).update(self.dt, ahead, right, speed)
    self.cars, self.near = ({track: car for track, car in cars.items() if car.missed < LOST} for cars in (self.cars, self.near))
    self.done &= self.cars.keys()
    self.passes = max([self.passes - self.dt, 0.0] + [t for car in self.near.values() if (t := self.until_past(v_ego, car)) < PASSING])
    return ramp

  @staticmethod
  def on_the_ramp(car: Car) -> bool:
    return car.age >= OUT_FOR and (SIDE[0] < car.right < SIDE[1] or SIDE[1] <= car.right < min(car.first - COMES, car.nearest + AWAY))

  def until_past(self, v_ego: float, car: Car) -> float:
    """s until that car is behind us. inf: we don't pass it, or it is far enough ahead to make room for"""
    faster = v_ego - car.speed
    passed = self.on_the_ramp(car) and faster > SLOWER and car.ahead < max(AHEAD_TIME * v_ego, PASSES * faster)
    return (car.ahead + CLEAR) / faster if passed else math.inf

  def waits_for(self, v_ego: float, ahead: float) -> bool:
    """Is a nearer one still further out? Then that one decides: we make room for it as soon as it is on the lane beside ours, or pass it"""
    return any(SIDE[1] <= car.right and car.ahead < ahead - 3.0 and v_ego - car.speed > SLOWER and self.on_the_ramp(car) for car in self.near.values())

  def need(self, v_ego: float, car: Car) -> float:
    gains = min(max((car.speed - car.speed_first) / max(car.age, 1.0), 0.0), GAINS) * GAINS_FOR
    closing = max(v_ego - car.speed - gains, 0.0)
    return closing ** 2 / (2 * max(car.ahead - GAP * car.speed - SPARE, 5.0))

  def update(self, v_ego: float, ramp: bool, follows: float) -> float | None:
    """The acceleration it wants, or None. follows: m to the car we follow, inf for none"""
    car = self.cars.get(self.track) if self.track is not None else None
    if car is not None and (self.spent > PATIENCE or not SIDE[0] / 2 < car.right < SIDE[1] or car.right > car.nearest + AWAY or
                            car.lets_go() or follows < car.ahead + 3.0 or car.ahead < SPARE):
      self.done.add(self.track)
      car = None
    if car is None:
      self.track = None
      if ramp and v_ego > MIN_SPEED and self.passes <= 0.0:
        found = [(car.ahead, track) for track, car in self.cars.items() if track not in self.done and car.comes() and SIDE[0] < car.right < SIDE[1] and
                 AHEAD_TIME * v_ego < car.ahead < AHEAD and follows > car.ahead + 3.0 and v_ego - car.speed > SLOWER and
                 car.ahead / (v_ego - car.speed) > PASSES and not self.waits_for(v_ego, car.ahead)]
        if found:
          self.track, self.spent, self.began_at = min(found)[1], 0.0, v_ego
          car = self.cars[self.track]
    if car is None:
      return None
    self.spent += self.dt
    if v_ego < max(self.began_at - SHED, MIN_SPEED - SHED) or v_ego < car.speed or \
       (v_ego - car.speed < SLOWER and car.ahead > GAP * v_ego + SPARE):
      return 0.0  # enough: it only doesn't speed up
    return -float(np.clip(self.need(v_ego, car), LEAST, MOST))


class MergeRoom:
  hold = False

  def __init__(self, CP, dt: float = DT_MDL):
    self.dt = dt
    self.merging = Merging(dt)
    self.ramp = False
    self.why = ""
    self.reset()

  def reset(self) -> None:
    self.accel: float | None = None
    self.active = False
    self.speed = self.distance = 0.0
    self.merging.reset()

  def watch(self, sm, v_ego: float) -> None:
    model = sm['modelV2']
    line = edge = math.nan
    sure = 0.0
    points = None
    if sm.valid['modelV2'] and len(model.laneLines) == 4 and len(model.laneLineProbs) == 4 and len(model.roadEdges) == 2 and len(model.position.x) > 1:
      line, edge = (float(np.interp(10.0, xs.x, xs.y)) if len(xs.x) else math.nan for xs in (model.laneLines[2], model.roadEdges[1]))
      sure = model.laneLineProbs[2]
      if sm.updated['radarTracks'] and sm.valid['radarTracks']:
        path_x, path_y = list(model.position.x), list(model.position.y)
        points = [(p.trackId, p.dRel, -p.yRel - float(np.interp(p.dRel, path_x, path_y)), v_ego + p.vRel) for p in sm['radarTracks'].points]
    self.ramp = self.merging.watch(v_ego, line, edge, sure, points)

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    self.watch(sm, v_ego)
    CS, lead = sm['carState'], sm['radarState'].leadOne
    wanted = None
    if CS.leftBlinker or CS.rightBlinker:  # we are leaving the lane ourselves
      self.merging.reset()
    else:
      wanted = self.merging.update(v_ego, self.ramp, lead.dRel if lead.present else math.inf)
    car = self.merging.cars.get(self.merging.track) if wanted is not None else None
    if car is not None:
      if not self.active:
        self.why = f"car from the right, {car.ahead:.0f} m ahead, {v_ego - car.speed:.1f} m/s slower"
      self.speed, self.distance = max(car.speed, 0.0), car.ahead
    self.active = car is not None

    if wanted is None:
      if self.accel is None:
        return None
      self.accel += JERK[1] * self.dt
      if self.accel >= planned:
        self.accel = None
      return self.accel
    if self.accel is None:
      self.accel = min(planned, max(a_ego, 0.0))
    self.accel = float(np.clip(wanted, self.accel - JERK[0] * self.dt, self.accel + JERK[1] * self.dt))
    return self.accel

  def fill(self, wish) -> None:
    wish.active, wish.why, wish.accel = self.active, self.why, self.accel if self.accel is not None else 0.0
    if self.active:
      wish.speed, wish.distance = self.speed, self.distance
