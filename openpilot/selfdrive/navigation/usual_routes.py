"""The way the driver usually takes between places, learned on the device (WhiskersPilot, the WhiskersUsualRoutes setting, off by default).

While it is on, navd hands every GPS position to TripRecorder, which keeps a thin line of the drive: a point about every 200 m. A finished drive is
filed under where it started and where it ended. When a route is asked for between places that have been driven the same way three times and more
often than any other way, and the router would go differently, the route is asked for again through one or two points of the driver's own way.
It is used only if it takes at most 10% and at most 5 minutes longer, and never after a missed turn.

It records where the car goes, so it stays here: one folder next to the recordings that no upload, backup, record or cloud copy reads, nothing of
it is ever logged, and Forget Usual Routes deletes it. The router learns the one or two points it is asked to route through.
"""
from __future__ import annotations

import json
import math
import shutil
import time
from pathlib import Path

import numpy as np

from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.common.utils import atomic_write
from openpilot.selfdrive.navigation.providers import RouteRequest, RoutingProvider
from openpilot.selfdrive.navigation.route import cumulative_distance, local_meters

SPACING = 200.0          # meters between the points that are kept
MAX_POINTS = 600         # of one drive; a longer one is thinned
MIN_TRIP = 1500.0        # meters; anything shorter is not worth a route
RESTART = 60.0           # seconds: a navd that starts again within this goes on with the same drive
SPLIT = 600.0            # ...and a gap this long is always two drives
SAVE_EVERY = 30.0

SAME_PLACE = 300.0       # meters between two ends that are the same place
NEAR_WAY = 150.0         # meters within which two ways are the same
SIMILAR = 0.85           # of the points
MIN_DRIVES = 3           # before a way counts as the usual one
MAX_PAIRS = 30
MAX_WAYS = 3             # between the same two places
OFF_PLAIN = 120.0        # meters from the router's way at which the usual one is a different one
MAX_LONGER = 1.10
MAX_LONGER_SECONDS = 300.0


def folder() -> Path:
  root = Path(Paths.log_root())
  return root.with_name(root.name + "_usual")


def _read(name: str, default):
  try:
    value = json.loads((folder() / name).read_text())
    return value if isinstance(value, type(default)) else default
  except (OSError, ValueError):
    return default


def _write(name: str, value) -> None:
  folder().mkdir(parents=True, exist_ok=True)
  with atomic_write(str(folder() / name), overwrite=True) as f:
    json.dump(value, f, separators=(',', ':'))


def forget() -> None:
  shutil.rmtree(folder(), ignore_errors=True)


def lonlat(points: list) -> np.ndarray:
  """Stored [latitude, longitude] pairs as (longitude, latitude) rows."""
  return np.array(points, dtype=np.float64).reshape((-1, 2))[:, ::-1]


def distances(points: np.ndarray, path: np.ndarray) -> np.ndarray:
  """Meters from each (longitude, latitude) point to a path of them."""
  if len(path) < 2:
    return np.full(len(points), np.inf)
  origin = path[0]
  line, spots = local_meters(path, origin), local_meters(points, origin)
  starts, ab = line[:-1], np.diff(line, axis=0)
  squared = np.maximum((ab * ab).sum(axis=1), 1e-9)
  out = np.empty(len(spots))
  for i, p in enumerate(spots):
    t = np.clip(((p - starts) * ab).sum(axis=1) / squared, 0, 1)
    out[i] = np.hypot(*(starts + t[:, None] * ab - p).T).min()
  return out


def apart(a: list, b: list) -> float:
  return float(np.hypot(*local_meters(lonlat([a]), lonlat([b])[0])[0]))


def similar(a: list, b: list) -> bool:
  x, y = lonlat(a), lonlat(b)
  return bool((distances(x, y) < NEAR_WAY).mean() >= SIMILAR and (distances(y, x) < NEAR_WAY).mean() >= SIMILAR)


def learn(points: list, at: float) -> None:
  """Files a finished drive, [latitude, longitude] pairs in order."""
  if len(points) < 3 or cumulative_distance(lonlat(points))[-1] < MIN_TRIP:
    return
  pairs = _read("routes.json", [])
  start, end = points[0], points[-1]
  pair = next((p for p in pairs if apart(p["from"], start) < SAME_PLACE and apart(p["to"], end) < SAME_PLACE), None)
  if pair is None:
    pair = {"from": [round(v, 3) for v in start], "to": [round(v, 3) for v in end], "ways": [], "last": at}
    pairs.append(pair)
  pair["last"] = at
  way = next((w for w in pair["ways"] if similar(w["points"], points)), None)
  if way is None:
    pair["ways"].append({"points": points, "count": 1, "last": at})
  else:
    way.update(points=points, count=way["count"] + 1, last=at)  # the newest drive of it: roads change
  pair["ways"] = sorted(pair["ways"], key=lambda w: (w["count"], w["last"]), reverse=True)[:MAX_WAYS]
  _write("routes.json", sorted(pairs, key=lambda p: p["last"], reverse=True)[:MAX_PAIRS])


def usual_way(origin: tuple[float, float], destination: tuple[float, float]) -> np.ndarray | None:
  """The rest of the usual way from here to a destination, as (longitude, latitude) rows. Both arguments are (longitude, latitude)."""
  for pair in _read("routes.json", []):
    try:
      if apart(pair["to"], [destination[1], destination[0]]) > SAME_PLACE:
        continue
      way = max(pair["ways"], key=lambda w: (w["count"], w["last"]))
      if way["count"] < MIN_DRIVES or way["count"] * 2 <= sum(w["count"] for w in pair["ways"]):
        continue
      line = lonlat(way["points"])
      from_here = np.hypot(*local_meters(line, origin).T)
      nearest = int(from_here.argmin())
      if from_here[nearest] <= SAME_PLACE and len(line) - nearest >= 3:
        return line[nearest:]
    except (KeyError, TypeError, ValueError, IndexError):
      continue
  return None


