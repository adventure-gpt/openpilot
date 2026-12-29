#!/usr/bin/env python3
"""Collect the stop signs, yields and traffic signals that New England's states and cities publish, for map_details.py --signs (WhiskersPilot).

OpenStreetMap has about one in six of Vermont's stop signs and a quarter of Boston's, and Mapbox has exactly the same ones. The states' own lists have
the rest where they keep one. Runs on the PC, needs no account and nothing that isn't in Python:

  python openpilot/tools/whiskers/sign_inventories.py --out signs.csv
  python openpilot/tools/whiskers/map_details.py vermont-latest.osm.pbf massachusetts-latest.osm.pbf --signs signs.csv --out home.details.sqlite

One line per sign: latitude, longitude, the way the traffic goes that it is for (degrees; empty for a signal, which is for the whole intersection),
stop or yield or signal, and the list. New Hampshire, Maine, Connecticut and Rhode Island publish no stop signs; the first two publish their signals.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

USER_AGENT = "WhiskersPilot/0.1 (openpilot fork; github.com/adventure-gpt/openpilot)"
TRIES = 4
AT_ONCE = 6
COMPASS = {name: i * 22.5 for i, name in enumerate("N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split())}
CODES = {"R1-1": "stop", "R1-2": "yield"}  # in the national manual of signs
BEFORE = 12.0           # meters before an intersection, for a list that has intersections and no signs
METERS_PER_DEGREE = 111194.9

MASSACHUSETTS = "https://gis.massdot.state.ma.us/arcgis/rest/services/Assets/SignsSignals/FeatureServer"
VERMONT = "https://maps.vtrans.vermont.gov/arcgis/rest/services"
NEW_HAMPSHIRE = "https://maps.dot.nh.gov/arcgis_server/rest/services/Traffic/NHDOT_SIGNALS_AND_BEACONS/MapServer/0"
MAINE = "https://gis.maine.gov/mapservices/rest/services/dot/MaineDOT_OpenData/MapServer/3"
BOSTON = "https://services3.arcgis.com/ImYoiBnIj5kSaAsi/arcgis/rest/services/Boston_Traffic_Signs_WFL1/FeatureServer/0"

Row = tuple[float, float, float | None, str]


def ask(layer: str, **what) -> dict:
  body = urllib.parse.urlencode({"f": "json", **what}).encode()
  request = urllib.request.Request(f"{layer}/query", data=body, headers={"User-Agent": USER_AGENT})
  for attempt in range(TRIES):
    try:
      with urllib.request.urlopen(request, timeout=120) as response:
        answer = json.load(response)
      if "error" not in answer:
        return answer
      problem = str(answer["error"])
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
      problem = str(e)
    time.sleep(2.0 * (attempt + 1))
  raise SystemExit(f"{layer}: {problem}")


def features(layer: str, where: str, fields: str) -> Iterator[dict]:
  """Every feature, in parts: the servers give a thousand or two at a time."""
  found = sorted(ask(layer, where=where, returnIdsOnly="true").get("objectIds") or [])
  parts = [found[i:i + 1000] for i in range(0, len(found), 1000)]
  with ThreadPoolExecutor(AT_ONCE) as pool:
    for answer in pool.map(lambda part: ask(layer, objectIds=",".join(map(str, part)), outFields=fields, outSR=4326, returnGeometry="true",
                                            geometryPrecision=7), parts):
      yield from answer["features"]


def place(feature: dict) -> tuple[float, float] | None:
  """(latitude, longitude)"""
  geometry = feature.get("geometry") or {}
  x, y = geometry.get("x"), geometry.get("y")
  return (y, x) if isinstance(x, float) and isinstance(y, float) else None


def traffic(looks: str | None) -> float | None:
  """A sign that looks south is for those who go north."""
  looks = (looks or "").strip().upper()
  return (COMPASS[looks] + 180.0) % 360.0 if looks in COMPASS else None


def signs(layer: str, where: str, code: str, looks: str) -> Iterator[Row]:
  for feature in features(layer, where, f"{code},{looks}"):
    at, heading = place(feature), traffic(feature["attributes"][looks])
    if at is not None and heading is not None and feature["attributes"][code] in CODES:
      yield *at, heading, CODES[feature["attributes"][code]]


def signals(layer: str, where: str) -> Iterator[Row]:
  for feature in features(layer, where, "OBJECTID"):
    if (at := place(feature)) is not None:
      yield *at, None, "signal"


def massachusetts() -> Iterator[Row]:
  """Along the state's own roads, so mostly where a town's road comes to one."""
  yield from signs(f"{MASSACHUSETTS}/1", "MUTCDCode IN ('R1-1','R1-2') AND RetiredDate IS NULL", "MUTCDCode", "SignOrientation")


def massachusetts_signals() -> Iterator[Row]:
  yield from signals(f"{MASSACHUSETTS}/0", "SIGNAL_TYPE = 'Intersection'")


def boston() -> Iterator[Row]:
  """Every sign in the city, from pictures of all streets of 2023."""
  yield from signs(BOSTON, "mutcdcode IN ('R1-1','R1-2')", "mutcdcode", "facingdirection")


def new_hampshire_signals() -> Iterator[Row]:
  yield from signals(NEW_HAMPSHIRE, "ASSET_STATUS = 'ACTIVE'")


def maine_signals() -> Iterator[Row]:
  yield from signals(MAINE, "signal_beacon = 'Signal'")


def vermont() -> Iterator[Row]:
  """The state's table of intersections says for each road that comes to one what stops it. 2 is a stop sign, 3 a yield, 4 a signal."""
  what = {2: "stop", 3: "yield", 4: "signal"}
  nodes = {f["attributes"]["NodeID"]: at for f in features(f"{VERMONT}/Master/vtrans/MapServer/18", "NotAtGrade = 0", "NodeID")
           if (at := place(f)) is not None}
  for feature in features(f"{VERMONT}/Master/vtrans/MapServer/17", "TrafficControl IN (2, 3, 4)", "NodeID,TrafficControl"):
    node = nodes.get(feature["attributes"]["NodeID"])
    paths = (feature.get("geometry") or {}).get("paths")
    if node is None or not paths:
      continue
    row = before(node, max(paths, key=len))
    if row is not None:
      yield *row, what[feature["attributes"]["TrafficControl"]]


