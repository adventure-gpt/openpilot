"""Road details from the map: which stop faces the car, the limit for its direction, and never anything from a road it isn't on."""
import math
import tempfile
import time
import tracemalloc
import unittest
from unittest import mock
from pathlib import Path

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation import road_ahead
from openpilot.selfdrive.navigation.helpers import FIX_AGE
from openpilot.selfdrive.navigation.mapinfod import MAX_POSITION_ERROR, ON_RAMP, MapInfo, message
from openpilot.tools.whiskers import map_details as builder

HOME = np.array([-95.0, 40.0])
MPH = 0.44704


def at(east: float, north: float) -> tuple[float, float]:
  return tuple((HOME + np.array([east, north]) / (md.METERS_PER_DEGREE * np.array([np.cos(np.radians(HOME[1])), 1.0]))).tolist())


class Town:
  """A few roads, as OpenStreetMap has them: nodes at places, ways through nodes."""

  def __init__(self):
    self.nodes: dict[tuple[float, float], int] = {}
    self.tags: dict[int, dict] = {}
    self.ways: list[tuple[list[int], dict]] = []
    self.signs: list[tuple[float, float, float | None, int]] = []  # of a published list

  def node(self, east: float, north: float, **tags) -> int:
    ident = self.nodes.setdefault((round(east, 2), round(north, 2)), len(self.nodes) + 1)
    if tags:
      self.tags[ident] = tags
    return ident

  def road(self, *places, highway: str = "residential", **tags):
    tags = {k.replace("__", ":"): v for k, v in tags.items()}
    self.ways.append(([self.node(*p) for p in places], {"highway": highway, **tags}))

  def write(self, path: Path) -> Path:
    build = builder.Builder()
    build.signs = [builder.Sign(*reversed(at(east, north)), heading, kind) for east, north, heading, kind in self.signs]
    places = {ident: at(*place) for place, ident in self.nodes.items()}
    for ident, tags in self.tags.items():
      build.add(("node", ident, places[ident][1], places[ident][0], tags))
    for refs, tags in self.ways:
      build.add(("way", refs, [places[r] for r in refs], tags))
    build.write(path)
    return path


class Car:
  """mapinfod with the messages it gets, built as the device builds them."""

  def __init__(self, folder: Path):
    self.mapinfo = MapInfo(folder)
    self.sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal', 'navRoute'])

  def drive(self, east: float, north: float, bearing: float = 0.0, speed: float = 15.0, accuracy: float = 3.0, fix: bool = True,
            age: float = 0.0, route: list | None = None):
    """The car is there now. Its receiver says where it was a moment ago."""
    now = time.monotonic()
    late = speed * FIX_AGE['gpsLocation']
    east, north = east - late * math.sin(math.radians(bearing)), north - late * math.cos(math.radians(bearing))
    gps = messaging.new_message('gpsLocation', valid=True)
    gps.gpsLocation.longitude, gps.gpsLocation.latitude = at(east, north)
    gps.gpsLocation.bearingDeg, gps.gpsLocation.speed, gps.gpsLocation.hasFix = bearing % 360, speed, fix
    gps.gpsLocation.horizontalAccuracy, gps.gpsLocation.bearingAccuracyDeg = accuracy, 2.0
    messages = [gps.as_reader()]
    if route is not None:
      nav = messaging.new_message('navRoute', valid=True)
      nav.navRoute.coordinates = [{'longitude': lon, 'latitude': lat} for lon, lat in (at(*p) for p in route)]
      messages.append(nav.as_reader())
    self.sm.update_msgs(now - age, messages)
    with mock.patch.object(time, "monotonic", return_value=now):  # or the car drives on while a busy computer is slow
      return self.mapinfo.update(self.sm)


class MapTestCase(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)

  def car(self, town: Town | None = None) -> Car:
    if town is not None:
      town.write(self.folder / ("test" + md.SUFFIX))
    car = Car(self.folder)
    self.addCleanup(car.mapinfo.close)
    return car

  def stops(self, ahead) -> list[tuple[str, int, bool]]:
    """What somebody has seen there."""
    return [(md.KINDS[s.kind], round(s.distance), s.faces_us) for s in ahead.stops if s.basis != md.GUESSED]

  def expected(self, ahead) -> list[tuple[str, int, bool]]:
    assert not any(s.faces_us for s in ahead.stops if s.basis == md.GUESSED), "nobody has seen it"
    return [(md.KINDS[s.kind], round(s.distance), s.road_ends) for s in ahead.stops if s.basis == md.GUESSED]


def crossroads(**stop) -> Town:
  """Main Street north, Oak Avenue across it at 400 m, both going on. A node 10 m before the crossing from the south, with these tags."""
  town = Town()
  south = (0, 390)
  town.road((0, 0), south, (0, 400), (0, 800), name="Main Street")
  town.road((-200, 400), (0, 400), (200, 400), name="Oak Avenue")
  if stop:
    town.node(*south, **stop)
  return town


class TestStops(MapTestCase):
  def test_a_stop_faces_the_way_its_place_says(self):
    car = self.car(crossroads(highway="stop"))
    ahead = car.drive(0, 90, speed=0.0)  # no heading yet
    assert ahead is None, "standing, with no course to go by"
    ahead = car.drive(0, 100, speed=10.0)
    (kind, distance, faces), = self.stops(ahead)
    assert (kind, faces) == ("stopSign", True) and abs(distance - 290) <= 2, self.stops(ahead)
    assert self.stops(car.drive(0, 600, bearing=180, speed=10.0)) == [], "it is for the other direction"

  def test_the_tag_wins(self):
    car = self.car(crossroads(highway="stop", direction="backward"))
    assert self.stops(car.drive(0, 100)) == []
    assert [s[0] for s in self.stops(car.drive(0, 700, bearing=180))] == ["stopSign"]

  def test_passed(self):
    car = self.car(crossroads(highway="stop"))
    (_, distance, _), = self.stops(car.drive(0, 398, speed=5.0))
    assert -10 <= distance < 0, distance

  def test_standing_at_it_keeps_the_heading(self):
    car = self.car(crossroads(highway="traffic_signals"))
    car.drive(0, 200)
    (kind, distance, faces), = self.stops(car.drive(0, 385, speed=0.0, bearing=133.0))
    assert kind == "signal" and faces and 0 <= distance <= 8

  def test_on_the_intersection_itself(self):
    for junction, main, side in (({"highway": "traffic_signals"}, True, True), ({"highway": "stop", "stop": "all"}, True, True),
                                 ({"highway": "stop"}, False, False)):
      town = crossroads()
      town.node(0, 400, **junction)
      car = self.car(town)
      line = 10 if junction["highway"] == "traffic_signals" else 7
      for ahead, middle, expected in ((car.drive(0, 200), 200, main), (car.drive(-100, 400, bearing=90), 100, side)):
        stop, = ahead.stops
        assert stop.faces_us == expected and abs(stop.distance - (middle - line)) <= 1, (junction, stop)
      car.mapinfo.close()

  def test_stop_for_the_side_road_only(self):
    town = Town()
    town.road((0, 0), (0, 400), (0, 800), name="Main Street", highway="primary")
    town.road((-200, 400), (0, 400), (200, 400), name="Oak Avenue")
    town.node(0, 400, highway="stop", stop="minor")
    car = self.car(town)
    assert self.stops(car.drive(0, 200)) == []
    assert [s[2] for s in self.stops(car.drive(-100, 400, bearing=90))] == [True]

  def test_unknown_in_the_middle_of_a_block(self):
    town = Town()
    town.road((0, 0), (0, 300), (0, 600), name="Main Street")
    town.node(0, 300, highway="stop")
    car = self.car(town)
    for north, bearing in ((100, 0), (500, 180)):
      (kind, distance, faces), = self.stops(car.drive(0, north, bearing))
      assert kind == "stopSign" and not faces and abs(distance - 200) <= 2

  def test_signs_and_crossings(self):
    town = Town()
    town.road((0, 0), (0, 200), (0, 300), (0, 600), name="Main Street")
    town.node(0, 200, railway="level_crossing")
    town.node(0, 300, highway="give_way", direction="forward")
    car = self.car(town)
    assert self.stops(car.drive(0, 50)) == [("railroad", 150, True), ("yield", 250, True)]


