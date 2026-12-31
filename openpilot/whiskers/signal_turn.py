"""Slows down for a turn that the driver signals, without a route (WhiskersPilot): WhiskersSignalTurn. One of the sources in slowdowns.py.

Of the 16 times that Bryan braked on five drives in December 2026 while WhiskersPilot had the pedals, 8 were before a turn or an exit that he had signaled:
nothing told the car about it. With a route route_turn.py does that. Without one the map still knows which roads leave ours, and the turn signal
says on which side. Where he signaled for a corner on those drives, the map's road on that side was within some 15 m of where he then turned.

How it slows down, holds the speed in the turn and lets go is TurnSpeed's, also what the driver's gas does. Here is only which turn:

* the nearest road on the signal's side that the car can still slow down for gently. One that would take more than REACHABLE isn't meant: he signals before
  he passes it, and brakes himself if it is that one;
* driveways and parking lots only if there is no street on that side;
* the street before the one that he means can be picked, if he signals before it. That was once in 330 recorded minutes, at 30 mph. His gas ends it;
* none on a motorway, on a route, while changing lanes, or once the signal is off.
"""
from __future__ import annotations

import math
from dataclasses import replace

from openpilot.whiskers.route_turn import BEFORE, GPS_SHARE, LEFT, NONE, PAST, RIGHT, SAME_PLACE, STALE_SECONDS, Turn, TurnSpeed, signal_side

PARAM = "WhiskersSignalTurn"

SIGNAL_FOR = 0.5       # s
RADIUS = 18.0          # m, as the map has no line for a turn off the road. 12 mph in route_turn.py; he drove 8 to 19 there
LONGEST = 15.0         # m from the start of the turn to the middle of the crossing
LEAST_HEADING = 45.0   # degrees, less is a fork or an exit
REACHABLE = 1.4        # m/s^2. The turns that he took needed 1.2 at most when he signaled
SPEED = 5.2            # m/s, for that only
IN_IT = 10.0           # m before its start: from here on a turn stays, whatever the map and the signal say
CHANGING = ('laneChangeStarting', 'laneChangeFinishing')


class SignaledTurn:
  """In the place of route_turn.NextTurn"""
  def __init__(self, dt: float):
    self.dt = dt
    self.turn: Turn | None = None
    self.branches: list[tuple[float, float, bool]] = []  # m to the crossing, degrees to the right, a driveway
    self.age = math.inf
    self.side, self.signaled = NONE, 0.0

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
      self.turn = old if old.end > -PAST and side != -old.side else None
      return self.turn
    new = self._choose(v_ego)
    if old is not None and side == old.side:
      # the same one a moment later. It stays the one also when it takes more than REACHABLE by now
      same = [d for d, h, _ in self.branches if h * side >= LEAST_HEADING and abs(d - (old.start + old.end) / 2) < SAME_PLACE]
      if same:
        off = min((d - (old.start + old.end) / 2 for d in same), key=abs) * (GPS_SHARE if sm.updated['whiskersMapInfo'] else 0.0)
        new = replace(old, start=old.start + off, end=old.end + off)
    elif new is not None and str(sm['modelV2'].meta.laneChangeState) in CHANGING:
      new = None
    self.turn = new
    return new


class SignalTurn(TurnSpeed):
  def __init__(self, CP, dt: float):
    super().__init__(CP, dt)
    self.next = SignaledTurn(dt)


__all__ = ['LEFT', 'RIGHT', 'PARAM', 'SignalTurn', 'SignaledTurn']
