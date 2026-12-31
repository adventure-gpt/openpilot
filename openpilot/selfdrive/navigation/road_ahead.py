"""Which road of the map the car is on, where it leads, and what is on it (WhiskersPilot).

With a route, what is ahead is what lies along the route. Without one it is the road the car is on, followed only as long as it is clear
which way it goes on: through side streets and past ramps the same road carries on, and at a fork, a turn or an end nothing more is said.
Distances are in meters from the car. Everything is only as good as the map.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np

from openpilot.selfdrive.navigation import map_details as md

BESIDE = 12.0           # meters: a road as close beside a ramp as this, and going the same way, may be the one that the car is on
BESIDE_ANGLE = 25.0     # degrees

HORIZON = 1500.0        # meters ahead worth knowing
BEHIND = 20.0           # meters: a stop just passed is still told, with a distance below zero
MATCH_ANGLE = 40.0      # degrees between the car's heading and the road's
MAX_STOPS = 8
MAX_CURVES = 8
MAX_BRANCHES = 16
BRANCH_REACH = 400.0    # meters
EXIT_REACH = 400.0      # meters
EXIT_ANGLE = 60.0       # degrees
EXIT_LOOK = 700.0       # meters of the ramp
BRANCH_HEADING = 40.0   # degrees: less is a fork or a ramp
FORK_VIEW = 250.0       # meters of each branch behind a ramp's fork
SURER = (0, 1, 3, 2)    # by basis, 0 the surest: what the car has seen itself is better than what is only expected
MERGE = 30.0            # meters: two of a kind this close are one (the signals of a wide intersection)

RAMP_HOLD = 6.0         # meters: a car on a highway is on a ramp beside it only once the ramp fits better by this much
SAME_ROAD_ANGLE = 35.0  # degrees: the road carries on if it bends no more than this at a junction
FORK_ANGLE = 30.0       # degrees: another road as important as this one, leaving within this, makes it a fork
U_TURN = 135.0

SAMPLE = 8.0            # meters between the looks along a route
ROUTE_LATERAL = 15.0    # meters from the route's line to the road it means

CURVE_RADIUS = 600.0    # meters: gentler than this needs no slowing at any legal speed
CURVE_HEADING = 15.0    # degrees: less than this in all is a kink, not a curve
CURVE_WINDOW = 10.0     # meters either side of a point of the line over which its bend is taken
# One point of the line that is a little off makes a tight bend out of a gentle one. On a ramp of 300 m that turned 3 to 5 degrees at every point, one
# point had 11 and the next none: 118 m by these 10 m, and the car braked from 63 to 52 mph on the highway while the car ahead kept its 65. So a bend
# is only as tight as it stays for LASTS at the speed that it asks for: 25 m at 23 mph, 55 m at 50. That is as much as a point 1.5 m beside the road
# can feign. In 319 bends of 291 recorded miles it was too slow by 6 mph and more in 36, and is in 17. Too fast by as much: 24 instead of 12, nearly all
# of them bends for 45 mph and more on roads driven at 30 to 38. A bend of 60 m is believed as before
LASTS = 2.5             # s
LATERAL = 2.0           # m/s^2 sideways, as in whiskers/map_curves.py
STEP = 2.0              # m
WIDER_MOST = ((60.0, 90.0), (1.0, 2.5))  # m by the 10 m, and how much wider it can be at most
CORNER = 60.0           # degrees at one point of the line: that is one whatever is drawn beside it
CURVE_GAP = 30.0        # meters of straight that still belong to one curve
TIGHT_SHARE = 0.4       # of a curve's curvature: what bends less, before or behind, allows 1.6 times the speed and is a curve of its own...
# ...and more of a wide curve's, by its radius: a ramp of 300 m that ends in 150 m was one curve, 39 mph from its beginning instead of 58. A corner's line is
# too rough for that. On 718 ramps of the map: 2.5 % take over 2 s less, up to 8 s, and as many as before are above 2.8 m/s2 to the side
TIGHT_SHARE_WIDE = ((30.0, 60.0), (TIGHT_SHARE, 0.7))
LEAD_IN = 15.0          # ...from this many meters on...
PAST = 10.0             # ...and the tight part goes on for this long: corners are off by some meters, and the car would speed up in them
PART_MARGIN = 5.0       # degrees more than that for the higher share: a part of 19.9 left a bend of 172 m without any slowing
PART_HEADING = 20.0     # ...if this many degrees are left for the tight part: map_curves.py doesn't look at less
TIGHTEST = 5.0          # meters
# the main lanes of a motorway are built for more than their limit, with this much to the side at most. The map has a point every 50 to 100 m there, and
# where those aren't quite in the middle, find_curves sees bends of 300 m that would have taken the car from 75 to 57 mph on an interstate
BUILT_FOR = 1.6         # m/s^2 at the limit
MOTORWAY_AHEAD = 250.0  # m, farther than the camera's signs and lights count (REACH in road_signs.py)
MOTORWAY_LIMIT = 24.6   # m/s, 55 mph, where the map has none
# a ramp is drawn from the middle of the highway over to its own lane, such as 32 degrees to the right and within 30 m as much to the left, and at its end
# back again. That is a lane change and no curve, and it would have had the car brake from 70 to 34 mph on the highway, 490 m before an exit
JOG = 60.0              # meters around where the ramp begins or ends, and the longest of them
JOG_EVEN = 0.35         # as straight afterwards as before, but for this share
JOG_BEND = 30.0         # degrees: a lone corner is no curve up to this...
JOG_ALONE = 45.0        # ...and without much of the same bend within these meters
# Where a two-way road parts into two halves, or they come together again, the map goes from the middle of the road over to the middle of the half, such
# as 14 degrees one way and 18 back within 14 m. On a state road that would have had the car brake from 50 to 23 mph
SPLIT_BEND = 45.0       # degrees each way at most: a US highway has 38 and 38 back within 12 m...
SPLIT_SHIFT = 8.0       # ...and meters over to the side, more is a bend of the road
NEAR_ROUNDABOUT = 100.0 # meters: the halves before a roundabout do bend

LIMIT_STRETCH = 100.0   # meters: another limit for less than this, and then the old one again, is a bridge that was forgotten when the limit was changed


def turn_between(first: float, second: float) -> float:
  """Degrees from one heading to another, to the right positive."""
  return (second - first + 180.0) % 360.0 - 180.0


@dataclass(frozen=True)
class Match:
  edge: md.Edge
  direction: int      # 1 driving from the edge's node a to b, -1 the other way
  position: float     # meters from node a
  lateral: float


@dataclass(frozen=True)
class Piece:
  """A stretch of one edge on the way ahead."""
  edge: md.Edge
  direction: int
  entry: float        # meters from node a, where the way comes onto it
  exit: float
  start: float        # meters from the car to the entry

  def distance(self, position: float) -> float:
    return self.start + (position - self.entry) * self.direction

  @property
  def end(self) -> float:
    return self.distance(self.exit)


@dataclass(frozen=True)
class Stop:
  distance: float
  kind: int
  faces_us: bool
  basis: int = md.MAPPED
  road_ends: bool = False


@dataclass(frozen=True)
class Curve:
  start: float
  end: float
  radius: float
  heading: float          # degrees, to the right positive
  advisory: float = 0.0   # m/s


@dataclass(frozen=True)
class Exit:
  distance: float
  right: bool
  curves: list[Curve]


@dataclass(frozen=True)
class Branch:
  distance: float
  heading: float          # degrees, to the right positive
  service: bool


def highway(edge: md.Edge) -> bool:
  """The main lanes of one, not a ramp"""
  return edge.rank >= md.TRUNK and edge.one_way and not edge.flags & md.LINK


def match(details: md.MapDetails, longitude: float, latitude: float, heading: float, radius: float,
          previous: tuple[md.Edge, int] | None = None, ramp_hold: float = 0.0) -> Match | None:
  """The road at a place that goes the car's way. previous: where the car was a moment ago, to stay on it rather than jump to its neighbor.
  ramp_hold: for a car, whose GPS is off by meters and whose lane is beside the line of the highway. A ramp starts right there."""
  near = details.near(latitude, longitude, radius)
  if not len(near.edge):
    return None
  scale = np.array([md.METERS_PER_DEGREE * math.cos(math.radians(latitude)), md.METERS_PER_DEGREE])
  starts, ends = (near.start - (longitude, latitude)) * scale, (near.end - (longitude, latitude)) * scale
  along = ends - starts
  t = np.clip(-(starts * along).sum(axis=1) / np.maximum((along * along).sum(axis=1), 1e-9), 0.0, 1.0)
  lateral = np.linalg.norm(starts + t[:, None] * along, axis=1)
  off = np.abs((near.bearing - heading + 180.0) % 360.0 - 180.0)
  backward = (off > 90.0) & ~near.one_way
  off = np.where(backward, 180.0 - off, off)
  possible = np.flatnonzero((lateral <= radius) & (off <= MATCH_ANGLE))
  if not len(possible):
    return None
  score = lateral[possible] + off[possible] / 6.0 + np.where(near.service[possible], 6.0, 0.0)
  if previous is not None:
    edge, direction = previous
    end = edge.b if direction > 0 else edge.a
    same = (near.edge[possible] == edge.id) & (backward[possible] == (direction < 0))
    score -= np.where(same, 8.0, 0.0)
    score -= np.where(np.isin(near.edge[possible], details.at(end)) & ~same, 5.0, 0.0)
    if ramp_hold and highway(edge):
      score += np.where([details.edge(int(i)).flags & md.LINK for i in near.edge[possible]], ramp_hold, 0.0)
  best = int(possible[int(score.argmin())])
  return Match(details.edge(int(near.edge[best])), -1 if backward[best] else 1, float(near.along[best] + t[best] * near.length[best]),
               float(lateral[best]))


def heading_at_end(edge: md.Edge, direction: int, leaving: bool) -> float:
  """Degrees, of the first (leaving a node) or last 15 m of an edge as driven in a direction."""
  points, along = (edge.points, edge.along) if direction > 0 else (edge.points[::-1], edge.length - edge.along[::-1])
  a, b = (0.0, min(15.0, edge.length)) if leaving else (max(edge.length - 15.0, 0.0), edge.length)
  (lon0, lon1), (lat0, lat1) = (np.interp((a, b), along, points[:, axis]) for axis in (0, 1))
  return math.degrees(math.atan2((lon1 - lon0) * math.cos(math.radians(lat0)), lat1 - lat0))


def same_road(first: md.Edge, second: md.Edge) -> bool:
  return bool((first.name and first.name == second.name) or (first.ref and set(first.ref.split(", ")) & set(second.ref.split(", "))))


def continuation(details: md.MapDetails, edge: md.Edge, direction: int) -> tuple[md.Edge, int] | None:
  """Where the road goes on after this edge, or None when it isn't clear."""
  node = edge.b if direction > 0 else edge.a
  arriving = heading_at_end(edge, direction, leaving=False)
  ways = []  # (edge, direction, degrees turned)
  for ident in details.at(node):
    other = details.edge(ident)
    for d in (1, -1):
      if (d > 0 and other.a != node) or (d < 0 and (other.b != node or other.one_way)) or (other.id == edge.id and d != direction):
        continue
      if other.rank == md.SERVICE and edge.rank != md.SERVICE:
        continue  # driveways and parking lots don't make a fork
      turn = turn_between(arriving, heading_at_end(other, d, leaving=True))
      if abs(turn) <= U_TURN:
        ways.append((other, d, turn))
  if highway(edge) and any(highway(w[0]) for w in ways):
    ways = [w for w in ways if not w[0].flags & md.LINK]  # it goes on, also where it bends and an exit goes straight
  if len(ways) == 1:
    return ways[0][0], ways[0][1]
  ahead = [w for w in ways if abs(w[2]) <= SAME_ROAD_ANGLE and same_road(edge, w[0])]
  if len(ahead) != 1:
    return None
  chosen = ahead[0]
  fork = any(w is not chosen and abs(w[2]) < FORK_ANGLE and not w[0].flags & md.LINK and w[0].rank >= edge.rank for w in ways)
  return None if fork else (chosen[0], chosen[1])


