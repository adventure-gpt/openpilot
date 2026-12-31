#!/usr/bin/env python3
"""Reads speed limits, stops and curves on the road ahead from the map (WhiskersPilot). Sends whiskersMapInfo, once a second.

The map is a details file beside the offline map, see map_details.py. Which road the car is on and what is ahead: road_ahead.py. With a
route the distances are along it; without one, or away from it, along the road. The message is not valid without a details file for this
place, a good GPS fix, or a road under the car that goes its way. Information only: nothing here steers or brakes.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation import road_ahead
from openpilot.selfdrive.navigation.helpers import latest_gps_source, traveled_since_fix
from openpilot.selfdrive.navigation.known_stops import FILE, KnownStops
from openpilot.selfdrive.navigation.route import RouteTracker, local_meters
from openpilot.selfdrive.navigation.tile_sources import media_dir
from openpilot.whiskers import features
from openpilot.whiskers.seen_lights import SeenLights

RATE = 1.0
LOOKS = 10                  # at the car's speed for each of these, so that a short stop isn't missed
MEMORY_STALE = 3.0          # s; roadmemd sends once a second
RESCAN_SECONDS = 30.0       # to notice a file copied over, or driving out of one into another
MAX_POSITION_ERROR = 20.0   # meters
TYPICAL_POSITION_ERROR = 5.0
MIN_COURSE_SPEED = 3.0      # m/s; slower, the GPS course says nothing, and the last one stands
MAX_COURSE_ERROR = 30.0     # degrees
ON_ROUTE = 40.0             # meters from the route's line
ROUTE_WINDOW = road_ahead.HORIZON + 500.0   # meters of route looked up at once
ROUTE_REFRESH = 300.0       # meters driven before it is looked up again
ROUTE_TIMEOUT = 25.0        # s; navd repeats the route every 10
OFF_THE_HIGHWAY = 15.0      # meters from the route's line, along a highway: nearer than this it is another lane or the GPS, not an exit
CLEAR_LOOKS = 2             # the same, clear of the highway beside it: for the stop behind the ramp's fork
ON_RAMP = 3                 # looks, one a second
ON_THE_RAMP = 3.0           # meters that the car may be nearer to the highway's line than to the route's, which has just left it by a ramp
JUST_ONTO = 30.0            # meters onto another road from the end of the last one, when one look is enough to believe it


@dataclass
class Ahead:
  speed_limit: float
  next_limit: float
  next_distance: float
  stops: list
  curves: list
  on_route: bool
  road_name: str
  source: str
  reach: float = 0.0
  line: tuple | None = None  # the way ahead: (longitude, latitude) points, and how far from the car each is
  usual: list = field(default_factory=list)  # stops from road memory
  highway: tuple[float, float] = (0.0, 0.0)  # from a ramp: meters to it, and its limit
  motorway: bool = False
  branches: list = field(default_factory=list)  # roads that leave ours, without a route
  exits: list = field(default_factory=list)  # and ramps
  ramp: bool = False


class RouteAhead:
  """What lies along the route, looked up in stretches and counted down as the car moves."""

  def __init__(self, coordinates: np.ndarray):
    self.tracker = RouteTracker(coordinates)
    self.since: float | None = None
    self.details: md.MapDetails | None = None
    self.pieces: list = []
    self.curves: list = []

  def update(self, details: md.MapDetails, progress: float) -> None:
    if details is self.details and self.since is not None and 0.0 <= progress - self.since < ROUTE_REFRESH:
      return
    route, distance = self.tracker.route, self.tracker.distance
    first, last = progress - 60.0, progress + ROUTE_WINDOW
    self.pieces = road_ahead.along_route(details, route, distance, first, last)
    inside = (distance > first) & (distance < last)
    at = np.r_[max(first, 0.0), distance[inside], min(last, distance[-1])]
    line = np.column_stack([np.interp(at, distance, route[:, axis]) for axis in (0, 1)])
    self.curves = road_ahead.curves_on(line, at, self.pieces)
    self.since, self.details = progress, details

  def on_highway(self, here: float) -> bool:
    return any(p.start <= here < p.end and road_ahead.highway(p.edge) for p in self.pieces)

  def on_ramp(self, here: float) -> bool:
    return any(p.start <= here < p.end and p.edge.flags & md.LINK for p in self.pieces)

  def has(self, edge: md.Edge, here: float) -> bool:
    return any(p.edge.id == edge.id and p.start - here < 100.0 and p.end - here > -60.0 for p in self.pieces)

  def turned_off(self, edge: md.Edge, here: float) -> bool:
    """Whether the route has already left the road that the car is on"""
    piece = next((p for p in self.pieces if p.end > here), None)
    return piece is not None and piece.edge.id != edge.id and not road_ahead.same_road(edge, piece.edge) and self.has(edge, here)


def along_road(details: md.MapDetails, at: road_ahead.Match, moved: float, shown: float = 0.0, on_ramp: bool = False) -> Ahead:
  pieces = road_ahead.follow(details, at)
  limit, following, distance = road_ahead.speed_limits(pieces, moved, shown=shown)
  line, distances = road_ahead.line_of(pieces)
  found = road_ahead.curves_on(line, distances, pieces)
  curves = [road_ahead.Curve(c.start - moved, c.end - moved, c.radius, c.heading, c.advisory) for c in found if c.end > moved]
  stops = road_ahead.stops_on(pieces, moved)
  past = road_ahead.stop_past_fork(details, pieces, moved) if on_ramp else None
  if past is not None:
    stops = road_ahead.merge([*stops, past])[:road_ahead.MAX_STOPS]
  return Ahead(limit, following, distance, stops, curves[:road_ahead.MAX_CURVES], False, at.edge.name or at.edge.ref,
               details.path.name, min(max(pieces[-1].end - moved, 0.0), road_ahead.HORIZON), (line, distances - moved),
               highway=road_ahead.onto_highway(pieces, moved, details), motorway=road_ahead.on_motorway(pieces, moved),
               branches=road_ahead.branches_on(details, pieces, moved), exits=road_ahead.exits_on(details, pieces, moved),
               ramp=bool(at.edge.flags & md.LINK))


def off_the_line(route: Ahead, road: Ahead) -> Ahead:
  """The car is on another road than the route's, such as the bypass lane of an intersection that the route goes through the middle of: what is
  on its own road counts as far as that goes, then what is on the route."""
  if road.speed_limit:
    # driving on past a turn of the route, the sign said the limit of the road not taken for 5 s
    route = replace(route, speed_limit=road.speed_limit, next_limit=road.next_limit, next_distance=road.next_distance)
  return replace(route, line=road.line, highway=road.highway, motorway=road.motorway,
                 stops=road_ahead.merge([*road.stops, *(s for s in route.stops if s.distance > road.reach)]),
                 curves=[*road.curves, *(c for c in route.curves if c.start > road.reach)][:road_ahead.MAX_CURVES])


def really_on(at: road_ahead.Match, before: tuple[md.Edge, int] | None) -> bool:
  """For the second time in a row, or it has just begun where the last road ended. A single odd GPS fix isn't enough."""
  if before is None:
    return False
  last, direction = before
  onto, driven = (at.edge.a, at.position) if at.direction > 0 else (at.edge.b, at.edge.length - at.position)
  return last.id == at.edge.id or (driven <= JUST_ONTO and onto == (last.b if direction > 0 else last.a))


