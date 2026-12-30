"""Usual routes and the trip preview, with made-up drives between made-up places."""
import json
import math
import unittest
from http import HTTPStatus
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import requests

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import destinations, trip_preview, usual_routes
from openpilot.selfdrive.navigation.navd import RouteEngine
from openpilot.selfdrive.navigation.providers import MapboxDirections, RouteRequest, ValhallaRouting
from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE
from openpilot.tools.whiskers.pipeline import habits
from openpilot.whiskers import features, navpreview
from openpilot.whiskers.navweb import page
import itertools

LAT, LON = 40.0, -100.0


def at(east, north=0.0) -> list:
  return [LON + east / (METERS_PER_DEGREE * math.cos(math.radians(LAT))), LAT + north / METERS_PER_DEGREE]


def line(*corners, step=50.0) -> list:
  """(longitude, latitude) points through corners given as (east, north) meters."""
  out = []
  for a, b in itertools.pairwise(corners):
    n = max(int(math.dist(a, b) / step), 1)
    out += [at(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]
  return out + [at(*corners[-1])]


DIRECT = line((0, 0), (5000, 0))
BACK_WAY = line((0, 0), (500, 0), (500, 800), (4500, 800), (4500, 0), (5000, 0))  # 32% longer in distance


def steps(coords, duration=400.0, name="Main St", classes=(), mode="driving"):
  distance = float(sum(math.dist(*(((p[0] - LON) * 85_000, (p[1] - LAT) * 111_000) for p in pair)) for pair in itertools.pairwise(coords)))
  return [{'geometry': {'coordinates': coords}, 'distance': distance, 'duration': duration, 'name': name, 'mode': mode,
           'intersections': [{'classes': list(classes)}], 'bannerInstructions': []},
          {'geometry': {'coordinates': [coords[-1], coords[-1]]}, 'distance': 0, 'duration': 0, 'bannerInstructions': []}]


def drive(coords, recorder=None, start=1_000_000.0):
  """A drive along coordinates, one fix every 2 s, then the car is turned off and the next start files it."""
  clock = [start]
  recorder = recorder or usual_routes.TripRecorder(clock=lambda: clock[0])
  recorder.clock = lambda: clock[0]
  for lon, lat in coords:
    clock[0] += 2
    recorder.add(lat, lon)
  recorder.saved = 0
  recorder.add(coords[-1][1], coords[-1][0])
  usual_routes.TripRecorder(clock=lambda: clock[0] + 3600)


class Router:
  """Returns the direct way, or the way through whatever it is asked to pass."""
  name = "fake"

  def __init__(self, via_duration=420.0):
    self.asked: list[RouteRequest] = []
    self.via_duration = via_duration

  def route(self, request):
    return self.routes(request)[0]

  def routes(self, request):
    self.asked.append(request)
    if request.via:
      return [steps(BACK_WAY, self.via_duration)]
    return [steps(DIRECT)] + ([steps(BACK_WAY, 500.0)] if request.alternatives else [])


REQUEST = RouteRequest(tuple(at(0)), tuple(at(5000)))


class TestLearning(OpenpilotTestCase):
  def test_after_three_drives(self):
    router = Router()
    plain = steps(DIRECT)
    for i in range(3):
      assert usual_routes.usual_way(REQUEST.origin, REQUEST.destination) is None, f"after {i} drives"
      drive(BACK_WAY, start=1e6 + i * 1e5)
    way = usual_routes.usual_way(REQUEST.origin, REQUEST.destination)
    assert way is not None and way[:, 1].max() > at(0, 700)[1]
    assert usual_routes.usual_way(tuple(at(2000, 800)), REQUEST.destination) is not None, "asked on the way: the rest of it"
    assert usual_routes.usual_way(tuple(at(0, -3000)), REQUEST.destination) is None
    assert usual_routes.usual_way(REQUEST.origin, tuple(at(9000))) is None
    chosen = usual_routes.prefer(router, REQUEST, plain)
    assert chosen is not plain and 1 <= len(router.asked[-1].via) <= 2
    for _, lat, _ in router.asked[-1].via:
      assert lat > at(0, 700)[1], "a point on the way that is usually taken"

  def test_not_much_longer(self):
    for i in range(3):
      drive(BACK_WAY, start=1e6 + i * 1e5)
    plain = steps(DIRECT)
    assert usual_routes.prefer(Router(via_duration=441.0), REQUEST, plain) is plain, "more than 10% longer"
    long_plain = steps(DIRECT, duration=4000.0)
    assert usual_routes.prefer(Router(via_duration=4310.0), REQUEST, long_plain) is long_plain, "more than 5 minutes longer"

  def test_the_usual_way_is_the_one_taken_most(self):
    for i, way in enumerate((DIRECT, BACK_WAY, DIRECT, BACK_WAY, DIRECT, BACK_WAY)):
      drive(way, start=1e6 + i * 1e5)
    assert usual_routes.usual_way(REQUEST.origin, REQUEST.destination) is None, "neither is taken more than half of the time"
    drive(DIRECT, start=2e6)
    router = Router()
    plain = steps(DIRECT)
    assert usual_routes.prefer(router, REQUEST, plain) is plain and not router.asked, "the router's way already"

  def test_bounded_private_and_forgotten(self):
    for i in range(usual_routes.MAX_PAIRS + 5):
      usual_routes.learn([[LAT + i * 0.01, LON], [LAT + i * 0.01, LON + 0.02], [LAT + i * 0.01, LON + 0.04]], float(i))
    stored = json.loads((usual_routes.folder() / "routes.json").read_text())
    assert len(stored) == usual_routes.MAX_PAIRS
    assert not str(usual_routes.folder()).startswith(Paths.log_root() + "/"), "not among the recordings, which are uploaded and copied"
    for i in range(10):
      usual_routes.learn([[LAT, LON], [LAT + 0.01 * (i + 1), LON + 0.02], [LAT, LON + 0.04]], 100.0 + i)
    assert all(len(pair["ways"]) <= usual_routes.MAX_WAYS for pair in json.loads((usual_routes.folder() / "routes.json").read_text()))
    usual_routes.forget()
    assert not usual_routes.folder().exists() and usual_routes.usual_way(REQUEST.origin, REQUEST.destination) is None

  def test_short_drives_and_long_ones(self):
    drive(line((0, 0), (800, 0)))
    assert not (usual_routes.folder() / "routes.json").exists()
    recorder = usual_routes.TripRecorder(clock=lambda: 1.0)
    for i in range(3000):
      recorder.add(LAT, LON + i * 0.003)
    assert len(recorder.points) <= usual_routes.MAX_POINTS + 1

  def test_a_restarted_navd_goes_on_with_the_drive(self):
    clock = [1e6]
    first = usual_routes.TripRecorder(clock=lambda: clock[0])
    for lon, lat in DIRECT[:40]:
      clock[0] += 2
      first.add(lat, lon)
    clock[0] += 10
    again = usual_routes.TripRecorder(clock=lambda: clock[0])
    assert len(again.points) > 3

  def test_broken_files(self):
    usual_routes.folder().mkdir(parents=True)
    (usual_routes.folder() / "routes.json").write_text("[{}, 3, null]")
    (usual_routes.folder() / "drive.json").write_text("{not json")
    assert usual_routes.usual_way(REQUEST.origin, REQUEST.destination) is None
    usual_routes.TripRecorder().add(float('nan'), 0.0)
    plain = steps(DIRECT)
    assert usual_routes.prefer(Router(), REQUEST, plain) is plain


class TestFromTheComputer(OpenpilotTestCase):
  """What tools/whiskers/pipeline/habits.py learned from the recordings, as the device reads it."""

  def setUp(self):
    self.addCleanup(usual_routes.forget)
    trips = [{"start": 1.9e9 + day * 86400, "stop": 1.9e9 + day * 86400 + 600, "km": 6.6, "line": [[lat, lon] for lon, lat in BACK_WAY]} for day in range(3)]
    self.known = habits.understand(trips, {"Shop": (BACK_WAY[-1][1], BACK_WAY[-1][0])})

  def install(self):
    usual_routes.folder().mkdir(parents=True, exist_ok=True)
    (usual_routes.folder() / "routes.json").write_text(json.dumps(habits.for_device(self.known)))

  def test_is_the_usual_way(self):
    self.install()
    way = usual_routes.usual_way(tuple(BACK_WAY[0]), tuple(BACK_WAY[-1]))
    self.assertLess(usual_routes.distances(way, np.array(BACK_WAY)).max(), 20)
    self.assertTrue(usual_routes.via_points(np.array(DIRECT), way))

  def test_the_next_drive_adds_to_it(self):
    self.install()
    usual_routes.learn([[round(lat, 4), round(lon, 4)] for lon, lat in BACK_WAY], 2e9)
    pairs = json.loads((usual_routes.folder() / "routes.json").read_text())
    self.assertEqual((len(pairs), pairs[0]["ways"][0]["count"], pairs[0]["name"]), (1, 4, "Shop"))

  def test_named_place_is_offered_only_with_the_setting(self):
    self.install()
    params = Params()
    params.put_bool("WhiskersUsualRoutes", False, block=True)
    self.assertEqual(destinations.recents(params), [])
    params.put_bool("WhiskersUsualRoutes", True, block=True)
    self.assertEqual([p["place_name"] for p in destinations.recents(params)], ["Shop"])
    self.assertIsNone(params.get("NavRecents"))
    destinations.set_destination(params, destinations.recents(params)[0])
    self.assertEqual(len(destinations.recents(params)), 1)

  def test_broken_file(self):
    usual_routes.folder().mkdir(parents=True, exist_ok=True)
    for text in ("[]", "[3]", '[{"name": "x"}]', '[{"name": "x", "spot": ["a", 1], "ways": [{"count": 9}]}]', '[{"name": "x", "spot": [1, 1], "ways": 5}]'):
      (usual_routes.folder() / "routes.json").write_text(text)
      self.assertEqual(usual_routes.named_places(), [])


class TestNavd(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    sm = MagicMock()
    sm.frame = 1
    self.engine = RouteEngine(sm, MagicMock(), params=self.params)
    self.engine.last_position = tuple(at(0))
    self.router = Router()
    patcher = patch("openpilot.selfdrive.navigation.navd.make_providers", return_value=[self.router])
    patcher.start()
    self.addCleanup(patcher.stop)

  def learned(self):
    for i in range(3):
      drive(BACK_WAY, start=1e6 + i * 1e5)

  def test_off_nothing_changes(self):
    self.params.put_bool("WhiskersUsualRoutes", False, block=True)
    assert not features.on(self.params, "WhiskersUsualRoutes")
    self.learned()
    self.engine.calculate_route(tuple(at(5000)))
    assert [r.via for r in self.router.asked] == [()]
    gps = MagicMock(latitude=LAT, longitude=LON)
    for _ in range(3):
      self.engine.record_drive(gps)
    assert self.engine.recorder is None and not (usual_routes.folder() / "drive.json").exists()

  def test_first_route_only(self):
    self.learned()
    self.params.put_bool("WhiskersUsualRoutes", True, block=True)
    self.engine.calculate_route(tuple(at(5000)))
    assert self.router.asked[-1].via and self.engine.route[0]['geometry']['coordinates'] == BACK_WAY
    self.router.asked.clear()
    self.engine.calculate_route(tuple(at(5000)))  # a missed turn
    assert [r.via for r in self.router.asked] == [()]

  def test_recording(self):
    self.params.put_bool("WhiskersUsualRoutes", True, block=True)
    self.engine.record_drive(MagicMock(latitude=LAT, longitude=LON))
    assert self.engine.recorder is not None and self.engine.recorder.points

  def test_a_chosen_way(self):
    destinations.set_destination(self.params, destinations.make_place(*at(5000)[::-1]))
    trip_preview.choose(self.params, [[*at(2500, 800), 90]])
    self.engine.recompute_route(gps_ok=True)
    assert self.router.asked[-1].via == ((*at(2500, 800), 90.0),)
    self.router.asked.clear()
    self.engine.recompute_hold = 0
    self.engine.step_idx = None  # off the route
    self.engine.recompute_route(gps_ok=True)
    assert [r.via for r in self.router.asked] == [()]

  def test_a_new_choice_recomputes(self):
    destinations.set_destination(self.params, destinations.make_place(*at(5000)[::-1]))
    self.engine.recompute_route(gps_ok=True)
    assert [r.via for r in self.router.asked] == [()]
    trip_preview.choose(self.params, [[*at(2500, 800), 90]])
    self.engine.recompute_hold = 0
    self.engine.recompute_route(gps_ok=True)
    assert len(self.router.asked) == 2 and self.router.asked[-1].via


class TestProviderRequests(unittest.TestCase):
  request = RouteRequest((1., 2.), (3., 4.), bearing=90., via=((5., 6., 180.),), alternatives=True)

  def answer(self, count):
    r = MagicMock(status_code=200)
    r.json.return_value = {'code': 'Ok', 'routes': [{'legs': [{'steps': steps(DIRECT)}]}] * count}
    return r

  def test_mapbox(self):
    with patch.object(requests, 'get', return_value=self.answer(2)) as get:
      assert len(MapboxDirections("tok").routes(self.request)) == 2
    url, params = get.call_args.args[0], get.call_args.kwargs['params']
    assert url.endswith("/1.0,2.0;5.0,6.0;3.0,4.0") and params['waypoints'] == "0;2" and params['bearings'] == "90,90;180,60;"
    with patch.object(requests, 'get', return_value=self.answer(1)) as get:
      MapboxDirections("tok").route(RouteRequest((1., 2.), (3., 4.)))
    params = get.call_args.kwargs['params']
    assert 'waypoints' not in params and 'bearings' not in params and params['alternatives'] == 'false', "as before"

  def test_valhalla(self):
    session = MagicMock()
    session.post.return_value = self.answer(1)
    ValhallaRouting("https://example.invalid", session).routes(self.request)
    body = session.post.call_args.kwargs['json']
    assert [loc.get('type') for loc in body['locations']] == [None, 'through', None] and 'alternates' not in body
    ValhallaRouting("https://example.invalid", session).routes(RouteRequest((1., 2.), (3., 4.), alternatives=True))
    assert session.post.call_args.kwargs['json']['alternates'] == 2


class TestPreview(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.router = Router()
    patcher = patch("openpilot.selfdrive.navigation.trip_preview.make_providers", return_value=[self.router])
    patcher.start()
    self.addCleanup(patcher.stop)

  def destination(self):
    destinations.set_destination(self.params, destinations.make_place(*at(5000)[::-1], "Far Place"))

  def test_needs_a_destination_and_a_position(self):
    with self.assertRaisesRegex(trip_preview.PreviewError, "destination"):
      trip_preview.preview(self.params)
    self.destination()
    with self.assertRaisesRegex(trip_preview.PreviewError, "Where the car is"):
      trip_preview.preview(self.params)

  def test_ways_turns_and_tolls(self):
    self.destination()
    result = trip_preview.preview(self.params, (LAT, LON))
    assert [o.label for o in result.options] == ["Fastest", "Other way"] and result.name == "Far Place" and result.conditions == "off"
    direct, back = result.options
    assert not direct.tight_turns and len(back.tight_turns) >= 2, "square corners"
    assert direct.via is None and back.via and not direct.toll and direct.summary == "Main St"
    assert trip_preview.has_class(steps(DIRECT, classes=["toll"]), 'toll') and trip_preview.has_class(steps(DIRECT, mode="ferry"), 'ferry')
    self.params.put("WhiskersTightTurnAngle", 0, block=True)
    off = trip_preview.preview(self.params, (LAT, LON))
    assert not off.steers and not any(o.tight_turns for o in off.options)

  def test_usual_way_first(self):
    for i in range(3):
      drive(BACK_WAY, start=1e6 + i * 1e5)
    self.params.put_bool("WhiskersUsualRoutes", True, block=True)
    self.destination()
    labels = [(o.label, o.via) for o in trip_preview.preview(self.params, (LAT, LON)).options]
    assert labels[0] == ("Your usual way", None) and labels[1] == ("Fastest", [])

  def test_road_conditions(self):
    from openpilot.whiskers.tests.test_roadinfo import Cache, Clock, RoadInfo, Services, alert, zone
    self.destination()
    self.params.put_bool("WhiskersRoadConditions", True, block=True)
    services = Services(alerts=[alert()], zones=[zone()])
    info = RoadInfo(Cache(http=services, clock=Clock()))
    result = trip_preview.preview(self.params, (LAT, LON), info)
    assert result.conditions == "ok" and {i.title for i in result.options[0].road} == {"Winter Storm Warning", "Roadwork"}
    services.down = True
    info = RoadInfo(Cache(Path(Paths.log_root()).parent / "empty", http=services, clock=Clock()))
    assert trip_preview.preview(self.params, (LAT, LON), info).conditions == "unavailable"

  def test_no_route(self):
    self.destination()
    self.router.routes = MagicMock(side_effect=trip_preview.RoutingError("fake: down"))
    with self.assertRaisesRegex(trip_preview.PreviewError, "fake: down"):
      trip_preview.preview(self.params, (LAT, LON))

  def test_phone_page(self):
    self.destination()
    handler = MagicMock()
    handler.server.params, handler.server.live.position = self.params, (LAT, LON)
    navpreview.get_preview(handler, {})
    sent = handler._json.call_args.args[0]
    json.dumps(sent)
    assert [o['label'] for o in sent['options']] == ["Fastest", "Other way"]
    points = np.array([p for o in sent['options'] for p in o['line']])
    assert points.min() >= 0 and points.max() <= 1000
    navpreview.post_choose(handler, {'via': sent['options'][1]['via']})
    assert self.params.get("NavDestination")['via']
    navpreview.post_choose(handler, {'via': None})
    assert 'via' not in self.params.get("NavDestination")
    with self.assertRaises(ValueError):
      navpreview.post_choose(handler, {'via': [["x"]]})
    destinations.clear_destination(self.params)
    navpreview.get_preview(handler, {})
    assert handler._error.call_args.args[0] == HTTPStatus.CONFLICT
    assert b'id="preview-box"' in page() and b"{{preview}}" not in page()


if __name__ == "__main__":
  unittest.main()