def named_places() -> list[dict]:
  """Where usual ways end that were given a name on the computer (tools/whiskers/pipeline/habits.py), the most often driven to first."""
  counts: dict[str, int] = {}
  spots: dict[str, list] = {}
  for pair in _read("routes.json", []):
    try:
      name, (latitude, longitude) = pair["name"], pair["spot"]
      if not isinstance(name, str) or not name or not (abs(float(latitude)) <= 90 and abs(float(longitude)) <= 180):
        continue
      counts[name] = counts.get(name, 0) + sum(int(w["count"]) for w in pair["ways"])
      spots[name] = [float(latitude), float(longitude)]
    except (KeyError, TypeError, ValueError):
      continue
  return [{"name": n, "latitude": spots[n][0], "longitude": spots[n][1]} for n in sorted(counts, key=lambda n: -counts[n]) if counts[n] >= MIN_DRIVES]


def via_points(plain: np.ndarray, other: np.ndarray) -> tuple[tuple[float, float, float], ...]:
  """Up to two (longitude, latitude, heading) points that pull the plain way onto the other one: the middle of where they differ most."""
  if len(other) < 3 or len(plain) < 2:
    return ()
  off = distances(other, plain) > OFF_PLAIN
  ends = np.hypot(*local_meters(other, other[0]).T), np.hypot(*local_meters(other, other[-1]).T)
  off &= (ends[0] > SAME_PLACE) & (ends[1] > SAME_PLACE)
  inside = np.flatnonzero(off)
  if not len(inside):
    return ()
  runs = sorted(np.split(inside, np.flatnonzero(np.diff(inside) > 1) + 1), key=len, reverse=True)[:2]
  chosen = sorted(int(run[len(run) // 2]) for run in runs)
  via = []
  for i in chosen:
    east, north = local_meters(other[min(i + 1, len(other) - 1)], other[max(i - 1, 0)])
    via.append((round(float(other[i][0]), 5), round(float(other[i][1]), 5), round(math.degrees(math.atan2(east, north)) % 360)))
  return tuple(via)


def chosen_via(value) -> tuple[tuple[float, float, float], ...]:
  """The via points of a destination, as the trip preview wrote them. Anything else is none."""
  try:
    via = tuple((float(lon), float(lat), float(heading)) for lon, lat, heading in value[:2])
  except (TypeError, ValueError):
    return ()
  return via if all(abs(lon) <= 180 and abs(lat) <= 90 and math.isfinite(heading) for lon, lat, heading in via) else ()


def path_of(steps: list[dict]) -> np.ndarray:
  return np.concatenate([np.array(s['geometry']['coordinates'], dtype=np.float64).reshape((-1, 2)) for s in steps])


def duration_of(steps: list[dict]) -> float:
  return float(sum(s['duration'] for s in steps))


def prefer(provider: RoutingProvider, request: RouteRequest, plain: list[dict]) -> list[dict]:
  """The route through the usual way if there is one, it differs and it isn't much longer; the plain one otherwise, also on any failure."""
  try:
    way = usual_way(request.origin, request.destination)
    if way is None:
      return plain
    plain_path = path_of(plain)
    via = via_points(plain_path, way)
    if not via:
      return plain
    steps = provider.route(RouteRequest(request.origin, request.destination, request.bearing, request.language, via=via))
    longer, base = duration_of(steps), duration_of(plain)
    closer = (distances(way, path_of(steps)) > OFF_PLAIN).sum() < (distances(way, plain_path) > OFF_PLAIN).sum()
    return steps if closer and longer <= base * MAX_LONGER and longer <= base + MAX_LONGER_SECONDS else plain
  except Exception as e:  # nothing of the places in the log
    cloudlog.error(f"usual route failed ({type(e).__name__})")
    return plain


class TripRecorder:
  """One drive's line, kept in a file as it goes, so that it is there when the car is turned off."""

  def __init__(self, clock=time.time):  # noqa: TID251 - a date: it is compared across restarts
    self.clock = clock
    saved = _read("drive.json", {})
    self.points: list = saved.get("points") if isinstance(saved.get("points"), list) else []
    self.at = float(saved.get("at") or 0.0)
    self.spacing = float(saved.get("spacing") or SPACING)
    self.saved = 0.0
    if self.points and not 0 <= self.clock() - self.at < RESTART:
      self.finish()

  def add(self, latitude: float, longitude: float) -> None:
    now = self.clock()
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
      return
    if self.points and not 0 <= now - self.at < SPLIT:
      self.finish()
    self.at = now
    here = [round(latitude, 4), round(longitude, 4)]
    # the last point is where the car is; it stays once it is far enough from the one before
    if len(self.points) >= 2 and apart(self.points[-2], self.points[-1]) < self.spacing:
      self.points[-1] = here
    elif not self.points or apart(self.points[-1], here) >= 10.0:
      self.points.append(here)
    if len(self.points) > MAX_POINTS:
      self.points = self.points[:-1:2] + self.points[-1:]
      self.spacing *= 2
    if now - self.saved >= SAVE_EVERY:
      self.saved = now
      _write("drive.json", {"points": self.points, "at": self.at, "spacing": self.spacing})

  def finish(self) -> None:
    try:
      learn(self.points, self.at)
    except Exception as e:
      cloudlog.error(f"filing a drive failed ({type(e).__name__})")
    self.points, self.spacing = [], SPACING
    (folder() / "drive.json").unlink(missing_ok=True)