class TestExpected(MapTestCase):
  """Stops that aren't in OpenStreetMap, from how the roads meet."""

  @staticmethod
  def junction(side: str = "residential", main: str = "secondary", across: bool = False, **tags) -> Town:
    """Side Street north, to Main Street at 400 m or over it."""
    town = Town()
    town.road((0, 0), (0, 400), *([(0, 800)] if across else []), name="Side Street", highway=side, **tags)
    town.road((-600, 400), (0, 400), (600, 400), name="Main Street", highway=main)
    return town

  def test_the_road_ends(self):
    car = self.car(self.junction())
    (kind, distance, ends), = self.expected(car.drive(0, 100))
    assert (kind, ends) == ("stopSign", True) and 287 <= distance <= 295, distance
    assert car.drive(-300, 400, bearing=90).stops == [], "the road that goes on doesn't stop"

  def test_over_a_bigger_road(self):
    car = self.car(self.junction(across=True))
    assert [s[::2] for s in self.expected(car.drive(0, 100))] == [("stopSign", False)]
    assert [s[::2] for s in self.expected(car.drive(0, 700, bearing=180))] == [("stopSign", False)]
    assert car.drive(-300, 400, bearing=90).stops == []

  def test_a_wide_road_is_stopped_at_earlier(self):
    town = self.junction()
    town.ways[1][1]["lanes"] = "6"
    narrow = self.expected(self.car(self.junction()).drive(0, 100))[0][1]
    assert 6 <= narrow - self.expected(self.car(town).drive(0, 100))[0][1] <= 8

  def test_a_bend_with_a_side_street(self):
    """The road turns, keeps its name, and the side street goes straight on from it."""
    town = Town()
    town.road((0, 0), (0, 400), (300, 550), name="Main Street")
    town.road((0, 400), (-300, 400), name="Side Street")
    assert self.car(town).drive(0, 100).stops == []

  def test_driveways(self):
    town = self.junction(main="service")
    assert self.car(town).drive(0, 100).stops == [], "a driveway is no road to stop for"
    assert self.car(self.junction(side="service")).drive(0, 100).stops == [], "out of a parking lot people drive themselves"

  def test_a_roundabout(self):
    town = Town()
    ring = [(0, 385), (15, 400), (0, 415), (-15, 400), (0, 385)]
    town.road(*ring, highway="secondary", junction="roundabout")
    town.road((0, 0), (0, 385), name="Side Street", highway="secondary")
    town.road((0, 415), (0, 800), name="Side Street", highway="secondary")
    assert [s[0] for s in self.expected(self.car(town).drive(0, 100))] == ["yield"]

  def test_a_mapped_one_is_all_there_is(self):
    town = self.junction()
    town.ways[0][0].insert(1, town.node(0, 392, highway="stop"))
    ahead = self.car(town).drive(0, 100)
    assert self.stops(ahead) == [("stopSign", 292, True)] and self.expected(ahead) == []

  def test_a_signal_on_one_road_is_one_for_all(self):
    town = self.junction(across=True)
    town.ways[1][0].insert(1, town.node(-10, 400, highway="traffic_signals", traffic_signals__direction="forward"))
    town.tags[town.node(-10, 400)] = {"highway": "traffic_signals", "traffic_signals:direction": "forward"}
    car = self.car(town)
    assert [s[0] for s in self.expected(car.drive(0, 100))] == ["signal"]
    assert [s[0] for s in self.stops(car.drive(-300, 400, bearing=90))] == ["signal"]

  def test_an_all_way_stop(self):
    """Mapped on one road, and tagged as one of all: nobody has to expect the others."""
    town = self.junction(across=True)
    town.ways[0][0].insert(1, town.node(0, 390, highway="stop", stop="all"))
    car = self.car(town)
    for east, north, bearing in ((0, 100, 0), (0, 700, 180), (-300, 400, 90), (300, 400, 270)):
      assert [s[::2] for s in self.stops(car.drive(east, north, bearing=bearing))] == [("stopSign", True)], bearing


class TestPublished(MapTestCase):
  """The states' and cities' own lists of signs."""

  def test_a_sign_beside_the_road(self):
    town = TestExpected.junction(across=True)
    town.signs = [(6, 391, 4.0, md.STOP)]  # on the right, for those who go north
    car = self.car(town)
    ahead = car.drive(0, 100)
    assert [(s.kind, s.faces_us, s.basis) for s in ahead.stops] == [(md.STOP, True, md.LISTED)]
    back = car.drive(0, 700, bearing=180)
    assert self.stops(back) == [] and len(self.expected(back)) == 1

  def test_a_sign_on_the_bigger_road(self):
    """What no rule would expect."""
    town = TestExpected.junction(across=True)
    town.signs = [(-9, 394, 90.0, md.STOP)]
    car = self.car(town)
    assert [s[::2] for s in self.stops(car.drive(-300, 400, bearing=90))] == [("stopSign", True)]
    assert self.stops(car.drive(300, 400, bearing=270)) == []

  def test_a_signal_is_for_every_road(self):
    town = TestExpected.junction(across=True)
    town.signs = [(12, 410, None, md.SIGNAL)]
    car = self.car(town)
    for east, north, bearing in ((0, 100, 0), (0, 700, 180), (-300, 400, 90), (300, 400, 270)):
      ahead = car.drive(east, north, bearing=bearing)
      assert [s[::2] for s in self.stops(ahead)] == [("signal", True)] and self.expected(ahead) == [], bearing

  def test_already_mapped(self):
    town = TestExpected.junction()
    town.ways[0][0].insert(1, town.node(0, 392, highway="stop"))
    town.signs = [(6, 389, 0.0, md.STOP)]
    ahead = self.car(town).drive(0, 100)
    assert [(s.kind, s.basis, round(s.distance)) for s in ahead.stops] == [(md.STOP, md.MAPPED, 292)]

  def test_nowhere_near(self):
    town = TestExpected.junction()
    town.signs = [(90, 300, 0.0, md.STOP), (0, 200, 90.0, md.STOP)]
    assert self.stops(self.car(town).drive(0, 100)) == []

  def test_the_file(self):
    path = self.folder / "signs.csv"
    path.write_text("40.1,-95.2,185.1,stop,vermont\n40.2,-95.3,,signal,maine\n")
    assert builder.read_signs(path) == [builder.Sign(40.1, -95.2, 185.1, md.STOP), builder.Sign(40.2, -95.3, None, md.SIGNAL)]


class TestMerge(unittest.TestCase):
  def test_the_surest_wins(self):
    def stop(distance, basis, kind=md.STOP, faces=False, ends=False):
      return road_ahead.Stop(distance, kind, faces, basis, ends)
    assert road_ahead.merge([stop(100, md.GUESSED, ends=True), stop(105, md.LEARNED)]) == [stop(105, md.LEARNED, ends=True)]
    assert road_ahead.merge([stop(105, md.MAPPED, faces=True), stop(100, md.LEARNED)]) == [stop(105, md.MAPPED, faces=True)]
    assert road_ahead.merge([stop(100, md.MAPPED), stop(110, md.MAPPED, faces=True)]) == [stop(100, md.MAPPED, faces=True)]
    signal = stop(120, md.MAPPED, md.SIGNAL, True)
    assert road_ahead.merge([stop(100, md.GUESSED), signal, stop(400, md.GUESSED)]) == [signal, stop(400, md.GUESSED)]
    assert len(road_ahead.merge([stop(i * 100, md.GUESSED) for i in range(20)])) == road_ahead.MAX_STOPS


