#!/usr/bin/env python3
"""Make the road details that go with an offline map: speed limits, stops, road names and addresses (WhiskersPilot).

Runs on the PC, from an OpenStreetMap extract: a .osm.pbf, for a US state from https://download.geofabrik.de, or plain .osm XML for a
small area. A .pbf needs `pip install osmium` (pyosmium); nothing on the 3X does.

  python openpilot/tools/whiskers/map_details.py california-latest.osm.pbf --out home.details.sqlite
  python openpilot/tools/whiskers/map_details.py california-latest.osm.pbf --center 32.75,-117.17 --radius-km 150 --out home.details.sqlite
  # several neighboring states in one file: what two of them share is taken once
  python openpilot/tools/whiskers/map_details.py oregon-latest.osm.pbf washington-latest.osm.pbf --out northwest.details.sqlite
  python openpilot/tools/whiskers/maps.py install home.pmtiles home.details.sqlite --host 192.168.1.50

Data © OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import argparse
import datetime
import itertools
import math
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from openpilot.selfdrive.navigation import address
from openpilot.selfdrive.navigation import map_details as md
from openpilot.tools.whiskers.maps import bbox_around, parse_floats

RANKS = {"motorway": md.MOTORWAY, "trunk": md.TRUNK, "primary": md.PRIMARY, "secondary": md.SECONDARY, "tertiary": md.TERTIARY,
         "unclassified": md.LOCAL, "residential": md.LOCAL, "road": md.LOCAL, "living_street": md.LIVING, "service": md.SERVICE}
CONTROLS = {"stop": md.STOP, "traffic_signals": md.SIGNAL, "give_way": md.YIELD}
SETBACK = 7.0           # meters before the middle of an intersection where a car stops, for a sign or signal mapped on the middle
NEXT_TO = 35.0          # meters from an intersection within which a sign is taken to belong to it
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


@dataclass
class Segment:
  """An edge while it is being built."""
  id: int
  a: int
  b: int
  rank: int
  flags: int
  length: float


class Builder:
  def __init__(self, bounds: tuple[float, float, float, float] | None = None):
    self.bounds = bounds
    self.ways: list[Way] = []
    self.controls: dict[int, dict] = {}                  # node id: its tags
    self.addresses: list[tuple] = []  # latitude, longitude, street, number, city, state, postcode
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
    return {"edges": edges, "controls": controls, "addresses": addresses, "bytes": path.stat().st_size}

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

      start = 0
      for end in range(1, len(refs)):
        if end < len(refs) - 1 and uses[refs[end]] <= 2:
          continue
        part = points[start:end + 1]
        along = md.lengths_along(part)
        if along[-1] > 0.0:
          number += 1
          segment = Segment(number, refs[start], refs[end], rank, flags, float(along[-1]))
          latitude, longitude, deltas = md.encode_points(part)
          db.execute("INSERT INTO edge VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (number, segment.a, segment.b, rank, flags, name, *speeds, *advisories, latitude, longitude, deltas))
          db.executemany("INSERT OR IGNORE INTO cell VALUES (?, ?)", [(c, number) for c in cells_of(part)])
          for node in (segment.a, segment.b):
            db.execute("INSERT OR IGNORE INTO node VALUES (?, ?)", (node, number))
            at_node.setdefault(node, []).append(segment)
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

    def put(segment: Segment, position: float, kind: int, facing: int) -> None:
      if segment.flags & md.ONE_WAY:
        facing &= md.FORWARD | md.FORWARD_SURE  # nobody drives it the other way
      if facing & (md.FORWARD | md.BACKWARD):
        key = (segment.id, round(min(max(position, 0.0), segment.length) * 10), kind)
        rows[key] = rows.get(key, 0) | facing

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
          for end, direction, position in ((segment.b, md.FORWARD, segment.length - SETBACK), (segment.a, md.BACKWARD, SETBACK)):
            if end == node:
              setback = position if kind != md.RAILROAD else (segment.length if direction == md.FORWARD else 0.0)
              put(segment, setback, kind, direction | (direction << 2 if sure else 0))
      else:  # where one way ends and the next begins, or at the end of a road
        for segment in segments:
          position = segment.length if segment.b == node else 0.0
          put(segment, position, kind, self.facing_inside(segment, position, kind, tagged, at_node))
    db.executemany("INSERT INTO control VALUES (?, ?, ?, ?)", [(*key, facing) for key, facing in rows.items()])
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


def build(sources: Path | list[Path], out: Path, bounds: tuple[float, float, float, float] | None = None) -> dict:
  sources = [sources] if isinstance(sources, Path) else sources
  names = ", ".join(s.name for s in sources)
  builder = Builder(bounds)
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
  stats = build(args.source, args.out, bounds)
  print(f"{args.out}: {stats['bytes'] / 1e6:.1f} MB, {stats['edges']} pieces of road, {stats['controls']} stops and signals, " +
        f"{stats['addresses']} addresses, in {time.monotonic() - start:.0f} s")


if __name__ == "__main__":
  sys.exit(main())
