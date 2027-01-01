"""What the driving does with the roads it remembers (WhiskersPilot). road_memory.py learns them, roadmemd.py says what is ahead (whiskersRoadMemory).

Three settings. Stop Where You Always Stop is off by default, the other two are on since 2026-12-30. Each only ever does less than openpilot would without it:

* LearnedCurves, one of the sources in slowdowns.py: gently down to the speed that suits a curve, before the camera sees it. Like MapCurves, but without a
  route, with the bend as it was driven instead of as it was drawn, and with the speed that people took there if there is one. The camera still has to
  agree once it can see the curve.
* LearnedStops, another one: an even stop at the line where every drive stopped (Stop.sure: five of five, or three with a stop sign on the map). It
  stops the car also if the driving model sees nothing, so it is for places that are certain, and any touch of the gas pedal ends it for that place.
  Never at a traffic light: one is either on the map, or known by the drives that went on, or the camera sees it green (seen_lights.py).
* LearnedMargin: more room for the lane guard at a line that WhiskersPilot got too close to in this curve before.

Under all of this lies one condition: it has to be clear where the way goes. roadmemd says nothing beyond a fork that drives took both ways.
"""
from __future__ import annotations

import math

import numpy as np

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features
from openpilot.whiskers.map_curves import MIN_HEADING, SAME_CURVE, STALE_SECONDS, Curve, MapCurves
from openpilot.whiskers.route_turn import LEFT, RIGHT, signal_side
from openpilot.whiskers.seen_lights import SeenLights

SERVICE = 'whiskersRoadMemory'
MIN_CURVE_SPEED = 5.5   # m/s: turning off at a junction, which a learned way has as well

STOP_START = 1.0        # m/s^2, begin when an even stop takes this much...
STOP_LATEST = 2.0       # ...and don't begin at all if it takes more than this: it came too late, and the warning says so
STOP_HARDEST = 2.2
STOP_JERK = 1.5         # m/s^3
SHORT = 1.0             # m before the line
STANDING = 0.3          # m/s
HOLD = 1.0              # s of standing until openpilot or Complete Stop, Then Wait for You has it again
LAST_METERS, LAST_DISTANCE = 0.6, 3.0  # m/s^2 at least, this close to the line
PAST = 4.0              # m
SAME_STOP = 40.0        # m between two reports of one stop
GPS_SHARE = 0.25        # of what a new report changes while it brakes, or each one's error would be felt

EXTRA_ROOM = 0.12       # m more than the lane guard keeps anyway
BEFORE_CURVE = 2.5      # s
# A turn at a junction that the car always took. Nobody slows down for one as for a bend: on 2027-01-01 (0x4d, 1:37) it began 144 m before one of 13 mph, and
# the driver pressed the gas twice, signaled 46 m before it and braked with 2.0 to 2.4
JUNCTION = 25.0, 45.0   # m of radius at most, degrees at least
JUNCTION_START = 1.5    # m/s^2, begin when slowing down in time takes this much...
JUNCTION_MOST = 2.0     # ...and never ask for more
JUNCTION_MARGIN = 6.0   # m


class LearnedCurves(MapCurves):
  SERVICE = SERVICE

  def _read(self, info) -> None:
    for curve in self.curves:
      curve.listed = False
    for c in info.curves:
      values = (c.start, c.tight, c.end, c.radius, c.heading, c.speed)
      if not c.seen.learned or not all(map(math.isfinite, values)) or c.speed <= 0 or abs(c.heading) < MIN_HEADING or c.end <= max(c.tight, 0):
        continue
      start = self.odometer + c.tight
      near = [k for k in self.curves if not k.listed and abs(k.start - start) < SAME_CURVE]
      curve = min(near, key=lambda k: abs(k.start - start)) if near else Curve()
      if not near:
        self.curves.append(curve)
      curve.start, curve.end, curve.radius, curve.heading = start, self.odometer + c.end, c.radius, abs(c.heading)
      curve.target, curve.listed = max(c.speed, MIN_CURVE_SPEED), True
      if c.radius <= JUNCTION[0] and curve.heading >= JUNCTION[1]:
        curve.start_at, curve.most, curve.margin = JUNCTION_START, JUNCTION_MOST, JUNCTION_MARGIN
        curve.side = RIGHT if c.heading > 0 else LEFT
        if self.pushed is not None and abs(c.radius - self.pushed[0]) < 0.1 * c.radius and abs(curve.heading - self.pushed[1]) < 5.0:
          curve.waved = True

  def _meant(self, sm, curve: Curve) -> bool:
    return signal_side(sm['carState']) == curve.side or self._model_view(sm, curve) == "bends"

  def _other_way(self, sm, curve: Curve) -> bool:
    # every drive had turned left there, he signaled to the right and turned right: it braked with 2.0 for the left turn's 13 mph (00000051, 16:44)
    return curve.side != 0 and signal_side(sm['carState']) == -curve.side