def follow(details: md.MapDetails, at: Match, horizon: float = HORIZON) -> list[Piece]:
  """The road from where the car is."""
  edge, direction = at.edge, at.direction
  entry = min(max(at.position - direction * BEHIND, 0.0), edge.length)
  piece = Piece(edge, direction, entry, edge.length if direction > 0 else 0.0, -abs(at.position - entry))
  pieces, seen = [piece], {(edge.id, direction)}
  while piece.end < horizon:
    key = (piece.edge.id, piece.direction)
    if key not in details.onward:  # the same every second: work it out once
      if len(details.onward) > 4096:
        details.onward.clear()
      details.onward[key] = continuation(details, piece.edge, piece.direction)
    onward = details.onward[key]
    if onward is None or (onward[0].id, onward[1]) in seen:
      break
    edge, direction = onward
    seen.add((edge.id, direction))
    piece = Piece(edge, direction, 0.0 if direction > 0 else edge.length, edge.length if direction > 0 else 0.0, piece.end)
    pieces.append(piece)
  return pieces


def along_route(details: md.MapDetails, route: np.ndarray, distance: np.ndarray, first: float, last: float) -> list[Piece]:
  """The roads under a (longitude, latitude) route between two distances along it. `start` is then a distance along the route."""
  at = np.arange(max(first, 0.0), min(last, distance[-1]) + SAMPLE, SAMPLE).clip(max=distance[-1])
  lon, lat = (np.interp(at, distance, route[:, axis]) for axis in (0, 1))
  lon0, lat0, lon1, lat1 = (np.interp(np.clip(at + step, 0, distance[-1]), distance, route[:, axis])
                            for step, axis in ((-6.0, 0), (-6.0, 1), (6.0, 0), (6.0, 1)))
  headings = np.degrees(np.arctan2((lon1 - lon0) * np.cos(np.radians(lat)), lat1 - lat0))

  runs: list[list] = []  # [edge, direction, first position, last position, route distance of the first]
  previous = None
  for i in range(len(at)):
    found = match(details, float(lon[i]), float(lat[i]), float(headings[i]), ROUTE_LATERAL, previous)
    if found is None:
      previous = None
      continue
    previous = (found.edge, found.direction)
    if runs and runs[-1][0].id == found.edge.id and runs[-1][1] == found.direction:
      runs[-1][3] = found.position
    else:
      runs.append([found.edge, found.direction, found.position, found.position, float(at[i])])

  pieces = []
  for edge, direction, entry, end, start in runs:
    # the samples stop short of the ends of an edge: reach them
    near, far = (0.0, edge.length) if direction > 0 else (edge.length, 0.0)
    if abs(entry - near) <= SAMPLE + 2.0:
      start -= abs(entry - near)
      entry = near
    if abs(end - far) <= SAMPLE + 2.0:
      end = far
    pieces.append(Piece(edge, direction, entry, end, start))
  return pieces


