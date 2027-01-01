"""Slows down for curves and ramps on the route that the camera can't see yet (WhiskersPilot). One of the sources in slowdowns.py.

From 65 mph to a 35 mph ramp takes some 300 m of gentle braking, and the driving model looks about 100 m ahead. The map knows the curve before that.

* Only on the active route, and only for a curve that asks for less than the current speed.
* The speed for a curve is what lateral() gives in its radius, below what openpilot's own curve_speed.py tolerates, or what the advisory sign says.
* Braking begins when it takes START, is never more than MAX_DECEL, and comes and goes at JERK. It can only make the plan slower.
* It doesn't speed up toward a curve that it is about to slow down for: from 61 to 64 mph, and a second later down to 57 with all it may.
* Once the model can see the curve, a path that is clearly straight ends it: the map is wrong, or the car isn't going that way.
* A driver who gives gas meanwhile wants to be faster in that curve: up to PUSHED times as fast. It braked again a second after the foot had left the pedal.
* It ends behind the curve, when the plan brakes by itself for a curve the model sees, when the map is silent, and after MAX_SECONDS at the latest.
"""
from __future__ import annotations

import math

import numpy as np

from openpilot.common.constants import CV

LATERAL = 2.0              # m/s^2 sideways in a curve. curve_speed.py steps in at 2.8
# More in the wide ones. On 2026-12-30 it braked from 63 to 52 mph on the ramp of an interchange, and the driver held the gas for ten seconds, up to 68. The map
# has that ramp with 300 m, the car turned with 390, and its bank of 3 to 4 degrees took 0.6 of the 2.0 m/s^2 that this gave at 63 mph: ramps and
# highways are banked, and corners aren't. That day the bank took 0.5 and more in nine of ten bends above 45 mph, and the steering would be at full power
# with 2.8 on flat road there. Below 30 mph it is with 2.2, so tighter bends stay as they were.
# But the bank isn't known ahead of time. With 0.5 more the car came to a flat ramp of 300 m with 61 mph, and the steering was above 0.9 of its power for up to
# 5 s, 0.2 m from the line. With this it is 58, and about 1 s. The driver took the ramp above with 57 to 60
WIDE = ((120.0, 250.0), (0.0, 0.25))  # m of radius: 35 mph and 56 mph; m/s^2 more
MOST_LATERAL = 2.8         # m/s^2, also after the driver's gas
SLIPPERY_FOR = 1800.0      # s that the wipers have been off
SLIPPERY_COLD = 3.0        # degrees C
ADVISORY_OVER = 1.1        # the signed advisory speed, and this much of it, is also enough to slow down to
PUSHED = 1.18              # with the driver's gas in front of it: 2.8 m/s^2 sideways, where curve_speed.py steps in
PUSHED_SECONDS = 20.0      # of gas, until it is forgotten what it was for
BRAKED = 1.0               # m/s slower than before: that wasn't the gas
MIN_TARGET = 7.0           # m/s, the map's lines can't be trusted to ask for less
MIN_OVER = 1.5             # m/s, don't start for less
MAX_RADIUS = 500.0         # m, wider curves need no help...
MIN_HEADING = 20.0         # degrees, ...and neither do slight bends, which are often just how the road is drawn
START = 0.8                # m/s^2, begin when slowing down in time takes this much...
MAX_DECEL = 1.5            # ...and never ask for more
MAX_ACCEL = 2.0            # what the plan may speed up with, so that it isn't held back while there is room
JERK = 1.0                 # m/s^3, on and off
MARGIN = 15.0              # m before the curve, where the speed should be reached
STALE_SECONDS = 3.0        # mapinfod sends once a second
MAX_SECONDS = 40.0         # longer than any honest slowdown
SAME_CURVE = 60.0          # m, reports with starts this close together are one curve
SEEN_DISTANCE = 100.0      # m, how far the model's path is taken to mean something...
SURE_DISTANCE = 60.0       # ...and how close a curve has to start before a straight path counts against the map
SEEN_LENGTH = 30.0         # m of the curve that have to be in view...
SHORTEST = 15.0            # ...or this much, and a shorter curve, one in 25 that the map has, is looked at over this much
BENDS, STRAIGHT = 0.5, 0.2  # shares of the map's curvature
STRAIGHT_SECONDS = 0.5
TAKEN_SECONDS = 1.0        # the plan brakes at least as hard for this long


def lateral(radius: float, slippery: bool = False) -> float:
  """m/s^2 sideways that a bend of this radius may give"""
  return LATERAL + (0.0 if slippery else float(np.interp(radius, *WIDE)))


