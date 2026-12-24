"""Roadwork and weather on the way: what is asked of whom and how often, what is matched to the route, and what the driver hears.

The answers are made by hand in the shape the services give them; no test touches the network."""
import json
import math
import unittest
from datetime import datetime, UTC
from unittest.mock import patch

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE
from openpilot.whiskers import features, notices, processes, roadinfo
from openpilot.whiskers.road_notices import ALERT_TYPE, ROADWORK_AHEAD, SHOW_SECONDS, STALE_SECONDS, RoadNotices, distance_text, panel_note
from openpilot.whiskers.roadinfo import (Cache, Place, RoadInfo, RouteIndex, in_polygon, parse_work_zones, weather_items,
                                         work_zone_items)
from openpilot.whiskers.roadinfod import RoadInfoDaemon
from openpilot.whiskers.tests.test_dm_off import sonata_cp
import itertools

NOW = 1_800_000_000.0
LAT, LON = 40.0, -100.0
EAST = 1.0 / (METERS_PER_DEGREE * math.cos(math.radians(LAT)))  # degrees of longitude in a meter
NORTH = 1.0 / METERS_PER_DEGREE
FEED = "https://example.invalid/wzdx.geojson"
AudibleAlert = messaging.log.SelfdriveState.AudibleAlert


def at(east, north=0.0):
  return [LON + east * EAST, LAT + north * NORTH]


def route(length=10_000.0):
  """Due east."""
  return np.array([at(e) for e in np.arange(0, length + 1, 500)])


def iso(seconds):
  return datetime.fromtimestamp(NOW + seconds, UTC).isoformat()


def zone(identity="a", points=None, impact="some-lanes-closed", direction="eastbound", road="I-70", start=-3600, end=3600,
         kind="work-zone", geometry="LineString"):
  points = [at(3000), at(3300)] if points is None else points
  return {"id": identity, "type": "Feature", "geometry": {"type": geometry, "coordinates": list(points)},
          "properties": {"core_details": {"event_type": kind, "road_names": [road], "direction": direction}, "vehicle_impact": impact,
                         "start_date": iso(start), "end_date": iso(end)}}


def alert(event="Winter Storm Warning", zones=("COZ001",), polygon=None, ends=7200, onset=-600, severity="Severe", status="Actual",
          message="Alert", sender="NWS Test"):
  return {"geometry": {"type": "Polygon", "coordinates": [polygon]} if polygon else None,
          "properties": {"event": event, "geocode": {"UGC": list(zones)}, "ends": iso(ends), "onset": iso(onset), "severity": severity,
                         "status": status, "messageType": message, "senderName": sender}}


def square(east, size=500.0):
  return [at(east - size, -size), at(east + size, -size), at(east + size, size), at(east - size, size), at(east - size, -size)]


POINT = {"properties": {"forecastZone": "https://api.weather.gov/zones/forecast/COZ001", "county": "https://api.weather.gov/zones/county/COC001",
                        "forecastHourly": "https://api.weather.gov/gridpoints/BOU/1,2/forecast/hourly",
                        "relativeLocation": {"properties": {"state": "CO"}}}}
REGISTRY = [{"state": "colorado", "issuingorganization": "Colorado DOT", "needapikey": False, "active": True, "url": {"url": FEED}},
            {"state": "colorado", "issuingorganization": "Keyed", "needapikey": True, "active": True, "url": {"url": "https://example.invalid/key"}},
            {"state": "colorado", "issuingorganization": "Old", "needapikey": False, "active": False, "url": {"url": "https://example.invalid/old"}},
            {"state": "colorado", "issuingorganization": "Plain", "needapikey": False, "active": True, "url": "http://example.invalid/plain"},
            {"state": "New Hampshire, Vermont, Maine", "needapikey": False, "active": True, "url": {"url": "https://example.invalid/ne"}}]


