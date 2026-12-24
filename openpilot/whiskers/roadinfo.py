"""Roadwork and severe weather on the way, from free public services without any signup (WhiskersPilot).

What is contacted, and what each learns (docs/whiskerspilot/ROAD-INFO.md):
* api.weather.gov (US National Weather Service): a position rounded to two decimals, about 1 km, to learn its state and weather zone; then the
  active alerts of whole states, and the forecast of one 2.5 km square at the destination.
* datahub.transportation.gov: the list of the states' work zone feeds. Nothing about the car.
* the states' own WZDx feeds, the ones that need no key: each is downloaded whole and filtered here. Nothing about the car.

Nothing is asked more often than every five minutes, answers are kept on the device, failures are retried later and later, and every download
has a size limit. Without a connection the last answers are used until they are too old to trust.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import requests

from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.common.utils import atomic_write
from openpilot.selfdrive.navigation.route import cumulative_distance, local_meters

USER_AGENT = "WhiskersPilot"  # the weather service wants one; no contact, no name, no version
WEATHER = "https://api.weather.gov"
REGISTRY = "https://datahub.transportation.gov/resource/69qe-yiui.json?$limit=200"

MIN_INTERVAL = 300.0       # seconds between two requests for the same thing, at least
MAX_BACKOFF = 4            # doublings of it after failures
MAX_DOWNLOAD_SECONDS = 60.0
MB = 1024 * 1024
MAX_CACHE_BYTES = 80 * MB
MAX_CACHE_FILES = 120

ALERTS_TTL, ALERTS_MAX_AGE = MIN_INTERVAL, 3600.0
ZONES_TTL, ZONES_MAX_AGE = 30 * 86400.0, 180 * 86400.0      # which zone a place is in hardly ever changes
REGISTRY_TTL, REGISTRY_MAX_AGE = 7 * 86400.0, 90 * 86400.0
FEED_TTL, FEED_MAX_AGE = 1800.0, 24 * 3600.0
FORECAST_TTL, FORECAST_MAX_AGE = 1800.0, 3 * 3600.0

SAMPLE_EVERY = 25_000.0    # meters between the places of a route whose weather zone is looked up
MAX_SAMPLES = 16           # ...so up to 400 km ahead
MAX_LOOKUPS = 8            # new places asked about at once
MAX_FEEDS_PER_STATE = 4
MAX_EVENTS_PER_FEED = 4000
MAX_NOTICES = 12
STARTS_WITHIN = 12 * 3600.0

ROUTE_REACH = 40.0         # meters between a work zone and the route for it to count
CROSSING_SPAN = 40.0       # a long work zone has to run along the route for this far: a crossing street doesn't
SAME_WORK = 2000.0         # meters within which entries about the same road are one notice

# told while driving: what closes roads or takes away grip or sight
SEVERE_WEATHER = frozenset({
  "Tornado Warning", "Blizzard Warning", "Ice Storm Warning", "Winter Storm Warning", "Snow Squall Warning", "Freezing Rain Advisory",
  "Freezing Fog Advisory", "Dense Fog Advisory", "Flash Flood Warning", "Flood Warning", "Dust Storm Warning", "Blowing Dust Warning",
  "Hurricane Warning",
})
# only listed in the trip preview. Everything else (heat, air quality, boats...) is left out, unless the service calls it severe
LISTED_WEATHER = frozenset({
  "Winter Weather Advisory", "Winter Storm Watch", "High Wind Warning", "Wind Advisory", "Tornado Watch", "Flood Advisory",
  "Severe Thunderstorm Warning",
})

STATES = dict(zip((
  "alabama alaska arizona arkansas california colorado connecticut delaware florida georgia hawaii idaho illinois indiana iowa kansas kentucky louisiana " +
  "maine maryland massachusetts michigan minnesota mississippi missouri montana nebraska nevada new_hampshire new_jersey new_mexico new_york " +
  "north_carolina north_dakota ohio oklahoma oregon pennsylvania rhode_island south_carolina south_dakota tennessee texas utah vermont virginia " +
  "washington west_virginia wisconsin wyoming"
).replace("_", "~").split(), (
  "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV " +
  "WI WY").split(), strict=True))
CARDINAL = {"northbound": 0.0, "eastbound": 90.0, "southbound": 180.0, "westbound": 270.0}


def cache_folder() -> Path:
  root = Path(Paths.log_root())
  return root.with_name(root.name + "_roadinfo")


def download(url: str, max_bytes: int) -> tuple[int, bytes]:
  """(status, body) over https, giving up on anything bigger or slower than it should be."""
  if not url.startswith("https://"):
    raise ValueError("not https")
  deadline = time.monotonic() + MAX_DOWNLOAD_SECONDS
  with requests.get(url, headers={'User-Agent': USER_AGENT}, timeout=(10, 20), stream=True) as response:
    if not response.url.startswith("https://"):
      raise ValueError("redirected away from https")
    body = bytearray()
    for chunk in response.iter_content(64 * 1024):
      body += chunk
      if len(body) > max_bytes or time.monotonic() > deadline:
        raise ValueError("too big or too slow")
    return response.status_code, bytes(body)


class Cache:
  """Answers on disk, shared by roadinfod and the trip preview, so that both together still ask no more often than allowed."""

  def __init__(self, folder: Path | None = None, http: Callable[[str, int], tuple[int, bytes]] = download, clock: Callable[[], float] = time.time):  # noqa: TID251 - compared with dates
    self.folder = folder or cache_folder()
    self.http = http
    self.clock = clock

  def _meta(self, path: Path) -> dict:
    try:
      meta = json.loads(path.read_text())
      return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError):
      return {}

  def _write(self, path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(str(path), mode="wb", overwrite=True) as f:
      f.write(data)

  def get(self, url: str, ttl: float, max_age: float, max_bytes: int) -> tuple[bytes, float] | None:
    """(body, when it was fetched), asking again only when the last answer is older than ttl. None: nothing recent enough is known."""
    key = hashlib.sha256(url.encode()).hexdigest()[:24]
    meta_path, body_path = self.folder / f"{key}.json", self.folder / f"{key}.gz"
    meta, now = self._meta(meta_path), self.clock()
    ok, attempt, failures = float(meta.get("ok", 0)), float(meta.get("attempt", 0)), int(meta.get("failures", 0))
    fresh = 0 <= now - ok < ttl and body_path.exists()
    wait = MIN_INTERVAL * 2 ** min(failures, MAX_BACKOFF)
    if not fresh and (now - attempt >= wait or attempt - now > MIN_INTERVAL):  # the second: the clock was wrong before
      meta = {"ok": ok, "attempt": now, "failures": failures + 1}
      try:
        self._write(meta_path, json.dumps(meta).encode())  # first, so that a crash or a second process doesn't ask again
        status, body = self.http(url, max_bytes)
        if status != 200:
          raise ValueError(f"HTTP {status}")
        self._write(body_path, gzip.compress(body, compresslevel=1))
        ok, meta = now, {"ok": now, "attempt": now, "failures": 0}
        self._write(meta_path, json.dumps(meta).encode())
        self._prune()
      except Exception as e:  # no connection is normal
        cloudlog.event("road info request failed", host=url.split('/')[2] if '//' in url else '', error=type(e).__name__)
    if not ok or now - ok > max_age:
      return None
    try:
      with gzip.open(body_path) as f:
        return f.read(max_bytes + 1), ok
    except (OSError, EOFError):
      return None

  def json(self, url: str, ttl: float, max_age: float, max_bytes: int):
    found = self.get(url, ttl, max_age, max_bytes)
    if found is None:
      return None
    try:
      return json.loads(found[0])
    except ValueError:
      return None

  def _prune(self) -> None:
    bodies = sorted(self.folder.glob("*.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    total = 0
    for i, path in enumerate(bodies):
      total += path.stat().st_size
      if i >= MAX_CACHE_FILES or total > MAX_CACHE_BYTES:
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)


def timestamp(text) -> float | None:
  try:
    return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
  except ValueError:
    return None


def valid_point(value) -> bool:
  return (isinstance(value, (list, tuple)) and len(value) >= 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in value[:2])
          and abs(value[0]) <= 180 and abs(value[1]) <= 90)


@dataclass(frozen=True)
class Item:
  kind: str                 # roadwork, closure or weather
  title: str
  severe: bool
  source: str
  id: str
  along: float | None       # meters along the route to where it starts; None without a route
  end: float | None = None  # ...and to where it ends
  position: tuple[float, float] | None = None  # (longitude, latitude), for the preview's map
  road: str = ""


@dataclass(frozen=True)
class WorkZone:
  id: str
  road: str
  closure: bool
  direction: float | None   # degrees, when the feed says which way
  path: np.ndarray          # (longitude, latitude) rows


def parse_work_zones(data, now: float) -> list[WorkZone]:
  """The work zones of a WZDx or CWZ feed that are in force now or later today, and that change something for a driver."""
  found: list[WorkZone] = []
  features = data.get("features") if isinstance(data, dict) else None
  for feature in features if isinstance(features, list) else []:
    try:
      properties = feature.get("properties") or {}
      core = properties.get("core_details") or properties
      impact = str(properties.get("vehicle_impact") or "")
      kind = str(core.get("event_type") or "work-zone")
      start, end = timestamp(properties.get("start_date")), timestamp(properties.get("end_date"))
      if (end is not None and end < now) or (start is not None and start > now + STARTS_WITHIN):
        continue
      closure = impact == "all-lanes-closed"
      if kind == "detour" or impact == "all-lanes-open" or (kind != "work-zone" and not closure):
        continue
      geometry = feature.get("geometry") or {}
      coordinates = geometry.get("coordinates") or []
      if geometry.get("type") == "Point":
        coordinates = [coordinates]
      points = [p[:2] for p in coordinates if valid_point(p)]
      if not points:
        continue
      names = core.get("road_names") or []
      road = str(names[0])[:60] if isinstance(names, list) and names else ""
      found.append(WorkZone(str(feature.get("id") or core.get("name") or f"{points[0][1]:.4f},{points[0][0]:.4f}")[:80], road, closure,
                            CARDINAL.get(str(core.get("direction") or "").lower()), np.array(points[:200], dtype=np.float64)))
    except (AttributeError, TypeError, ValueError):
      continue
    if len(found) >= MAX_EVENTS_PER_FEED:
      break
  return found


def densify(path: np.ndarray, spacing: float) -> tuple[np.ndarray, np.ndarray]:
  """(points, meters along the path) with no two further apart than the spacing."""
  if len(path) < 2:
    return path, np.zeros(len(path))
  distance = cumulative_distance(path)
  at = np.unique(np.concatenate((distance, np.arange(0, distance[-1], spacing))))
  return np.column_stack([np.interp(at, distance, path[:, axis]) for axis in (0, 1)]), at


class RouteIndex:
  """Which spot of a route is near a point, fast enough for thousands of work zones."""
  CELL = 100.0

  def __init__(self, route: np.ndarray):
    self.points, self.distance = densify(route, 20.0)
    self.origin = self.points[0]
    self.local = local_meters(self.points, self.origin)
    self.low, self.high = self.points.min(axis=0) - 0.01, self.points.max(axis=0) + 0.01  # about 1 km around the route
    self.cells: dict[tuple[int, int], list[int]] = {}
    for i, cell in enumerate(map(tuple, np.floor(self.local / self.CELL).astype(int).tolist())):
      self.cells.setdefault(cell, []).append(i)
    # the road's direction over a short stretch: neighboring points can be the same spot, which has none
    before, after = (np.column_stack([np.interp(self.distance + d, self.distance, self.local[:, axis]) for axis in (0, 1)]) for d in (-20.0, 20.0))
    step = after - before
    self.bearing = np.degrees(np.arctan2(step[:, 0], step[:, 1])) % 360

  @property
  def length(self) -> float:
    return float(self.distance[-1])

  def nearest(self, points: np.ndarray, reach: float = ROUTE_REACH) -> list[int]:
    """For each (longitude, latitude) point that is within reach of the route, the index of the closest spot."""
    found = []
    for x, y in local_meters(points, self.origin).tolist():
      cx, cy = math.floor(x / self.CELL), math.floor(y / self.CELL)
      near = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in self.cells.get((cx + dx, cy + dy), ())]
      if near:
        d = np.hypot(self.local[near, 0] - x, self.local[near, 1] - y)
        if d.min() <= reach:
          found.append(near[int(d.argmin())])
    return found

  def match(self, zone: WorkZone) -> tuple[float, float, int] | None:
    """(start, end, index) of a work zone on the route, or None when it is on another road or for the other direction."""
    if (zone.path.max(axis=0) < self.low).any() or (zone.path.min(axis=0) > self.high).any():
      return None  # most of a state's work zones are nowhere near
    path, at = densify(zone.path, 25.0)
    hits = self.nearest(path)
    if not hits:
      return None
    first, last = min(hits), max(hits)
    start, end = float(self.distance[first]), float(self.distance[last])
    if at[-1] > 100.0 and end - start < CROSSING_SPAN:
      return None
    if zone.direction is not None and abs((self.bearing[first] - zone.direction + 180) % 360 - 180) > 135:
      return None
    return start, end, first


def work_zone_items(zones: list[tuple[str, WorkZone]], index: RouteIndex) -> list[Item]:
  """(source, zone) pairs as notices along the route, entries about the same stretch of a road as one."""
  matched = []
  for source, zone in zones:
    if found := index.match(zone):
      matched.append((found, source, zone))
  matched.sort(key=lambda m: (m[0][0], not m[2].closure))
  items: list[Item] = []
  for (start, end, i), source, zone in matched:
    kind = "closure" if zone.closure else "roadwork"
    same = next((n for n, item in enumerate(items) if item.kind == kind and item.road == zone.road and start - (item.end or 0) <= SAME_WORK), None)
    if same is not None:
      old = items[same]
      items[same] = Item(old.kind, old.title, old.severe, old.source, old.id, old.along, max(old.end or 0, end), old.position, old.road)
      continue
    title = "Road Closed" if zone.closure else "Roadwork"
    items.append(Item(kind, title, zone.closure, source, f"wz:{zone.id}", start, end, (float(index.points[i, 0]), float(index.points[i, 1])), zone.road))
  return items


def in_polygon(point: tuple[float, float], rings: list) -> bool:
  """Whether a (longitude, latitude) point is inside a GeoJSON polygon: inside an odd number of its rings."""
  x, y = point
  inside = False
  for ring in rings:
    r = np.array([p[:2] for p in ring if valid_point(p)], dtype=np.float64)
    if len(r) < 3:
      continue
    x0, y0, x1, y1 = r[:, 0], r[:, 1], np.roll(r[:, 0], -1), np.roll(r[:, 1], -1)
    crosses = (y0 > y) != (y1 > y)
    at = x0[crosses] + (y - y0[crosses]) * (x1[crosses] - x0[crosses]) / (y1[crosses] - y0[crosses])
    inside ^= bool((at > x).sum() % 2)
  return inside


@dataclass(frozen=True)
class Place:
  position: tuple[float, float]  # (longitude, latitude)
  along: float | None            # meters along the route
  zones: frozenset[str] = frozenset()
  state: str = ""


def weather_items(data, places: list[Place], now: float) -> list[Item]:
  """The alerts that cover one of the places, each at the first one it covers."""
  found: dict[str, Item] = {}
  features = data.get("features") if isinstance(data, dict) else None
  for feature in features if isinstance(features, list) else []:
    try:
      p = feature["properties"]
      event = str(p.get("event") or "")[:60]
      severe = event in SEVERE_WEATHER
      if not (severe or event in LISTED_WEATHER or p.get("severity") in ("Extreme", "Severe")):
        continue
      if p.get("status") != "Actual" or p.get("messageType") == "Cancel":
        continue
      ends = timestamp(p.get("ends") or p.get("expires"))
      onset = timestamp(p.get("onset") or p.get("effective"))
      if (ends is not None and ends < now) or (onset is not None and onset > now + STARTS_WITHIN):
        continue
      geometry = feature.get("geometry") or {}
      polygons = [geometry["coordinates"]] if geometry.get("type") == "Polygon" else \
                 geometry.get("coordinates", []) if geometry.get("type") == "MultiPolygon" else []
      zones = set((p.get("geocode") or {}).get("UGC") or [])
      for place in places:
        covered = any(in_polygon(place.position, rings) for rings in polygons) if polygons else bool(zones & place.zones)
        if not covered:
          continue
        key = f"wx:{event}:{p.get('senderName') or ''}"[:100]
        old = found.get(key)
        if old is None or (place.along or 0) < (old.along or 0):
          found[key] = Item("weather", event, severe, "National Weather Service", key, place.along, position=place.position)
        break
    except (AttributeError, KeyError, TypeError, ValueError):
      continue
  return list(found.values())


def order(items: list[Item]) -> list[Item]:
  """The most important first: severe ones, then the nearest."""
  return sorted(items, key=lambda i: (not i.severe, i.along or 0.0, i.id))


class RoadInfo:
  def __init__(self, cache: Cache | None = None):
    self.cache = cache or Cache()
    self._feeds: dict[str, tuple[float, list[WorkZone]]] = {}  # parsed once per download: url -> (when fetched, zones)
    self.weather_known = self.roadwork_known = False  # whether the last lookup had anything to go on

  def place(self, position: tuple[float, float], along: float | None, ask: bool = True) -> Place:
    """The state and weather zones of a place, from its position rounded to about 1 km."""
    lon, lat = position
    url = f"{WEATHER}/points/{lat:.2f},{lon:.2f}"
    data = self.cache.json(url, ZONES_TTL, ZONES_MAX_AGE, 1 * MB) if ask else None
    try:
      p = data["properties"]
      zones = frozenset(str(p[k]).rsplit('/', 1)[-1] for k in ("forecastZone", "county", "fireWeatherZone") if p.get(k))
      return Place(position, along, zones, str(p["relativeLocation"]["properties"]["state"])[:2].upper())
    except (KeyError, TypeError):
      return Place(position, along)

  def places(self, index: RouteIndex | None, position: tuple[float, float] | None, progress: float) -> list[Place]:
    if index is None:
      return [self.place(position, None)] if position is not None else []
    at = list(np.arange(progress, index.length, SAMPLE_EVERY)[:MAX_SAMPLES - 1]) + [index.length]
    places, lookups = [], 0
    for along in at:
      spot = tuple(float(np.interp(along, index.distance, index.points[:, axis])) for axis in (0, 1))
      places.append(self.place(spot, float(along), ask=lookups < MAX_LOOKUPS))
      lookups += 1
    # alerts with an outline are compared with more places than are looked up: a flood warning can be a few kilometers across
    fine = np.arange(progress, min(index.length, progress + SAMPLE_EVERY * MAX_SAMPLES), 2000.0)
    for along in fine:
      spot = tuple(float(np.interp(along, index.distance, index.points[:, axis])) for axis in (0, 1))
      places.append(Place(spot, float(along)))
    return sorted(places, key=lambda p: p.along or 0.0)

  def feeds(self, states: set[str]) -> list[tuple[str, str]]:
    """(source, url) of the keyless work zone feeds of these states, from the federal register of them."""
    rows = self.cache.json(REGISTRY, REGISTRY_TTL, REGISTRY_MAX_AGE, 1 * MB)
    found: dict[str, list[tuple[str, str]]] = {}
    for row in rows if isinstance(rows, list) else []:
      try:
        url = row["url"]["url"] if isinstance(row["url"], dict) else str(row["url"])
        if str(row.get("needapikey")).lower() != "false" or str(row.get("active")).lower() != "true" or not url.startswith("https://"):
          continue
        for name in str(row["state"]).lower().split(","):
          state = STATES.get(name.strip().replace(" ", "~"))
          if state in states and len(found.setdefault(state, [])) < MAX_FEEDS_PER_STATE:
            found[state].append((str(row.get("issuingorganization") or "State road agency")[:60], url))
      except (KeyError, TypeError, AttributeError):
        continue
    return list(dict.fromkeys(feed for state in sorted(found) for feed in found[state]))

  def work_zones(self, states: set[str], now: float) -> list[tuple[str, WorkZone]]:
    zones: list[tuple[str, WorkZone]] = []
    wanted = self.feeds(states)
    self._feeds = {url: value for url, value in self._feeds.items() if url in {u for _, u in wanted}}
    self.roadwork_known = False
    for source, url in wanted:
      found = self.cache.get(url, FEED_TTL, FEED_MAX_AGE, 40 * MB)
      if found is None:
        continue
      body, fetched = found
      if self._feeds.get(url, (None,))[0] != fetched:
        try:
          self._feeds[url] = (fetched, parse_work_zones(json.loads(body), now))
        except ValueError:
          self._feeds[url] = (fetched, [])
      self.roadwork_known = True
      zones += [(source, zone) for zone in self._feeds[url][1]]
    return zones

  def lookup(self, index: RouteIndex | None, position: tuple[float, float] | None, progress: float = 0.0) -> list[Item]:
    """What is on the way: along the route from the progress on, or where the car is. Roadwork needs a route, to know which road and direction."""
    now = self.cache.clock()
    self.weather_known = self.roadwork_known = False
    places = self.places(index, position, progress)
    states = {p.state for p in places if p.state}
    if not states:
      return []
    alerts = self.cache.json(f"{WEATHER}/alerts/active?area={','.join(sorted(states))}", ALERTS_TTL, ALERTS_MAX_AGE, 8 * MB)
    self.weather_known = alerts is not None
    items = weather_items(alerts, places, now)
    if index is not None:
      items += [item for item in work_zone_items(self.work_zones(states, now), index) if (item.end or 0) >= progress]
    return order(items)

  def forecast(self, position: tuple[float, float], at: float) -> tuple[float, str] | None:
    """(degrees Fahrenheit, a few words) for the hour of a time at a place."""
    lon, lat = position
    point = self.cache.json(f"{WEATHER}/points/{lat:.2f},{lon:.2f}", ZONES_TTL, ZONES_MAX_AGE, 1 * MB)
    try:
      url = str(point["properties"]["forecastHourly"])
      if not url.startswith(f"{WEATHER}/"):
        return None
      data = self.cache.json(url, FORECAST_TTL, FORECAST_MAX_AGE, 2 * MB)
      for period in data["properties"]["periods"]:
        if timestamp(period["startTime"]) <= at < timestamp(period["endTime"]):
          degrees = float(period["temperature"])
          if period.get("temperatureUnit") == "C":
            degrees = degrees * 9 / 5 + 32
          return degrees, str(period.get("shortForecast") or "")[:60]
    except (KeyError, TypeError, ValueError):
      pass
    return None