def stops_on(pieces: list[Piece], here: float = 0.0, horizon: float = HORIZON) -> list[Stop]:
  """Nearest first. here: what `start` of the pieces is at the car."""
  found = []
  for piece in pieces:
    facing = md.FORWARD if piece.direction > 0 else md.BACKWARD
    sure = md.FORWARD_SURE if piece.direction > 0 else md.BACKWARD_SURE
    main = highway(piece.edge)
    low, high = sorted((piece.entry, piece.exit))
    for control in piece.edge.controls:
      if control.facing & facing and low - 0.5 <= control.position <= high + 0.5:
        if main and control.kind == md.STOP and (piece.edge.rank == md.MOTORWAY or control.basis != md.MAPPED):
          continue  # the states' lists have some of a side road or a ramp there
        distance = piece.distance(control.position) - here
        if -BEHIND <= distance <= horizon:
          found.append(Stop(distance, control.kind, bool(control.facing & sure), control.basis, control.road_ends))
  return merge(found)


def merge(found: list[Stop]) -> list[Stop]:
  """Nearest first, and each place once: as the surest of its sources has it, and of equal ones at the nearest distance. What is only expected
  says nothing next to a signal, or to a sign of another kind, that somebody has seen."""
  merged: list[Stop] = []
  for stop in sorted(found, key=lambda s: s.distance):
    for i, other in enumerate(merged):
      if other.kind == stop.kind and stop.distance - other.distance <= MERGE:
        best = min(other, stop, key=lambda s: SURER[s.basis])
        merged[i] = Stop(best.distance, best.kind, other.faces_us or stop.faces_us, best.basis, other.road_ends or stop.road_ends)
        break
    else:
      merged.append(stop)
  seen = [s.distance for s in merged if s.basis != md.GUESSED and s.kind != md.RAILROAD]
  left = [s for s in merged if s.basis != md.GUESSED or all(abs(s.distance - d) > MERGE for d in seen)]
  return sorted(left, key=lambda s: s.distance)[:MAX_STOPS]


