"""Address search in the map on the device: found however it is typed, and never in the way of the online search."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import geocode, map_details as md, offline_search
from openpilot.tools.whiskers import map_details as builder

# public buildings' style of address, made up
HOUSES = [("1200", "North Main Street", "Springfield", "IL", "62701", 39.80, -89.65),
          ("1200", "Main Street", "Riverton", "IL", "62561", 39.84, -89.54),
          ("1210", "North Main Street", "Springfield", "IL", "62701", 39.801, -89.65),
          ("45", "West Martin Luther King Junior Boulevard", "", "", "", 39.79, -89.66),
          ("7", "Fifth Avenue", "Springfield", "IL", "", 39.81, -89.64),
          ("300", "Elm Court", "Riverton", "MO", "", 39.85, -89.53)]


def make(folder: Path) -> None:
  build = builder.Builder()
  build.add(("way", [1, 2], [(-89.66, 39.79), (-89.53, 39.85)], {"highway": "residential"}))
  build.add(("way", [3, 4], [(-89.70, 39.70), (-89.70, 39.71)], {"highway": "residential", "name": "Larkspur Lane"}))  # no house on it
  build.add(("way", [5, 6], [(-89.655, 39.80), (-89.655, 39.801)], {"highway": "residential", "name": "Aster Way"}))  # in Springfield
  for number, street, city, state, postcode, lat, lon in HOUSES:
    build.add_address(lat, lon, {"addr:housenumber": number, "addr:street": street, "addr:city": city, "addr:state": state,
                                 "addr:postcode": postcode})
  build.write(folder / ("town" + md.SUFFIX))


class SearchTestCase(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    make(self.folder)

  def find(self, query: str, near=None) -> list:
    return offline_search.search(query, near, self.folder)


class TestSpelling(SearchTestCase):
  def test_however_it_is_typed(self):
    for query in ("1200 North Main Street, Springfield, IL 62701", "1200 n main st springfield illinois", "1200 N. Main St.",
                  "1200 main, springfield", "1200 Nrth Main Street Springfield", "1200 NORTH MAIN STRET SPRINGFEILD"):
      first = self.find(query)[0]
      assert (first.name, first.details, first.note) == ("1200 North Main Street", "Springfield, IL 62701", ""), (query, first)

  def test_words_that_mean_a_number_or_a_person(self):
    assert self.find("7 5th ave")[0].name == "7 Fifth Avenue"
    assert self.find("45 w martin luther king jr blvd")[0].name == "45 West Martin Luther King Junior Boulevard"

  def test_the_nearer_one_first(self):
    names = [f.details for f in self.find("1200 main st", near=(39.84, -89.54))]
    assert names[0] == "Riverton, IL 62561" and len(names) == 2, names

  def test_not_quite_what_was_asked(self):
    closest = self.find("1204 North Main Street Springfield")[0]
    assert closest.name == "1200 North Main Street" and closest.note == "the map has no number 1204 here"
    assert self.find("300 Elm Court, Riverton, IL")[0].note == "not in Illinois"
    assert self.find("9999 Main Street, Riverton")[0].details == "Riverton, IL 62561", "the closest house in the town asked for"

  def test_a_street_without_a_number(self):
    assert [(f.name, f.details) for f in self.find("elm ct")] == [("Elm Court", "Riverton, MO")]

  def test_nothing(self):
    for query in ("coffee", "1200 Nothing Road", "", "12", "street"):
      assert self.find(query) == [] or query == "street", query

  def test_a_road_without_houses(self):
    near = (39.72, -89.70)
    for query in ("3 Larkspur Lane", "3 larkspur ln, springfield il"):
      assert self.find(query, near) == []
      road, = offline_search.roads_near(query, near, self.folder)
      assert road.name == "Larkspur Lane" and road.note.startswith("the map has the road, but no number 3")
      assert ("which town" in road.note) is ("springfield" in query) and abs(road.latitude - 39.705) < 0.006
    for query, where in (("3 Larkspur Lane", (41.0, -89.70)), ("3 Lark Lane", near), ("3 Lane", near), ("3", near)):
      assert offline_search.roads_near(query, where, self.folder) == [], query

  def test_the_town_of_a_road_without_houses(self):
    near = (39.83, -89.60)  # between the two towns
    for query in ("9 aster way", "9 Aster Way, Springfield, IL", "9 aster way springfeild"):
      road, = offline_search.roads_near(query, near, self.folder)
      assert (road.name, road.details) == ("Aster Way", "Springfield, IL"), query
    assert offline_search.roads_near("9 Aster Way, Riverton, IL", near, self.folder) == [], "that is another town's"

  def test_bad_files(self):
    (self.folder / ("broken" + md.SUFFIX)).write_bytes(b"not a database")
    assert self.find("7 fifth avenue")[0].name == "7 Fifth Avenue"
    assert offline_search.search("7 fifth avenue", folder=self.folder / "missing") == []


class TestWithTheOnlineSearch(SearchTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.params.put("NavGeocoder", "photon", block=True)
    patcher = patch.object(offline_search, "media_dir", lambda: self.folder)
    patcher.start()
    self.addCleanup(patcher.stop)

  def search(self, online):
    with patch.object(geocode, "_get", side_effect=online):
      return geocode.search("1200 n main st", (39.80, -89.65), self.params)

  def offline(self, *args):
    raise geocode.GeocodeError("ConnectionError")

  def test_no_connection(self):
    first = self.search(self.offline)[0]
    assert first.name == "1200 North Main Street" and first.distance < 100 and first.note == ""

  def test_nothing_online(self):
    assert self.search(lambda url, params: {'features': []})[0].name == "1200 North Main Street"

  def test_a_road_whose_houses_nobody_knows(self):
    """The operator's own address, 2026-12-29: the road is on the map, none of its houses is"""
    elsewhere = {'features': [{'geometry': {'coordinates': [-71.0, 42.0]}, 'properties': {
      'countrycode': 'US', 'housenumber': '3', 'street': 'Larkspur Road', 'city': 'Boston', 'state': 'Massachusetts'}}]}
    for online in (self.offline, lambda url, params: {'features': []}, lambda url, params: elsewhere):
      with patch.object(geocode, "_get", side_effect=online):
        first = geocode.search("3 Larkspur Lane, Springfield, IL", (39.72, -89.70), self.params)[0]
      assert first.name == "Larkspur Lane" and "no number 3" in first.note and first.distance < 3000

  def test_online_comes_first(self):
    found = {'features': [{'geometry': {'coordinates': [-89.0, 39.0]}, 'properties': {
      'countrycode': 'US', 'housenumber': '1200', 'street': 'North Main Street', 'name': 'Online'}}]}
    assert [p.name for p in self.search(lambda url, params: found)] == ["Online"]

  def test_setting_off(self):
    self.params.put_bool("WhiskersOfflineSearch", False, block=True)
    with self.assertRaises(geocode.GeocodeError):
      self.search(self.offline)
    assert self.search(lambda url, params: {'features': []}) == []

  def test_default_is_on(self):
    self.params.remove("WhiskersOfflineSearch")
    assert self.search(self.offline)


if __name__ == "__main__":
  unittest.main()