class MapInfo:
  def __init__(self, folder: Path | None = None):
    self.folder = folder
    self.details: md.MapDetails | None = None
    self.bad: set[Path] = set()
    self.scan_at = 0.0
    self.heading: float | None = None
    self.previous: tuple | None = None
    self.route: RouteAhead | None = None
    self.route_key: bytes | None = None
    self.shown = 0.0  # the speed limit it said last
    self.ramp_looks = 0  # in a row at which the car was surely on a ramp, coming from a street
    self.left_highway = False  # and on nothing but ramps since
    self.clear_looks = 0  # in a row at which the car was on a ramp and clear of everything beside it, wherever it came from

  def open_details(self, latitude: float, longitude: float) -> md.MapDetails | None:
    """The newest details file with roads at a place. Covering it is not enough: a state's rectangle takes in parts of its neighbors."""
    def here(details: md.MapDetails) -> bool:
      return details.covers(latitude, longitude) and len(details.near(latitude, longitude, 50.0).edge) > 0

    now = time.monotonic()
    if self.details is not None and now < self.scan_at and self.details.covers(latitude, longitude):
      return self.details
    if now < self.scan_at and self.details is None:
      return None
    self.scan_at = now + RESCAN_SECONDS
    for path in md.files_in(self.folder if self.folder is not None else media_dir()):
      if path in self.bad:
        continue
      if self.details is not None and self.details.path == path and here(self.details):
        return self.details
      try:
        details = md.MapDetails(path)
      except Exception:
        cloudlog.exception(f"mapinfod: unreadable map details {path.name}")
        self.bad.add(path)
        continue
      if here(details):
        self.close()
        self.details = details
        cloudlog.warning(f"mapinfod: map details from {path.name}")
        return details
      details.close()
    self.close()
    return None

  def set_route(self, sm) -> None:
    if sm.updated['navRoute']:
      coordinates = np.array([(c.longitude, c.latitude) for c in sm['navRoute'].coordinates], dtype=np.float64).reshape((-1, 2))
      key = coordinates.tobytes()
      if key != self.route_key:  # navd repeats it: keep what was looked up
        self.route_key = key
        self.route = RouteAhead(coordinates) if len(coordinates) >= 2 and np.isfinite(coordinates).all() else None
    if self.route is not None and time.monotonic() - sm.recv_time['navRoute'] > ROUTE_TIMEOUT:
      self.route, self.route_key = None, None  # navd is gone

  def update(self, sm) -> Ahead | None:
    """What is ahead, or None when there is no telling."""
    looks, clear = self.ramp_looks, self.clear_looks
    ahead = self.look(sm)
    if self.ramp_looks == looks:  # it couldn't look
      self.ramp_looks = 0
    if self.clear_looks == clear:
      self.clear_looks = 0
    self.shown = ahead.speed_limit if ahead is not None else 0.0
    if ahead is not None and self.ramp_looks < ON_RAMP:  # a set speed goes up for it, so it has to be sure
      ahead = replace(ahead, highway=(0.0, 0.0))
    return ahead

  def look(self, sm) -> Ahead | None:
    source = latest_gps_source(sm)
    if source is None:
      self.previous = self.heading = None
      return None
    gps = sm[source]
    error = gps.horizontalAccuracy or TYPICAL_POSITION_ERROR  # for a receiver that doesn't say
    if error > MAX_POSITION_ERROR or not np.isfinite((gps.latitude, gps.longitude)).all():
      return None
    if gps.speed >= MIN_COURSE_SPEED and gps.bearingAccuracyDeg <= MAX_COURSE_ERROR:
      self.heading = gps.bearingDeg
    if self.heading is None:
      return None
    details = self.open_details(gps.latitude, gps.longitude)
    if details is None:
      return None
    self.set_route(sm)

    radius = min(max(2.0 * error, 20.0), 35.0)
    at = road_ahead.match(details, gps.longitude, gps.latitude, self.heading, radius, self.previous, road_ahead.RAMP_HOLD)
    before, self.previous = self.previous, (at.edge, at.direction) if at is not None else None
    if at is not None and not at.edge.flags & md.LINK:
      self.left_highway = road_ahead.highway(at.edge)
    # not on an exit: some lead back onto the highway too, and one of those would have sped up a car that was braking for the street at its end
    ramp = (at is not None and bool(at.edge.flags & md.LINK) and not self.left_highway and
            road_ahead.surely_on(details, at, gps.longitude, gps.latitude, self.heading))
    self.ramp_looks = self.ramp_looks + 1 if ramp else 0
    # beside the highway the GPS can have the car on a ramp that it doesn't take, and that ramp's light is none of its business
    clear = (at is not None and bool(at.edge.flags & md.LINK) and
             road_ahead.surely_on(details, at, gps.longitude, gps.latitude, self.heading, highway_may=False))
    self.clear_looks = self.clear_looks + 1 if clear else 0
    moved = traveled_since_fix(sm, source)
    name = (at.edge.name or at.edge.ref) if at is not None else ""

    if self.route is not None:
      tracker = self.route.tracker
      progress = tracker.project(gps.longitude, gps.latitude)
      aside = tracker.distance_from(gps.longitude, gps.latitude)
      longitude, latitude, course = tracker.pose(progress)
      there = True
      # project() only looks 100 m ahead. After 10 s without GPS it was behind for seconds, and told stop signs that the car had passed long before
      if aside <= ON_ROUTE < float(np.hypot(*local_meters([longitude, latitude], [gps.longitude, gps.latitude]))):
        there = tracker.find(gps.longitude, gps.latitude, self.heading, ON_ROUTE)
        progress = tracker.progress
        course = tracker.pose(progress)[2]
      if there and aside <= ON_ROUTE and abs(road_ahead.turn_between(self.heading, course)) < 75.0:
        self.route.update(details, progress)
        here = progress + moved
        limit, following, distance = road_ahead.speed_limits(self.route.pieces, here, shown=self.shown)
        if at is not None and limit and self.route.turned_off(at.edge, here):  # at the corner, and maybe the driver doesn't take it
          under = at.edge.speed[0 if at.direction > 0 else 1]
          if under and abs(under - limit) > 0.1:
            limit, following, distance = under, limit, 0.0
        curves = [road_ahead.Curve(c.start - here, c.end - here, c.radius, c.heading, c.advisory) for c in self.route.curves
                  if c.end > here and c.start < here + road_ahead.HORIZON]
        ahead = Ahead(limit, following, distance, road_ahead.stops_on(self.route.pieces, here), curves[:road_ahead.MAX_CURVES], True, name,
                      details.path.name, min(max(float(tracker.distance[-1]) - here, 0.0), road_ahead.HORIZON),
                      (tracker.route, tracker.distance - here), highway=road_ahead.onto_highway(self.route.pieces, here),
                      motorway=road_ahead.on_motorway(self.route.pieces, here))
        # beside an exit the GPS and the lane can fit the ramp better than the highway. Its stop sign had the car brake at 70 mph
        exit_beside = at is not None and at.edge.flags & md.LINK and aside < OFF_THE_HIGHWAY and self.route.on_highway(here)
        # and on a ramp that the route takes, the highway beside it. For 9 s the map told the bends of the lanes not taken, let the car speed up from 58 to
        # 63 mph, and then braked for the ramp. That was so 24 times in 291 recorded miles, for up to 15 s
        highway_beside = at is not None and road_ahead.highway(at.edge) and self.route.on_ramp(here) and \
                         aside < min(OFF_THE_HIGHWAY, at.lateral + ON_THE_RAMP)
        if at is not None and at.edge.rank > md.SERVICE and not (exit_beside or highway_beside) and not self.route.has(at.edge, here) and \
           really_on(at, before):
          return off_the_line(ahead, along_road(details, at, moved, self.shown, self.clear_looks >= CLEAR_LOOKS))
        return ahead

    return along_road(details, at, moved, self.shown, self.clear_looks >= CLEAR_LOOKS) if at is not None else None

  def close(self) -> None:
    if self.details is not None:
      self.details.close()
    self.details = None
    self.previous = None