class TestLimits(MapTestCase):
  def test_each_direction_has_its_own(self):
    town = Town()
    town.road((0, 0), (0, 500), name="Main Street", maxspeed__forward="35 mph", maxspeed__backward="25 mph")
    town.road((0, 500), (0, 900), name="Main Street", maxspeed="50")
    car = self.car(town)
    north = car.drive(0, 100)
    self.assertAlmostEqual(north.speed_limit, 35 * MPH, 2)
    self.assertAlmostEqual(north.next_limit, 50 / 3.6, 2)
    self.assertAlmostEqual(north.next_distance, 400, delta=3)
    assert north.road_name == "Main Street" and not north.on_route
    south = car.drive(0, 700, bearing=180)
    self.assertAlmostEqual(south.speed_limit, 50 / 3.6, 2)
    self.assertAlmostEqual(south.next_limit, 25 * MPH, 2)
    self.assertAlmostEqual(south.next_distance, 200, delta=3)

  def test_unknown_stays_unknown(self):
    town = Town()
    town.road((0, 0), (0, 500), maxspeed="signals")
    ahead = self.car(town).drive(0, 100)
    assert (ahead.speed_limit, ahead.next_limit, ahead.next_distance, ahead.stops, ahead.curves) == (0.0, 0.0, 0.0, [], [])

  def highway(self, *limits: tuple[float, str]) -> Car:
    """Stretches of one, with their lengths and limits"""
    town, north = Town(), 0.0
    for length, limit in limits:
      town.road((0, north), (0, north + length), name="Freeway", highway="motorway", oneway="yes", **({"maxspeed": limit} if limit else {}))
      north += length
    return self.car(town)

  def said(self, car: Car, *places: float, **how) -> list[tuple[int, int]]:
    looks = [car.drive(0, north, speed=31.0, **how) for north in places]
    return [(round(a.speed_limit / MPH), round(a.next_limit / MPH)) for a in looks]

  def test_a_bridge_that_was_forgotten(self):
    """An interstate: 70 mph since years, and 65 on a dozen bridges of 20 to 84 m"""
    bridges = ((900, "70 mph"), (45, "65 mph"), (110, "70 mph"), (84, "65 mph"), (900, "70 mph"), (600, "65 mph"), (900, "70 mph"))
    places = [*range(400, 1700, 31)]
    route = {"route": [(0, 0), (0, 3500)]}
    for how in ({}, route):
      assert set(self.said(self.highway(*bridges), *places, **how)) == {(70, 0), (70, 65)}, how
    assert self.said(self.highway(*bridges), 800, 2000, 2100, 2580, 2700) == [(70, 65), (70, 65), (65, 70), (65, 70), (70, 0)], "600 m are meant"

  def test_a_gap_in_the_limits(self):
    assert set(self.said(self.highway((900, "65 mph"), (21, ""), (900, "65 mph")), *range(700, 1100, 9))) == {(65, 0)}

  def test_a_short_stretch_with_another_limit_after_it(self):
    car = self.highway((900, "70 mph"), (80, "65 mph"), (900, "55 mph"))
    assert self.said(car, 800, 940, 1000) == [(70, 65), (65, 55), (55, 0)]

  def test_a_tag_that_is_no_number(self):
    assert [builder.speed(t) for t in ("35 mph", "35mph", "50", "walk", "none", "US:urban", "", None, "1e9")] == \
      [1565, 1565, 1389, 0, 0, 0, 0, 0, 0]

  def test_driven_against_the_order_it_was_drawn(self):
    town = Town()
    town.road((0, 800), (0, 0), name="One Way", oneway="-1", maxspeed__backward="30 mph")
    car = self.car(town)
    self.assertAlmostEqual(car.drive(0, 100).speed_limit, 30 * MPH, 2)
    assert car.drive(0, 100, bearing=180) is None, "nobody drives it that way: the car is somewhere else"


class TestWhichRoad(MapTestCase):
  def test_parallel_roads(self):
    town = Town()
    town.road((0, 0), (0, 900), name="Freeway", highway="motorway", maxspeed="65 mph")
    town.road((22, 900), (22, 0), name="Frontage Road", highway="motorway", maxspeed="35 mph")
    town.road((44, 0), (44, 900), name="Service Lane", highway="service", maxspeed="10 mph")
    car = self.car(town)
    assert car.drive(4, 100).road_name == "Freeway"
    assert car.drive(10, 130).road_name == "Freeway", "a wobble of the GPS doesn't move the car over"
    assert car.drive(13, 160).road_name == "Freeway"
    assert car.drive(20, 200, bearing=180).road_name == "Frontage Road"

  def test_the_road_over_the_bridge_is_not_the_one_under_it(self):
    town = Town()
    town.road((0, 0), (0, 800), name="Below", maxspeed="30 mph")
    town.road((-400, 400), (400, 400), name="Bridge", highway="primary", maxspeed="55 mph", bridge="yes")
    car = self.car(town)
    assert car.drive(0, 399, bearing=0).road_name == "Below"
    assert car.drive(1, 400, bearing=90).road_name == "Bridge"

  def test_nothing_past_a_fork(self):
    town = Town()
    town.road((0, 0), (0, 400), name="Main Street")
    town.road((0, 400), (-60, 560), (-60, 700), (-60, 800), name="Main Street")
    town.road((0, 400), (60, 560), (60, 800), name="Main Street")
    town.node(-60, 700, highway="stop", direction="forward")
    car = self.car(town)
    assert self.stops(car.drive(0, 100)) == []
    route = [(0, 0), (0, 400), (-60, 560), (-60, 800)]
    ahead = car.drive(0, 100, route=route)
    assert ahead.on_route and [s[0] for s in self.stops(ahead)] == ["stopSign"], "the route says which way"
    assert self.stops(car.drive(0, 100, route=[])) == [], "the route was ended"

  def test_side_streets_and_ramps_are_no_fork(self):
    town = Town()
    town.road((0, 0), (0, 200), (0, 400), (0, 900), name="Highway 1", highway="trunk")
    town.road((-100, 200), (0, 200), (100, 200), name="Elm Street")
    town.road((0, 400), (25, 520), (40, 600), highway="trunk_link", oneway="yes")
    town.ways[0][0].insert(3, town.node(0, 800))
    town.tags[town.node(0, 800)] = {"highway": "traffic_signals", "traffic_signals:direction": "forward"}
    car = self.car(town)
    assert [s[0] for s in self.stops(car.drive(0, 50))] == ["signal"]

  def test_the_end_of_the_road_and_a_turn(self):
    town = Town()
    town.road((0, 0), (0, 400), name="Main Street")
    town.road((-300, 400), (-100, 400), (0, 400), (300, 400), name="Oak Avenue")
    town.node(-100, 400, highway="stop", direction="forward")
    car = self.car(town)
    assert self.stops(car.drive(0, 100)) == [], "which way at the T is up to the driver"
    assert [s[0] for s in self.stops(car.drive(-200, 400, bearing=90))] == ["stopSign"], "the stop is there once the car is on that road"


