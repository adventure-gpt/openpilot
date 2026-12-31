"""Stop signs that the car learns by itself (WhiskersPilot).

The map only guesses many of them: "expected", where a small road meets a bigger one. Two out of three of those really have a sign. Where the car came
to a full stop at such a place, with nobody ahead, it had a reason; after the second time it counts as a stop sign for us. Nothing is learned anywhere
else: a stop in the middle of a road, to turn left or in a parking lot says nothing about signs. And where the road camera sees a traffic light (Look for
Signs and Lights), nothing is learned, and what was learned is forgotten.

The reason may have been a red light that no map has, and then the car brakes at a green one. So one time without a stop outweighs several with one
(PER_PASS). The gas pedal while the car brakes for the place is such a time, however slow the car already was. And that the car stopped by itself where it
had learned to stop says nothing: a mistake would confirm itself.

mapinfod asks and tells. The places stay in one file on this device and go nowhere.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation import road_ahead
from openpilot.whiskers.seen_lights import SeenLights

FILE = "known_stops.json"
NEAR = 20.0             # m between what is remembered and what the map shows
SAME_WAY = 45.0         # degrees
AT_LINE = (-12.0, 25.0)  # m to the map's line: a stop in here is a stop at it
STOPPED, ROLLED = 0.7, 4.0  # m/s. Slower than the first is a stop, faster than the second is none, and between them nobody knows
CAR_AHEAD = 15.0        # m: standing behind this is that car's stop
CERTAIN = 2             # stops after which it is a stop sign, as long as there were...
PER_PASS = 4            # ...this many for each time without
COUNTED = 10            # of either. Then both are halved: old times fade, and a few passes in years don't make a real sign uncertain for good
MOST = 2000             # places. The oldest go first
LIGHT_WITHIN = 80.0     # m, nearer than this the camera knows well enough which crossing a light is at


@dataclass
class Place:
  latitude: float
  longitude: float
  heading: float         # degrees, of the car
  stops: int = 0
  passes: int = 0
  last: int = 0          # unix time

  @property
  def certain(self) -> bool:
    return self.stops >= CERTAIN and self.likely

  @property
  def likely(self) -> bool:
    return self.stops >= max(PER_PASS * self.passes, 1)


@dataclass
class Visit:
  """The car on its way over one of the map's guesses"""
  latitude: float
  longitude: float
  heading: float
  slowest: float = math.inf
  behind: bool = False
  ours: bool = False     # it came to a stop while WhiskersPilot had the speed
  gas: bool = False      # the driver pressed the gas while WhiskersPilot slowed down, before the car stood
  gone: int = 0          # looks since it was last ahead


def meters(latitude: float, longitude: float, to_latitude: float, to_longitude: float) -> float:
  return math.hypot((to_longitude - longitude) * math.cos(math.radians(latitude)), to_latitude - latitude) * md.METERS_PER_DEGREE