def without_forgotten(ahead: list[Piece], shown: float) -> list[float]:
  """The limit on each piece of the way ahead, without short stretches that differ from the same road before and after them"""
  stretches: list[list] = []  # [limit, pieces]
  for piece in ahead:
    limit = piece.edge.speed[0 if piece.direction > 0 else 1]
    if stretches and abs(stretches[-1][0] - limit) <= 0.1:
      stretches[-1][1].append(piece)
    else:
      stretches.append([limit, [piece]])
  before = shown
  for stretch, (after, beyond) in pairwise(stretches):
    under = stretch[1]
    if before and abs(after - before) <= 0.1 and under[-1].end - under[0].start <= LIMIT_STRETCH and same_road(under[0].edge, beyond[0].edge):
      stretch[0] = before
    before = stretch[0]
  return [limit for limit, under in stretches for _ in under]


def speed_limits(pieces: list[Piece], here: float = 0.0, horizon: float = HORIZON, shown: float = 0.0) -> tuple[float, float, float]:
  """(the limit here, the next different one, its distance) in m/s and meters, 0 where the map says nothing. shown: the limit a moment ago."""
  ahead = [p for p in pieces if p.end - here > 0.0]
  if not ahead:
    return 0.0, 0.0, 0.0
  limits = [(limit, p.start - here) for limit, p in zip(without_forgotten(ahead, shown), ahead, strict=True)]
  current = limits[0][0] if limits[0][1] <= BEHIND else 0.0
  for limit, distance in limits[1 if current else 0:]:
    if limit and abs(limit - current) > 0.1 and distance <= horizon:
      return current, limit, max(distance, 0.0)
  return current, 0.0, 0.0


def on_motorway(pieces: list[Piece], here: float = 0.0) -> bool:
  """Whether the car is on the main lanes of a motorway and stays there for MOTORWAY_AHEAD. Other divided highways can have traffic lights"""
  ahead = [p for p in pieces if p.end > here and p.start < here + MOTORWAY_AHEAD]
  return bool(ahead) and ahead[0].start <= here and ahead[-1].end >= here + MOTORWAY_AHEAD and \
         all(p.edge.rank == md.MOTORWAY and highway(p.edge) for p in ahead)


