#!/usr/bin/env python3
"""Make the road details that go with an offline map: speed limits, stops, road names and addresses (WhiskersPilot).

Runs on the PC, from an OpenStreetMap extract: a .osm.pbf, for a US state from https://download.geofabrik.de, or plain .osm XML for a
small area. A .pbf needs `pip install osmium` (pyosmium); nothing on the 3X does.

  python openpilot/tools/whiskers/map_details.py california-latest.osm.pbf --out home.details.sqlite
  python openpilot/tools/whiskers/map_details.py california-latest.osm.pbf --center 32.75,-117.17 --radius-km 150 --out home.details.sqlite
  # several neighboring states in one file: what two of them share is taken once
  python openpilot/tools/whiskers/map_details.py oregon-latest.osm.pbf washington-latest.osm.pbf --out northwest.details.sqlite
  # with the stop signs and signals that states and cities publish, from sign_inventories.py
  python openpilot/tools/whiskers/map_details.py vermont-latest.osm.pbf --signs signs.csv --out home.details.sqlite
  python openpilot/tools/whiskers/maps.py install home.pmtiles home.details.sqlite --host 192.168.1.50

Data © OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import itertools
import math
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from array import array
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from openpilot.selfdrive.navigation import address
from openpilot.selfdrive.navigation import map_details as md
from openpilot.tools.whiskers.maps import bbox_around, parse_floats

RANKS = {"motorway": md.MOTORWAY, "trunk": md.TRUNK, "primary": md.PRIMARY, "secondary": md.SECONDARY, "tertiary": md.TERTIARY,
         "unclassified": md.LOCAL, "residential": md.LOCAL, "road": md.LOCAL, "living_street": md.LIVING, "service": md.SERVICE}
CONTROLS = {"stop": md.STOP, "traffic_signals": md.SIGNAL, "give_way": md.YIELD}
# meters before the middle of an intersection where a car stops, for a sign or signal mapped on the middle: half of the road that is crossed, and
# from its edge to the line. At a signal there is mostly a crosswalk between
LANE = 3.6
TO_LINE = {md.STOP: 3.4, md.YIELD: 3.4, md.SIGNAL: 6.4}
FARTHEST_LINE = 24.0
NEXT_TO = 35.0          # meters from an intersection within which a sign is taken to belong to it
APPROACH = 45.0         # meters before an intersection within which a stop is the one of that intersection
AHEAD_ANGLE = 40.0      # degrees: turning less than this is going on, not turning off
BEND_ANGLE = 100.0      # degrees: a road that keeps its name and turns less than this has a bend at the intersection, and doesn't end there
THROUGH_ANGLE = 130.0   # degrees between two roads of an intersection that are one road going through
SHORTEST = 22.0         # meters from the last intersection: what is shorter is the gap in a divided road, not a road that comes to it
SIGN_NEAR = 45.0        # meters from an intersection to a sign of a published list
SIGN_ANGLE = 50.0       # degrees between the way a sign's traffic goes and the road
UNITS = {"mph": 0.44704, "km/h": 1 / 3.6, "kmh": 1 / 3.6, "kph": 1 / 3.6, "knots": 0.514444}


def speed(text: str | None) -> int:
  """A maxspeed tag in cm/s, 0 if it says no number. Without a unit it is km/h."""
  parts = (text or "").split(";")[0].strip().lower().split()
  if not parts or len(parts) > 2:
    return 0
  number, unit = parts[0], parts[1] if len(parts) > 1 else "km/h"
  if len(parts) == 1:
    for suffix in UNITS:
      if number.endswith(suffix):
        number, unit = number.removesuffix(suffix), suffix
  try:
    value = float(number) * UNITS[unit]
  except (ValueError, KeyError):
    return 0
  return round(value * 100) if 0 < value < 100 else 0


# *** reading OpenStreetMap ***

def wanted_node(tags: dict) -> bool:
  return tags.get("highway") in CONTROLS or tags.get("railway") == "level_crossing" or "addr:housenumber" in tags


def wanted_way(tags: dict) -> bool:
  return drivable(tags) or "addr:housenumber" in tags


def drivable(tags: dict) -> bool:
  return tags.get("highway", "").removesuffix("_link") in RANKS and tags.get("area") != "yes"


def read_xml(path: Path) -> Iterator[tuple]:
  """("node", id, latitude, longitude, tags) for the nodes that matter, then ("way", [id...], [(longitude, latitude)...], tags, id)."""
  locations: dict[int, tuple[float, float]] = {}
  for _, element in ET.iterparse(path):
    if element.tag not in ("node", "way", "relation"):
      continue
    tags = {t.get("k"): t.get("v") for t in element.findall("tag")}
    if element.tag == "node":
      ident, latitude, longitude = int(element.get("id")), float(element.get("lat")), float(element.get("lon"))
      locations[ident] = (longitude, latitude)
      if wanted_node(tags):
        yield "node", ident, latitude, longitude, tags
    elif element.tag == "way" and wanted_way(tags):
      refs = [int(n.get("ref")) for n in element.findall("nd") if int(n.get("ref")) in locations]
      yield "way", refs, [locations[r] for r in refs], tags, int(element.get("id"))
    element.clear()


def read_pbf(path: Path) -> Iterator[tuple]:
  try:
    import osmium
  except ImportError:
    raise SystemExit("reading a .pbf needs pyosmium: pip install osmium") from None
  # the filter runs inside osmium: a state has tens of millions of nodes, and nearly all of them are only corners of something
  for obj in osmium.FileProcessor(str(path)).with_locations().with_filter(osmium.filter.KeyFilter("highway", "railway", "addr:housenumber")):
    if obj.is_node():
      tags = dict(obj.tags)
      if wanted_node(tags):
        yield "node", obj.id, obj.location.lat, obj.location.lon, tags
    elif obj.is_way():
      tags = dict(obj.tags)
      if wanted_way(tags):
        nodes = [(n.ref, (n.location.lon, n.location.lat)) for n in obj.nodes if n.location.valid()]
        yield "way", [n for n, _ in nodes], [p for _, p in nodes], tags, obj.id


# *** building ***

@dataclass
class Way:
  refs: array
  points: np.ndarray  # (longitude, latitude)
  tags: dict


@dataclass(slots=True)
class Segment:
  """An edge while it is being built."""
  id: int
  a: int
  b: int
  rank: int
  flags: int
  length: float
  name: int | None = None
  from_a: float = 0.0     # degrees, the way it leaves node a, and node b
  from_b: float = 0.0
  lanes: int = 2          # of all directions together


@dataclass(slots=True)
class Leg:
  """A road at an intersection, as seen from there."""
  segment: Segment
  at_a: bool

  @property
  def out(self) -> float:
    return self.segment.from_a if self.at_a else self.segment.from_b

  @property
  def towards(self) -> int:
    """The direction in which it is driven to the intersection."""
    return md.BACKWARD if self.at_a else md.FORWARD

  @property
  def arrives(self) -> bool:
    return not (self.at_a and self.segment.flags & md.ONE_WAY)

  @property
  def leaves(self) -> bool:
    return self.at_a or not self.segment.flags & md.ONE_WAY


@dataclass(frozen=True)
class Sign:
  """From a published list. Without a heading it is a signal for the whole intersection."""
  latitude: float
  longitude: float
  heading: float | None   # degrees, the way the traffic goes that it is for
  kind: int


class Builder:
  def __init__(self, bounds: tuple[float, float, float, float] | None = None):
    self.bounds = bounds
    self.ways: list[Way] = []
    self.controls: dict[int, dict] = {}                  # node id: its tags
    self.addresses: list[tuple] = []  # latitude, longitude, street, number, city, state, postcode
    self.signs: list[Sign] = []       # from published lists
    self.places: dict[int, tuple[float, float]] = {}      # of the intersections, for those: longitude, latitude
    self.seen = [180.0, 90.0, -180.0, -90.0]              # west, south, east, north of what was read

  def inside(self, longitude: float, latitude: float) -> bool:
    if self.bounds is None:
      return True
    west, south, east, north = self.bounds
    return west <= longitude <= east and south <= latitude <= north

  def add(self, item: tuple) -> None:
    if item[0] == "node":
      _, ident, latitude, longitude, tags = item
      if not self.inside(longitude, latitude):
        return
      if tags.get("highway") in CONTROLS or tags.get("railway") == "level_crossing":
        self.controls[ident] = tags
      if "addr:housenumber" in tags:
        self.add_address(latitude, longitude, tags)
      return
    _, refs, points, tags = item[:4]
    if not points or not any(self.inside(*p) for p in points):
      return
    if "addr:housenumber" in tags:
      longitude, latitude = np.mean(points[:-1] if len(points) > 1 and refs[0] == refs[-1] else points, axis=0)
      self.add_address(float(latitude), float(longitude), tags)
    if drivable(tags) and len(points) > 1:
      self.ways.append(Way(array('q', refs), np.asarray(points, dtype=np.float64), tags))

  def add_address(self, latitude: float, longitude: float, tags: dict) -> None:
    street, number, *place = (sys.intern(tags.get(f"addr:{key}", "").strip()) for key in ("street", "housenumber", "city", "state", "postcode"))
    if street and number:
      self.addresses.append((latitude, longitude, street, number.lower(), *place))

  def write(self, path: Path, source: str = "") -> dict:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    try:
      db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA page_size=4096;" + md.SCHEMA)
      inside, at_node, edges = self.write_roads(db)
      controls = self.write_controls(db, inside, at_node)
      addresses = self.write_addresses(db)
      west, south, east, north = self.bounds or self.seen
      meta = {"format": md.FORMAT, "bounds": f"{west},{south},{east},{north}", "source": source,
              "made": datetime.datetime.now(datetime.UTC).date().isoformat(), "attribution": "© OpenStreetMap contributors, ODbL"}
      db.executemany("INSERT INTO meta VALUES (?, ?)", [(k, str(v)) for k, v in meta.items()])
      db.commit()
      db.execute("VACUUM")
    finally:
      db.close()
    return {"edges": edges, "controls": controls, "addresses": addresses, "bytes": path.stat().st_size, **self.counts}

  def write_roads(self, db) -> tuple[dict[int, list], dict[int, list[Segment]], int]:
    """Cut the ways at intersections. Returns the control nodes' places inside edges, the edges at each node, and how many there are."""
    uses: dict[int, int] = {}
    for way in self.ways:
      for i, ref in enumerate(way.refs):
        uses[ref] = uses.get(ref, 0) + (1 if i in (0, len(way.refs) - 1) else 2)  # a node inside a way has two ends of it
    names: dict[tuple[str, str], int] = {}
    inside: dict[int, list] = {}              # control node: [(segment, meters from a)]
    at_node: dict[int, list[Segment]] = {}
    number = 0
    for way in self.ways:
      tags, refs, points = way.tags, way.refs, way.points
      highway = tags["highway"]
      rank = RANKS[highway.removesuffix("_link")]
      one_way = tags.get("oneway")
      roundabout = tags.get("junction") in ("roundabout", "circular")
      if one_way is None and (highway == "motorway" or roundabout):
        one_way = "yes"
      flags = (md.ONE_WAY if one_way in ("yes", "1", "true", "-1") else 0) | (md.LINK if highway.endswith("_link") else 0)
      flags |= md.ROUNDABOUT if roundabout else 0
      speeds = [speed(tags.get(f"maxspeed:{d}") or tags.get("maxspeed")) for d in ("forward", "backward")]
      advisories = [speed(tags.get(f"maxspeed:advisory:{d}") or tags.get("maxspeed:advisory")) for d in ("forward", "backward")]
      if one_way == "-1":  # driven against the way's order: turn it around, so that forward is the way it is driven
        refs, points, speeds, advisories = refs[::-1], points[::-1], speeds[::-1], advisories[::-1]
      key = (tags.get("name", ""), tags.get("ref", "").replace(";", ", "))
      name = names.setdefault(key, len(names) + 1) if any(key) else None
      lanes = lanes_of(tags, bool(flags & md.ONE_WAY))

      start = 0
      for end in range(1, len(refs)):
        if end < len(refs) - 1 and uses[refs[end]] <= 2:
          continue
        part = points[start:end + 1]
        along = md.lengths_along(part)
        if along[-1] > 0.0:
          number += 1
          segment = Segment(number, refs[start], refs[end], rank, flags, float(along[-1]), name, *leaving(part, along), lanes)
          latitude, longitude, deltas = md.encode_points(part)
          db.execute("INSERT INTO edge VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (number, segment.a, segment.b, rank, flags, name, *speeds, *advisories, latitude, longitude, deltas))
          db.executemany("INSERT OR IGNORE INTO cell VALUES (?, ?)", [(c, number) for c in cells_of(part)])
          for node in (segment.a, segment.b):
            db.execute("INSERT OR IGNORE INTO node VALUES (?, ?)", (node, number))
            at_node.setdefault(node, []).append(segment)
          if self.signs:
            self.places[segment.a], self.places[segment.b] = tuple(part[0]), tuple(part[-1])
          for i in range(start + 1, end):
            if refs[i] in self.controls:
              inside.setdefault(refs[i], []).append((segment, float(along[i - start])))
          low, high = part.min(axis=0), part.max(axis=0)
          self.seen = [min(self.seen[0], low[0]), min(self.seen[1], low[1]), max(self.seen[2], high[0]), max(self.seen[3], high[1])]
        start = end
    db.executemany("INSERT INTO name VALUES (?, ?, ?)", [(i, name, ref) for (name, ref), i in names.items()])
    return inside, at_node, number

  def write_controls(self, db, inside: dict[int, list], at_node: dict[int, list[Segment]]) -> int:
    rows: dict[tuple[int, int, int], int] = {}
    all_way: set[tuple[int, int, int]] = set()  # signs that say that all roads of their intersection have one

    def put(segment: Segment, position: float, kind: int, facing: int) -> None:
      if segment.flags & md.ONE_WAY:
        facing &= md.FORWARD | md.FORWARD_SURE  # nobody drives it the other way
      if facing & (md.FORWARD | md.BACKWARD):
        key = (segment.id, round(min(max(position, 0.0), segment.length) * 10), kind)
        rows[key] = rows.get(key, 0) | facing
        if kind == md.STOP and tags.get("stop") == "all":
          all_way.add(key)

    for node, tags in self.controls.items():
      kind = md.RAILROAD if tags.get("railway") == "level_crossing" else CONTROLS[tags["highway"]]
      tagged = {"forward": md.FORWARD, "backward": md.BACKWARD}.get(
        tags.get("traffic_signals:direction" if kind == md.SIGNAL else "direction") or tags.get("direction"))
      if node in inside:  # on one road, between intersections
        for segment, position in inside[node]:
          put(segment, position, kind, self.facing_inside(segment, position, kind, tagged, at_node))
        continue
      segments = at_node.get(node, [])
      if len(segments) >= 3:  # on the middle of an intersection: it is for the roads coming in
        top = max(s.rank for s in segments)
        for segment in segments:
          sure = True
          if kind in (md.STOP, md.YIELD):
            if tags.get("stop") == "minor":
              if segment.rank == top and any(s.rank < top for s in segments):
                continue
              sure = segment.rank < top
            else:
              sure = tags.get("stop") == "all"
          for end, direction in ((segment.b, md.FORWARD), (segment.a, md.BACKWARD)):
            if end == node:
              line = 0.0 if kind == md.RAILROAD else to_line(Leg(segment, direction == md.BACKWARD), legs_at(node, segments), kind)
              put(segment, segment.length - line if direction == md.FORWARD else line, kind, direction | (direction << 2 if sure else 0))
      else:  # where one way ends and the next begins, or at the end of a road
        for segment in segments:
          position = segment.length if segment.b == node else 0.0
          put(segment, position, kind, self.facing_inside(segment, position, kind, tagged, at_node))
    approaches = Approaches(at_node, rows)
    approaches.add_all_way(all_way)
    approaches.add_signs(self.signs, self.places)
    approaches.add_expected()
    db.executemany("INSERT INTO control VALUES (?, ?, ?, ?)", [(*key, facing) for key, facing in rows.items()])
    self.counts = approaches.counts
    return len(rows)

  @staticmethod
  def facing_inside(segment: Segment, position: float, kind: int, tagged: int | None, at_node: dict[int, list[Segment]]) -> int:
    """Which way a sign or signal on a road faces: from its tag, else from which intersection it stands next to."""
    both = md.FORWARD | md.BACKWARD
    sure_both = both | md.FORWARD_SURE | md.BACKWARD_SURE
    if kind == md.RAILROAD:
      return sure_both
    if tagged:
      return tagged | tagged << 2
    if segment.flags & md.ONE_WAY:
      return md.FORWARD | md.FORWARD_SURE

    def to_intersection(node: int, distance: float, edge: Segment) -> float:
      while distance <= NEXT_TO * 3:
        others = [s for s in at_node.get(node, []) if s.id != edge.id]
        if len(others) >= 2:
          return distance
        if not others:
          break
        edge = others[0]  # the same road, in another piece
        node = edge.b if edge.a == node else edge.a
        distance += edge.length
      return math.inf

    ahead = to_intersection(segment.b, segment.length - position, segment)   # driving forward
    behind = to_intersection(segment.a, position, segment)
    if min(ahead, behind) > NEXT_TO:
      return sure_both if kind == md.SIGNAL else both  # in the middle of a block a signal stops both ways; a sign could be either
    if ahead * 2 <= behind:
      return md.FORWARD | md.FORWARD_SURE
    if behind * 2 <= ahead:
      return md.BACKWARD | md.BACKWARD_SURE
    return both

  def write_addresses(self, db) -> int:
    streets: dict[str, int] = {}
    places: dict[tuple[str, str, str], int] = {}
    count = 0
    for latitude, longitude, street, number, *place in self.addresses:
      words = address.words(street)
      if not words:
        continue
      key = " ".join(words)
      if key not in streets:
        streets[key] = len(streets) + 1
        db.execute("INSERT INTO street VALUES (?, ?)", (streets[key], street))
        db.executemany("INSERT OR IGNORE INTO word VALUES (?, ?)", [(w, streets[key]) for w in words])
      if (where := tuple(place)) not in places:
        places[where] = len(places) + 1
        db.execute("INSERT INTO place VALUES (?, ?, ?, ?)", (places[where], *where))
      for one in number.replace(",", ";").split(";"):  # one building, several numbers
        if one.strip():
          added = db.execute("INSERT OR IGNORE INTO address VALUES (?, ?, ?, ?, ?)",
                             (streets[key], one.strip(), places[where], round(latitude / md.COORDINATE), round(longitude / md.COORDINATE)))
          count += added.rowcount
    return count


def leaving(points: np.ndarray, along: np.ndarray) -> tuple[float, float]:
  """The degrees in which a line leaves its first point, and its last one backward, over some 15 m."""
  def heading(start: np.ndarray, end: np.ndarray) -> float:
    return math.degrees(math.atan2((end[0] - start[0]) * math.cos(math.radians(start[1])), end[1] - start[1])) % 360.0
  last = len(points) - 1
  return (heading(points[0], points[min(int(np.searchsorted(along, 15.0)), last)]),
          heading(points[last], points[max(int(np.searchsorted(along, along[-1] - 15.0, side='right')) - 1, 0)]))


def lanes_of(tags: dict, one_way: bool) -> int:
  try:
    return min(max(int(tags.get("lanes", "").split(";")[0]), 1), 12)
  except ValueError:
    return 1 if one_way else 2


def legs_at(node: int, segments: Iterable[Segment]) -> list[Leg]:
  return [Leg(s, at_a) for s in {s.id: s for s in segments}.values() for at_a, end in ((True, s.a), (False, s.b)) if end == node]


def to_line(own: Leg, legs: list[Leg], kind: int) -> float:
  """Meters from the middle of an intersection to where a car stops that comes on one of its roads."""
  lanes = [leg.segment.lanes for leg in legs if leg.segment.rank > md.SERVICE and AHEAD_ANGLE < abs(turn(own.out + 180.0, leg.out)) < 180.0 - AHEAD_ANGLE]
  return min(max(lanes, default=2) * LANE / 2 + TO_LINE[kind], FARTHEST_LINE)


class Approaches:
  """What stops each road at each intersection, beyond what OpenStreetMap has: most of the stop signs aren't in it.

  * Signs and signals of published lists, where OpenStreetMap has none.
  * What is to be expected where neither has any: a road that ends at another one or crosses a more important one nearly always has a stop sign,
    and where one road of an intersection has a signal, the others have one too. Those are marked as expected: nobody has seen them."""

  def __init__(self, at_node: dict[int, list[Segment]], rows: dict[tuple[int, int, int], int]):
    self.at_node, self.rows = at_node, rows
    self.on: dict[int, list[tuple[int, int, int]]] = {}     # segment: (position in 0.1 m, kind, facing)
    for (segment, position, kind), facing in rows.items():
      self.on.setdefault(segment, []).append((position, kind, facing))
    self.counts = {"published": 0, "expected": 0}

  def legs(self, node: int) -> list[Leg]:
    return legs_at(node, self.at_node.get(node, ()))

  @staticmethod
  def roads(legs: list[Leg]) -> list[Leg]:
    return [leg for leg in legs if leg.segment.rank > md.SERVICE]

  def back(self, leg: Leg) -> tuple[list[tuple[Leg, float]], float]:
    """The road before an intersection: its pieces with the meters from there to their near ends, and how long it is until the one before.
    Driveways cut a road into pieces but are no intersections."""
    pieces, distance = [(leg, 0.0)], leg.segment.length
    while distance < APPROACH:
      far = leg.segment.b if leg.at_a else leg.segment.a
      others = [o for o in self.legs(far) if o.segment.id != leg.segment.id]
      onward = self.roads(others) if leg.segment.rank > md.SERVICE else others
      if len(onward) != 1 or any(onward[0].segment.id == piece.segment.id for piece, _ in pieces):
        return pieces, distance if onward else math.inf  # a dead end is as long as it likes
      leg = onward[0]
      pieces.append((leg, distance))
      distance += leg.segment.length
    return pieces, distance

  def controls(self, leg: Leg, reach: float = APPROACH) -> list[tuple[int, int, int, bool]]:
    """What stands on the road before an intersection and is for those who come to it: (segment, position, kind, sure)."""
    found = []
    for piece, near in self.back(leg)[0]:
      for position, kind, facing in self.on.get(piece.segment.id, ()):
        away = near + (position / 10.0 if piece.at_a else piece.segment.length - position / 10.0)
        if facing & piece.towards and away <= reach:
          found.append((piece.segment.id, position, kind, bool(facing & piece.towards << 2)))
    return found

  def add(self, leg: Leg, kind: int, basis: int) -> None:
    """Before the intersection, where a car stops."""
    segment = leg.segment
    line = min(to_line(leg, self.legs(segment.a if leg.at_a else segment.b), kind), segment.length)
    position = line if leg.at_a else segment.length - line
    self.put(segment.id, round(position * 10), kind, leg.towards | (0 if basis & md.EXPECTED else leg.towards << 2) | basis)

  def put(self, segment: int, position: int, kind: int, facing: int) -> None:
    while (segment, position, kind) in self.rows:
      # one row says it for both directions: a basis is only kept when it is that of all of them, and "seen by somebody" beats "expected"
      position += 1
    self.rows[(segment, position, kind)] = facing
    self.on.setdefault(segment, []).append((position, kind, facing))

  # *** all-way stops ***

  def add_all_way(self, signs: set[tuple[int, int, int]]) -> None:
    """A stop sign that is mapped on one road, and as one of an all-way stop, says that the others have one as well."""
    if not signs:
      return
    found = []
    for node, segments in self.at_node.items():
      roads = self.roads(self.legs(node)) if len(segments) >= 3 else []
      if len(roads) >= 3 and any(c[:3] in signs for leg in roads if leg.arrives for c in self.controls(leg)):
        found += [leg for leg in roads if leg.arrives and not any(kind in (md.STOP, md.SIGNAL) and sure for *_, kind, sure in self.controls(leg))]
    for leg in found:
      self.drop(leg, self.controls(leg), (md.STOP,))
      self.add(leg, md.STOP, md.MAPPED)

  # *** published lists ***

  def add_signs(self, signs: list[Sign], places: dict[int, tuple[float, float]]) -> None:
    if not signs:
      return
    grid: dict[tuple[int, int], list[int]] = {}
    for node, segments in self.at_node.items():
      if len(segments) >= 3:
        longitude, latitude = places[node]
        grid.setdefault((math.floor(longitude / 0.001), math.floor(latitude / 0.001)), []).append(node)
    for sign in signs:
      if sign.heading is None:
        self.add_signal(self.near(sign, grid, places))
      elif (leg := self.leg_for(sign, self.near(sign, grid, places))) is not None:
        self.add_sign(sign, leg)

  @staticmethod
  def near(sign: Sign, grid: dict[tuple[int, int], list[int]], places: dict[int, tuple[float, float]]) -> list[tuple[float, int, float]]:
    """The intersections around a sign: (meters, node, degrees from there to the sign)."""
    column, row = math.floor(sign.longitude / 0.001), math.floor(sign.latitude / 0.001)
    found = []
    for node in (n for i in (-1, 0, 1) for j in (-1, 0, 1) for n in grid.get((column + i, row + j), ())):
      longitude, latitude = places[node]
      east = (sign.longitude - longitude) * math.cos(math.radians(latitude)) * md.METERS_PER_DEGREE
      north = (sign.latitude - latitude) * md.METERS_PER_DEGREE
      if (distance := math.hypot(east, north)) <= SIGN_NEAR:
        found.append((distance, node, math.degrees(math.atan2(east, north))))
    return sorted(found)

  def add_signal(self, near: list[tuple[float, int, float]]) -> None:
    for _, node, _ in near:
      roads = self.roads(self.legs(node))
      if len(roads) >= 3:
        for leg in roads:
          if leg.arrives and not self.has_signal(leg) and not self.after_signal(leg):
            self.add(leg, md.SIGNAL, md.PUBLISHED)
            self.counts["published"] += 1
        return

  def leg_for(self, sign: Sign, near: list[tuple[float, int, float]]) -> Leg | None:
    """The road that a sign stands at, before the intersection."""
    best = None
    for distance, node, bearing in near:
      legs = self.legs(node)
      if len(self.roads(legs)) < 2 or len(legs) < 3:
        continue
      for leg in legs:
        off = abs(turn(leg.out + 180.0, sign.heading or 0.0))
        if not leg.arrives or off > SIGN_ANGLE:
          continue
        # how far the sign is beside the road, and how far behind the intersection
        angle = math.radians(turn(leg.out, bearing))
        beside, along = distance * abs(math.sin(angle)), distance * math.cos(angle)
        score = beside + max(-along, 0.0) + 0.3 * max(along, 0.0) + off / 5.0 + (10.0 if leg.segment.rank == md.SERVICE else 0.0)
        if beside <= 25.0 and along > -15.0 and (best is None or score < best[0]):
          best = score, leg
    return best[1] if best is not None else None

  def add_sign(self, sign: Sign, leg: Leg) -> None:
    there = self.controls(leg)
    if any(kind == md.SIGNAL or (kind == sign.kind and sure) for _, _, kind, sure in there):
      return
    self.drop(leg, there, (sign.kind,))
    self.add(leg, sign.kind, md.PUBLISHED)
    self.counts["published"] += 1

  def drop(self, leg: Leg, there: list[tuple[int, int, int, bool]], kinds: tuple[int, ...]) -> None:
    """Takes away what the map wasn't sure of, for this direction."""
    towards = {piece.segment.id: piece.towards for piece, _ in self.back(leg)[0]}
    for segment, position, kind, sure in there:
      if kind in kinds and not sure:
        left = self.rows[(segment, position, kind)] & ~(towards[segment] | towards[segment] << 2)
        self.on[segment] = [c for c in self.on[segment] if c[:2] != (position, kind)]
        if left & (md.FORWARD | md.BACKWARD):
          self.rows[(segment, position, kind)] = left
          self.on[segment].append((position, kind, left))
        else:
          del self.rows[(segment, position, kind)]

  # *** what is to be expected ***

  def add_expected(self) -> None:
    found = []
    for node, segments in self.at_node.items():
      if len(segments) < 3:
        continue
      legs = self.legs(node)
      roads = self.roads(legs)
      if len(roads) < 2:
        continue
      signals = [self.has_signal(leg) for leg in roads]
      for leg in legs:
        if not leg.arrives or leg.segment.rank == md.SERVICE:  # out of a driveway or a parking lot nobody comes fast
          continue
        there = self.controls(leg)
        if any(sure or kind in (md.SIGNAL, md.RAILROAD) for _, _, kind, sure in there if kind != md.RAILROAD):
          continue
        shape = self.shape(leg, roads)
        kind = self.rule(leg, shape, any(signals)) if shape is not None else None
        if kind is not None:
          found.append((leg, kind, md.EXPECTED | (md.ENDS if shape[0] == "ends" else 0), there))
    for leg, kind, basis, there in found:  # only now: what is expected is no reason to expect more
      self.drop(leg, there, (md.STOP, md.YIELD))
      self.add(leg, kind, basis)
      self.counts["expected"] += 1

  def has_signal(self, leg: Leg) -> bool:
    return leg.arrives and any(kind == md.SIGNAL for _, _, kind, _ in self.controls(leg))

  def after_signal(self, leg: Leg) -> bool:
    """The short piece between the two halves of a divided road: its signal is the one before."""
    pieces, length = self.back(leg)
    last = pieces[-1][0]
    return length < SHORTEST + 13.0 and any(self.has_signal(o) for o in self.roads(self.legs(last.segment.b if last.at_a else last.segment.a)))

  def shape(self, own: Leg, roads: list[Leg]) -> tuple | None:
    """How a road meets the others: (what it does there, the rank of the road that goes through)."""
    others = [leg for leg in roads if leg.segment.id != own.segment.id]
    arriving = own.out + 180.0
    if not own.segment.flags & md.ROUNDABOUT and sum(bool(leg.segment.flags & md.ROUNDABOUT) for leg in others) >= 2:
      return "circle", max(leg.segment.rank for leg in others)
    onward = [leg for leg in others if leg.leaves and abs(turn(arriving, leg.out)) <= AHEAD_ANGLE]
    mine = [leg for leg in onward or others if own.segment.name is not None and leg.segment.name == own.segment.name and leg.leaves
            and abs(turn(arriving, leg.out)) < BEND_ANGLE]
    through = []
    for first, second in itertools.combinations(others, 2):
      if abs(turn(first.out, second.out)) < THROUGH_ANGLE or first in mine or second in mine:
        continue
      if not ((first.arrives and second.leaves) or (second.arrives and first.leaves)):
        continue
      joins = first in onward or second in onward
      through.append((min(first.segment.rank, second.segment.rank), not joins))
    if not through:
      return None
    rank, across = max(through)
    return ("joins" if not across else "crosses" if onward else "ends"), rank

  def rule(self, own: Leg, shape: tuple, signal: bool) -> int | None:
    """What stands there, going by lists that cover whole areas: docs/whiskerspilot/MAP-DETAILS.md has the numbers."""
    what, rank = shape
    if signal:
      return None if self.after_signal(own) else md.SIGNAL
    if own.segment.flags & md.ROUNDABOUT:
      return None  # who is in the circle goes first
    if what == "circle":
      return md.YIELD
    link, smaller = own.segment.flags & md.LINK, own.segment.rank < rank
    if self.back(own)[1] < SHORTEST and not (what == "ends" and smaller):
      return None
    if what == "joins":
      return md.STOP if smaller and not link else md.YIELD
    return md.STOP if what == "ends" or link or own.segment.rank <= rank else None


def turn(first: float, second: float) -> float:
  """Degrees from one heading to another, to the right positive."""
  return (second - first + 180.0) % 360.0 - 180.0


def read_signs(path: Path) -> list[Sign]:
  """latitude,longitude,heading or nothing,stop or yield or signal. More columns don't matter."""
  kinds = {"stop": md.STOP, "yield": md.YIELD, "signal": md.SIGNAL}
  with path.open(newline='', encoding='utf-8') as f:
    return [Sign(float(row[0]), float(row[1]), float(row[2]) if row[2] else None, kinds[row[3]]) for row in csv.reader(f) if row and row[3] in kinds]


def cells_of(points: np.ndarray) -> set[int]:
  """The grid cells a line passes through, and a few more where it cuts a corner."""
  cells: set[int] = set()
  for start, end in itertools.pairwise(points):
    low, high = np.floor(np.minimum(start, end) / md.CELL).astype(int), np.floor(np.maximum(start, end) / md.CELL).astype(int)
    cells.update((row + 20000) * 100000 + column + 40000 for row in range(low[1], high[1] + 1) for column in range(low[0], high[0] + 1))
  return cells


def read(sources: list[Path]) -> Iterator[tuple]:
  """Everything in the files, once: neighboring extracts both have the roads that cross their border."""
  seen: dict[str, set[int]] = {"node": set(), "way": set()}
  for source in sources:
    found: dict[str, set[int]] = {"node": set(), "way": set()}
    for item in (read_pbf if source.name.endswith(".pbf") else read_xml)(source):
      ident = item[1] if item[0] == "node" else item[4]
      if ident in seen[item[0]]:
        continue
      if len(sources) > 1:
        found[item[0]].add(ident)
      yield item
    for kind, idents in found.items():
      seen[kind] |= idents


def build(sources: Path | list[Path], out: Path, bounds: tuple[float, float, float, float] | None = None, signs: list[Sign] | None = None) -> dict:
  sources = [sources] if isinstance(sources, Path) else sources
  names = ", ".join(s.name for s in sources)
  builder = Builder(bounds)
  builder.signs = [s for s in signs or [] if builder.inside(s.longitude, s.latitude)]
  for item in read(sources):
    builder.add(item)
  if not builder.ways:
    raise SystemExit(f"no roads in {names}" + (" inside the area asked for" if bounds else ""))
  partial = out.with_name(out.name + ".partial")
  stats = builder.write(partial, names)
  partial.replace(out)
  return stats


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("source", type=Path, nargs="+", help="OpenStreetMap extracts, .osm.pbf or .osm")
  parser.add_argument("--out", type=Path, default=Path("whiskers" + md.SUFFIX))
  parser.add_argument("--signs", type=Path, help="stop signs and signals from published lists, from sign_inventories.py")
  parser.add_argument("--bbox", help="only this part: west,south,east,north")
  parser.add_argument("--center", help="only around here: latitude,longitude")
  parser.add_argument("--radius-km", type=float, default=150)
  args = parser.parse_args()
  if not args.out.name.endswith(md.SUFFIX):
    raise SystemExit(f"--out has to end in {md.SUFFIX}, or the 3X won't find it")
  bounds = None
  if args.bbox:
    bounds = tuple(parse_floats(args.bbox, 4, "--bbox"))
  elif args.center:
    bounds = bbox_around(*parse_floats(args.center, 2, "--center"), args.radius_km)
  start = time.monotonic()
  stats = build(args.source, args.out, bounds, read_signs(args.signs) if args.signs else None)
  print(f"{args.out}: {stats['bytes'] / 1e6:.1f} MB, {stats['edges']} pieces of road, {stats['controls']} stops and signals " +
        f"({stats['published']} from published lists, {stats['expected']} expected), " +
        f"{stats['addresses']} addresses, in {time.monotonic() - start:.0f} s")


if __name__ == "__main__":
  sys.exit(main())
