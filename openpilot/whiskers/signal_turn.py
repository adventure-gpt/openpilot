"""Slows down for a turn that the driver signals, without a route (WhiskersPilot): WhiskersSignalTurn. One of the sources in slowdowns.py.

Of the 16 times that Bryan braked on five drives in December 2026 while WhiskersPilot had the pedals, 8 were before a turn or an exit that he had signaled:
nothing told the car about it. With a route route_turn.py does that. Without one the map still knows which roads leave ours, and the turn signal
says on which side. Where he signaled for a corner on those drives, the map's road on that side was within some 15 m of where he then turned.

How it slows down, holds the speed in the turn and lets go is TurnSpeed's, also what the driver's gas does. Here is only which turn:

* the nearest road on the signal's side that the car can still slow down for gently. One that would take more than REACHABLE isn't meant: he signals before
  he passes it, and brakes himself if it is that one;
* driveways and parking lots only if there is no street on that side;
* the street before the one that he means can be picked, if he signals before it. That was once in 330 recorded minutes, at 30 mph. His gas ends it;
* not the next street after the turn that the signal was for, while it is still on, unless the model's path goes there, too;
* none on a motorway, on a route, in the first seconds of a lane change, or once the signal is off.

SignalExit does the same for a highway's exits: the curves of the ramp, slowed down for as MapCurves does on a route. A lane change is signaled as well, so
a ramp counts only when the signal has been on for a second with the ramp close ahead, and behind its beginning only if the signal was still on there.
And before it only if the car was in the outermost lane when the signal came on: 28 times he signaled to the right above 45 mph, 5 of them for an exit,
4 from that lane, and there the camera had the road's edge 3.8 to 5.1 m away and no line behind the lane's own. For most lane changes it saw one more lane.
From another lane it waits for the map to say that the car is on the ramp: a lane change beside an exit would cost 7 to 13 mph on the highway.
On his drives the map asked for 36, 28 and 20 mph on the curves of two exits, and he drove 34 to 38, 29 to 31 and 13 to 19. Of three signals near a ramp
that he didn't take, two were off 170 m and more before it, and one came on 1 s before it.
"""
from __future__ import annotations

import math
from dataclasses import replace
from types import SimpleNamespace

from openpilot.whiskers.map_curves import MapCurves
from openpilot.whiskers.route_turn import (BEFORE, GPS_SHARE, NONE, PAST, PLANNED, RIGHT, SAME_PLACE, STALE_SECONDS, Turn, TurnSpeed,
                                           planned_share, signal_side)

PARAM = "WhiskersSignalTurn"

SIGNAL_FOR = 0.5       # s
RADIUS = 18.0          # m, as the map has no line for a turn off the road. 12 mph in route_turn.py; he drove 8 to 19 there
LONGEST = 15.0         # m from the start of the turn to the middle of the crossing
LEAST_HEADING = 45.0   # degrees, less is a fork or an exit
REACHABLE = 1.4        # m/s^2. The turns that he took needed 1.2 at most when he signaled
SPEED = 5.2            # m/s, for that only
IN_IT = 10.0           # m before its start: from here on a turn stays, whatever the map and the signal say...
TOO_FAST = 10.0        # m/s, ...but nobody takes one of 18 m at 22 mph: without the signal at that speed, it wasn't for him, or is behind him
# exits
EXIT_SIGNAL = 1.0      # s that the signal has been on...
EXIT_NEAR = 5.0        # ...with the ramp this many seconds ahead
EXIT_FLICKER = 1.0     # s without a signal, that still count as with it
EXIT_UNSURE = 140.0    # m behind the beginning of the ramp until the map has to say that the car is on one. On his drives it took 96 and 124
OUTER_EDGE = 5.5       # m to the edge of the road on that side, 12 m ahead: no room for another lane
OUTER_LINE = 0.4       # how sure the camera is of a line behind the lane's own
OUTER_FOR = 1.0        # s, smoothed over
AHEAD = 8              # the model's point 12 m ahead
# The signal is for one turn. On 2027-01-01 (0x4c, 2:38) it stayed on for 3 s after a left turn, and the car braked with up to 2.2 for the next street on
# the left, 52 m ahead. That turn was behind the car with 30 degrees, counted from the steering, of the map's 52
USED = 40.0            # degrees that the car has turned to that side with the signal on, or...
USED_PASSED = 15.0     # ...this many, and the turn that was chosen is behind it
CHANGING = ('laneChangeStarting', 'laneChangeFinishing')
CHANGING_FOR = 4.0     # s of signal. A nudge of the wheel begins a lane change for openpilot, and on 2026-12-29 (0e, 7:55) that lasted 12 s, up to the corner