class LearnedStops:
  def __init__(self, CP, dt: float):
    self.dt = dt
    self.why = ""
    self.refused: float | None = None  # m to a stop at which the driver used the gas pedal
    self._clear()

  def _clear(self) -> None:
    self.lights = SeenLights()
    self.mapped: list[float] = []      # m to stop signs on the map: at those a light changes nothing
    self.distance: float | None = None  # m to the next sure stop
    self.active = self.hold = False
    self.stood = 0.0
    self.accel: float | None = None
    self.age = math.inf

  def reset(self) -> None:
    if self.active and self.distance is not None:
      self.refused, self.why = self.distance, "the driver goes on"
    self._clear()

  def _look(self, sm, v: float) -> None:
    self.lights.update(sm, v, self.dt)
    self.mapped = [distance - v * self.dt for distance in self.mapped]
    if sm.updated.get('whiskersMapInfo'):
      self.mapped = [s.distance for s in sm['whiskersMapInfo'].stops if s.kind == 'stopSign' and s.facesUs and s.basis in ('mapped', 'published')
                     ] if sm.valid['whiskersMapInfo'] else []

  def _green(self, distance: float) -> bool:
    return self.lights.go(distance) and all(abs(sign - distance) >= SAME_STOP for sign in self.mapped)

  def _read(self, sm) -> None:
    self.age = 0.0
    ahead = [s.distance for s in sm[SERVICE].stops if s.sure and math.isfinite(s.distance) and s.distance > -PAST and not self._green(s.distance)
             ] if sm.valid[SERVICE] else []
    nearest = min(ahead, default=None)
    if self.refused is not None:
      if nearest is None or nearest > self.refused + SAME_STOP:
        self.refused = None  # that was the one before
      else:
        self.refused = min(self.refused, nearest)
        ahead = [d for d in ahead if d > self.refused + SAME_STOP]
        nearest = min(ahead, default=None)
    if self.active and self.distance is not None and (nearest is None or abs(nearest - self.distance) > SAME_STOP):
      self._end("the road is no longer known")
    if self.active and nearest is not None and self.distance is not None:
      nearest = self.distance + GPS_SHARE * (nearest - self.distance)  # the wheels count better than GPS over so short a way
    self.distance = nearest

  def _end(self, why: str) -> None:
    self.active = self.hold = False
    self.stood, self.why = 0.0, why

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    v = max(v_ego, 0.0)
    self.age += self.dt
    if self.distance is not None:
      self.distance -= v * self.dt
    if self.refused is not None:
      self.refused -= v * self.dt
    self._look(sm, v)
    if self.distance is not None and self._green(self.distance):
      if self.active:
        self._end("the camera sees a green light there")
      self.distance = None
    if sm.updated[SERVICE]:
      self._read(sm)
    if self.age > STALE_SECONDS and self.active:
      self._end("nothing was heard about the road")
    if self.age > STALE_SECONDS:
      self.distance = None

    if self.distance is not None:
      need = v ** 2 / (2 * max(self.distance - SHORT, 0.5))
      if not self.active and self.distance > SHORT and v > 2.0 and STOP_START <= need <= STOP_LATEST:
        self.active, self.stood = True, 0.0
        self.why = f"always a stop here, in {round(self.distance)} m from {round(v * CV.MS_TO_MPH)} mph"
      if self.active:
        self.stood = self.stood + self.dt if v < STANDING else 0.0
        self.hold = v < STANDING
        if self.stood >= HOLD:
          self.refused = self.distance  # done with this one
          self._end("stopped")
        elif self.distance < -PAST:
          self._end("passed")
    if self.active and self.distance is not None:
      wanted = -min(max(need, LAST_METERS if self.distance < LAST_DISTANCE else 0.0), STOP_HARDEST)
      start = self.accel if self.accel is not None else min(planned, max(a_ego, 0.0))
      step = STOP_JERK * self.dt
      self.accel = float(np.clip(wanted, min(start, max(planned, wanted)) - step, start + step))
      return self.accel
    if self.accel is not None:
      self.accel += STOP_JERK * self.dt
      if self.accel >= planned:
        self.accel = None
    return self.accel

  def fill(self, wish) -> None:
    wish.active, wish.why = self.active, self.why
    wish.accel = self.accel if self.accel is not None else 0.0
    if self.active and self.distance is not None:
      wish.distance = max(self.distance, 0.0)


class LearnedMargin:
  """For controlsd: tells the lane guard to keep farther from the inner line of a curve in which it wasn't far enough before."""

  def __init__(self, params: Params):
    self.on = features.on(params, "WhiskersLearnedMargin") and features.on(params, "WhiskersRoadMemory")
    self.curves: list[tuple[float, float, int]] = []  # m to the start and the end, and the side: 0 left, 1 right
    self.age = math.inf

  @property
  def services(self) -> list[str]:
    return [SERVICE] if self.on else []

  def update(self, sm, v_ego: float, dt: float) -> tuple[float, float]:
    """More margin, in m, on the left and on the right."""
    if not self.on:
      return 0.0, 0.0
    try:
      moved = max(v_ego, 0.0) * dt
      self.age += dt
      self.curves = [(a - moved, b - moved, side) for a, b, side in self.curves]
      if sm.updated[SERVICE]:
        self.age = 0.0
        self.curves = [(c.start, c.end, int(c.heading > 0)) for c in sm[SERVICE].curves
                       if c.cuts and c.seen.learned and math.isfinite(c.start) and math.isfinite(c.end)] if sm.valid[SERVICE] else []
      extra = [0.0, 0.0]
      if self.age <= STALE_SECONDS:
        for a, b, side in self.curves:
          if a < BEFORE_CURVE * v_ego and b > 0:
            extra[side] = EXTRA_ROOM
      return extra[0], extra[1]
    except Exception:
      cloudlog.exception("the learned margin failed, and is off for this drive")
      self.on = False
      return 0.0, 0.0
