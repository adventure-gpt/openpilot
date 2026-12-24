#!/usr/bin/env python3
"""Looks up roadwork and weather on the way (WhiskersPilot). Sends whiskersRoadConditions.

It only runs while driving with navigation and the Roadwork and Weather setting on. Requests and matching happen on a second thread, see
roadinfo.py; this loop follows the car along the route and says how far away each thing is.
"""
from __future__ import annotations

import threading
import time

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.navigation.route import RouteTracker, local_meters
from openpilot.whiskers.roadinfo import MAX_NOTICES, Item, RoadInfo, RouteIndex

PUBLISH_EVERY = 10.0   # seconds, as services.py says
LOOKUP_EVERY = 30.0    # how often the worker looks again; what it may ask for is limited by the cache
OFF_ROUTE = 150.0      # meters from the route beyond which nothing is said about what is along it


class RoadInfoDaemon:
  def __init__(self, info: RoadInfo | None = None):
    self.info = info or RoadInfo()
    self.route = np.empty((0, 2))
    self.tracker: RouteTracker | None = None
    self.position: tuple[float, float] | None = None
    self.progress = 0.0
    self.on_route = False
    self.result: tuple[int, list[Item]] = (0, [])  # (the route it is about, what was found)
    self.generation = 0
    self.index: tuple[int, RouteIndex | None] = (0, None)  # the worker's, made once for each route
    self.wake = threading.Event()

  def update(self, sm) -> None:
    if sm.updated['navRoute']:
      route = np.array([(c.longitude, c.latitude) for c in sm['navRoute'].coordinates], dtype=np.float64).reshape((-1, 2))
      if not np.array_equal(route, self.route):  # navd sends it again every few seconds
        self.route, self.tracker = route, RouteTracker(route) if len(route) >= 2 else None
        self.progress, self.on_route = 0.0, False
        self.generation += 1
        self.wake.set()
    source = latest_gps_source(sm)
    if source is None:
      return
    first = self.position is None
    self.position = (sm[source].longitude, sm[source].latitude)
    if self.tracker is not None:
      self.on_route = self.tracker.distance_from(*self.position) < OFF_ROUTE
      if self.on_route:
        self.progress = float(self.tracker.project(*self.position))
        lon, lat, _ = self.tracker.pose(self.progress)
        if np.hypot(*local_meters([lon, lat], self.position)) > OFF_ROUTE:  # it only looks a little ahead: GPS was gone for a while
          self.tracker.progress = -np.inf
          self.progress = float(self.tracker.project(*self.position))
    if first:
      self.wake.set()

  def look(self) -> None:
    """One round of the worker."""
    generation, route, position, progress = self.generation, self.route, self.position, self.progress
    if self.index[0] != generation:
      self.index = (generation, RouteIndex(route) if len(route) >= 2 else None)
    index = self.index[1]
    if position is None and index is None:
      return
    self.result = (generation, self.info.lookup(index, position, progress))

  def message(self):
    msg = messaging.new_message('whiskersRoadConditions', valid=self.position is not None)
    generation, items = self.result
    notices = []
    for item in items if generation == self.generation else []:
      distance = -1.0
      if item.along is None:
        distance = 0.0
      elif self.on_route:
        if (item.end if item.end is not None else item.along) < self.progress and item.kind != "weather":
          continue  # passed
        distance = max(item.along - self.progress, 0.0)
      elif item.kind != "weather":
        continue  # off the route, nothing along it is known to be ahead
      title = f"{item.title} on {item.road}" if item.road else item.title
      notices.append({'kind': item.kind, 'distance': distance, 'title': title[:80], 'severe': item.severe, 'source': item.source, 'id': item.id})
    msg.whiskersRoadConditions.notices = notices[:MAX_NOTICES]
    return msg

  def work(self) -> None:
    while True:
      self.wake.wait(LOOKUP_EVERY)
      self.wake.clear()
      try:
        self.look()
      except Exception:
        cloudlog.exception("roadinfod: lookup failed")
        self.result = (self.generation, [])


def main():
  daemon = RoadInfoDaemon()
  sm = messaging.SubMaster(['navRoute', 'gpsLocation', 'gpsLocationExternal'])
  pm = messaging.PubMaster(['whiskersRoadConditions'])
  threading.Thread(target=daemon.work, daemon=True).start()
  published = 0.0
  while True:
    sm.update(1000)
    daemon.update(sm)
    if time.monotonic() - published >= PUBLISH_EVERY:
      published = time.monotonic()
      pm.send('whiskersRoadConditions', daemon.message())


if __name__ == "__main__":
  main()