def exits_on(details: md.MapDetails, pieces: list[Piece], here: float = 0.0) -> list[Exit]:
  """The next ramp to each side that leaves the main lanes of the highway under the car, and its curves"""
  found: dict[bool, Exit] = {}
  for i, piece in enumerate(pieces):
    distance = piece.end - here
    if not highway(piece.edge) or distance > EXIT_REACH:
      break
    if distance <= 0.0 or i + 1 == len(pieces):  # where the highway itself isn't clear, neither is the side
      continue
    node, onward = piece.edge.b, pieces[i + 1]
    straight = heading_at_end(onward.edge, onward.direction, leaving=True)
    for ramp in (details.edge(ident) for ident in details.at(node)):
      if not ramp.flags & md.LINK or not ramp.one_way or ramp.a != node:
        continue
      turn = turn_between(straight, heading_at_end(ramp, 1, leaving=True))
      if not 0.5 < abs(turn) < EXIT_ANGLE or (turn > 0) in found:
        continue
      way, seen = [*pieces[:i + 1], Piece(ramp, 1, 0.0, ramp.length, piece.end)], {ramp.id}
      while way[-1].end - piece.end < EXIT_LOOK:
        after = continuation(details, way[-1].edge, way[-1].direction)
        if after is None or after[0].id in seen:
          break
        seen.add(after[0].id)
        edge, d = after
        way.append(Piece(edge, d, 0.0 if d > 0 else edge.length, edge.length if d > 0 else 0.0, way[-1].end))
      line, distances = line_of(way)
      curves = [Curve(c.start - here, c.end - here, c.radius, c.heading, c.advisory) for c in curves_on(line, distances, way) if c.start > piece.end - JOG / 2]
      found[turn > 0] = Exit(distance, turn > 0, curves[:MAX_CURVES])
  return sorted(found.values(), key=lambda e: e.distance)


def branches_on(details: md.MapDetails, pieces: list[Piece], here: float = 0.0) -> list[Branch]:
  """The roads that leave the way ahead at the ends of its pieces, nearest first, to either side"""
  found = []
  for piece in pieces:
    distance = piece.end - here
    if not 0.0 < distance <= BRANCH_REACH or piece.exit not in (0.0, piece.edge.length):
      continue
    node, arriving = piece.edge.b if piece.direction > 0 else piece.edge.a, heading_at_end(piece.edge, piece.direction, leaving=False)
    for other in (details.edge(i) for i in details.at(node)):
      for d in (1, -1):
        if (other.a if d > 0 else other.b) == node and other.id != piece.edge.id and not (d < 0 and other.one_way):
          turn = turn_between(arriving, heading_at_end(other, d, leaving=True))
          if BRANCH_HEADING <= abs(turn) <= U_TURN:
            found.append(Branch(distance, turn, other.rank == md.SERVICE))
  return sorted(found, key=lambda b: b.distance)[:MAX_BRANCHES]


def forks(details: md.MapDetails, edge: md.Edge, direction: int) -> bool:
  """Whether there is more than one way to go on at the end of a ramp's piece"""
  node, arriving, ways = edge.b if direction > 0 else edge.a, heading_at_end(edge, direction, leaving=False), 0
  for other in (details.edge(i) for i in details.at(node)):
    for d in (1, -1):
      if (other.a if d > 0 else other.b) == node and other.id != edge.id and not (d < 0 and other.one_way) and other.rank != md.SERVICE:
        ways += abs(turn_between(arriving, heading_at_end(other, d, leaving=True))) <= U_TURN
  return ways > 1


def onto_highway(pieces: list[Piece], here: float = 0.0, details: md.MapDetails | None = None) -> tuple[float, float]:
  """(meters to where the ramp under the car becomes a highway, the limit there in m/s or 0), or zeros where it leads elsewhere or the car is on no ramp.
  Ramps have no limit on the map as a rule, and the one of the street before them is too slow for a merge.
  With details, for a car without a route: not before a fork of the ramp either. At 6 of New England's 2500 ways onto a highway the straighter branch
  leads there and the other one to a street, and a set speed that went up before it would stay up."""
  ahead = [p for p in pieces if p.end - here > 0.0]
  if not ahead or ahead[0].start - here > 0.0 or not ahead[0].edge.flags & md.LINK:
    return 0.0, 0.0
  after = next((i for i, p in enumerate(ahead) if not p.edge.flags & md.LINK), None)
  if after is None or not highway(ahead[after].edge):
    return 0.0, 0.0
  # from the piece that the last fix was on: here can be past a fork that the car hasn't been seen behind yet
  if details is not None and any(forks(details, p.edge, p.direction) for p in pieces if p.end <= ahead[after].start):
    return 0.0, 0.0
  limits = [p.edge.speed[0 if p.direction > 0 else 1] for p in ahead[after:] if highway(p.edge)]
  return max(ahead[after].start - here, 0.1), next((limit for limit in limits if limit), 0.0)


