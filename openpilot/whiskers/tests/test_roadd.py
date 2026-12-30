"""The map's word that a road goes one way, which lets the car move left by itself: it must never say so of a two-way road."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.roadd import MAX_POSITION_ERROR, RETRY_SECONDS, RoadD, RoadMap
from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE
from openpilot.selfdrive.navigation.tile_sources import LocalTiles
from openpilot.tools.whiskers.small_map import write_map

HOME = np.array([-95.0, 40.0])
MOTORWAY = {"kind": "highway", "kind_detail": "motorway", "oneway": "yes"}
TWO_WAY = {"kind": "major_road", "kind_detail": "secondary"}


def at(east: float, north: float) -> np.ndarray:
  return HOME + np.array([east, north]) / (METERS_PER_DEGREE * np.array([np.cos(np.radians(HOME[1])), 1.0]))


def line(*points) -> np.ndarray:
  return np.array([at(*p) for p in points])


class TestRoad(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.path = Path(folder.name) / "map.pmtiles"

  def road_map(self, *roads, **kwargs) -> RoadMap:
    write_map(self.path, list(roads), **kwargs)
    road_map = RoadMap(PMTiles(LocalTiles(self.path)))
    self.addCleanup(road_map.close)
    return road_map

  def ask(self, road_map: RoadMap, east=0.0, north=0.0, bearing=0.0, ahead=100.0, error=3.0) -> bool:
    return road_map.one_way(*at(east, north), bearing, ahead, error)

  def test_which_roads(self):
    north = line((0, -800), (0, 800))
    for properties, expected in ((MOTORWAY, True), (TWO_WAY, False), (TWO_WAY | {"oneway": "no"}, False), (TWO_WAY | {"oneway": "yes"}, True)):
      road_map = self.road_map((north, properties))
      assert self.ask(road_map) == expected, properties
      assert not self.ask(road_map, bearing=180.0), "nobody drives a one-way road backwards: the car is somewhere else"
      assert not self.ask(road_map, bearing=90.0), "crossing it"
      assert not self.ask(road_map, east=60.0), "not on it"

  def test_divided_highway(self):
    road_map = self.road_map((line((0, -800), (0, 800)), MOTORWAY), (line((-18, 800), (-18, -800)), MOTORWAY))
    assert self.ask(road_map) and self.ask(road_map, east=-18.0, bearing=180.0)

  def test_two_way_road_beside_it(self):
    for distance, error, expected in ((40, 3.0, True), (22, 2.0, True), (22, 6.0, False), (12, 1.0, False)):
      road_map = self.road_map((line((0, -800), (0, 800)), MOTORWAY), (line((distance, -800), (distance, 800)), TWO_WAY))
      assert self.ask(road_map, error=error) == expected, (distance, error)
      for offset in (-4.0, 0.0, 4.0):
        assert not self.ask(road_map, east=distance + offset, error=error), "on the two-way road"
    # one that only crosses, and a driveway, don't matter
    road_map = self.road_map((line((0, -800), (0, 800)), MOTORWAY), (line((-300, 30), (300, 30)), TWO_WAY),
                             (line((12, -800), (12, 800)), {"kind": "other", "kind_detail": "service"}))
    assert self.ask(road_map)

  def test_where_the_divided_road_ends(self):
    road_map = self.road_map((line((0, -800), (0, 0)), TWO_WAY | {"oneway": "yes"}), (line((0, 0), (0, 800)), TWO_WAY))
    assert self.ask(road_map, north=-300.0) and not self.ask(road_map, north=-90.0) and not self.ask(road_map, north=50.0)

  def test_edge_of_the_map(self):
    road_map = self.road_map((line((0, 0), (0, 100)), MOTORWAY), border=0)
    assert not self.ask(road_map, ahead=3000.0)
    assert not road_map.one_way(0.0, 0.0, 0.0, 100.0)

  def test_coarse_map_is_refused(self):
    with self.assertRaises(ValueError):
      self.road_map((line((0, -800), (0, 800)), MOTORWAY), zoom=13)

  def test_random_positions_on_two_way_roads(self):
    """Beside a highway, with GPS errors as large as the receiver admits to."""
    rng = np.random.default_rng(0)
    highway = sum(self.ask(self.road_map((line((0, -800), (0, 800)), MOTORWAY)), *rng.normal(0, 4, 2), rng.normal(0, 3), error=4.0) for _ in range(20))
    assert highway >= 18
    for distance in (15, 20, 30, 45):
      road_map = self.road_map((line((0, -800), (0, 800)), MOTORWAY), (line((distance, -800), (distance, 800)), TWO_WAY))
      for error in (1.0, 3.0, 6.0, MAX_POSITION_ERROR):
        for _ in range(300):
          east, north = np.clip(rng.normal(0, error, 2), -3 * error, 3 * error)
          assert not self.ask(road_map, east=distance + east, north=north, bearing=rng.normal(0, 3), error=error), (distance, error, east)


class TestDaemon(unittest.TestCase):
  def sub_master(self, **changes):
    fix = {"hasFix": True, "longitude": HOME[0], "latitude": HOME[1], "bearingDeg": 0.0, "speed": 30.0, "horizontalAccuracy": 2.0,
           "bearingAccuracyDeg": 1.0} | changes
    names = ("gpsLocation", "gpsLocationExternal")
    return type("SM", (), {"valid": dict.fromkeys(names, True), "logMonoTime": dict.fromkeys(names, time.monotonic_ns()),
                           "recv_time": dict.fromkeys(names, time.monotonic()), "__getitem__": lambda self, name: SimpleNamespace(**fix)})()

  def test_needs_a_good_fix_and_a_map(self):
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / "map.pmtiles"
      write_map(path, [(line((0, -800), (0, 800)), MOTORWAY)])
      with patch("openpilot.selfdrive.navigation.roadd.open_tiles", side_effect=lambda osm_only: (PMTiles(LocalTiles(path)), "test")):
        roadd = RoadD()
        assert roadd.update(self.sub_master()) is True
        assert roadd.update(self.sub_master(horizontalAccuracy=0.0)) is True  # a receiver that doesn't say
        assert roadd.update(self.sub_master(bearingDeg=180.0)) is False
        for bad in ({"hasFix": False}, {"speed": 2.0}, {"horizontalAccuracy": 30.0}, {"bearingAccuracyDeg": 40.0}):
          assert roadd.update(self.sub_master(**bad)) is None, bad
        roadd.map.close()
    with patch("openpilot.selfdrive.navigation.roadd.open_tiles", side_effect=OSError("no map")) as open_tiles:
      roadd = RoadD()
      for _ in range(5):
        assert roadd.update(self.sub_master()) is None
      assert open_tiles.call_count == 1 and roadd.retry_at > time.monotonic() + RETRY_SECONDS - 5


if __name__ == "__main__":
  unittest.main()
