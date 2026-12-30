#!/usr/bin/env python3
import os
import time

import numpy as np

import openpilot.cereal.messaging as messaging
from msgq.visionipc import VisionIpcServer
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.helpers import latest_gps_source, traveled_since_fix
from openpilot.selfdrive.navigation.renderer import SIZE, MapRenderer
from openpilot.selfdrive.navigation.route import HEADING_HALF_WINDOW, RouteTracker
from openpilot.selfdrive.navigation.tile_sources import TileOnItsWay, failed_tiles, open_tiles

RETRY_SECONDS = 10
# WhiskersPilot: the map is drawn from the route, not from the GPS position. Farther from it than a wide road plus GPS
# error, the car has left the route, and that map would show the model a place it isn't in until navd reroutes.
MAX_ROUTE_DISTANCE = 40.0


class MapsD:
  def __init__(self, heading_half_window: float | None = None):
    self.renderer = None
    self.tracker = None
    self.route = np.empty((0, 2))
    self.prefetched = False
    self.retry_at = 0.0
    self.tile_source = ''
    env_w = os.getenv('MAPSD_HEADING_HALF_WINDOW')
    # WhiskersPilot: otherwise the window the loaded route model was trained with, which modeld reports
    self.follow_model, self.params, self.model_check_at = heading_half_window is None and not env_w, Params(), 0.0
    self.heading_half_window = float(env_w) if heading_half_window is None and env_w else (
      HEADING_HALF_WINDOW if heading_half_window is None else float(heading_half_window)
    )

  def update(self, sm) -> tuple[np.ndarray, int]:
    """The map frame for the latest messages: black with a zero timestamp without a usable map, never stale."""
    if sm.updated['navRoute']:
      route = np.array([(c.longitude, c.latitude) for c in sm['navRoute'].coordinates], dtype=np.float64).reshape((-1, 2))
      if not np.array_equal(route, self.route):
        self.route = route
        self.tracker = RouteTracker(route, self.heading_half_window) if len(route) >= 2 else None  # progress along the route starts over
        self.prefetched = False
    now = time.monotonic()
    if self.follow_model and now >= self.model_check_at:
      self.model_check_at = now + 1.0
      self._follow_model()
    source = latest_gps_source(sm)
    try:
      if self.tracker is not None and now >= self.retry_at:
        if self.renderer is None:
          archive, self.tile_source = open_tiles(wait=False, driving=True)  # WhiskersPilot: local / http / Mapbox tiles
          self.renderer = MapRenderer(archive)
          cloudlog.warning(f'mapsd: map tiles from {self.tile_source}')
        if not self.prefetched:
          # TODO: fetch the tiles more intelligently on demand
          # Every tile the route can show is fetched up front, so each render below is a cache hit.
          self.renderer.prefetch(self.route)
          self.prefetched = True
        if source is not None:
          gps = sm[source]
          if self.tracker.distance_from(gps.longitude, gps.latitude) > MAX_ROUTE_DISTANCE:
            return np.zeros((SIZE, SIZE), dtype=np.uint8), 0
          # As in training, the map is centered on the route and headed along it, not at the GPS fix.
          progress = self.tracker.project(gps.longitude, gps.latitude) + traveled_since_fix(sm, source)
          image, valid = self.renderer.render(*self.tracker.pose(progress), self.route)
          if valid:
            return image, sm.logMonoTime[source]
          if failed_tiles(self.renderer.archive):  # WhiskersPilot: past the edge of the offline map, without a connection. Try again later
            raise OSError("no map tiles here")
    except TileOnItsWay:  # WhiskersPilot
      pass
    except Exception:  # a failed fetch, or a corrupt cached tile
      cloudlog.exception('mapsd.render_failed')
      self.close()  # a changed archive needs a fresh reader
      self.retry_at = now + RETRY_SECONDS
    return np.zeros((SIZE, SIZE), dtype=np.uint8), 0

  def _follow_model(self):
    status = self.params.get("WhiskersModelStatus")
    window = status.get("heading_window") if isinstance(status, dict) else None
    self.heading_half_window = float(window) if isinstance(window, (int, float)) and window > 0 else HEADING_HALF_WINDOW
    if self.tracker is not None:
      self.tracker.heading_half_window = self.heading_half_window

  def close(self):
    if self.renderer is not None:
      self.renderer.archive.close()
    self.renderer = None
    self.prefetched = False


def main():
  rk = Ratekeeper(20.0)
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal', 'navRoute'])
  server = VisionIpcServer('mapsd')
  server.create_buffers_with_sizes(VisionStreamType.VISION_STREAM_MAP, 4, SIZE, SIZE, SIZE * SIZE, SIZE, SIZE * SIZE)
  server.start_listener()
  mapsd = MapsD()
  try:
    while True:
      sm.update(0)
      image, timestamp = mapsd.update(sm)
      server.send(VisionStreamType.VISION_STREAM_MAP, image.tobytes(), rk.frame, timestamp, time.monotonic_ns())
      rk.keep_time()
  finally:
    mapsd.close()


if __name__ == '__main__':
  main()