def stop_past_fork(details: md.MapDetails, pieces: list[Piece], here: float = 0.0) -> Stop | None:
  """Where a ramp splits before the street, to the left and to the right, follow() ends: nobody knows which way the car goes. What it hears of
  behind the fork can come too late: on 0x20 a light 34 m behind it. In WhiskersSim a car told 26 m ahead stopped for a red light at the end of a ramp in 7
  of 12 runs, one told early in all 12.
  * A light on one of the branches is told if the car has to stop on each of the others as well. Not beside a lane that yields: in WhiskersSim the car then
    stopped there for its neighbors' red light in 12 of 12 runs, and in 3 without the map's word. Nothing brakes for a light because the map has it: it only
    helps the camera to be sure of what it sees.
  * For a stop sign or the end of the road the car does brake, so that is only told if every branch has one within FORK_VIEW: the farthest, and only as
    sure as the least sure."""
  last = pieces[-1]
  if not last.edge.flags & md.LINK or last.end - here >= HORIZON:
    return None
  node, arriving = last.edge.b if last.direction > 0 else last.edge.a, heading_at_end(last.edge, last.direction, leaving=False)
  stops: list[Stop | None] = []
  lights: list[Stop] = []
  through = False
  for other in (details.edge(i) for i in details.at(node)):
    for d in (1, -1):
      if (other.a if d > 0 else other.b) != node or other.id == last.edge.id or (d < 0 and other.one_way) or other.rank == md.SERVICE:
        continue
      if abs(turn_between(arriving, heading_at_end(other, d, leaving=True))) > U_TURN:
        continue
      if not other.flags & md.LINK:
        return None  # the ramp is over, and the street's own signs are told
      way = follow(details, Match(other, d, 0.0 if d > 0 else other.length, 0.0), FORK_VIEW)
      stop = next((s for s in stops_on(way, 0.0, FORK_VIEW) if s.faces_us or s.road_ends), None)
      through = through or stop is None or (stop.kind == md.YIELD and not stop.road_ends)
      stops.append(stop)
      if stop is not None and stop.kind == md.SIGNAL and stop.faces_us:
        lights.append(stop)
  if len(stops) < 2 or through:
    return None
  if lights:
    light = min(lights, key=lambda s: s.distance)
    return replace(light, distance=last.end - here + light.distance)
  sure = [s for s in stops if s is not None and s.kind == md.STOP]
  if len(sure) < len(stops):
    return None
  return Stop(last.end - here + max(s.distance for s in sure), md.STOP, all(s.faces_us for s in sure), max((s.basis for s in sure), key=lambda b: SURER[b]),
              any(s.road_ends for s in sure))


def surely_on(details: md.MapDetails, at: Match, longitude: float, latitude: float, heading: float, highway_may: bool = True) -> bool:
  """Whether no street and no other branch of the ramp is so close beside the car's ramp, and going the same way, that it might be on that instead.
  highway_may: the highway itself may be."""
  near = details.near(latitude, longitude, at.lateral + BESIDE)
  scale = np.array([md.METERS_PER_DEGREE * math.cos(math.radians(latitude)), md.METERS_PER_DEGREE])
  starts, ends = (near.start - (longitude, latitude)) * scale, (near.end - (longitude, latitude)) * scale
  along = ends - starts
  t = np.clip(-(starts * along).sum(axis=1) / np.maximum((along * along).sum(axis=1), 1e-9), 0.0, 1.0)
  off = np.abs((near.bearing - heading + 180.0) % 360.0 - 180.0)
  off = np.where(near.one_way, off, np.minimum(off, 180.0 - off))
  beside = (np.linalg.norm(starts + t[:, None] * along, axis=1) <= at.lateral + BESIDE) & (off <= BESIDE_ANGLE)
  others = (details.edge(int(i)) for i in set(near.edge[beside]) - {at.edge.id})
  start, end = (at.edge.a, at.edge.b) if at.direction > 0 else (at.edge.b, at.edge.a)
  return all((highway_may and highway(e)) or (e.flags & md.LINK and (e.b == start or e.a == end)) for e in others)


def line_of(pieces: list[Piece]) -> tuple[np.ndarray, np.ndarray]:
  """The (longitude, latitude) line of a road followed piece by piece, and each point's distance from the car."""
  points, distances = [], []
  for piece in pieces:
    edge = piece.edge
    low, high = sorted((piece.entry, piece.exit))
    at = np.r_[low, edge.along[(edge.along > low) & (edge.along < high)], high]
    if piece.direction < 0:
      at = at[::-1]
    points.append(np.column_stack([np.interp(at, edge.along, edge.points[:, axis]) for axis in (0, 1)]))
    distances.append(piece.start + np.abs(at - piece.entry))
  return np.concatenate(points), np.concatenate(distances)


def ramp_ends(pieces: list[Piece]) -> list[float]:
  """Where the way goes from a highway onto a ramp, from a ramp onto a highway, or from one ramp onto another"""
  return [after.start for before, after in pairwise(pieces) if (before.edge.flags | after.edge.flags) & md.LINK and
          all(p.edge.rank >= md.TRUNK and p.edge.one_way for p in (before, after))]


def splits(pieces: list[Piece]) -> list[float]:
  """Where a two-way road parts into two one-way halves, or they come together again"""
  round_ones = [p for p in pieces if p.edge.flags & md.ROUNDABOUT]
  return [after.start for before, after in pairwise(pieces) if before.edge.one_way != after.edge.one_way and same_road(before.edge, after.edge) and
          not (before.edge.flags | after.edge.flags) & md.LINK and
          all(p.start - after.start > NEAR_ROUNDABOUT or after.start - p.end > NEAR_ROUNDABOUT for p in round_ones)]