class SignaledTurn:
  """In the place of route_turn.NextTurn"""
  def __init__(self, dt: float):
    self.dt = dt
    self.turn: Turn | None = None
    self.branches: list[tuple[float, float, bool]] = []  # m to the crossing, degrees to the right, a driveway
    self.age = math.inf
    self.side, self.signaled = NONE, 0.0
    self.around = 0.0  # degrees that the car has turned to the signal's side since it came on
    self.passed = False  # a turn that was chosen since then is behind the car

  def _choose(self, v_ego: float) -> Turn | None:
    if self.side == NONE or self.signaled < SIGNAL_FOR:
      return None
    found = []
    for distance, heading, service in self.branches:
      if heading * self.side < LEAST_HEADING:
        continue
      half = min(RADIUS * math.tan(math.radians(min(abs(heading), 120.0)) / 2), LONGEST)
      turn = Turn(distance - half, distance + half, RADIUS, self.side, abs(heading))
      if (v_ego ** 2 - SPEED ** 2) / (2 * max(turn.start - BEFORE, 1.0)) <= REACHABLE and turn.start > 0.0:
        found.append((service, turn.start, turn))
    return min(found, key=lambda f: f[:2])[2] if found else None

  def update(self, sm, v_ego: float) -> Turn | None:
    moved = max(v_ego, 0.0) * self.dt
    self.age += self.dt
    side = signal_side(sm['carState'])
    self.signaled = self.signaled + self.dt if side == self.side else 0.0
    self.around = 0.0 if side == NONE or side != self.side else self.around + math.degrees(side * sm['controlsState'].curvature * moved)
    self.passed = self.passed and side != NONE and side == self.side
    self.side = side
    self.branches = [(d - moved, h, s) for d, h, s in self.branches]
    old = self.turn
    if old is not None:
      old = replace(old, start=old.start - moved, end=old.end - moved)
    if sm.updated['whiskersMapInfo']:
      info = sm['whiskersMapInfo']
      use = sm.valid['whiskersMapInfo'] and not info.onRoute and not info.motorway
      self.age = 0.0
      self.branches = [(b.distance, b.heading, b.service) for b in info.branches if math.isfinite(b.distance + b.heading)] if use else []
    if self.age > STALE_SECONDS:
      self.branches = []

    if old is not None and old.start < IN_IT:
      # He took the signal back and drove on, 2026-12-31 (0x35, 2:33): with Set at 30 mph the car braked for the turn 19 m behind it
      passed = side == NONE and v_ego > TOO_FAST
      self.turn = old if old.end > -PAST and side != -old.side and not passed else None
      self.passed = self.passed or (self.turn is None and side == old.side)
      return self.turn
    new = self._choose(v_ego)
    if old is not None and side == old.side:
      # the same one a moment later. It stays the one also when it takes more than REACHABLE by now
      same = [d for d, h, _ in self.branches if h * side >= LEAST_HEADING and abs(d - (old.start + old.end) / 2) < SAME_PLACE]
      if same:
        off = min((d - (old.start + old.end) / 2 for d in same), key=abs) * (GPS_SHARE if sm.updated['whiskersMapInfo'] else 0.0)
        new = replace(old, start=old.start + off, end=old.end + off)
    elif new is not None and self.signaled < CHANGING_FOR and str(sm['modelV2'].meta.laneChangeState) in CHANGING:
      new = None
    if new is not None and self.around > (USED_PASSED if self.passed else USED) and planned_share(sm['modelV2'], new) < PLANNED:
      new = None  # the next street on that side is his only if the path goes there, too
    self.turn = new
    return new