def driven(known: KnownStops, car) -> None:
  """Often: how the car is driven, for the stops that it learns"""
  if car.updated['carState'] and car.valid['carState']:
    CS, CC, lead = car['carState'], car['carControl'], car['radarState'].leadOne
    known.drive(CS.vEgo, lead.dRel if car.alive['radarState'] and lead.present else None, CS.gasPressed, CC.longActive, CC.enabled)


def with_learned(ahead: Ahead | None, sm, drives: bool = False) -> Ahead | None:
  """Adds the places where every drive so far has stopped, from roadmemd, as stop signs that the car has seen itself. With a map or without one.
  What the map says stays as it is: that no drive stopped at a sign is told in whiskersRoadMemory, and changes nothing.
  The planner brakes for what is in stops, so they are only there if the driver wants that (drives)."""
  age = time.monotonic() - sm.recv_time['whiskersRoadMemory']
  if not sm.valid['whiskersRoadMemory'] or not sm.seen['whiskersRoadMemory'] or age > MEMORY_STALE:
    return ahead
  source = latest_gps_source(sm)
  gone = age * max(float(sm[source].speed), 0.0) if source is not None else 0.0
  lights = [s.distance for s in ahead.stops if s.kind == md.SIGNAL] if ahead is not None else []
  learned = [road_ahead.Stop(float(s.distance) - gone, md.STOP, True, md.LEARNED) for s in sm['whiskersRoadMemory'].stops
             if s.sure and np.isfinite(s.distance) and all(abs(s.distance - gone - light) > road_ahead.MERGE for light in lights)]
  if not learned:
    return ahead
  if ahead is None:
    ahead = Ahead(0.0, 0.0, 0.0, [], [], False, "", "learned")
  return replace(ahead, usual=learned[:road_ahead.MAX_STOPS], stops=road_ahead.merge([*ahead.stops, *learned]) if drives else ahead.stops)