def without_jogs(bend: np.ndarray, corner: np.ndarray, ends: Iterable[float], parted: Iterable[float] = ()) -> np.ndarray:
  bend = bend.copy()
  for end, split in [*((e, False) for e in ends), *((e, True) for e in parted)]:
    near = np.flatnonzero((np.abs(corner - end) < JOG) & (np.abs(bend) > 0.5))
    size, jog = 0.0, None
    for i, first in enumerate(near):  # over and back
      for last in near[i + 1:]:
        if corner[last] - corner[first] > JOG:
          break
        part = bend[first:last + 1]
        right, left = part[part > 0].sum(), -part[part < 0].sum()
        if split and (max(right, left) > SPLIT_BEND or
                      abs((np.diff(corner[first:last + 1]) * np.sin(np.radians(np.cumsum(part[:-1])))).sum()) > SPLIT_SHIFT):
          continue
        if abs(right - left) <= JOG_EVEN * max(right, left) and min(right, left) > size:
          size, jog = min(right, left), slice(first, last + 1)
    if jog is not None:
      bend[jog] = 0.0
    for i in near if not split else ():  # only over
      beside = (np.abs(corner - corner[i]) < JOG_ALONE) & (np.sign(bend) == np.sign(bend[i]))
      if 0.0 < abs(bend[i]) < JOG_BEND and np.abs(bend[beside]).sum() < 1.4 * abs(bend[i]):
        bend[i] = 0.0
  return bend


def curves_on(points: np.ndarray, distances: np.ndarray, pieces: list[Piece]) -> list[Curve]:
  """The curves of the way along these pieces of road"""
  return with_advisories(find_curves(points, distances, ramp_ends(pieces), splits(pieces)), pieces)


def find_curves(points: np.ndarray, distances: np.ndarray, ramps: Iterable[float] = (), parted: Iterable[float] = ()) -> list[Curve]:
  """The curves of a (longitude, latitude) line. distances: what to call each point; the curves' start and end are in the same.
  ramps: from ramp_ends, parted: from splits.

  A map draws a curve as straight stretches between points. The bend at a point is taken to be spread over half of each stretch beside it,
  so that evenly spaced points on a circle give its radius exactly, and a lone corner a tight one."""
  if len(points) < 3:
    return []
  steps = np.diff(points, axis=0) * md.METERS_PER_DEGREE
  steps[:, 0] *= np.cos(np.radians(points[:-1, 1]))
  length = np.linalg.norm(steps, axis=1)
  keep = length > 0.5
  steps, length, at = steps[keep], length[keep], distances[1:][keep] - length[keep]  # where each stretch starts
  if len(length) < 2:
    return []
  headings = np.degrees(np.arctan2(steps[:, 0], steps[:, 1]))
  bend = (np.diff(headings) + 180.0) % 360.0 - 180.0
  corner = at[1:]
  bend = without_jogs(bend, corner, ramps, parted)
  cap = np.where(np.abs(bend) < 25.0, 40.0, 10.0)  # a long straight before a slight bend isn't part of it; a sharp corner is short
  before, after = np.minimum(length[:-1] / 2, cap), np.minimum(length[1:] / 2, cap)
  spread = before + after

  total_bend, total_spread = np.r_[0.0, np.cumsum(bend)], np.r_[0.0, np.cumsum(spread)]
  # how far the road has turned by where: each bend evenly over its stretches
  turning_at = np.column_stack([corner - before, corner + after]).ravel()
  turned = np.column_stack([total_bend[:-1], total_bend[1:]]).ravel()

  def lasting(tightest: float, start: float, end: float, side: float) -> float:
    """The radius that this curve has for LASTS, from its tightest on"""
    radius = tightest
    for wider in np.geomspace(tightest, tightest * np.interp(tightest, *WIDER_MOST), 16)[1:]:
      steps = max(round(LASTS * math.sqrt(LATERAL * wider) / STEP), 1)
      at = np.arange(start - STEP * steps, end + STEP * (steps + 1), STEP)
      heading = np.interp(at, turning_at, turned) * side
      if math.radians((heading[steps:] - heading[:-steps]).max()) / (STEP * steps) >= 1.0 / wider:
        break
      radius = float(wider)
    return radius

  def curvature_over(window: float) -> np.ndarray:
    low, high = np.searchsorted(corner, corner - window), np.searchsorted(corner, corner + window, side='right')
    return np.radians(total_bend[high] - total_bend[low]) / (total_spread[high] - total_spread[low])
  curvature = curvature_over(CURVE_WINDOW)
  # a point of the line just beside a corner has no bend, but a long stretch: that made 54 m, 24 mph, of a right angle, for one corner in sixty
  own = np.radians(bend) / np.maximum(spread, 2 * CURVE_WINDOW)
  curvature = np.where((np.abs(bend) >= CORNER) & (np.abs(own) > np.abs(curvature)), own, curvature)

  groups: list[list[int]] = []
  for i in np.flatnonzero((np.abs(curvature) > 1.0 / CURVE_RADIUS) & (np.abs(bend) > 0.5)):
    last = groups[-1][-1] if groups else None
    if last is not None and np.sign(curvature[i]) == np.sign(curvature[last]) and (corner[i] - before[i]) - (corner[last] + after[last]) <= CURVE_GAP:
      groups[-1].append(int(i))
    else:
      groups.append([int(i)])

  curves = []
  for group in groups:
    # where a curve begins and ends it bends half as much, over a long reach: that bend still belongs to it
    for end, step in ((0, -1), (-1, 1)):
      i = group[end] + step
      if 0 <= i < len(bend) and abs(bend[i]) > 0.5 and np.sign(bend[i]) == np.sign(bend[group].sum()) and \
         abs(corner[i] - corner[group[end]]) - spread[i] / 2 - spread[group[end]] / 2 <= CURVE_GAP:
        group.insert(0, i) if step < 0 else group.append(i)
    heading = float(bend[group].sum())
    if abs(heading) >= CURVE_HEADING:
      start, end = float(corner[group[0]] - before[group[0]]), float(corner[group[-1]] + after[group[-1]])
      radius = lasting(max(1.0 / float(np.abs(curvature[group]).max()), TIGHTEST), start, end, math.copysign(1.0, heading))
      curves += by_radius(Curve(start, end, radius, heading), turning_at, turned)
  return curves


