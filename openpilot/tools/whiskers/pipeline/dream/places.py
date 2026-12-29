"""What the map says about a recorded drive: the speed limit, and the stop signs and lights that were passed. Worked out here, afterwards.

The 3X logs this itself once it has a details file (whiskersMapInfo). The first drives had none, so the drive's own positions are laid on the same
file on this computer, with the same code as on the 3X. OpenStreetMap doesn't know every sign and limit: what it doesn't know is unknown, not fine.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation import road_ahead
from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.dream import HOME
from openpilot.tools.whiskers.pipeline.facts import DT, Signals

VERSION = 2
FOLDER = hosts.LAB / "maps"
RADIUS = 20.0  # m from the road's line, as on the 3X
COURSE_FROM = 3.0  # m/s, below it the last course stands
AHEAD = 200.0  # m
KINDS = {"stopSign": 0, "signal": 1, "yield": 2, "railroad": 3}  # WhiskersMapInfo.Kind
COLUMNS = ("limit", "stop_d", "stop_kind", "stop_ours")


def map_file(lat: float, lon: float, folder: Path | None = None) -> Path | None:
  """The newest details file with that place in it."""
  for path in sorted((folder or FOLDER).glob(f"*{md.SUFFIX}"), key=lambda p: -p.stat().st_mtime):
    try:
      details = md.MapDetails(path)
    except Exception:  # unreadable, or half copied
      continue
    try:
      if details.covers(lat, lon) and len(details.near(lat, lon, 50.0).edge):
        return path
    finally:
      details.close()
  return None


def lay_on(s: Signals, path: Path) -> tuple[dict[str, np.ndarray], list[list]]:
  """(columns, crossings) of a drive. A crossing is [index, kind, whether the map says that it faces us]."""
  details = md.MapDetails(path)
  columns = {name: np.full(s.n, np.nan) for name in COLUMNS}
  crossings: list[list] = []
  v, previous, heading = np.nan_to_num(s.v), None, None
  try:
    fixes = np.flatnonzero(np.isfinite(s.gps_lat) & np.isfinite(s.gps_lon))
    for i in fixes[np.r_[True, np.diff(fixes // 10) > 0]] if len(fixes) else []:  # one a second, as mapinfod
      if v[i] >= COURSE_FROM and np.isfinite(s.gps_bearing[i]):
        heading = float(s.gps_bearing[i])
      if heading is None:
        continue
      at = road_ahead.match(details, float(s.gps_lon[i]), float(s.gps_lat[i]), heading, RADIUS, previous)
      previous = None if at is None else (at.edge, at.direction)
      if at is None:
        continue
      pieces = road_ahead.follow(details, at, AHEAD)
      limit = road_ahead.speed_limits(pieces)[0]
      last = min(i + 15, s.n)  # until the next one, and a little longer if one is missing
      columns["limit"][i:last] = limit or np.nan
      way = np.concatenate(([0.0], np.cumsum(v[i : last - 1]) * DT))
      stops = list(road_ahead.stops_on(pieces, 0.0, AHEAD))
      ahead = next((stop for stop in stops if stop.distance > -3), None)
      for name, value in (
        ("stop_d", None if ahead is None else ahead.distance - way),
        ("stop_kind", ahead and ahead.kind),
        ("stop_ours", ahead and ahead.faces_us),
      ):
        columns[name][i:last] = np.nan if ahead is None else value
      for stop in stops:
        reached = np.flatnonzero(way >= stop.distance) if stop.distance > 0 else ()
        if len(reached) and way[-1] > 0:
          j = int(i + reached[0])
          same = next((c for c in reversed(crossings) if c[1] == stop.kind and v[c[0] : j + 1].sum() * DT < road_ahead.MERGE and j - c[0] < 1200), None)
          if same is None:
            crossings.append([j, stop.kind, stop.faces_us])
          else:
            same[2] = same[2] or stop.faces_us
  finally:
    details.close()
  return columns, crossings


def crossings_logged(s: Signals) -> list[list]:
  """The same from what the 3X itself logged: where the distance to a stop goes through zero, or jumps on just before it."""
  found = []
  d, kind = s.stop_d, s.stop_kind
  for i in np.flatnonzero(np.isfinite(d[:-1]) & (d[:-1] < 4) & ((np.nan_to_num(d[1:], nan=999) - d[:-1]) > 8)):
    found.append([int(i), int(kind[i]), bool(s.on("stop_ours")[i])])
  return found


def add_to(s: Signals, drive: str, folder: Path | None = None) -> dict:
  """Fills the limit and the stops into the signals. Returns {"source": "3X" | "map" | None, "crossings": [...]}."""
  if np.isfinite(s.limit).any() or np.isfinite(s.stop_d).any():
    return {"source": "3X", "crossings": crossings_logged(s)}
  fixes = np.flatnonzero(np.isfinite(s.gps_lat) & np.isfinite(s.gps_lon))
  if not len(fixes):
    return {"source": None, "crossings": []}
  first = fixes[len(fixes) // 2]
  path = map_file(float(s.gps_lat[first]), float(s.gps_lon[first]), folder)
  if path is None:
    return {"source": None, "crossings": []}
  cache = HOME / "map" / f"{drive}.npz"
  key = f"{VERSION} {path.name} {path.stat().st_mtime_ns} {s.n} {len(fixes)}"
  try:
    with np.load(cache) as file:
      if str(file["key"]) == key:
        s.arrays.update({name: file[name] for name in COLUMNS})
        return {"source": "map", "crossings": json.loads(str(file["crossings"]))}
  except (OSError, KeyError, ValueError):
    pass
  columns, crossings = lay_on(s, path)
  cache.parent.mkdir(parents=True, exist_ok=True)
  np.savez_compressed(cache, key=key, crossings=json.dumps(crossings), **{k: x.astype(np.float32) for k, x in columns.items()})
  s.arrays.update(columns)
  return {"source": "map", "crossings": crossings}
