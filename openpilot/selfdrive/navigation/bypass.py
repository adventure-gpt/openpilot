"""Roads that cut the corner at an intersection (WhiskersPilot, the WhiskersBypassLanes setting).

Next to many intersections a short link road, with a triangle of grass in between, takes one of the turns. It is on the map, but routers charge
for using a link, and so both Mapbox and Valhalla often send the route through the middle, where hardly anybody who turns there drives. The
picture of the route and the next maneuver, which the route model follows, then show a turn that the road doesn't have.

find() looks in the map details file for a link from the road before a turn to the road after it that is shorter than the way through the middle.
take() then asks the same router for the same route over that link. So one-way roads, forbidden turns and closed roads stay the router's
business, and so do the maneuvers and lanes. The new route is only taken if it is no longer and differs nowhere else.
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import replace

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation.providers import RouteRequest, RoutingProvider
from openpilot.selfdrive.navigation.route import along_path, cumulative_distance, local_meters
from openpilot.selfdrive.navigation.tile_sources import media_dir
from openpilot.selfdrive.navigation.usual_routes import distances, duration_of, path_of

TURNS = ('turn', 'end of road', 'continue')
REACH = 150.0             # meters from the intersection to either end of the link, along the route
ON_PATH = 2.0             # meters: both maps are OpenStreetMap, so an end of the link is a point of the route's own line
MIN_SAVED = 3.0           # meters that the link is shorter than the way through the middle
MAX_PIECES = 5            # a link is cut wherever another road touches it
MAX_BEND = 100.0          # degrees between the road and the link at either end. More is no way to cut a corner
MIN_TURN = 30.0           # degrees
MAX_BYPASSES = 6          # of one route, the nearest ones. The rest come with a later route
HORIZON = 60_000.0        # meters of route looked at
MAX_DIFFERENT = 400       # points of a route that aren't on the other one. With more it is another way
SLOWER = 15.0             # seconds that the router may find each of them slower: it counts its charge for links as time


def bearing(a, b) -> float:
  east, north = local_meters(b, a)
  return math.degrees(math.atan2(east, north)) % 360


def turned(a: float, b: float) -> float:
  return abs((b - a + 180) % 360 - 180)


def links_from(details: md.MapDetails, edges: list[md.Edge], node: int, passed: tuple[int, ...] = ()) -> Iterator[list[tuple[md.Edge, bool]]]:
  """Every way over links alone that starts at a node: [(edge, whether it is driven from a to b)]."""
  for edge in edges:
    if edge.id in passed:
      continue
    for start, forward in ((edge.a, True), (edge.b, False)):
      if start != node or (not forward and edge.one_way):
        continue
      piece = [(edge, forward)]
      yield piece
      if len(passed) + 1 < MAX_PIECES:
        for rest in links_from(details, edges, edge.b if forward else edge.a, (*passed, edge.id)):
          yield piece + rest


def line_of(way: list[tuple[md.Edge, bool]]) -> np.ndarray:
  return np.concatenate([edge.points if forward else edge.points[::-1] for edge, forward in way])


def at_turn(details: md.MapDetails, before: np.ndarray, after: np.ndarray) -> np.ndarray | None:
  """The shortest link past a turn, as (longitude, latitude) rows. `before` ends at the intersection and `after` starts there."""
  middle = before[-1]
  near = details.near(float(middle[1]), float(middle[0]), REACH)
  edges = [e for e in (details.edge(int(i)) for i in np.unique(near.edge)) if e.flags & md.LINK and not e.flags & md.ROUNDABOUT and e.length <= 2 * REACH]
  if not edges:
    return None
  to_middle, from_middle = cumulative_distance(before), cumulative_distance(after)
  best, shortest = None, math.inf
  for start in {e.a for e in edges} | {e.b for e in edges}:
    first = next(e.points[0] if e.a == start else e.points[-1] for e in edges if start in (e.a, e.b))
    along, off = along_path(before, first)
    left = float(to_middle[-1]) - along
    if off > ON_PATH or not 1.0 < left <= REACH:
      continue
    for way in links_from(details, edges, start):
      line = line_of(way)
      out, off = along_path(after, line[-1])
      length = sum(e.length for e, _ in way)
      if off > ON_PATH or not 1.0 < out <= min(REACH, float(from_middle[-1])) or length + MIN_SAVED > left + out or length >= shortest:
        continue
      road_in = bearing(_point(before, to_middle, along - 10.0), _point(before, to_middle, along + 1.0))
      road_out = bearing(_point(after, from_middle, out - 1.0), _point(after, from_middle, out + 10.0))
      if turned(road_in, bearing(line[0], line[1])) <= MAX_BEND and turned(bearing(line[-2], line[-1]), road_out) <= MAX_BEND:
        best, shortest = line, length
  return best


def _point(path: np.ndarray, distance: np.ndarray, at: float) -> tuple[float, float]:
  return float(np.interp(at, distance, path[:, 0])), float(np.interp(at, distance, path[:, 1]))


def _clean(path: np.ndarray) -> np.ndarray:
  """Without points that repeat, as where one step ends and the next begins."""
  keep = np.r_[True, np.any(np.diff(path, axis=0) != 0.0, axis=1)]
  return path[keep]


def find(steps: list[dict], details: md.MapDetails) -> list[tuple[float, float, float]]:
  """(longitude, latitude, heading) of a point on each link that the route should take, in the order they come."""
  found = []
  lines = [np.array(s['geometry']['coordinates'], dtype=np.float64).reshape((-1, 2)) for s in steps]
  driven = 0.0
  for i in range(1, len(steps)):
    driven += float(steps[i - 1]['distance'])
    if driven > HORIZON or len(found) >= MAX_BYPASSES:
      break
    if (steps[i].get('maneuver') or {}).get('type') not in TURNS or not details.covers(float(lines[i][0][1]), float(lines[i][0][0])):
      continue
    # the maneuver before or after can be closer than a link reaches
    before, after = _clean(np.concatenate(lines[max(i - 3, 0):i])), _clean(np.concatenate(lines[i:i + 3]))
    if len(before) < 2 or len(after) < 2 or turned(bearing(before[-2], before[-1]), bearing(after[0], after[1])) < MIN_TURN:
      continue
    line = at_turn(details, before, after)
    if line is None:
      continue
    along = cumulative_distance(line)
    half = float(along[-1]) / 2
    piece = min(int(np.searchsorted(along, half, side='right')) - 1, len(line) - 2)
    lon, lat = _point(line, along, half)
    found.append((round(lon, 6), round(lat, 6), round(bearing(line[piece], line[piece + 1])) % 360))
  return found


def near(a: np.ndarray, b: np.ndarray) -> bool:
  """Whether every point of a is close to b. Most of them are points of b, and only the others take time."""
  known = set(map(tuple, b.tolist()))
  others = [p for p in a.tolist() if tuple(p) not in known]
  return not others or (len(others) <= MAX_DIFFERENT and bool(distances(np.array(others), b).max() <= REACH))


def take(provider: RoutingProvider, request: RouteRequest, steps: list[dict], details: md.MapDetails) -> list[dict]:
  """The route over the links it should take. The one that was given if there are none, or the router doesn't agree."""
  points = find(steps, details)
  if not points:
    return steps
  path = path_of(steps)
  for chosen in ([points, points[:1]] if len(points) > 1 else [points]):
    # a way that somebody chose has points of its own to pass through
    via = tuple(sorted((*request.via, *chosen), key=lambda p: along_path(path, p[:2])[0]))
    other = provider.route(replace(request, via=via, alternatives=False))
    if sum(s['distance'] for s in other) <= sum(s['distance'] for s in steps) + 1.0 \
       and duration_of(other) <= duration_of(steps) + SLOWER * len(chosen) \
       and near(path_of(other), path) and near(path, path_of(other)):
      cloudlog.event("bypass lanes taken", count=len(chosen), provider=provider.name)
      return other
  return steps


def improve(provider: RoutingProvider, request: RouteRequest, steps: list[dict]) -> list[dict]:
  """take() with the details files on this device. The route as it is without one, and after any failure."""
  try:
    here = steps[0]['geometry']['coordinates'][0]
    for path in md.files_in(media_dir()):
      details = md.MapDetails(path)
      try:
        if details.covers(here[1], here[0]):
          return take(provider, request, steps, details)
      finally:
        details.close()
  except Exception as e:  # nothing of the places in the log
    cloudlog.error(f"bypass lanes failed ({type(e).__name__})")
  return steps