def curves_message(curves: list) -> list[dict]:
  return [{'start': float(c.start), 'end': float(c.end), 'radius': float(c.radius), 'heading': float(c.heading), 'advisorySpeed': float(c.advisory)}
          for c in curves]


def message(ahead: Ahead | None):
  msg = messaging.new_message('whiskersMapInfo', valid=ahead is not None)
  if ahead is None:
    return msg
  info = msg.whiskersMapInfo
  # float(): capnp doesn't take NumPy's numbers
  info.speedLimit, info.nextSpeedLimit, info.nextSpeedLimitDistance = float(ahead.speed_limit), float(ahead.next_limit), float(ahead.next_distance)
  info.stops, info.usualStops = ([{'distance': float(s.distance), 'kind': md.KINDS[s.kind], 'facesUs': bool(s.faces_us), 'basis': md.BASES[s.basis],
                                   'roadEnds': bool(s.road_ends)} for s in stops] for stops in (ahead.stops, ahead.usual))
  info.curves = curves_message(ahead.curves)
  info.onRoute, info.roadName, info.source, info.reach = ahead.on_route, ahead.road_name, ahead.source, float(ahead.reach)
  info.highwayDistance, info.highwayLimit = (float(x) for x in ahead.highway)
  info.motorway = bool(ahead.motorway)
  info.branches = [{'distance': float(b.distance), 'heading': float(b.heading), 'service': bool(b.service)} for b in ahead.branches]
  info.exits = [{'distance': float(e.distance), 'right': bool(e.right), 'curves': curves_message(e.curves)} for e in ahead.exits]
  info.onRamp = bool(ahead.ramp)
  return msg