class KnownStops:
  def __init__(self, path: Path | None):
    self.path = path
    self.places: list[Place] = []
    self.visit: Visit | None = None
    self.ours = False  # WhiskersPilot has the speed, or had it until the driver pressed the gas
    self.lights: list[tuple[float, float]] = []  # (latitude, longitude) of crossings where the camera saw one on this drive
    try:
      if path is not None and path.exists():
        self.places = [Place(**entry) for entry in json.loads(path.read_text())]
    except Exception:
      cloudlog.exception("known_stops: unreadable, starting over")

  def find(self, latitude: float, longitude: float, heading: float) -> Place | None:
    near = [(meters(latitude, longitude, p.latitude, p.longitude), i) for i, p in enumerate(self.places)
            if abs(p.latitude - latitude) < 0.001 and abs(road_ahead.turn_between(p.heading, heading)) < SAME_WAY]
    distance, i = min(near, default=(math.inf, -1))
    return self.places[i] if distance <= NEAR else None

  def tell(self, stops: list[road_ahead.Stop], line: tuple[np.ndarray, np.ndarray] | None, lights: SeenLights | None = None) -> list[road_ahead.Stop]:
    """The stops ahead, with those of the map's guesses that are known made certain. line: the way ahead as (longitude, latitude) points and how far
    from the car each is. lights: that the camera sees now. A place with one is forgotten once it is passed: until then approach.py goes by its color."""
    if line is None or len(line[0]) < 2:
      return stops
    out, at_line = [], False
    for stop in stops:
      # behind a ramp's fork the line ends, and nobody knows the place yet
      if stop.kind == md.STOP and stop.basis == md.GUESSED and stop.distance <= line[1][-1] + 1.0:
        latitude, longitude, heading = where(line, stop.distance)
        place = self.find(latitude, longitude, heading)
        if place is not None and place.likely:
          stop = replace(stop, basis=md.LEARNED, faces_us=place.certain)
        if lights is not None and stop.distance < LIGHT_WITHIN and lights.light(stop.distance) and not self._lit(latitude, longitude):
          self.lights = [*self.lights[-19:], (latitude, longitude)]
        if AT_LINE[0] <= stop.distance <= AT_LINE[1] and not at_line:
          at_line = True
          if self.visit is None or meters(latitude, longitude, self.visit.latitude, self.visit.longitude) > NEAR:
            self._finish()
            self.visit = Visit(latitude, longitude, heading)
          self.visit.gone = 0
      out.append(stop)
    if self.visit is not None and not at_line:
      self.visit.gone += 1
      if self.visit.gone >= 2:
        self._finish()
    return out

  def drive(self, speed: float, car_ahead: float | None, gas: bool = False, active: bool = False, enabled: bool = False) -> None:
    """Often: the car's speed, m to a car ahead, the gas pedal, and whether WhiskersPilot has the speed (longActive, which the pedal ends) and is on"""
    self.ours = active or (self.ours and enabled)
    visit = self.visit
    if visit is None or visit.gone:
      return
    if visit.slowest >= STOPPED:
      if speed < STOPPED:
        visit.ours = self.ours
      elif gas and self.ours:
        visit.gas = True
    if speed < visit.slowest:
      visit.slowest, visit.behind = speed, car_ahead is not None and car_ahead < CAR_AHEAD

  def _lit(self, latitude: float, longitude: float) -> bool:
    return any(meters(latitude, longitude, *light) <= NEAR for light in self.lights)

  def _finish(self) -> None:
    visit, self.visit = self.visit, None
    if visit is None:
      return
    place = self.find(visit.latitude, visit.longitude, visit.heading)
    if self._lit(visit.latitude, visit.longitude):
      if place is not None:
        self.places.remove(place)
        self._save()
      return
    stopped, learned = visit.slowest < STOPPED, place is not None and place.certain
    if visit.behind or not math.isfinite(visit.slowest) or (stopped and learned and visit.ours):
      return
    if STOPPED <= visit.slowest <= ROLLED and not (learned and visit.gas):
      return
    if place is None:
      if not stopped:
        return
      place = Place(round(visit.latitude, 6), round(visit.longitude, 6), round(visit.heading, 1))
      self.places.append(place)
    place.stops, place.passes, place.last = place.stops + stopped, place.passes + (not stopped), int(datetime.now().timestamp())
    if max(place.stops, place.passes) > COUNTED:
      place.stops, place.passes = place.stops // 2, (place.passes + 1) // 2
    self.places = sorted(self.places, key=lambda p: p.last)[-MOST:]
    self._save()

  def _save(self) -> None:
    if self.path is None:
      return
    try:
      self.path.parent.mkdir(parents=True, exist_ok=True)
      new = self.path.with_suffix(".new")
      new.write_text(json.dumps([asdict(p) for p in self.places]))
      new.replace(self.path)
    except OSError:
      cloudlog.exception("known_stops: not saved")


def where(line: tuple[np.ndarray, np.ndarray], distance: float) -> tuple[float, float, float]:
  """(latitude, longitude, heading) on the way ahead, this many m from the car"""
  points, distances = line
  def at(d: float) -> tuple[float, float]:
    return float(np.interp(d, distances, points[:, 0])), float(np.interp(d, distances, points[:, 1]))
  longitude, latitude = at(distance)
  (x0, y0), (x1, y1) = at(distance - 15.0), at(distance)
  heading = math.degrees(math.atan2((x1 - x0) * math.cos(math.radians(latitude)), y1 - y0)) % 360.0
  return latitude, longitude, heading