class TestRoute(MapTestCase):
  def town(self) -> Town:
    town = crossroads()
    town.road((200, 400), (500, 400), name="Oak Avenue", maxspeed="40 mph")
    town.tags[town.node(100, 400)] = {"highway": "traffic_signals"}
    town.ways[1][0].insert(2, town.node(100, 400))
    return town

  def test_a_turn(self):
    car = self.car(self.town())
    route = [(0, 0), (0, 400), (200, 400), (500, 400)]
    ahead = car.drive(0, 100, route=route)
    assert ahead.on_route
    (kind, distance, _), = self.stops(ahead)
    assert kind == "signal" and abs(distance - 400) <= 5, distance
    self.assertAlmostEqual(ahead.next_limit, 40 * MPH, 2)
    self.assertAlmostEqual(ahead.next_distance, 500, delta=10)
    corner = next(c for c in ahead.curves if abs(c.heading - 90) < 5)
    assert corner.start < 300 < corner.end and corner.radius < 40, corner
    later = car.drive(0, 300)  # the route isn't sent again, and the car moves on
    assert abs(self.stops(later)[0][1] - 200) <= 5

  def test_off_the_route(self):
    car = self.car(self.town())
    route = [(300, 0), (300, 800)]
    assert not car.drive(0, 100, route=route).on_route
    assert not car.drive(0, 100, bearing=180, route=[(0, 0), (0, 800)]).on_route, "driving it backwards"

  def test_the_limit_past_a_turn_that_the_driver_does_not_take(self):
    """Real drives: straight on where the route turned, the sign said the limit of the road not taken for 5 s"""
    town = Town()
    town.road((0, 0), (0, 400), name="Main Street", maxspeed="35 mph")
    town.road((0, 400), (0, 800), name="Main Street", maxspeed="35 mph")
    town.road((0, 400), (300, 400), name="Oak Avenue", maxspeed="40 mph")
    town.road((-300, 400), (0, 400), name="Oak Avenue", maxspeed="40 mph")
    route = [(0, 0), (0, 400), (300, 400)]
    car = self.car(town)
    ahead = car.drive(0, 380, route=route)
    assert ahead.on_route and round(ahead.speed_limit / MPH) == 35 and round(ahead.next_limit / MPH) == 40, ahead
    for north in (398, 405, 415, 425, 440, 455):
      assert round(car.drive(0, north).speed_limit / MPH) == 35, north
    car = self.car(town)
    car.drive(0, 380, route=route)
    said = [round(car.drive(east, 400, bearing=90).speed_limit / MPH) for east in (10, 20, 60)]
    assert said == [40, 40, 40], "and the new one at once where the driver takes it"

  def test_after_a_time_without_gps(self):
    """It was behind for seconds, and told stop signs that the car had passed in the tunnel."""
    town = Town()
    signs = (990, 1390, 1790)
    places = sorted({(0, y) for y in range(0, 6001, 50)} | {(0, y) for y in signs})
    town.road(*places, highway="secondary", name="Main Street")
    for y in signs:
      town.node(0, y, highway="stop", direction="forward")
      town.road((-200, y + 10), (0, y + 10), (200, y + 10))
    for gap in (300, 900, 2500):
      car = self.car(town)
      car.drive(0, 700, speed=29.0, route=places)
      for y in np.arange(700 + gap, 1000 + gap, 29.0):
        told = [d for _, d, faces in self.stops(car.drive(0, y, speed=29.0)) if faces and d > 0]
        assert np.allclose(told, [s - y for s in signs if s - y > 0], atol=8), (gap, y, told)

  def test_the_other_way_on_the_same_road(self):
    """To the end of a road and back: a car that turns around early is on the way back, not on the way there."""
    town = Town()
    town.road(*[(0, y) for y in range(0, 2001, 50)], name="Main Street")
    town.node(0, 500, highway="stop", direction="backward")
    town.road((-200, 490), (0, 490), (200, 490))
    car = self.car(town)
    car.drive(0, 900, route=[*((0, y) for y in range(0, 2001, 50)), *((0, y) for y in range(1950, -1, -50))])
    ahead = car.drive(0, 800, bearing=180)
    assert ahead.on_route and [(d, faces) for _, d, faces in self.stops(ahead) if d > 0] == [(300, True)], ahead.stops

  def test_the_bypass_lane_that_the_route_leaves_out(self):
    """A real drive: the route went through the middle of the intersection, the driver took the bypass, and the stop sign at its end was not told."""
    town = Town()
    town.road((0, 0), (0, 360), (0, 400), (0, 800), name="Main Street", highway="secondary")
    town.road((-300, 400), (0, 400), (40, 400), (400, 400), name="Oak Avenue", highway="tertiary")
    town.road((0, 360), (12, 380), town_stop := (30, 394), (40, 400), highway="secondary_link")
    town.node(*town_stop, highway="stop", direction="forward")
    car = self.car(town)
    route = [(0, 0), (0, 400), (400, 400)]
    ahead = car.drive(0, 330, route=route)
    assert ahead.on_route and self.stops(ahead) == []
    ahead = car.drive(9, 375, bearing=31)  # just onto it, from the road before
    assert ahead.on_route and [s[::2] for s in self.stops(ahead)] == [("stopSign", True)] and 20 <= ahead.stops[0].distance <= 32, ahead.stops
    assert self.stops(car.drive(150, 400, bearing=90)) == [], "back on the route"
    car.drive(0, 330, route=route)
    assert self.stops(car.drive(25, 391, bearing=52)) == [], "one odd fix, not where the last road ends"

  def highway(self) -> Town:
    """An exit that starts beside the right lane, and comes to a stop sign"""
    town = Town()
    town.road((0, 0), (0, 600), (0, 2000), name="Freeway", highway="motorway", oneway="yes", maxspeed="65 mph")
    town.road((0, 600), (6, 680), (9, 760), sign := (60, 1000), (80, 1040), highway="motorway_link", oneway="yes")
    town.road((-300, 1040), (80, 1040), (400, 1040), name="Oak Avenue", highway="secondary")
    town.node(*sign, highway="stop", direction="forward")
    return town

  def test_an_exit_beside_the_highway(self):
    """The right lane and a GPS that is off by a few meters fit the exit better. The car braked at 70 mph for the stop sign at its end."""
    for route in ([(0, 0), (0, 2000)], None):
      car = self.car(self.highway())
      for north in range(500, 860, 30):
        ahead = car.drive(9, north, bearing=2, speed=31.0, route=route)
        assert self.stops(ahead) == [] and ahead.road_name == "Freeway", (north, ahead)

  def test_on_a_motorway(self):
    """Its main lanes only, not the ramp, not a divided highway of another kind, and not shortly before it ends"""
    for route in ([(0, 0), (0, 2000)], None):
      car = self.car(self.highway())
      assert car.drive(0, 300, speed=30.0, route=route).motorway
      assert not car.drive(0, 1900, speed=30.0, route=route).motorway
    car = self.car(self.highway())
    for north in range(500, 760, 25):
      car.drive(float(np.interp(north, [600, 680, 760], [0, 6, 9])), north, bearing=4 if north > 600 else 0, speed=25.0)
    for north in (800, 825, 850):
      ahead = car.drive(9 + 51 * (north - 760) / 240, north, bearing=12, speed=20.0)
    assert not ahead.motorway
    town = Town()
    town.road((0, 0), (0, 2000), name="Parkway", highway="trunk", oneway="yes")
    assert not self.car(town).drive(0, 300, speed=25.0).motorway

  def test_the_highway_bends_and_the_exit_goes_straight(self):
    town = Town()
    town.road((0, 0), (0, 600), (-9, 612), (-60, 760), (-300, 1500), name="Freeway", highway="motorway", oneway="yes", maxspeed="55 mph")
    town.road((0, 600), (0, 700), sign := (0, 800), (0, 840), highway="motorway_link", oneway="yes")
    town.road((-30, 840), (0, 840), (300, 840), name="Oak Avenue", highway="secondary")
    town.node(*sign, highway="stop", direction="forward")
    assert self.stops(self.car(town).drive(0, 400, speed=25.0)) == []

  def test_taking_the_exit(self):
    """Also if the route goes on"""
    for route in ([(0, 0), (0, 2000)], None):
      car = self.car(self.highway())
      for north in range(500, 760, 25):
        car.drive(float(np.interp(north, [600, 680, 760], [0, 6, 9])), north, bearing=4 if north > 600 else 0, speed=25.0, route=route)
      for north in (800, 825, 850):
        ahead = car.drive(9 + 51 * (north - 760) / 240, north, bearing=12, speed=20.0)
      (kind, distance, sure), = self.stops(ahead)
      assert kind == "stopSign" and sure and 120 < distance < 175, ahead

  def ramp(self, **street) -> Town:
    """From a street onto a highway with 65, and a street beside the ramp's last part if there are tags for one"""
    town = Town()
    town.road((-100, 0), (60, 0), (300, 0), name="Oak Avenue", highway="secondary", maxspeed="30 mph")
    town.road((60, 0), (60, 60), (40, 500), (0, 600), highway="motorway_link", oneway="yes")
    town.road((0, -300), (0, 600), (0, 1000), (0, 2500), name="Freeway", highway="motorway", oneway="yes", maxspeed="65 mph")
    if street:
      town.road((70, 80), (50, 500), (50, 900), **street)
    return town

  def test_a_ramp_onto_a_highway(self):
    """The set speed goes up for it, so it has to be sure"""
    for route in (None, [(0, 0), (60, 0), (60, 60), (40, 500), (0, 600), (0, 2000)]):
      car = self.car(self.ramp())
      ahead = car.drive(40, 0, bearing=90, route=route)
      assert ahead.highway == (0.0, 0.0) and ahead.speed_limit > 0, "on the street"
      told = [car.drive(60 - 20 * (north - 60) / 440, north, bearing=-3, route=route).highway for north in (100, 120, 140, 160, 300)]
      assert [bool(distance) for distance, _ in told] == [i + 1 >= ON_RAMP for i in range(5)], told
      distance, limit = told[-1]
      assert 280 <= distance <= 330 and abs(limit - 65 * MPH) < 0.1, told
      for north in (640, 670):
        assert car.drive(0, north, bearing=0, speed=25.0, route=route).highway == (0.0, 0.0), "there"
      assert messaging.log_from_bytes(message(ahead).to_bytes()).whiskersMapInfo.highwayDistance == 0.0

  def test_a_street_beside_the_ramp(self):
    car = self.car(self.ramp(highway="secondary", maxspeed="35 mph"))
    for north in range(100, 460, 20):
      assert car.drive(60 - 20 * (north - 60) / 440, north, bearing=-3).highway == (0.0, 0.0), north

  def test_a_ramp_that_forks(self):
    """The straighter branch leads onto the highway, the other one to a street. A set speed that went up before the fork would stay up"""
    def town() -> Town:
      town = self.ramp()
      town.ways[1][0][:] = [town.node(*p) for p in ((60, 0), (60, 60), (50, 300), (40, 500), (0, 600))]
      town.road((50, 300), (58, 400), (75, 500), (120, 600), highway="motorway_link", oneway="yes")
      town.road((0, 600.5), (120, 600), (400, 600), name="Elm Street", highway="secondary", maxspeed="30 mph")
      return town
    onto = [(60, 60), (50, 300), (40, 500), (0, 600), (0, 2000)]
    for route in (None, onto):
      car = self.car(town())
      before = [car.drive(60 - 10 * (north - 60) / 240, north, bearing=-3, route=route).highway[0] for north in range(80, 300, 20)]
      assert any(before) == (route is not None), before
      assert not any(before) or before[-1] > 250
    beside = [car.drive(50 - 10 * (north - 300) / 200, north, bearing=-3).highway[0] for car in [self.car(town())] for north in range(310, 480, 10)]
    assert not any(beside[:6]) and beside[-1] > 100, beside
    car = self.car(town())
    for x, north, bearing in ((52, 250, -3), (50, 290, -3), (52, 325, 4), (54, 350, 4), (56, 375, 5), (59, 405, 10), (67, 450, 10), (74, 495, 15),
                              (97, 550, 24)):
      assert car.drive(x, north, bearing=bearing).highway == (0.0, 0.0), north

  @staticmethod
  def exit_that_splits(left: str | None = "stop", right: str | None = "stop") -> Town:
    """An exit whose ramp splits 40 m before the street, as most do"""
    town = Town()
    town.road((0, 0), (0, 600), (0, 2000), (0, 3000), name="Freeway", highway="motorway", oneway="yes", maxspeed="65 mph")
    town.road((0, 600), (60, 800), (80, 1000), (80, 1150), highway="motorway_link", oneway="yes")
    town.road((80, 1150), (70, 1180), (50, 1200), highway="motorway_link", oneway="yes")
    town.road((80, 1150), (90, 1180), (110, 1200), highway="motorway_link", oneway="yes")
    town.road((-400, 1200), (50, 1200), (110, 1200), (500, 1200), name="Elm Street", highway="secondary", maxspeed="30 mph")
    for x, control in ((70, left), (90, right)):
      if control is not None:
        town.node(x, 1180, highway=control, **({"direction": "forward"} if control == "stop" else {"traffic_signals:direction": "forward"}))
    return town

  def test_the_stop_behind_the_fork_of_an_exit(self):
    """On 0x20 the map said nothing until the car was past the fork"""
    for left, right, kind in (("stop", "stop", md.STOP), ("traffic_signals", "traffic_signals", md.SIGNAL), ("stop", "traffic_signals", md.SIGNAL),
                              ("traffic_signals", None, md.SIGNAL)):
      car = self.car(self.exit_that_splits(left, right))
      told = {north: car.drive(80, north, bearing=0, speed=20.0).stops for north in range(1005, 1140, 15)}
      assert not told[1005], "not at the first look"
      for north, stops in list(told.items())[2:]:
        assert len(stops) == 1 and stops[0].kind == kind and stops[0].faces_us, (left, right, north, stops)
        assert abs(stops[0].distance - (1180 - north)) < 8, (north, stops)
      assert car.drive(74, 1168, bearing=-20, speed=8.0).stops[0].distance < 20, "its own, behind the fork"

  def test_a_fork_with_a_way_through(self):
    """One branch leads somewhere else without a stop, or only yields: maybe the car takes that one"""
    car = self.car(self.exit_that_splits("traffic_signals", "give_way"))
    assert not any(car.drive(80, north, bearing=0, speed=20.0).stops for north in range(1005, 1140, 15))
    for control in ("stop", "traffic_signals"):
      town = self.exit_that_splits(control, control)
      town.road((80, 1150), (81, 1300), (80, 2000), highway="motorway_link", oneway="yes")
      car = self.car(town)
      assert not any(car.drive(80, north, bearing=0, speed=20.0).stops for north in range(1005, 1140, 15)), control
    car = self.car(self.exit_that_splits("stop", None))
    assert not any(s.faces_us for north in range(1005, 1140, 15) for s in car.drive(80, north, bearing=0, speed=20.0).stops)

  def test_the_fork_of_an_exit_beside_the_highway(self):
    """The GPS can have a car on the highway on the ramp beside it, and that isn't where it brakes for the street"""
    town = self.exit_that_splits()
    town.ways[1][0][:] = [town.node(*p) for p in ((0, 600), (8, 640), (9, 1000), (80, 1150))]
    car, on_the_ramp = self.car(town), 0
    for north in range(640, 1010, 27):
      assert not car.drive(9, north, bearing=0, speed=27.0).stops, north
      on_the_ramp += bool(car.mapinfo.previous[0].flags & md.LINK)
    assert on_the_ramp > 5

  def test_a_ramp_with_a_sharp_branch(self):
    """Here the map says which way the ramp goes on, but not which one the car takes"""
    town = self.ramp()
    town.ways[1][0][:] = [town.node(*p) for p in ((60, 0), (60, 60), (50, 300), (40, 500), (0, 600))]
    town.ways[1][1]["name"] = "Freeway Ramp"  # it only knows which way the ramp goes on if that has a name
    town.road((50, 300), (90, 330), (200, 340), highway="motorway_link", oneway="yes")
    town.road((200, 0), (200, 340), (200, 700), name="Elm Street", highway="secondary", maxspeed="30 mph")
    car = self.car(town)
    for north in range(80, 304, 3):  # at the end the receiver still says that it is before the fork
      ahead = car.drive(60 - 10 * (north - 60) / 240, north, bearing=-3, speed=15.0)
      assert ahead.next_limit > 0 and ahead.highway == (0.0, 0.0), north
    told = [car.drive(50 - 10 * (north - 300) / 200, north, bearing=-3).highway[0] for north in range(320, 480, 10)]
    assert told[-1] > 100, told

  def test_an_exit_that_leads_back_onto_the_highway(self):
    """The car was braking for the street at its end"""
    town = Town()
    town.road((0, 0), (0, 600), (0, 2000), (0, 3000), name="Freeway", highway="motorway", oneway="yes", maxspeed="65 mph")
    town.road((0, 600), (30, 750), (40, 1000), (40, 1700), (0, 2000), highway="motorway_link", oneway="yes")
    car = self.car(town)
    for north in range(400, 600, 50):
      car.drive(0, north, speed=30.0)
    for north in range(1000, 1650, 50):
      ahead = car.drive(40, north, speed=20.0)
      assert ahead.highway == (0.0, 0.0) and ahead.next_limit > 0, north

  def test_an_exit_of_the_route(self):
    """The highway goes on beside it, bends the other way, and the GPS and the lane fit it as well. What was told was the highway's bend, for 9 s"""
    town = Town()
    bend = [(-300 * (1 - math.cos(a)), 1000 + 300 * math.sin(a)) for a in np.linspace(0, np.pi / 3, 12)]
    town.road((0, 0), (0, 600), (0, 1000), *bend[1:], name="Freeway", highway="motorway", oneway="yes", maxspeed="55 mph")
    right = [(20 + 200 * (1 - math.cos(a)), 1000 + 200 * math.sin(a)) for a in np.linspace(0.1, np.pi / 3, 12)]
    exit_ = [(0, 600), (4, 700), (8, 800), (12, 900), (20, 1000), *right]
    town.road(*exit_, highway="motorway_link", oneway="yes")
    car, route = self.car(town), [(0, 0), *exit_]
    for north in range(500, 940, 25):  # in the lane, up to 3 m to the left of the exit's line
      ahead = car.drive(float(np.interp(north, [600, 900, 1000], [0, 9, 17])), north, bearing=2, speed=25.0, route=route)
      assert ahead.on_route and all(c.heading > 0 for c in ahead.curves) and ahead.curves, (north, ahead.curves)
    for east, north in ((0, 910), (0, 935), (0, 960)):  # the next driver doesn't take it
      ahead = car.drive(east, north, speed=25.0, route=route)
    assert ahead.curves[0].heading < 0, ahead.curves

  def test_no_stop_sign_on_a_highway(self):
    """The states' lists have some of a ramp or a side road that ended up on the main lanes"""
    for kind, there in (("motorway", False), ("trunk", False), ("primary", True)):
      town = Town()
      town.road((0, 0), (0, 400), (0, 1200), name="Freeway", highway=kind, oneway="yes", maxspeed="55 mph")
      town.road((0, 400), (300, 400), name="Oak Avenue", highway="secondary")
      town.signs = [(6, 391, 4.0, md.STOP)]
      ahead = self.car(town).drive(0, 100)
      assert any(s.kind == md.STOP and s.basis == md.LISTED for s in ahead.stops) == there, (kind, ahead)

  def test_navd_gone(self):
    car = self.car(self.town())
    assert car.drive(0, 100, route=[(0, 0), (0, 800)]).on_route
    car.sm.recv_time['navRoute'] -= 60.0
    car.sm.updated['navRoute'] = False
    assert not car.mapinfo.update(car.sm).on_route