def before(node: tuple[float, float], line: list[list[float]]) -> tuple[float, float, float] | None:
  """(latitude, longitude, heading) a little before the end of a road that is at an intersection."""
  scale = math.cos(math.radians(node[0]))

  def meters(point: list[float]) -> tuple[float, float]:
    return (point[0] - node[1]) * scale * METERS_PER_DEGREE, (point[1] - node[0]) * METERS_PER_DEGREE
  points = [meters(p) for p in line]
  if math.hypot(*points[-1]) < math.hypot(*points[0]):
    points.reverse()
  if math.hypot(*points[0]) > 15.0:
    return None
  east, north = points[0]
  far = next((p for p in points if math.hypot(p[0] - east, p[1] - north) >= BEFORE), points[-1])
  length = math.hypot(far[0] - east, far[1] - north)
  if length < 1.0:
    return None
  back = min(BEFORE / length, 1.0)
  x, y = east + (far[0] - east) * back, north + (far[1] - north) * back
  heading = math.degrees(math.atan2(east - far[0], north - far[1])) % 360.0
  return node[0] + y / METERS_PER_DEGREE, node[1] + x / scale / METERS_PER_DEGREE, heading


LISTS: dict[str, Callable[[], Iterator[Row]]] = {
  "vermont": vermont, "massachusetts": massachusetts, "boston": boston, "massachusetts-signals": massachusetts_signals,
  "new-hampshire-signals": new_hampshire_signals, "maine-signals": maine_signals,
}


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--out", type=Path, default=Path("signs.csv"))
  parser.add_argument("--only", choices=LISTS, action="append", help="only this list; may be given more than once")
  args = parser.parse_args()
  names = args.only or list(LISTS)
  with ThreadPoolExecutor(len(names)) as pool:
    found = dict(zip(names, pool.map(lambda name: list(LISTS[name]()), names), strict=True))
  for name, rows in found.items():
    print(f"{name}: {dict(Counter(row[3] for row in rows))}")
    if not rows:
      raise SystemExit(f"{name} is empty: the list has moved or changed")
  partial = args.out.with_name(args.out.name + ".partial")
  with partial.open("w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f, lineterminator="\n")
    for name, rows in found.items():
      writer.writerows((f"{row[0]:.7f}", f"{row[1]:.7f}", "" if row[2] is None else f"{row[2]:.1f}", row[3], name) for row in rows)
  partial.replace(args.out)
  print(f"{args.out}: {sum(map(len, found.values()))} signs and signals")


if __name__ == "__main__":
  sys.exit(main())
