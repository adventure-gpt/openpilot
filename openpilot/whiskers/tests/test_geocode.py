"""Address search: the query read the same however it is typed, and the answer checked against it.

geocode_responses.json holds trimmed answers of Photon and Nominatim for public addresses (libraries, ordinary streets),
recorded once. Map data © OpenStreetMap contributors (ODbL). The Mapbox answers here are written by hand.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import address, geocode

RECORDED = json.loads(Path(__file__).with_name("geocode_responses.json").read_text(encoding="utf-8"))


class Services:
  """Answers like the recorded services, and keeps what was asked."""

  def __init__(self, responses: dict | None = None, fail: tuple[str, ...] = ()):
    self.responses, self.fail = RECORDED if responses is None else responses, fail
    self.asked: list[tuple[str, str]] = []

  def __call__(self, url: str, params: dict):
    name = next(n for n in ('mapbox', 'photon', 'nominatim') if n in url)
    self.asked.append((name, params['q']))
    if name in self.fail:
      raise geocode.GeocodeError("HTTP 503")
    empty = [] if name == 'nominatim' else {'features': []}
    return next((v for q, v in self.responses.items() if address.plain(q) == address.plain(params['q'])), {}).get(name, empty)


def photon(lat: float, lon: float, **properties) -> dict:
  return {'geometry': {'coordinates': [lon, lat]}, 'properties': {'countrycode': 'US', **properties}}


def mapbox(lat: float, lon: float, kind: str, name: str, number: str, street: str, town: str, state: str) -> dict:
  return {'geometry': {'coordinates': [lon, lat]}, 'properties': {
    'feature_type': kind, 'name': name, 'place_formatted': f"{town}, {state}", 'context': {
      'address': {'address_number': number, 'street_name': street}, 'place': {'name': town},
      'region': {'region_code': state}, 'country': {'country_code': 'US'}}}}


class TestReadingTheQuery(unittest.TestCase):
  def test_every_state_reads_the_same_however_it_is_written(self):
    for code, name in address.US_STATES.items():
      wanted = address.parse(f"12 Elm Street Springfield {name}")
      self.assertEqual((wanted.number, wanted.state, wanted.words), ('12', code, ('elm', 'st', 'springfield')), name)
      for written in (name.lower(), name.upper(), code.upper(), f"{code.upper()} 01234", f"{name}, USA", name.replace(' ', '')):
        got = address.parse(f"12 Elm Street, Springfield, {written}")
        self.assertEqual((got.state, got.words), (code, wanted.words), written)
      self.assertEqual(address.parse(f"12 Elm Street Springfield {code}").canonical, wanted.canonical, code)

  def test_common_abbreviations(self):
    for written, code in (("N.H.", 'nh'), ("Mass", 'ma'), ("Mass.", 'ma'), ("Conn", 'ct'), ("Calif.", 'ca'), ("Penn", 'pa'), ("D.C.", 'dc'),
                          ("Fla", 'fl'), ("W.Va", 'wv')):
      self.assertEqual(address.parse(f"5 Oak Road Milford {written}").state, code, written)

  def test_words_that_are_not_a_state(self):
    for query in ("12 Oak Ct", "10 Main St NE", "100 Delaware Street", "2500 Virginia Avenue", "12 Main Street Port Washington",
                  "Washington Street", "Washington", "New York", "Kansas City", "coffee"):
      self.assertEqual(address.parse(query).state, '', query)

  def test_state_names_inside_an_address(self):
    for query, state, words in (("2500 Virginia Avenue NW Washington DC", 'dc', ('virginia', 'ave', 'nw', 'washington')),
                                ("New York, New York", 'ny', ('new', 'york')),
                                ("400 Washington Street Seattle Washington", 'wa', ('washington', 'st', 'seattle')),
                                ("10 Main St, Washington", 'wa', ('main', 'st')),
                                ("318 Delaware Street Leavenworth Kansas", 'ks', ('delaware', 'st', 'leavenworth')),
                                ("5 Elm St Hartford CT", 'ct', ('elm', 'st', 'hartford')),
                                ("12 Main Street, Lincoln, NE", 'ne', ('main', 'st', 'lincoln')),
                                ("300 West Virginia Avenue Morgantown West Virginia", 'wv', ('w', 'virginia', 'ave', 'morgantown'))):
      asked = address.parse(query)
      self.assertEqual((asked.state, asked.words), (state, words), query)

  def test_units_and_zip_codes_stay_out_of_the_way(self):
    asked = address.parse("77 Center Street Apt 4B, Salem, Oregon 97301-1234")
    self.assertEqual((asked.number, asked.state, asked.postcode, asked.words), ('77', 'or', '97301', ('ctr', 'st', 'salem')))
    self.assertEqual(asked.canonical, "77 Center Street, Salem, Oregon 97301")

  def test_spellings_of_a_street(self):
    self.assertEqual(address.words("North Saint John's Lane"), address.words("N St Johns Ln"))
    self.assertTrue(address.fit(address.parse("4 Newcastle Road"), '', '4', 'New Castle Road', '', 'nh', '').exact)
    self.assertFalse(address.fit(address.parse("7 Birch Drive Fargo ND"), '', '', 'Birchwood Drive', 'Fargo', 'nd', '').exact)


class TestSearch(OpenpilotTestCase):
  def search(self, query: str, services: Services) -> list[geocode.Place]:
    with patch.object(geocode, '_get', services):
      return geocode.search(query, params=Params())

  def test_a_street_without_the_house_is_not_the_end(self):
    """Photon has these streets but not the house; Nominatim, asked next, has it."""
    for query, number, street in (("520 Spruce Street Rapid City South Dakota", '520', 'North Spruce Street'),
                                  ("318 Delaware Street Leavenworth Kansas", '318', 'Delaware Street'),
                                  ("230 Cedar Street Bozeman Montana", '230', 'Cedar Street')):
      services = Services()
      places = self.search(query, services)
      self.assertEqual((places[0].house, places[0].street, places[0].note), (number, street, ''), query)
      self.assertEqual(places[0].name, f"{number} {street}")  # not just the number
      self.assertNotIn(places[0].name, places[0].details)
      self.assertEqual([name for name, _ in services.asked], ['photon', 'nominatim'])
      self.assertIn('', [p.house for p in places[1:]])  # the bare street is still listed, below

  def test_full_and_short_state_name_give_the_same_answer(self):
    answers = []
    for state in ("South Dakota", "south dakota", "SD", "S.D.", "S. Dak"):
      services = Services()
      places = self.search(f"520 spruce street rapid city {state}", services)
      answers.append([(p.name, p.latitude) for p in places])
      self.assertEqual(services.asked[0][1].lower(), "520 spruce street rapid city, south dakota")
    self.assertTrue(all(a == answers[0] for a in answers))

  def test_an_exact_answer_ends_the_search(self):
    for query in ("901 G Street NW Washington DC", "476 5th Avenue New York, New York", "1000 4th Avenue Seattle Washington",
                  "700 Boylston Street Boston MA"):
      services = Services()
      places = self.search(query, services)
      self.assertEqual((len(services.asked), places[0].note), (1, ''), query)
      self.assertEqual(places[0].house, query.split()[0])

  def test_the_closest_match_says_so(self):
    for query, why in (("300 West Virginia Avenue Morgantown West Virginia", "no number 300"),
                       ("77 Birch Drive Fargo North Dakota", '"birch"')):
      services = Services()
      places = self.search(query, services)
      self.assertTrue(places[0].note.startswith("Closest match: ") and why in places[0].note, (query, places[0].note))
      self.assertTrue(all(not p.note for p in places[1:]))
      self.assertEqual({name for name, _ in services.asked}, {'photon', 'nominatim'})

  def test_the_right_town_without_the_house_beats_the_house_one_town_over(self):
    query = "14 Cedar Lane Milford, New Hampshire"
    responses = {query: {'photon': {'features': [
      photon(42.9, -71.8, type='house', housenumber='14', street='Cedar Lane', city='Keene', state='New Hampshire'),
      photon(42.8, -71.6, type='street', name='Cedar Lane', city='Milford', state='New Hampshire'),
      photon(42.1, -71.5, type='house', housenumber='14', street='Cedar Lane', city='Milford', state='Massachusetts')]}}}
    responses["14 cedar lane, milford, New Hampshire"] = responses[query]  # how a query typed with commas is asked
    for typed in (query, "14 cedar lane, milford, nh", "14 cedar lane milford new hampshire"):
      places = self.search(typed, Services(responses))
      self.assertEqual((places[0].street, places[0].house, places[0].latitude), ('Cedar Lane', '', 42.8), typed)
      self.assertEqual(places[0].note, "Closest match: the map has no number 14 here")

  def test_the_query_as_typed_is_the_second_try(self):
    found = {'features': [photon(40.0, -75.0, type='house', housenumber='9', street='Elm Street', city='Dover', state='Delaware')]}
    services = Services({"9 elm street dover de": {'photon': found}})
    self.assertEqual(self.search("9 elm street dover de", services)[0].note, '')
    self.assertEqual([q for _, q in services.asked], ["9 elm street dover, Delaware"] * 2 + ["9 elm street dover de"])

  def test_mapbox_results_are_checked_too(self):
    query = "9 Cherry Road Dover, New Hampshire"
    services = Services({query: {'mapbox': {'features': [
      mapbox(43.6, -70.4, 'address', '9 Cherry Road', '9', 'Cherry Road', 'Saco', 'ME'),
      mapbox(43.2, -70.9, 'address', '9 Cherry Road', '9', 'Cherry Road', 'Dover', 'NH')]}}})
    Params().put("MapboxToken", "pk.test", block=True)
    places = self.search(query, services)
    self.assertEqual([p.state for p in places], ['nh', 'me'])
    self.assertEqual((len(services.asked), places[0].note), (1, ''))

  def test_a_business_with_its_address_is_what_was_asked_for(self):
    query = "Hardware Store, 9 Cherry Rd, Dover, NH"
    store = mapbox(43.2, -70.9, 'poi', 'Hardware Store', '9', 'Cherry Rd', 'Dover', 'NH')
    services = Services({f"{query.removesuffix(', NH')}, New Hampshire": {'mapbox': {'features': [store]}}})
    Params().put("MapboxToken", "pk.test", block=True)
    places = self.search(query, services)
    self.assertEqual((places[0].name, places[0].note, len(services.asked)), ("Hardware Store", '', 1))

  def test_a_name_alone_is_left_to_the_first_service(self):
    found = {'features': [photon(1, 2, name='Cafe One'), photon(3, 4, name='The Bean')]}
    services = Services({"coffee": {'photon': found}})
    self.assertEqual([p.name for p in self.search("coffee", services)], ['Cafe One', 'The Bean'])
    self.assertEqual(services.asked, [('photon', 'coffee')])

  def test_services_that_fail(self):
    services = Services(fail=('photon',))
    self.assertEqual(self.search("520 Spruce Street Rapid City SD", services)[0].house, '520')
    with self.assertRaises(geocode.GeocodeError):
      self.search("520 Spruce Street Rapid City SD", Services(fail=('photon', 'nominatim')))
    self.assertEqual(self.search("5 Nowhere Road, Alaska", Services()), [])
    self.assertEqual(self.search("5 Nowhere Road, Alaska", Services({"5 Nowhere Road, Alaska": {'photon': {'features': [{}]}}})), [])


if __name__ == "__main__":
  unittest.main()