def by_radius(curve: Curve, turning_at: np.ndarray, turned: np.ndarray) -> list[Curve]:
  """A curve and what it has before and behind its tight part as curves of their own. A road that drifts to the left before its left corner was one curve with
  the corner's radius from the beginning: the car would have been at the corner's 16 mph up to 95 m too early, on 3 of 7 recorded turns, and stayed there."""
  side = math.copysign(1.0, curve.heading)

  def turn(start: float, end: float) -> float:
    return float(np.diff(np.interp((start, end), turning_at, turned))[0])
  at = np.arange(curve.start, curve.end + STEP, STEP)
  curvature = np.radians(np.interp(at + CURVE_WINDOW, turning_at, turned) - np.interp(at - CURVE_WINDOW, turning_at, turned)) * side / (2 * CURVE_WINDOW)
  share = float(np.interp(curve.radius, *TIGHT_SHARE_WIDE))
  into = CURVE_WINDOW * (share - TIGHT_SHARE) / (TIGHT_SHARE_WIDE[1][1] - TIGHT_SHARE)  # a higher share is reached later on the way into the tight part
  rough, tight = at[curvature >= TIGHT_SHARE / curve.radius], at[curvature >= share / curve.radius]
  if len(tight) == 0:
    return [curve]
  start, end = max(float(rough[0]) - STEP, curve.start), min(float(rough[-1]) + PAST, curve.end)
  # The higher share only where the other finds nothing to part, or the easement into the tight bend would count as the gentle one's. And only for enough
  # of a bend beside the tight part: what bends too little for a curve of its own is left out, and here that isn't gentle
  if turn(curve.start, start) * side < CURVE_HEADING:
    later = float(tight[0]) - STEP - into
    if turn(curve.start, max(later, curve.start)) * side >= PART_HEADING + PART_MARGIN:
      start = later
  if turn(end, curve.end) * side < CURVE_HEADING:
    sooner = float(tight[-1]) + max(PAST, into)
    if turn(min(sooner, curve.end), curve.end) * side >= PART_HEADING + PART_MARGIN:
      end = sooner
  before, behind = start - curve.start >= LEAD_IN, curve.end - end >= LEAD_IN
  start, end = start if before else curve.start, end if behind else curve.end
  if not (before or behind) or abs(turn(start, end)) < PART_HEADING + (PART_MARGIN if share > TIGHT_SHARE else 0.0):
    return [curve]
  parts, corner = [], curve.heading
  for low, high, here in ((curve.start, start, before), (end, curve.end, behind)):
    heading = turn(low, high) if here else 0.0
    if heading * side >= CURVE_HEADING:
      own = curvature[(at >= low + (CURVE_WINDOW if low == end else 0.0)) & (at <= high - (CURVE_WINDOW if high == start else 0.0))]  # not the corner's
      most = max(float(own.max(initial=0.0)), math.radians(abs(heading)) / (high - low))
      parts += by_radius(Curve(low, high, max(1.0 / most, curve.radius), heading, curve.advisory), turning_at, turned)
      corner -= heading
  parts.append(Curve(start, end, curve.radius, corner, curve.advisory))
  return sorted(parts, key=lambda c: c.start)


def with_advisories(curves: list[Curve], pieces: list[Piece]) -> list[Curve]:
  """The advisory speed signed where each curve is, if the map has one."""
  out = []
  for curve in curves:
    signed = [p.edge.advisory[0 if p.direction > 0 else 1] for p in pieces if p.start < curve.end and p.end > curve.start]
    advisory = min((v for v in signed if v), default=0.0)
    out.append(Curve(curve.start, curve.end, max(curve.radius, least_radius(curve, pieces)), curve.heading, advisory))
  return out


def least_radius(curve: Curve, pieces: list[Piece]) -> float:
  """What a curve has at least there, whatever the map's line looks like. Only for the main lanes of a motorway: ramps and other roads can be tight."""
  under = [p for p in pieces if p.start < curve.end and p.end > curve.start]
  if not under or not all(p.edge.rank == md.MOTORWAY and highway(p.edge) for p in under):
    return 0.0
  return min(p.edge.speed[0 if p.direction > 0 else 1] or MOTORWAY_LIMIT for p in under) ** 2 / BUILT_FOR