def main():
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal', 'navRoute', 'whiskersRoadMemory'])
  car = messaging.SubMaster(['carState', 'carControl', 'radarState', 'whiskersRoadSigns'])
  pm = messaging.PubMaster(['whiskersMapInfo'])
  mapinfo, rk = MapInfo(), Ratekeeper(RATE * LOOKS)
  known = KnownStops(media_dir().parent / "whiskers" / FILE) if features.on(Params(), "WhiskersLearnStops") else None
  drives = features.on(Params(), "WhiskersLearnedStops")
  lights = SeenLights()
  while True:
    car.update(0)
    lights.update(car, car['carState'].vEgo, 1 / (RATE * LOOKS))
    if known is not None:
      driven(known, car)
    if rk.frame % LOOKS:
      rk.keep_time()
      continue
    sm.update(0)
    try:
      ahead = mapinfo.update(sm)
      if ahead is not None and known is not None:
        ahead = replace(ahead, stops=known.tell(ahead.stops, ahead.line, lights))
      ahead = with_learned(ahead, sm, drives)
    except Exception:  # a damaged file: say nothing, and try again with a fresh look
      cloudlog.exception("mapinfod.failed")
      mapinfo.close()
      mapinfo.scan_at = time.monotonic() + RESCAN_SECONDS
      ahead = None
    pm.send('whiskersMapInfo', message(ahead))
    rk.keep_time()


if __name__ == "__main__":
  main()