class Slippery:
  """Wipers on and near freezing, and a while after that: nothing is driven faster than it used to be then."""
  def __init__(self, dt: float):
    self.dt, self.left = dt, 0.0

  def update(self, sm) -> bool:
    self.left = max(self.left - self.dt, 0.0)
    if 'whiskersCarState' in getattr(sm, 'data', {}) and sm.alive['whiskersCarState']:
      state = sm['whiskersCarState']
      if str(state.wipers) in ("intermittent", "low", "high") and state.outsideTempValid and state.outsideTemp <= SLIPPERY_COLD:
        self.left = SLIPPERY_FOR
    return self.left > 0.0


class Curve:
  def __init__(self):
    self.start = self.end = 0.0  # on the odometer
    self.radius = self.heading = self.target = 0.0
    self.listed = False
    self.begun = self.done = False
    self.seconds = self.straight = self.taken = 0.0
    self.start_at, self.most, self.margin = START, MAX_DECEL, MARGIN
    self.side = 0           # 1 to the right, -1 to the left, 0 if it doesn't matter
    self.waved = False  # the driver gave gas for it


class MapCurves:
  SERVICE = 'whiskersMapInfo'
  hold = False

  def __init__(self, CP, dt: float):
    self.dt = dt
    self.why = ""
    self.active: Curve | None = None
    self.weather, self.slippery = Slippery(dt), False
    self.pushed: tuple[float, float, float] | None = None  # the curve that the driver gave gas for: radius, heading, and the speed then
    self.without = 0.0  # s since
    self.v = 0.0
    self.reset()

  def reset(self) -> None:
    """With every plan while the driver has the speed"""
    self.without += self.dt
    if self.active is not None:
      self.pushed, self.without = (self.active.radius, self.active.heading, self.v), 0.0
    elif self.without > PUSHED_SECONDS:
      self.pushed = None
    self.curves: list[Curve] = []
    self.active = None
    self.accel: float | None = None  # what is asked for, also while it eases off
    self.odometer = 0.0
    self.age = math.inf

  def _read(self, info) -> None:
    for curve in self.curves:
      curve.listed = False
    if not info.onRoute:
      return
    for c in info.curves:
      values = (c.start, c.end, c.radius, c.heading, c.advisorySpeed)
      if not all(map(math.isfinite, values)) or not (0 < c.radius <= MAX_RADIUS and abs(c.heading) >= MIN_HEADING and c.end > max(c.start, 0)):
        continue
      start = self.odometer + c.start
      near = [k for k in self.curves if not k.listed and abs(k.start - start) < SAME_CURVE]
      curve = min(near, key=lambda k: abs(k.start - start)) if near else Curve()
      if not near:
        self.curves.append(curve)
      target = math.sqrt(lateral(c.radius, self.slippery) * c.radius)
      if c.advisorySpeed > 0:
        target = min(target, ADVISORY_OVER * c.advisorySpeed)
      if self.pushed is not None and abs(c.radius - self.pushed[0]) < 0.1 * c.radius and abs(abs(c.heading) - self.pushed[1]) < 5.0:
        target = min(target * PUSHED, max(math.sqrt(MOST_LATERAL * c.radius), target))
      curve.start, curve.end, curve.radius, curve.heading = start, self.odometer + c.end, c.radius, abs(c.heading)
      curve.target, curve.listed = max(target, MIN_TARGET), True

  def _required(self, curve: Curve, v_ego: float) -> float:
    """The braking, positive, that brings the car to the curve's speed in time."""
    return max(v_ego ** 2 - curve.target ** 2, 0.0) / (2 * max(curve.start - self.odometer - curve.margin, 10.0))

  def _model_view(self, sm, curve: Curve) -> str:
    """What the model's path says where the map has the curve: "bends", "straight" or "" for nothing."""
    if not sm.valid['modelV2']:
      return ""
    x = np.asarray(sm['modelV2'].position.x)
    heading = np.asarray(sm['modelV2'].orientation.z)
    if len(x) < 2 or len(heading) != len(x):
      return ""
    # nothing ended a curve of 12 m before: the car slowed from 36 to 16 mph on a straight road, past a corner of the route that it wasn't taking
    beside = max(SHORTEST - (curve.end - curve.start), 0.0) / 2
    near, far = curve.start - beside - self.odometer, curve.end + beside - self.odometer
    low, high = max(near, 0.0), min(far, float(x[-1]), SEEN_DISTANCE)
    if high - low < min(SEEN_LENGTH, max(far - low, SHORTEST - 0.1)):
      return ""
    turned = float(np.interp(high, x, heading) - np.interp(low, x, heading))
    seen = (curve.side * turned if curve.side else abs(turned)) / (high - low)
    expected = math.radians(curve.heading) / (far - near)
    if seen >= BENDS * expected:
      return "bends"
    return "straight" if seen < STRAIGHT * expected and near <= SURE_DISTANCE else ""

  def _meant(self, sm, curve: Curve) -> bool:
    """Whether the car is going to take a curve that the driver gave gas for"""
    return True

  def _other_way(self, sm, curve: Curve) -> bool:
    """Whether the driver signals that the car isn't going to take it"""
    return False

  def _end(self, curve: Curve, why: str) -> None:
    curve.done, self.why = True, why

  def _check(self, sm, curve: Curve, v_ego: float) -> None:
    """Whether a slowdown that has begun is still wanted."""
    curve.seconds += self.dt
    view = self._model_view(sm, curve)
    curve.straight = curve.straight + self.dt if view == "straight" else 0.0
    # the model's own wish, not the plan: the plan carries on with whatever was braked a moment ago, also with what was asked for here
    camera = sm['modelV2'].action.desiredAcceleration
    curve.taken = curve.taken + self.dt if view == "bends" and camera <= -max(self._required(curve, v_ego), 0.3) else 0.0
    if not curve.listed:
      self._end(curve, "the map no longer says so")
    elif self.odometer > curve.end:
      self._end(curve, "passed")
    elif self._other_way(sm, curve):
      self._end(curve, "the driver turns off the other way")
    elif curve.straight >= STRAIGHT_SECONDS:
      self._end(curve, "the model sees a straight road")
    elif curve.taken >= TAKEN_SECONDS:
      self._end(curve, "the camera slows for it")
    elif curve.seconds > MAX_SECONDS:
      self._end(curve, "timed out")

  def _wanted(self, curve: Curve, v_ego: float, accel: float) -> float:
    ahead = max(curve.start - self.odometer - curve.margin, 0.0)
    turning = v_ego * max(accel + curve.start_at, 0.0) / (2 * JERK)  # m that are gone before it brakes with START, more of them while it speeds up
    allowed = math.sqrt(curve.target ** 2 + 2 * curve.start_at * max(ahead - turning, 0.0))  # this fast, slowing down in time takes START
    if ahead > 0 and v_ego > allowed - 0.5:
      # letting go of the brake takes a while, too: it went 2 mph below the curve's speed
      return -min(self._required(curve, v_ego), curve.most, math.sqrt(2 * JERK * max(v_ego - curve.target, 0.0)))
    return float(np.clip((allowed - v_ego) * 0.5, -curve.most, MAX_ACCEL))

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    if self.pushed is not None and math.isinf(self.age) and v_ego < self.pushed[2] - BRAKED:
      self.pushed = None
    self.v = v_ego
    self.slippery = self.weather.update(sm)
    self.odometer += max(v_ego, 0.0) * self.dt
    self.age += self.dt
    if sm.updated[self.SERVICE]:
      self.age = 0.0
      self._read(sm[self.SERVICE])
    if self.age > STALE_SECONDS or not sm.valid[self.SERVICE]:
      for curve in self.curves:
        curve.listed = False
    self.curves = [c for c in self.curves if c.end > self.odometer - SAME_CURVE]

    for curve in self.curves:
      if curve.done:
        continue
      if not curve.begun:
        if (curve.waved and not self._meant(sm, curve)) or self._other_way(sm, curve):
          continue
        if not (curve.listed and curve.start - self.odometer > curve.margin and v_ego > curve.target + MIN_OVER):
          continue
        in_vain = planned > 0.0 and self._wanted(curve, v_ego, planned) < planned  # it speeds up, and would have to brake for that, too
        if not in_vain and self._required(curve, v_ego) < curve.start_at:
          continue
        curve.begun = True
        self.why = f"{round(curve.target * CV.MS_TO_MPH)} mph curve in {round(curve.start - self.odometer)} m"
      self._check(sm, curve, v_ego)

    begun = [c for c in self.curves if c.begun and not c.done]
    accel = min(planned, max(a_ego, 0.0)) if self.accel is None else self.accel
    self.active = min(begun, key=lambda c: self._wanted(c, v_ego, accel), default=None)
    if self.active is None:
      if self.accel is None:
        return None
      self.accel += JERK * self.dt  # ease off
      if self.accel >= planned:
        self.accel = None
      return self.accel

    self.accel, wanted = accel, self._wanted(self.active, v_ego, accel)
    # never further above the plan than it takes to matter, so that it can't come on late
    step = JERK * self.dt
    self.accel = float(np.clip(wanted, min(self.accel, max(planned, wanted)) - step, self.accel + step))
    return self.accel

  def fill(self, wish) -> None:
    curve = self.active
    wish.active = curve is not None
    wish.why = self.why
    wish.accel = self.accel if self.accel is not None else 0.0
    if curve is not None:
      wish.speed, wish.distance = curve.target, max(curve.start - self.odometer, 0.0)