class TestCurves(unittest.TestCase):
  @staticmethod
  def arc(radius: float, degrees: float, spacing: float, straight: float = 200.0) -> tuple[np.ndarray, np.ndarray]:
    """North, then around to the right (degrees > 0) or left, then straight on; a point every `spacing` meters of curve."""
    angle = np.radians(np.linspace(0, abs(degrees), max(int(np.radians(abs(degrees)) * radius / spacing), 2) + 1))
    side = np.sign(degrees)
    curve = np.column_stack((side * radius * (1 - np.cos(angle)), straight + radius * np.sin(angle)))
    end = curve[-1] + straight * np.array([side * np.sin(angle[-1]), np.cos(angle[-1])])
    meters = np.vstack(([0.0, 0.0], curve, end))
    points = np.array([at(*p) for p in meters])
    return points, md.lengths_along(points)

  def test_radius_of_known_curves(self):
    for radius, degrees, spacing in ((40, 90, 6), (100, 90, 15), (250, -60, 25), (400, 45, 70)):
      curve, = road_ahead.find_curves(*self.arc(radius, degrees, spacing))
      self.assertAlmostEqual(curve.radius, radius, delta=0.15 * radius, msg=f"{radius} {degrees} {spacing}: {curve}")
      self.assertAlmostEqual(curve.heading, degrees, delta=4)
      self.assertAlmostEqual(curve.start, 200, delta=40)
      self.assertAlmostEqual(curve.end, 200 + np.radians(abs(degrees)) * radius, delta=45)

  def test_a_point_that_is_a_little_off(self):
    points, distances = self.arc(180, 35, 11)
    first, = road_ahead.find_curves(points, distances)
    points[len(points) // 2] += np.array(at(0.7, 0)) - at(0, 0)
    curves = road_ahead.find_curves(points, distances)
    assert first.radius > 170 and min(c.radius for c in curves) > 130, f"0.7 m don't make it a bend of 100 m: {curves}"

  def test_a_point_that_is_off_on_a_ramp(self):
    """300 m, a point every 22 m, one of them 1.5 m to the side. It was 118 m, 34 mph, in the middle of a highway interchange"""
    for off in (-1.5, 1.5):
      points, distances = self.arc(300, 50, 22)
      points[len(points) // 2] += np.array(at(off, 0)) - at(0, 0)
      curves = road_ahead.find_curves(points, distances)
      assert min(math.sqrt(2.0 * c.radius) for c in curves) > 45 * MPH, f"{off}: {curves}"

  def test_a_bend_that_gets_tighter(self):
    """The end of a ramp: what lasts counts, not the mean of it all"""
    wide = [(400 * (1 - math.cos(a)), 200 + 400 * math.sin(a)) for a in np.linspace(0, 0.4, 9)]
    (east, north), tight = wide[-1], []
    for a in np.linspace(0.4, 1.4, 9)[1:]:
      tight.append((east + 80 * (math.cos(0.4) - math.cos(a)), north + 80 * (math.sin(a) - math.sin(0.4))))
    points = np.array([at(*p) for p in [(0, 0), *wide, *tight]])
    curves = road_ahead.find_curves(points, md.lengths_along(points))
    self.assertAlmostEqual(min(c.radius for c in curves), 80, delta=12)

  def test_a_short_tight_bend_stays_tight(self):
    for radius in (40, 60):
      points, distances = self.arc(radius, 35, 12)
      curve, = road_ahead.find_curves(points, distances)
      assert curve.radius < 1.15 * radius, f"{radius} m: {curve}"

  def test_a_corner_stays_one(self):
    for east, north in ((200, 200), (150, 330), (100, 50)):
      points = np.array([at(0, 0), at(0, 200), at(east, north)])
      curve, = road_ahead.find_curves(points, md.lengths_along(points))
      assert curve.radius < 25, f"{east} {north}: {curve}"

  @staticmethod
  def way(*parts: tuple[float, float], spacing: float = 8.0) -> tuple[np.ndarray, np.ndarray]:
    """From (radius, degrees) of each bend and (0, m) of each straight"""
    east = north = heading = 0.0
    meters = [(0.0, 0.0)]
    for radius, much in parts:
      length = math.radians(abs(much)) * radius if radius else much
      for _ in range(n := max(round(length / spacing), 1) if radius else 1):
        turn = math.radians(much) / n if radius else 0.0
        east, north = east + length / n * math.sin(heading + turn / 2), north + length / n * math.cos(heading + turn / 2)
        heading += turn
        meters.append((east, north))
    points = np.array([at(*p) for p in meters])
    return points, md.lengths_along(points)

  def test_a_corner_begins_at_the_corner(self):
    """A road that drifts to the left before its left corner, or goes on to the left behind it, isn't a corner all the way"""
    for side in (-1, 1):
      curves = road_ahead.find_curves(*self.way((0, 200), (180, 28 * side), (17, 88 * side), (0, 200)))
      corner = min(curves, key=lambda c: c.radius)
      assert corner.radius < 25 and abs(corner.heading) > 70, f"{curves}"
      assert corner.start > 200 + 88 - 20, f"88 m of drift come first: {curves}"
      assert corner.end > 200 + 88 + 26, f"not over before it is: {curves}"
      drift = [c for c in curves if c is not corner]
      assert len(drift) == 1 and 140 < drift[0].radius < 220 and drift[0].start < 210 and drift[0].end == corner.start, f"{curves}"

      curves = road_ahead.find_curves(*self.way((0, 200), (17, 88 * side), (180, 28 * side), (0, 200)))
      corner = min(curves, key=lambda c: c.radius)
      assert corner.start < 210 and 200 + 26 <= corner.end < 200 + 26 + 30, f"{curves}"
      assert [c.start for c in curves] == sorted(c.start for c in curves)

  def test_a_ramp_that_gets_tighter(self):
    """All of it keeps a speed that its own radius allows: 45 mph on the way into the bend of 30"""
    curves = road_ahead.find_curves(*self.way((0, 300), (220, 50), (80, 60), (0, 300), spacing=15))
    assert len(curves) == 2 and curves[0].end == curves[1].start, f"{curves}"
    self.assertAlmostEqual(curves[0].radius, 220, delta=45)
    self.assertAlmostEqual(curves[1].radius, 80, delta=12)
    self.assertAlmostEqual(curves[1].start, 300 + 192, delta=30)

  def test_a_wide_ramp_that_gets_a_little_tighter(self):
    """The gentle part of a ramp keeps its own speed, whichever part comes first"""
    for side in (-1, 1):
      for tight in (110, 150, 180):
        gentle, sharp = (300, 48 * side), (tight, 60 * side)
        for parts, first in (((gentle, sharp), 300), ((sharp, gentle), tight)):
          curves = road_ahead.find_curves(*self.way((0, 300), *parts, (0, 300)))
          assert len(curves) == 2, f"{parts}: {curves}"
          self.assertAlmostEqual(curves[0].radius, first, delta=0.1 * first)
          self.assertAlmostEqual(curves[1].radius, 300 + tight - first, delta=30)
          self.assertAlmostEqual(curves[0].end, curves[1].start, delta=1.0)

  def test_a_ramp_that_gets_much_tighter_as_before(self):
    """The easement into the tight part isn't the gentle part's: that made 245 m of 300"""
    for easing in (0, 6, 12):
      gentle, _ = road_ahead.find_curves(*self.way((0, 300), (300, 45), *(((190, easing),) if easing else ()), (120, 70), (0, 300)))
      self.assertAlmostEqual(gentle.radius, 300, delta=15, msg=f"{easing} degrees of easement")

  def test_nothing_is_left_out(self):
    """Wherever a road bends, the speed that its curves allow there is one that this bend can take"""
    rng = np.random.default_rng(3)
    for k in range(300):
      parts = [(0, 100.0)]
      for _ in range(rng.integers(1, 5)):
        parts.append((float(rng.choice([20, 40, 80, 150, 300])), float(rng.choice([-1, 1]) * rng.uniform(20, 90))))
        if rng.random() < 0.5:
          parts.append((0, float(rng.uniform(20, 120))))
      points, distances = self.way(*parts, (0, 100.0))
      curves, along = road_ahead.find_curves(points, distances), 100.0
      for radius, much in parts[1:]:
        length = math.radians(abs(much)) * radius if radius else much
        if radius and length > 40:  # what is shorter is over before it is felt, see lasting()
          middle = along + length / 2
          here = min((c.radius for c in curves if c.start <= middle <= c.end), default=math.inf)
          assert here < 1.5 * radius, f"{k}, {radius} m at {middle:.0f}: {parts} {curves}"
        along += length

  def test_a_corner_with_a_point_beside_it(self):
    for before, after in ((5.6, 5.9), (3, 90), (90, 3), (4.3, 5.3)):
      way = self.way((0, 90), (0, before), (1e-3, 88), (0, after), (0, 60))
      points = way[0] + np.array([[0, 0], [2e-6, 0], [0, 0], [0, 2e-6], [0, 0], [0, 0]])[:len(way[0])]  # 0.2 m beside it, as maps are drawn
      curve = min(road_ahead.find_curves(points, md.lengths_along(points)), key=lambda c: c.radius)
      assert curve.radius < 25, f"{before} m before, {after} m behind: {curve}"

  def test_straight_and_gentle(self):
    straight = np.array([at(0, n) for n in range(0, 500, 50)])
    assert road_ahead.find_curves(straight, md.lengths_along(straight)) == []
    assert road_ahead.find_curves(*self.arc(2000, 30, 40)) == [], "needs no slowing at any speed"
    assert road_ahead.find_curves(*self.arc(300, 8, 10)) == [], "a kink"
    assert road_ahead.find_curves(straight[:2], md.lengths_along(straight[:2])) == []

  def test_advisory_speed(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    town = Town()
    bend = [(100 * (1 - np.cos(a)), 200 + 100 * np.sin(a)) for a in np.linspace(0, np.pi / 2, 12)]
    town.road((0, 0), *bend, (300, 300), name="Ramp", maxspeed__advisory="30 mph")
    town.write(Path(folder.name) / ("r" + md.SUFFIX))
    car = Car(Path(folder.name))
    self.addCleanup(car.mapinfo.close)
    curve, = car.drive(0, 50).curves
    self.assertAlmostEqual(curve.advisory, 30 * MPH, 2)
    self.assertAlmostEqual(curve.radius, 100, delta=10)


class TestMotorwayCurves(MapTestCase):
  def bend(self, highway: str, radius: float, **tags) -> Car:
    town = Town()
    bend = [(radius * (1 - np.cos(a)), 400 + radius * np.sin(a)) for a in np.linspace(0, np.pi / 6, 6)]
    end = np.array(bend[-1]) + 600 * np.array([0.5, 0.75 ** 0.5])
    town.road((0, 0), *bend, tuple(end), name="Freeway", highway=highway, oneway="yes", **tags)
    return self.car(town)

  def test_no_tighter_than_the_road_is_built_for(self):
    """Drawn with 300 m, for which Slow Down for Curves on the Map goes from 75 to 55 mph"""
    curve, = self.bend("motorway", 300, maxspeed="70 mph").drive(0, 100, speed=33.0).curves
    assert math.sqrt(2.0 * curve.radius) > 75 * MPH, curve
    curve, = self.bend("motorway", 300).drive(0, 100, speed=28.0).curves
    assert 60 * MPH < math.sqrt(2.0 * curve.radius) < 65 * MPH, curve

  def test_ramps_and_other_roads_are_as_drawn(self):
    for highway in ("motorway_link", "trunk", "primary"):
      curve, = self.bend(highway, 150, maxspeed="55 mph").drive(0, 100, speed=25.0).curves
      self.assertAlmostEqual(curve.radius, 150, delta=15, msg=highway)

  def exit(self, *ramp) -> list:
    """The curves on the way off a highway at 700 m"""
    town = Town()
    town.road((0, 0), (0, 700), (0, 1600), name="Freeway", highway="motorway", oneway="yes", maxspeed="65 mph")
    town.road((0, 700), *ramp, highway="motorway_link", oneway="yes")
    return self.car(town).drive(0, 200, speed=29.0, route=[(0, 0), (0, 700), *ramp]).curves

  def test_the_way_over_to_an_exit_is_no_curve(self):
    """How exits are drawn: from the middle of the highway, over to the lane beside it, and on"""
    assert self.exit((1, 725), (18, 770), (50, 870), (100, 1000), (170, 1150)) == []
    assert self.exit((3, 705), (5, 709), (8, 717), (11, 730), (20, 800), (32, 900), (45, 1000)) == [], "32 degrees over, and back in small steps"

  def test_an_exit_that_curves_at_once(self):
    loop = [(8 + 60 * (1 - np.cos(a)), 730 + 60 * np.sin(a)) for a in np.linspace(0, 1.4 * np.pi, 22)]
    curve, = self.exit((8, 730), *loop[1:])
    self.assertAlmostEqual(curve.radius, 60, delta=12)
    assert curve.heading > 200 and 440 < curve.start < 560, curve

  def parted(self, *half, before: float = 700.0, **tags) -> tuple[list, list]:
    """A two-way road that parts into halves: the curves on the way into one of them, with a route and without"""
    town = Town()
    town.road((0, 0), (0, before), name="State Road", highway="primary", maxspeed="50 mph")
    town.road((0, before), *half, name="State Road", highway="primary", maxspeed="50 mph", oneway="yes", **tags)
    car = self.car(town)
    return car.drive(0, 400, speed=23.0, route=[(0, 0), (0, before), *half]).curves, car.drive(0, 400, speed=23.0, route=[]).curves

  def test_a_road_that_parts_does_not_bend(self):
    """A state road: 14 degrees over and 18 back within 14 m, and then a gentle bend. It was a curve for 23 mph"""
    way, place, heading = [], np.array([0.0, 700.0]), 0.0
    for turn, length in ((14, 14), (-18, 20), (-2, 23), (-1, 21), (-5, 20), (-3, 24), (-1, 25), (-5, 24), (0, 300)):
      heading += turn
      place = place + length * np.array([math.sin(math.radians(heading)), math.cos(math.radians(heading))])
      way.append(tuple(place))
    for curves in self.parted(*way):
      assert all(math.sqrt(2.0 * c.radius) > 50 * MPH for c in curves), curves

  def test_a_road_that_parts_in_a_steep_jog(self):
    """A US highway: 38 degrees over and 38 back within 12 m"""
    for curves in self.parted((7.4, 709.5), (7.4, 1200)):
      assert curves == []

  def test_what_bends_where_a_road_parts(self):
    for curves in self.parted((0, 720), (10, 750), (40, 780), (300, 900)):
      assert min(c.radius for c in curves) < 80, f"to the right and on: {curves}"
    for curves in self.parted((12, 715), (24, 750), (24, 1200)):
      assert min(c.radius for c in curves) < 50, f"24 m over to the side: {curves}"

  def test_a_road_that_parts_before_a_roundabout(self):
    town = Town()
    ring = [(20 * math.sin(a), 740 - 20 * math.cos(a)) for a in np.linspace(0, 2 * np.pi, 17)[:-1]]
    town.road((0, 0), (0, 690), name="Main Street", highway="primary")
    town.road((0, 690), (4, 700), ring[1], name="Main Street", highway="primary", oneway="yes")
    town.road(*ring, ring[0], name="Main Street", highway="primary", junction="roundabout")
    town.road(ring[7], (0, 800), (0, 1200), name="Main Street", highway="primary")
    route = [(0, 0), (0, 690), (4, 700), *ring[1:8], (0, 800), (0, 1200)]
    assert min(c.radius for c in self.car(town).drive(0, 400, speed=15.0, route=route).curves) < 30

  def test_a_signed_speed_counts(self):
    curve, = self.bend("motorway", 300, maxspeed="65 mph", maxspeed__advisory="45 mph").drive(0, 100, speed=29.0).curves
    self.assertAlmostEqual(curve.advisory, 45 * MPH, 2)


class TestNothingToSay(MapTestCase):
  def test_no_details(self):
    (self.folder / "old.pmtiles").write_bytes(b"PMTiles\x03")
    assert self.car().drive(0, 100) is None
    assert not message(None).valid

  def test_details_of_somewhere_else_or_unreadable(self):
    (self.folder / ("broken" + md.SUFFIX)).write_bytes(b"not a database")
    car = self.car()
    assert car.drive(0, 100) is None
    car = self.car(crossroads())
    assert car.drive(50000, 100) is None
    car.mapinfo.scan_at = 0.0
    assert car.drive(0, 100) is not None

  def test_a_newer_file_that_only_covers_the_place(self):
    crossroads().write(self.folder / ("here" + md.SUFFIX))
    time.sleep(0.05)
    elsewhere = Town()
    elsewhere.road((-9000, -9000), (-9000, -8000))
    elsewhere.road((9000, 9000), (9000, 8000))
    elsewhere.write(self.folder / ("neighbor" + md.SUFFIX))
    assert self.car().drive(0, 100).source == "here" + md.SUFFIX

  def test_a_new_format_is_left_alone(self):
    path = crossroads().write(self.folder / ("new" + md.SUFFIX))
    import sqlite3
    db = sqlite3.connect(path)
    db.execute("UPDATE meta SET value = '99' WHERE key = 'format'")
    db.commit()
    db.close()
    assert self.car().drive(0, 100) is None

  def test_gps(self):
    car = self.car(crossroads(highway="stop"))
    assert car.drive(0, 100) is not None
    assert car.drive(0, 100, age=3.0) is None, "stale"
    assert car.drive(0, 100, fix=False) is None
    assert car.drive(0, 100, accuracy=MAX_POSITION_ERROR + 1) is None
    assert car.drive(float("nan"), 100) is None
    assert car.drive(100, 100) is None, "in a parking lot: no road"
    assert car.drive(0, 100, bearing=90) is None, "across the road"


class TestMessage(MapTestCase):
  def test_what_is_sent(self):
    town = crossroads(highway="stop")
    ahead = self.car(town).drive(0, 100)
    msg = message(ahead)
    sent = messaging.log_from_bytes(msg.to_bytes())
    info = sent.whiskersMapInfo
    assert sent.valid and info.roadName == "Main Street" and info.source == "test" + md.SUFFIX and not info.onRoute
    assert [(s.kind, s.facesUs, s.basis, s.roadEnds) for s in info.stops] == [("stopSign", True, "mapped", False)]
    self.assertAlmostEqual(info.reach, 700, delta=2)
    assert info.speedLimit == 0.0 and list(info.curves) == []


class TestCost(MapTestCase):
  def test_time_and_memory(self):
    """A dense town, 100 m blocks. mapinfod has a core's 3 percent: 30 ms once a second on the 3X, which is slower than this machine."""
    town = Town()
    for i in range(41):
      town.road(*[(i * 100, n * 100) for n in range(41)], name=f"Street {i}", maxspeed="30 mph")
      town.road(*[(n * 100, i * 100) for n in range(41)], name=f"Avenue {i}")
    path = town.write(self.folder / ("big" + md.SUFFIX))
    tracemalloc.start()
    car = self.car()
    times = []
    for i in range(120):  # two minutes up Street 20
      start = time.process_time()
      ahead = car.drive(2000, 200 + i * 20)
      times.append(time.process_time() - start)
      assert ahead is not None and ahead.road_name == "Street 20"
    route = []
    for i in range(120):
      start = time.process_time()
      assert car.drive(2000, 200 + i * 20, route=[(2000, 0), (2000, 4000)] if i == 0 else None).on_route
      route.append(time.process_time() - start)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"\nmapinfod: {len(path.read_bytes()) / 1e6:.2f} MB file of 82 roads, per second: {1000 * np.mean(times):.1f} ms without a route " +
          f"(worst {1000 * max(times):.0f}), {1000 * np.mean(route):.1f} ms with one (worst {1000 * max(route):.0f}), {peak / 1e6:.1f} MB traced")
    assert np.mean(times) < 0.03 and np.mean(route) < 0.03 and peak < 60e6


class TestBuilder(MapTestCase):
  XML = """<?xml version="1.0"?><osm version="0.6">
    <node id="1" lat="40.0000" lon="-95.0"/><node id="2" lat="40.0010" lon="-95.0"><tag k="highway" v="stop"/></node>
    <node id="3" lat="40.0020" lon="-95.0"/><node id="4" lat="40.0005" lon="-95.0003"><tag k="addr:housenumber" v="12"/>
    <tag k="addr:street" v="North Main Street"/><tag k="addr:city" v="Springfield"/></node>
    <way id="10"><nd ref="1"/><nd ref="2"/><nd ref="3"/><tag k="highway" v="residential"/><tag k="name" v="Main Street"/></way>
    <way id="11"><nd ref="1"/><nd ref="3"/><tag k="highway" v="footway"/></way>
  </osm>"""

  def test_from_an_openstreetmap_file(self):
    source = self.folder / "small.osm"
    source.write_text(self.XML)
    stats = builder.build(source, self.folder / ("small" + md.SUFFIX))
    assert (stats["edges"], stats["controls"], stats["addresses"]) == (1, 1, 1), stats
    with self.assertRaises(SystemExit):
      builder.build(source, self.folder / ("none" + md.SUFFIX), (0.0, 0.0, 1.0, 1.0))


if __name__ == "__main__":
  unittest.main()