class Services:
  """Stands in for the three kinds of server, and remembers what was asked."""

  def __init__(self, alerts=(), zones=()):
    self.alerts, self.zones = list(alerts), list(zones)
    self.asked: list[str] = []
    self.down = False

  def __call__(self, url, max_bytes):
    self.asked.append(url)
    if self.down:
      raise ConnectionError
    if "/points/" in url:
      body = POINT
    elif "/alerts/" in url:
      body = {"features": self.alerts}
    elif url == roadinfo.REGISTRY:
      body = REGISTRY
    elif url == FEED:
      body = {"features": self.zones}
    elif "/forecast/hourly" in url:
      body = {"properties": {"periods": [{"startTime": iso(0), "endTime": iso(3600), "temperature": 30, "temperatureUnit": "F",
                                          "shortForecast": "Light Snow"}]}}
    else:
      return 404, b""
    data = json.dumps(body).encode()
    assert len(data) <= max_bytes
    return 200, data


class Clock:
  def __init__(self):
    self.now = NOW

  def __call__(self):
    return self.now


class TestCache(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.clock, self.asked, self.answer = Clock(), [], (200, b'{"a": 1}')

    def http(url, max_bytes):
      self.asked.append(url)
      if isinstance(self.answer, Exception):
        raise self.answer
      return self.answer
    self.cache = Cache(http=http, clock=self.clock)

  def get(self, ttl=600.0, max_age=3600.0):
    return self.cache.json("https://example.invalid/x", ttl, max_age, 1000)

  def test_kept_and_asked_again_only_when_old(self):
    assert self.get() == {"a": 1}
    self.clock.now += 599
    assert self.get() == {"a": 1} and len(self.asked) == 1
    self.clock.now += 2
    assert self.get() == {"a": 1} and len(self.asked) == 2
    assert Cache(http=self.cache.http, clock=self.clock).json("https://example.invalid/x", 600, 3600, 1000) == {"a": 1}, "also after a restart"
    assert len(self.asked) == 2

  def test_never_more_than_once_in_five_minutes(self):
    assert self.get(ttl=0) == {"a": 1}
    for _ in range(29):
      self.clock.now += 10
      self.get(ttl=0)
    assert len(self.asked) == 1

  def test_backs_off_and_survives_no_connection(self):
    assert self.get(ttl=60) == {"a": 1}
    self.answer = ConnectionError()
    tried = []
    for minute in range(1, 200):
      self.clock.now = NOW + 60 * minute
      self.get(ttl=60)
      tried += [minute] * (len(self.asked) - 1 - len(tried))
    gaps = [b - a for a, b in itertools.pairwise(tried)]
    assert gaps[:4] == [10, 20, 40, 80] and max(gaps) == 80, gaps
    assert self.get(ttl=60, max_age=1e9) == {"a": 1}, "the last answer while it is fresh enough"
    assert self.get(ttl=60, max_age=3600) is None, "and nothing once it is too old"

  def test_no_answer_ever(self):
    self.answer = (503, b"down")
    assert self.get() is None
    self.clock.now += 100
    assert self.get() is None and len(self.asked) == 1

  def test_garbage_answer(self):
    self.answer = (200, b"<html>")
    assert self.get() is None

  def test_download_limits(self):
    with self.assertRaises(ValueError):
      roadinfo.download("http://example.invalid", 10)

    class Big:
      url, status_code = "https://example.invalid", 200

      def __enter__(self):
        return self

      def __exit__(self, *args):
        pass

      def iter_content(self, size):
        yield b"x" * 100

    with patch("requests.get", return_value=Big()) as get, self.assertRaises(ValueError):
      roadinfo.download("https://example.invalid", 10)
    assert get.call_args.kwargs["headers"] == {"User-Agent": "WhiskersPilot"}, "no contact, name or email"


class TestWorkZones(unittest.TestCase):
  def test_what_counts(self):
    data = {"features": [zone("now"), zone("over", end=-10), zone("tomorrow", start=86400, end=90000), zone("open", impact="all-lanes-open"),
                         zone("detour", kind="detour"), zone("restriction", kind="restriction"),
                         zone("closed", kind="restriction", impact="all-lanes-closed"), zone("nowhere", points=[[999, 999]]),
                         {"properties": None}, "junk"]}
    found = parse_work_zones(data, NOW)
    assert [z.id for z in found] == ["now", "closed"] and found[1].closure and not found[0].closure
    for bad in (None, {}, [], {"features": 3}, {"features": [{}]}):
      assert parse_work_zones(bad, NOW) == []

  def test_old_shape_and_points(self):
    flat = zone("v3", geometry="Point", points=at(100))
    flat["properties"] = {"event_type": "work-zone", "road_names": ["A"], "vehicle_impact": "unknown"} | flat["properties"]
    del flat["properties"]["core_details"]
    flat["geometry"]["coordinates"] = at(100)
    found, = parse_work_zones({"features": [flat]}, NOW)
    assert found.road == "A" and len(found.path) == 1

  def items(self, *zones):
    parsed = parse_work_zones({"features": list(zones)}, NOW)
    return work_zone_items([("DOT", z) for z in parsed], RouteIndex(route()))

  def test_on_the_route(self):
    item, = self.items(zone())
    self.assertAlmostEqual(item.along, 3000, delta=25)
    self.assertAlmostEqual(item.end, 3300, delta=25)
    assert item.kind == "roadwork" and not item.severe and item.road == "I-70" and item.source == "DOT"
    closed, = self.items(zone(impact="all-lanes-closed"))
    assert closed.kind == "closure" and closed.severe and closed.title == "Road Closed"

  def test_other_roads_and_the_other_direction(self):
    assert self.items(zone(points=(at(3000, 200), at(3300, 200)))) == [], "a street 200 m away"
    assert self.items(zone(points=(at(3000, -200), at(3000, 200)), direction="")) == [], "a crossing street"
    assert self.items(zone(points=(at(3300), at(3000)), direction="westbound")) == []
    assert self.items(zone(points=(at(3300), at(3000)), direction="unknown")), "without a direction in the feed it is shown"
    assert self.items(zone(points=[at(5000)], geometry="MultiPoint")), "a single spot"

  def test_one_notice_for_one_stretch(self):
    items = self.items(zone("a", (at(3000), at(3300))), zone("b", (at(3400), at(3800))), zone("c", (at(8000), at(8300))),
                       zone("d", (at(3500), at(3700)), road="Other Rd"))
    assert [(i.road, i.id) for i in items] == [("I-70", "wz:a"), ("Other Rd", "wz:d"), ("I-70", "wz:c")]
    self.assertAlmostEqual(items[0].end, 3800, delta=25)


  def test_a_point_given_twice(self):
    """A route's steps end where the next begins: the direction there is the road's, not that of nothing."""
    doubled = np.repeat(route(), 2, axis=0)
    parsed, = parse_work_zones({"features": [zone(points=[at(3300), at(3000)], direction="westbound")]}, NOW)
    assert RouteIndex(doubled).match(parsed) is None
    assert np.allclose(RouteIndex(doubled).bearing, 90, atol=1)


class TestWeather(unittest.TestCase):
  places = [Place(tuple(at(0)), 0.0, frozenset({"COZ001"}), "CO"), Place(tuple(at(20_000)), 20_000.0, frozenset({"COZ002"}), "CO")]

  def test_zones_and_outlines(self):
    items = weather_items({"features": [alert(zones=("COZ002",)), alert("Tornado Warning", polygon=square(20_000), zones=())]}, self.places, NOW)
    assert sorted((i.title, i.along, i.severe) for i in items) == [("Tornado Warning", 20_000.0, True), ("Winter Storm Warning", 20_000.0, True)]
    assert in_polygon(tuple(at(0)), [square(0)]) and not in_polygon(tuple(at(2000)), [square(0)])
    assert not in_polygon(tuple(at(0)), [square(0), square(0, 100)]), "a hole"

  def test_what_is_left_out(self):
    for kwargs in ({"event": "Heat Advisory", "severity": "Moderate"}, {"ends": -10}, {"onset": 86400, "ends": 90000}, {"status": "Test"},
                   {"message": "Cancel"}, {"zones": ("COZ009",)}):
      assert weather_items({"features": [alert(**kwargs)]}, self.places, NOW) == [], kwargs
    for bad in (None, {}, {"features": "x"}, {"features": [{}, 1, {"properties": None}]}):
      assert weather_items(bad, self.places, NOW) == []

  def test_not_every_advisory_is_severe(self):
    items = weather_items({"features": [alert("Winter Weather Advisory", severity="Moderate"), alert("Dense Fog Advisory", severity="Moderate")]},
                          self.places, NOW)
    assert {i.title: i.severe for i in items} == {"Winter Weather Advisory": False, "Dense Fog Advisory": True}

  def test_updates_are_one_notice(self):
    items = weather_items({"features": [alert(zones=("COZ002",)), alert(zones=("COZ001",), message="Update")]}, self.places, NOW)
    assert len(items) == 1 and items[0].along == 0.0


class TestRoadInfo(OpenpilotTestCase):
  def info(self, **kwargs):
    self.clock, self.services = Clock(), Services(**kwargs)
    return RoadInfo(Cache(http=self.services, clock=self.clock))

  def test_along_the_route(self):
    info = self.info(alerts=[alert()], zones=[zone(), zone("x", impact="all-lanes-closed", points=(at(6000), at(6300)), road="US-6")])
    items = info.lookup(RouteIndex(route()), tuple(at(0)))
    assert [(i.kind, i.title, i.severe) for i in items] == [("weather", "Winter Storm Warning", True), ("closure", "Road Closed", True),
                                                            ("roadwork", "Roadwork", False)]
    assert info.weather_known and info.roadwork_known
    assert [i.kind for i in info.lookup(RouteIndex(route()), tuple(at(5000)), 5000.0)] == ["weather", "closure"], "the passed one is gone"

  def test_what_is_told_to_whom(self):
    info = self.info()
    info.lookup(RouteIndex(route(60_000)), (LON + 0.0012345, LAT + 0.0054321))
    for url in self.services.asked:
      if "/points/" in url:
        lat, lon = url.rsplit("/", 1)[1].split(",")
        assert len(lat.split(".")[1]) == 2 and len(lon.split(".")[1]) == 2, url
      else:
        assert str(int(LAT)) + "." not in url and "-100" not in url, url
    assert f"{roadinfo.WEATHER}/alerts/active?area=CO" in self.services.asked
    assert FEED in self.services.asked and not any(u.endswith(("/key", "/old", "/plain", "/ne")) for u in self.services.asked)
    count = len(self.services.asked)
    info.lookup(RouteIndex(route(60_000)), tuple(at(0)))
    assert len(self.services.asked) == count, "nothing again so soon"
    self.clock.now += 400
    info.lookup(RouteIndex(route(60_000)), tuple(at(0)))
    assert self.services.asked[count:] == [f"{roadinfo.WEATHER}/alerts/active?area=CO"]

  def test_only_a_few_places_at_once(self):
    info = self.info()
    info.lookup(RouteIndex(route(2_000_000)), tuple(at(0)))
    assert sum("/points/" in u for u in self.services.asked) <= roadinfo.MAX_LOOKUPS

  def test_without_a_route(self):
    info = self.info(alerts=[alert()], zones=[zone()])
    item, = info.lookup(None, tuple(at(0)))
    assert item.kind == "weather" and item.along is None
    assert FEED not in self.services.asked, "without a route nobody knows which road"
    assert info.lookup(None, None) == []

  def test_no_connection(self):
    info = self.info(alerts=[alert()], zones=[zone()])
    self.services.down = True
    assert info.lookup(RouteIndex(route()), tuple(at(0))) == [] and not info.weather_known
    info = self.info(alerts=[alert()], zones=[zone()])
    self.clock.now += 1200  # the cache on disk still remembers that it just failed
    assert len(info.lookup(RouteIndex(route()), tuple(at(0)))) == 2
    self.services.down = True
    self.clock.now += 600
    assert len(info.lookup(RouteIndex(route()), tuple(at(0)))) == 2, "the last answers while they are fresh enough"
    self.clock.now += 2 * 86400
    assert info.lookup(RouteIndex(route()), tuple(at(0))) == []

  def test_forecast(self):
    info = self.info()
    assert info.forecast(tuple(at(0)), NOW + 100) == (30.0, "Light Snow")
    assert info.forecast(tuple(at(0)), NOW + 86400) is None


def gps_sm(position=None, coordinates=None):
  sm = messaging.SubMaster(['navRoute', 'gpsLocation', 'gpsLocationExternal'])
  msgs = []
  if coordinates is not None:
    m = messaging.new_message('navRoute', valid=True)
    m.navRoute.coordinates = [{'longitude': float(lon), 'latitude': float(lat)} for lon, lat in coordinates]
    msgs.append(m.as_reader())
  if position is not None:
    m = messaging.new_message('gpsLocationExternal', valid=True)
    m.gpsLocationExternal.hasFix, m.gpsLocationExternal.longitude, m.gpsLocationExternal.latitude = True, position[0], position[1]
    msgs.append(m.as_reader())
  import time
  sm.update_msgs(time.monotonic(), msgs)
  return sm


class TestDaemon(OpenpilotTestCase):
  def daemon(self):
    services = Services(alerts=[alert()], zones=[zone()])
    return RoadInfoDaemon(RoadInfo(Cache(http=services, clock=Clock())))

  def notices(self, daemon):
    msg = daemon.message()
    return msg.valid, [(str(n.kind), n.title, round(n.distance, -2)) for n in msg.whiskersRoadConditions.notices]

  def test_follows_the_car(self):
    d = self.daemon()
    assert self.notices(d) == (False, [])
    d.update(gps_sm(at(0), route()))
    d.look()
    assert self.notices(d) == (True, [("weather", "Winter Storm Warning", 0), ("roadwork", "Roadwork on I-70", 3000)])
    d.update(gps_sm(at(2000)))
    assert self.notices(d)[1][1] == ("roadwork", "Roadwork on I-70", 1000)
    d.update(gps_sm(at(4000)))
    assert [n[0] for n in self.notices(d)[1]] == ["weather"], "passed"

  def test_off_the_route(self):
    d = self.daemon()
    d.update(gps_sm(at(0), route()))
    d.look()
    d.update(gps_sm(at(1000, 500)))
    assert self.notices(d)[1] == [("weather", "Winter Storm Warning", -0.0)], "nothing along a route the car has left"

  def test_a_new_route_drops_what_was_about_the_old_one(self):
    d = self.daemon()
    d.update(gps_sm(at(0), route()))
    d.look()
    d.update(gps_sm(at(0), route(9000)))
    assert self.notices(d)[1] == []


def conditions(*items, valid=True):
  msg = messaging.new_message('whiskersRoadConditions', valid=valid)
  msg.whiskersRoadConditions.notices = [{'kind': kind, 'distance': distance, 'title': title, 'severe': severe, 'id': identity, 'source': 'test'}
                                        for identity, kind, title, distance, severe in items]
  return msg.as_reader()


class TestNotices(unittest.TestCase):
  def setUp(self):
    self.source = RoadNotices()
    self.sm = messaging.SubMaster(['whiskersRoadConditions'])
    self.cs = messaging.new_message('carState').carState
    self.cs.vEgo = 20.0
    self.shown = ""
    self.frame = 0

  def run_for(self, seconds, message=None, heard=True):
    """The alerts of this long, with a new message now and then as roadinfod sends them."""
    out = []
    for i in range(int(seconds / DT_CTRL)):
      self.frame += 1
      self.sm.update_msgs(self.frame * DT_CTRL, [message] if message is not None and i % 1000 == 0 else [])
      alert_ = self.source.update(self.sm, self.cs, False, self.shown, False)
      self.shown = alert_.alert_type if alert_ is not None and heard else ""
      if alert_ is not None:
        out.append(alert_)
    return out

  def test_once_for_each(self):
    message = conditions(("a", "closure", "Road Closed on I-70", 8000, True))
    said = self.run_for(SHOW_SECONDS + 1, message)
    assert said and said[0].alert_type == ALERT_TYPE
    assert (said[0].alert_text_1, said[0].alert_text_2) == ("Road Closed in 5.0 mi", "On I-70")
    assert said[0].audible_alert == AudibleAlert.prompt and said[-1].audible_alert == AudibleAlert.none
    self.assertAlmostEqual(len(said) * DT_CTRL, SHOW_SECONDS, delta=0.1)
    assert self.run_for(30, message) == [], "not again"
    assert self.run_for(1, conditions(("b", "weather", "Blizzard Warning", 0, True)))[0].alert_text_1 == "Blizzard Warning"

  def test_covered_comes_afterwards(self):
    message = conditions(("a", "closure", "Road Closed", 8000, True))
    assert len(self.run_for(20, message, heard=False)) == int(20 / DT_CTRL), "another alert is on the screen: it waits"

  def test_roadwork_within_a_mile_or_so(self):
    message = conditions(("a", "roadwork", "Roadwork on I-70", ROADWORK_AHEAD + 400, False))
    assert self.run_for(5, message) == []
    said = self.run_for(20, None)  # the car drives on, between two messages
    assert said and said[0].alert_text_1.startswith("Roadwork in 1.2 mi") and said[0].audible_alert == AudibleAlert.none

  def test_stale_invalid_and_unknown(self):
    message = conditions(("a", "closure", "Road Closed", 8000, True))
    self.run_for(0.1, message)
    assert self.run_for(1, None)
    self.setUp()
    assert self.run_for(1, conditions(("a", "closure", "Road Closed", 8000, True), valid=False)) == []
    assert self.run_for(1, conditions(("a", "roadwork", "Roadwork", -1, False))) == []
    self.setUp()
    self.run_for(0.1, message)
    self.source.told.clear()
    self.run_for(STALE_SECONDS + 1, None)
    assert self.source.notices == []

  def test_texts(self):
    assert distance_text(120, False) == "400 ft" and distance_text(1609, False) == "1.0 mi" and distance_text(40_000, False) == "25 mi"
    assert distance_text(420, True) == "400 m" and distance_text(2500, True) == "2.5 km"
    message = conditions(("a", "roadwork", "Roadwork on I-70", 900, False), ("b", "weather", "Flood Warning", 30_000, True))
    assert panel_note(message.whiskersRoadConditions, True, False) == "Roadwork in 0.6 mi"
    assert panel_note(message.whiskersRoadConditions, False, False) == ""


class TestSetting(OpenpilotTestCase):
  def test_off_by_default(self):
    params = Params()
    assert not features.on(params, "WhiskersRoadConditions")
    params.put_bool("NavigationEnabled", True, block=True)
    CP = sonata_cp()
    assert not processes.road_conditions(True, params, CP)
    off = notices.Notices(params)
    assert not off.on["WhiskersRoadConditions"]
    params.put_bool("WhiskersRoadConditions", True, block=True)
    assert processes.road_conditions(True, params, CP) and not processes.road_conditions(False, params, CP)
    params.put_bool("NavigationEnabled", False, block=True)
    assert not processes.road_conditions(True, params, CP)


if __name__ == "__main__":
  unittest.main()
