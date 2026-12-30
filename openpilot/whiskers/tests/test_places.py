"""Businesses, sights and towns in the map on the device: by name, by kind, closest first, and not held up by a weak signal."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import geocode, places
from openpilot.tools.whiskers import map_places as builder

HERE = (44.05, -71.13)
# made up, but for the chains
NODES = [({"amenity": "fast_food", "name": "McDonald's", "brand": "McDonald's", "cuisine": "burger", "addr:housenumber": "10", "addr:street": "Elm Street"},
          44.06, -71.13),
         ({"amenity": "fast_food", "name": "McDonald's"}, 44.40, -71.60),
         ({"amenity": "fast_food", "name": "Dunkin'", "cuisine": "donut;coffee_shop"}, 44.07, -71.13),
         ({"amenity": "cafe", "name": "The Early Bird"}, 44.051, -71.13),
         ({"amenity": "fuel", "brand": "Irving"}, 44.055, -71.13),
         ({"amenity": "fuel"}, 44.052, -71.13),
         ({"amenity": "fuel", "access": "private"}, 44.0501, -71.13),
         ({"shop": "convenience", "name": "7-Eleven"}, 44.08, -71.13),
         ({"shop": "doityourself", "name": "The Home Depot"}, 44.09, -71.13),
         ({"natural": "peak", "name": "Bear Mountain"}, 44.10, -71.20),
         ({"amenity": "bench", "name": "Bear Bench"}, 44.05, -71.13),
         ({"place": "town", "name": "Eastfield"}, 44.05, -71.13),
         ({"place": "town", "name": "Westfield"}, 44.40, -71.60),
         ({"aeroway": "aerodrome", "name": "Eastfield Field International Airport", "iata": "EFX"}, 44.20, -71.13),
         ({"tourism": "hotel", "name": "Field Airport Inn"}, 44.19, -71.13),
         ({"office": "lawyer", "name": "McDonald & Smith"}, 44.051, -71.13),
         ({"amenity": "post_office", "name": "The UPS Store"}, 44.051, -71.13),
         ({"amenity": "post_office", "name": "Eastfield Post Office"}, 44.06, -71.13),
         ({"amenity": "restaurant", "name": "Smoke", "cuisine": "barbecue"}, 44.06, -71.13),
         ({"amenity": "restaurant", "name": "BBQ Shack"}, 44.30, -71.13),
         ({"tourism": "zoo", "name": "Animal Farm"}, 44.15, -71.13),
         ({"leisure": "fitness_centre", "name": "The Zoo"}, 44.051, -71.13),
         ({"shop": "gift", "name": "Westfield Gifts"}, 44.06, -71.14),
         ({"amenity": "restaurant", "name": "Ninety Nine Restaurant & Pub"}, 44.10, -71.13),
         ({"shop": "variety_store", "name": "99 Cent Market"}, 44.055, -71.13),
         ({"shop": "convenience", "name": "Cumberland Farms"}, 44.12, -71.13),
         ({"shop": "carpet", "name": "Dunkins Rugs"}, 44.05, -71.13),
         ({"amenity": "restaurant", "name": "Pizza Corner", "cuisine": "pizza"}, 44.402, -71.60),
         ({"amenity": "restaurant", "name": "Gold House", "cuisine": "pizza", "addr:housenumber": "148;150", "addr:street": "Mill Street"}, 44.401, -71.60),
         ({"amenity": "restaurant", "name": "Oven", "cuisine": "pizza"}, 44.05, -71.14),
         ({"leisure": "park", "name": "Fenmoor"}, 44.15, -71.30),
         ({"leisure": "stadium", "name": "Fenmoor Park"}, 44.17, -71.30),
         ({"natural": "peak", "name": "Mount Example"}, 44.27, -71.30),
         ({"tourism": "museum", "name": "Mount Example Museum"}, 44.06, -71.13),
         ({"place": "village", "name": "Mount Example"}, 42.10, -73.45),
         ({"natural": "peak", "name": "Eastfield"}, 44.0501, -71.13)]


def make(folder: Path) -> None:
  build = builder.Builder()
  for i, (tags, latitude, longitude) in enumerate(NODES):
    build.add(builder.Item(("node", i), latitude, longitude, tags), "nh")
  # a ski area 3 km across, whose parking lot is at its edge
  build.add(builder.Item(("area", 1), 44.10, -71.21, {"landuse": "winter_sports", "name": "Bear Mountain"}, (44.09, -71.23, 44.11, -71.19)), "nh")
  build.add(builder.Item(("area", 2), 44.0905, -71.195, {"amenity": "parking"}, (44.090, -71.196, 44.091, -71.194)), "nh")
  build.write(folder / ("town" + places.SUFFIX))


class PlacesTestCase(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    make(self.folder)
    self.enterContext(patch.object(places, "media_dir", lambda: self.folder))

  def names(self, query: str, near=HERE) -> list[str]:
    return [p.name for p in places.search(query, near)]


class TestNames(PlacesTestCase):
  def test_what_people_call_them(self):
    for query, name in (("dunkins", "Dunkin'"), ("Dunkin's", "Dunkin'"), ("the 99", "Ninety Nine Restaurant & Pub"),
                        ("99 Restaurants", "Ninety Nine Restaurant & Pub"), ("cumbies", "Cumberland Farms"), ("macdonalds", "McDonald's"),
                        ("99 cent market", "99 Cent Market")):
      assert self.names(query)[0] == name, (query, self.names(query))

  def test_words_that_no_name_has(self):
    for query, name in (("mcdonald's drive through", "McDonald's"), ("mcdonalds restaurant", "McDonald's"), ("home depot store", "The Home Depot")):
      found = places.search(query, HERE)
      assert found[0].name == name and not found[0].missing, (query, found)
    assert self.names("cheap gas") == self.names("gas") == self.names("24 hour gas") != []
    assert places.search("dealer", HERE) == [], "such a word alone finds nothing"

  def test_all_that_was_typed_comes_first(self):
    assert self.names("fenmoor park")[:2] == ["Fenmoor Park", "Fenmoor"], "also when the other one is closer"
    found = places.search("mount example", HERE)
    assert (found[0].name, round(found[0].latitude, 2)) == ("Mount Example", 44.27), found
    assert places.search("eastfield", HERE)[0].details == "Town, NH", "but a hill doesn't come before the town of its name"

  def test_however_it_is_typed(self):
    for query in ("McDonald's", "mcdonalds", "MCDONALD’S", "mc donalds", "mcdonlds", "mcdonalds near me", "nearest mcdonalds"):
      found = places.search(query, HERE)
      assert [p.name for p in found] == ["McDonald's"] * 2, (query, found)
      assert found[0].details == "10 Elm Street, Eastfield NH" and found[0].away < 2 < found[1].away
    for query, name in (("dunkin donuts", "Dunkin'"), ("7 eleven", "7-Eleven"), ("homedepot", "The Home Depot"), ("home depot", "The Home Depot")):
      assert self.names(query)[0] == name, query

  def test_in_a_town(self):
    for query in ("mcdonalds westfield", "mcdonalds in Westfield, NH", "McDonald's Westfield New Hampshire"):
      found = places.search(query, HERE)
      assert len(found) == 1 and "Westfield" in found[0].details, (query, found)
    assert places.search("mcdonalds westfield vermont", HERE) == []

  def test_a_town_beats_a_shop_named_after_it(self):
    assert self.names("westfield") == ["Westfield", "Westfield Gifts"]

  def test_a_ski_area_is_driven_to_at_its_parking_lot(self):
    for query in ("bear mountain", "bear mountain ski area", "ski"):
      first = places.search(query, HERE)[0]
      assert first.details.startswith("Ski area") and abs(first.latitude - 44.0905) < 1e-5 and abs(first.longitude + 71.195) < 1e-5, (query, first)

  def test_a_name_with_its_kind(self):
    assert self.names("field airport") == ["Eastfield Field International Airport", "Field Airport Inn"]

  def test_nothing_and_not_quite(self):
    assert self.names("zzzz") == self.names("bench") == self.names("") == self.names("!?") == []
    closest = places.search("early bird bistro", HERE)[0]
    assert (closest.name, closest.missing) == ("The Early Bird", "bistro")

  def test_without_a_position(self):
    assert self.names("mcdonalds", None) == ["McDonald's"] * 2


class TestKinds(PlacesTestCase):
  def test_closest_first(self):
    assert self.names("gas") == self.names("gas station near me") == ["Gas station", "Irving"]
    assert self.names("coffee") == ["The Early Bird", "Dunkin'"]
    assert self.names("hardware store") == ["The Home Depot"]

  def test_what_people_mean(self):
    assert self.names("mcdonald")[0] == "McDonald's"  # not the lawyer next door
    assert self.names("post office") == ["Eastfield Post Office"]
    assert self.names("bbq")[0] == "Smoke"
    assert self.names("zoo") == ["Animal Farm"]
    assert self.names("mexican food") == []

  def test_in_a_town(self):
    for query in ("fast food in westfield", "fast food westfield nh"):
      found = places.search(query, HERE)
      assert len(found) == 1 and "Westfield" in found[0].details, (query, found)
    for query in ("pizza in westfield", "pizza westfield", "pizza westfield nh"):  # not only those that have it in their name
      found = places.search(query, HERE)
      assert [(p.name, p.details) for p in found] == [("Gold House", "148 Mill Street, Westfield NH"),
                                                      ("Pizza Corner", "Restaurant, Westfield NH")], (query, found)


class TestFiles(PlacesTestCase):
  def test_unreadable_or_missing(self):
    (self.folder / ("broken" + places.SUFFIX)).write_bytes(b"not a database, but long enough to look at")
    assert self.names("gas")
    for file in self.folder.iterdir():
      file.unlink()
    assert self.names("gas") == []

  def test_the_same_place_in_two_extracts(self):
    build = builder.Builder()
    for _ in range(2):
      build.add(builder.Item(("node", 1), 44.0, -71.0, {"amenity": "cafe", "name": "Border Cafe"}), "nh")
    assert len(build.places) == 1


class TestTogether(PlacesTestCase):
  """With the services: geocode.search() is what the screen and the phone page call."""
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.release = threading.Event()
    self.addCleanup(self.release.set)

  def online(self, answer):
    self.enterContext(patch.object(geocode, "_providers", lambda near, params: [("mapbox", answer)]))

  def no_signal(self, query):
    raise geocode.GeocodeError("no connection")

  def test_no_signal(self):
    self.online(self.no_signal)
    first = geocode.search("McDonald's", HERE, self.params)[0]
    assert (first.name, first.details, first.note) == ("McDonald's", "10 Elm Street, Eastfield NH", "") and 1000 < first.distance < 1300
    with self.assertRaises(geocode.GeocodeError):
      geocode.search("zzzz", HERE, self.params)

  def test_a_weak_signal_is_not_waited_for(self):
    self.online(lambda query: self.release.wait(20) and [])
    with patch.object(geocode, "PATIENCE", 0.2), patch.object(geocode, "LONGEST", 1.0):
      start = time.monotonic()
      assert geocode.search("gas", HERE, self.params)[0].name == "Gas station"
      assert time.monotonic() - start < 0.8
      with self.assertRaises(geocode.GeocodeError):  # nobody knows it: longer, but not forever
        geocode.search("zzzz", HERE, self.params)
      assert time.monotonic() - start < 3.0

  def test_both_know_some(self):
    far_away = geocode.Place("McDonald", "New Jersey", 40.0, -74.0)
    self.online(lambda query: [far_away, geocode.Place("McDonald's", "10 Elm St, Eastfield, New Hampshire", 44.0605, -71.13, kinds="fast_food"),
                               geocode.Place("McDonald's", "1 New Rd, Eastfield, New Hampshire", 44.08, -71.13, kinds="fast_food")])
    found = geocode.search("mcdonalds", HERE, self.params)
    assert [round(p.latitude, 4) for p in found] == [44.0605, 44.08, 44.4, 40.0], found

  def test_all_that_was_typed_comes_first(self):
    self.online(lambda query: [geocode.Place("Fenmoor", "Eastfield, New Hampshire", 44.14, -71.30, kinds="park"),
                               geocode.Place("Fenmoor Park", "4 Elm St, Eastfield, New Hampshire", 44.1701, -71.30, kinds="stadium")])
    assert geocode.search("fenmoor park", HERE, self.params)[0].name == "Fenmoor Park"

  def test_hours_are_not_a_house_number(self):
    asked = []
    self.online(lambda query: asked.append(query) or [geocode.Place("24 Gas", "24 Hour Rd, Melbourne", -37.8, 145.0, house="24")])
    for query in ("24 hour gas", "24hr gas", "gas open 24 hours", "gas 24/7"):
      assert geocode.search(query, HERE, self.params)[0].name == "Gas station", query
    assert asked == ["gas"] * 4
    geocode.search("24 Elm Street, Eastfield NH", HERE, self.params)
    assert asked[-1] == "24 Elm Street, Eastfield NH", "a house number stays"

  def test_a_town_that_both_know(self):
    self.online(lambda query: [geocode.Place("Westfield", "New Hampshire, United States", 44.401, -71.601)])
    assert [p.name for p in geocode.search("westfield", HERE, self.params)] == ["Westfield", "Westfield Gifts"]

  def test_near_me_is_not_maine(self):
    asked = []
    self.online(lambda query: asked.append(query) or [])
    geocode.search("coffee near me", HERE, self.params)
    assert asked == ["coffee"]

  def test_an_address_stays_an_address(self):
    house = geocode.Place("10 Elm Street", "Eastfield, New Hampshire", 44.06, -71.13, house="10", street="Elm Street", town="Eastfield", state="nh")
    self.online(lambda query: [house])
    assert geocode.search("10 Elm Street, Eastfield, NH", HERE, self.params) == [house]

  def test_switched_off(self):
    self.params.put_bool("WhiskersOfflineSearch", False, block=True)
    self.online(lambda query: [])
    assert geocode.search("gas", HERE, self.params) == []


if __name__ == "__main__":
  unittest.main()