class SignalTurn(TurnSpeed):
  def __init__(self, CP, dt: float):
    super().__init__(CP, dt)
    self.next = SignaledTurn(dt)


def outermost(model, right: bool) -> bool:
  """No other lane on that side, as far as the camera sees"""
  if len(model.laneLineProbs) < 4 or len(model.roadEdges) < 2 or len(model.roadEdgeStds) < 2 or len(model.roadEdges[right].y) <= AHEAD:
    return False
  return model.laneLineProbs[3 if right else 0] < OUTER_LINE and model.roadEdgeStds[right] < 1.0 and abs(model.roadEdges[right].y[AHEAD]) < OUTER_EDGE


class SignalExit(MapCurves):
  """Another one of the sources: MapCurves with the curves of the exit that the driver signals for, instead of the route's"""
  def __init__(self, CP, dt: float):
    self.side, self.signaled, self.without_signal = NONE, 0.0, math.inf
    self.fork: float | None = None                  # m to the beginning of the ramp that is signaled for, negative behind it
    self.ramp: list[tuple[float, float, float, float, float]] = []  # its curves
    self.taken = False                              # the car went past its beginning with the signal on
    self.on_ramp = False                            # and the map has it on the ramp
    self.outer = {True: 0.0, False: 0.0}            # to the right, to the left: how much of the last second the car was in the outermost lane
    self.meant = False                              # it was when the signal came on
    super().__init__(CP, dt)

  def _forget(self) -> None:
    self.fork, self.ramp, self.taken, self.on_ramp = None, [], False, False

  def _exit(self, sm, v_ego: float) -> None:
    """Which exit it is, with every plan, also while the driver has the speed"""
    moved = max(v_ego, 0.0) * self.dt
    side = signal_side(sm['carState'])
    if side == NONE or side != self.side or self.signaled == 0.0:
      if side != NONE:
        self.meant = self.outer[side == RIGHT] > 0.5
      for right in self.outer:
        self.outer[right] += min(self.dt / OUTER_FOR, 1.0) * (outermost(sm['modelV2'], right) - self.outer[right])
    if side != NONE:
      self.signaled = self.signaled + self.dt if side == self.side else 0.0
      if side != self.side and not self.taken:
        self._forget()
      self.side, self.without_signal = side, 0.0
    else:
      self.without_signal += self.dt
      if self.without_signal > EXIT_FLICKER:
        self.signaled = 0.0
        if not self.taken:
          self._forget()
    if self.fork is not None:
      self.fork -= moved
      self.ramp = [(start - moved, end - moved, *rest) for start, end, *rest in self.ramp]
      if self.fork <= 0.0:
        self.taken = True

    if not sm.updated[self.SERVICE]:
      return
    info = sm[self.SERVICE]
    if not sm.valid[self.SERVICE] or info.onRoute:
      self._forget()
    elif self.taken:
      if info.onRamp:
        self.on_ramp, self.ramp = True, [(c.start, c.end, c.radius, c.heading, c.advisorySpeed) for c in info.curves]
      elif self.on_ramp or self.fork < -EXIT_UNSURE:  # it stayed on the highway, or the ramp is over
        self._forget()
    elif self.signaled >= EXIT_SIGNAL:
      exit_ = next((e for e in info.exits if e.right == (self.side == RIGHT)), None)
      if exit_ is not None and math.isfinite(exit_.distance) and (self.fork is not None or exit_.distance < EXIT_NEAR * v_ego):
        self.fork, self.ramp = exit_.distance, [(c.start, c.end, c.radius, c.heading, c.advisorySpeed) for c in exit_.curves]
      elif self.fork is not None and self.fork > EXIT_NEAR * v_ego:
        self._forget()

  def _read(self, info) -> None:
    curves = [SimpleNamespace(start=c[0], end=c[1], radius=c[2], heading=c[3], advisorySpeed=c[4]) for c in self.ramp]
    super()._read(SimpleNamespace(onRoute=self.fork is not None and (self.meant or self.on_ramp), curves=curves))

  def watch(self, sm, v_ego: float) -> None:
    self._exit(sm, v_ego)

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    self._exit(sm, v_ego)
    return super().update(sm, v_ego, a_ego, planned)
