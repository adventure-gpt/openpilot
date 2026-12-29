#!/usr/bin/env python3
"""Whether the road the car is on goes one way, from the map, with or without a route (WhiskersPilot).

The driving model sees lanes, but not which way they go: on a two-way road the lane to the left is for oncoming traffic. Lane
changes to the left on the turn signal alone therefore need this. It says yes only when it is sure: a wrong yes is dangerous, a
wrong no costs a nudge of the wheel.
"""
from __future__ import annotations

import math
import time
from functools import lru_cache

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.helpers import latest_gps_source, traveled_since_fix
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.renderer import EARTH_CIRCUMFERENCE, ZOOM, mercator
from openpilot.selfdrive.navigation.tile_sources import open_tiles
from openpilot.selfdrive.navigation.vector_tile import decode_roads

RATE = 5.0
RETRY_SECONDS = 30.0
ONE_WAY_ZOOM = 14           # coarser tiles don't say which roads go one way
MIN_SPEED = 5.0             # m/s; slower, the GPS course is not a heading
MAX_POSITION_ERROR = 10.0   # meters
TYPICAL_POSITION_ERROR = 5.0  # for a receiver that doesn't say
MAX_COURSE_ERROR = 15.0     # degrees
ALIGNED = math.cos(math.radians(30.0))
ON_ROAD = 20.0              # meters from the middle of a road to a car on it, with GPS error: half a wide highway
LOOK_AHEAD_SECONDS = 4.0    # the road has to stay one-way for about the length of a lane change
SAMPLE_SPACING = 20.0       # meters
CLEAR_OF_TWO_WAY = (10.0, 3.0, 15.0)  # meters, times the position error, at least: closer to a two-way road, the car may be on it
IGNORED = ('service', 'track', 'path', 'footway', 'cycleway', 'pedestrian', 'steps', 'bridleway', 'corridor')  # not driven at speed


class RoadMap:
  def __init__(self, archive: PMTiles):
    self.archive = archive
    self.zoom = min(max(ZOOM, archive.min_zoom), archive.max_zoom)
    if self.zoom < ONE_WAY_ZOOM:
      archive.close()
      raise ValueError(f"a map with zoom {self.zoom} does not say which roads go one way")
    self.roads = lru_cache(maxsize=16)(self._load)

  def _load(self, x: int, y: int) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Road segments of a tile: starts and ends in mercator, and whether each goes one way, from start to end."""
    tile = self.archive.get(self.zoom, x, y)
    if tile is None:
      return None
    starts, ends, one_way = [np.empty((0, 2))], [np.empty((0, 2))], [np.empty(0, bool)]
    for road in decode_roads(tile):
      if road.detail in IGNORED:
        continue
      points = (road.points + np.array([x, y])) / (1 << self.zoom)
      starts.append(points[:-1])
      ends.append(points[1:])
      one_way.append(np.full(len(points) - 1, road.oneway))
    return np.concatenate(starts), np.concatenate(ends), np.concatenate(one_way)

  def one_way(self, longitude: float, latitude: float, bearing: float, ahead: float, position_error: float = TYPICAL_POSITION_ERROR) -> bool:
    """Whether every road the car can be on here, and for `ahead` meters, goes one way: the car's."""
    base, factor, least = CLEAR_OF_TWO_WAY
    clear = max(base + factor * position_error, least)
    origin = mercator(np.array([[longitude, latitude]]))[0]
    meters = EARTH_CIRCUMFERENCE * math.cos(math.radians(latitude))
    heading = np.array([math.sin(math.radians(bearing)), -math.cos(math.radians(bearing))])  # y is down in mercator
    samples = np.arange(0.0, max(ahead, 0.0) + SAMPLE_SPACING, SAMPLE_SPACING)[:, None] * heading

    count, margin = 1 << self.zoom, max(ON_ROAD, clear)
    low = np.floor((origin + (samples.min(axis=0) - margin) / meters) * count).astype(int)
    high = np.floor((origin + (samples.max(axis=0) + margin) / meters) * count).astype(int)
    loaded = [self.roads(x % count, y) for y in range(low[1], high[1] + 1) for x in range(low[0], high[0] + 1)]
    tiles = [t for t in loaded if t is not None]
    if not tiles or len(tiles) != len(loaded):
      return False  # the edge of the map: what is missing may be a two-way road
    starts, ends, one_way = (np.concatenate(column) for column in zip(*tiles, strict=True))
    starts, ends = (starts - origin) * meters, (ends - origin) * meters
    along = ends - starts
    length = np.linalg.norm(along, axis=1)
    cosine = along @ heading / np.maximum(length, 1e-6)
    same_direction = (np.abs(cosine) > ALIGNED) & (length > 0.0)
    starts, along, length, cosine, one_way = (v[same_direction] for v in (starts, along, length, cosine, one_way))
    if not len(starts):
      return False

    # distance of every sample to every segment
    t = np.clip(((samples[:, None] - starts) * along).sum(axis=2) / length ** 2, 0.0, 1.0)
    distance = np.linalg.norm(starts + t[..., None] * along - samples[:, None], axis=2)
    if (distance[:, ~one_way] < clear).any():
      return False
    nearest = int(distance[0].argmin())
    return bool(distance[0, nearest] < ON_ROAD and one_way[nearest] and cosine[nearest] > 0.0)

  def close(self) -> None:
    self.archive.close()


class RoadD:
  def __init__(self):
    self.map: RoadMap | None = None
    self.retry_at = 0.0

  def update(self, sm) -> bool | None:
    """Whether the road goes one way, or None when there is no telling."""
    source = latest_gps_source(sm)
    now = time.monotonic()
    if source is None or now < self.retry_at:
      return None
    gps = sm[source]
    if gps.speed < MIN_SPEED or gps.horizontalAccuracy > MAX_POSITION_ERROR or gps.bearingAccuracyDeg > MAX_COURSE_ERROR:
      return None
    try:
      if self.map is None:
        # OpenStreetMap only: a lane change to the left without a nudge rests on this, and how Mapbox marks one-way roads hasn't been checked for it
        archive, name = open_tiles(osm_only=True)
        self.map = RoadMap(archive)
        cloudlog.warning(f"roadd: map tiles from {name}")
      ahead = traveled_since_fix(sm, source) + LOOK_AHEAD_SECONDS * gps.speed
      return self.map.one_way(gps.longitude, gps.latitude, gps.bearingDeg, ahead, gps.horizontalAccuracy or TYPICAL_POSITION_ERROR)
    except Exception as e:  # no map, a failed fetch, or a corrupt tile
      if isinstance(e, OSError):
        cloudlog.warning(f"roadd: {e}")
      else:
        cloudlog.exception("roadd.failed")
      if self.map is not None:
        self.map.close()
      self.map, self.retry_at = None, now + RETRY_SECONDS
      return None


def main():
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal'])
  pm = messaging.PubMaster(['whiskersRoad'])
  roadd, rk = RoadD(), Ratekeeper(RATE)
  while True:
    sm.update(0)
    one_way = roadd.update(sm)
    msg = messaging.new_message('whiskersRoad', valid=one_way is not None)
    msg.whiskersRoad.oneWay = bool(one_way)
    pm.send('whiskersRoad', msg)
    rk.keep_time()


if __name__ == "__main__":
  main()
