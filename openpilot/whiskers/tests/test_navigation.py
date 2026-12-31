"""WhiskersPilot navigation backends: routing fallback, tile sources, destination search and the phone page."""
import itertools
import json
import os
import re
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import requests

import openpilot.cereal.messaging as messaging
from openpilot.common.params import ParamKeyFlag, Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import destinations, geocode, navd, tile_sources, unfinished_trip
from openpilot.selfdrive.navigation.helpers import FIX_AGE, MAX_ADVANCE_SECONDS
from openpilot.selfdrive.navigation.mapsd import MAX_ROUTE_DISTANCE, MapsD
from openpilot.selfdrive.navigation.navd import RouteEngine, set_banner
from openpilot.selfdrive.navigation.providers import MapboxDirections, RouteRequest, RoutingError, ValhallaRouting, make_providers
from openpilot.selfdrive.navigation.tests.test_navigation import make_archive
from openpilot.whiskers.navweb import NavServer, get_token, private_address

DISTANCE = 111.195


def steps():
  banner = {'distanceAlongGeometry': 100, 'primary': {'text': 'Main St', 'type': 'turn', 'modifier': 'right'},
            'sub': {'text': '', 'components': [{'type': 'lane', 'active': False, 'directions': ['left', 'straight']},
                                               {'type': 'lane', 'active': True, 'directions': ['slight right'], 'active_direction': 'slight right'}]}}
  return [
    {'geometry': {'coordinates': [[0, 0], [0.001, 0]]}, 'distance': DISTANCE, 'duration': 10, 'maneuver': {'type': 'depart', 'modifier': ''},
     'bannerInstructions': [banner]},
    {'geometry': {'coordinates': [[0.001, 0], [0.002, 0]]}, 'distance': DISTANCE, 'duration': 10,
     'maneuver': {'type': 'turn', 'modifier': 'right'}, 'bannerInstructions': []},
    {'geometry': {'coordinates': [[0.002, 0], [0.002, 0]]}, 'distance': 0, 'duration': 0,
     'maneuver': {'type': 'arrive', 'modifier': 'left'}, 'bannerInstructions': []},
  ]


def response(value, status=200):
  r = MagicMock(status_code=status)
  r.json.return_value = value
  return r


def route_response(status=200):
  return response({'code': 'Ok', 'routes': [{'legs': [{'steps': steps()}]}]}, status)


def sent(engine: RouteEngine, service: str):
  """What the engine sent last on a service."""
  return getattr([c.args[1] for c in engine.pm.send.call_args_list if c.args[0] == service][-1], service)


class TestProviders(OpenpilotTestCase):
  request = RouteRequest((1., 2.), (3., 4.), bearing=-90., language='en')

  def test_auto_order(self):
    names = lambda *args: [p.name for p in make_providers(*args)]  # noqa: E731
    assert names("auto", "tok", None) == names("", "tok", None) == ["mapbox", "valhalla"]
    assert names("auto", None, None) == ["valhalla"]
    assert names("mapbox", "tok", None) == ["mapbox", "valhalla"]
    assert names("mapbox", None, None) == ["valhalla"]  # a chosen Mapbox without a token still gives a route
    own = "http://router.example:8002/"
    assert [p.url for p in make_providers("auto", None, own)] == ["http://router.example:8002", "https://valhalla1.openstreetmap.de"]
    assert [p.url for p in make_providers("valhalla", "tok", own)] == ["http://router.example:8002"]
    assert names("comma", None, None) == ["valhalla"]  # a choice from before this build stopped using comma's servers

  def test_valhalla_request(self):
    session = MagicMock()
    session.post.return_value = route_response()
    out = ValhallaRouting("https://example.invalid/", session).route(self.request)
    assert len(out) == 3
    assert session.post.call_args.args[0] == "https://example.invalid/route"
    body = session.post.call_args.kwargs['json']
    assert body['format'] == 'osrm' and body['banner_instructions'] and body['shape_format'] == 'geojson'
    assert body['locations'][0] == {'lon': 1., 'lat': 2., 'heading': 270, 'heading_tolerance': 60}

  def test_failures_raise_without_leaking_the_token(self):
    provider = MapboxDirections("s3cret")
    for kwargs in ({'return_value': route_response(500)}, {'return_value': response({'routes': []})},
                   {'side_effect': requests.ConnectionError("https://example.invalid?access_token=s3cret")}):
      with patch('requests.get', **kwargs), self.assertRaises(RoutingError) as e:
        provider.route(self.request)
      assert "s3cret" not in str(e.exception)

  def test_malformed_routes(self):
    for bad in ([], [{'distance': 1}], [{'distance': 1, 'duration': 1, 'geometry': 'polyline'}]):
      session = MagicMock()
      session.post.return_value = response({'code': 'Ok', 'routes': [{'legs': [{'steps': bad}]}]})
      with self.assertRaises(RoutingError):
        ValhallaRouting("https://example.invalid", session).route(self.request)


class TestRouteEngineFallback(OpenpilotTestCase):
  def engine(self):
    params = Params()
    params.put("DongleId", "UnregisteredDevice", block=True)
    sm = MagicMock()
    sm.frame = 1
    engine = RouteEngine(sm, MagicMock(), params=params)
    engine.last_position, engine.last_bearing = (0., 0.), 90.
    return engine, params

  def test_falls_back_to_valhalla(self):
    os.environ["MAPBOX_TOKEN"] = "tok"
    engine, _ = self.engine()
    with patch('requests.get', return_value=route_response(401)), patch('requests.Session.post', return_value=route_response()):
      engine.calculate_route((0.002, 0.))
    assert engine.provider == "valhalla" and engine.status["state"] == "routing"
    assert engine.status["errors"] == ["HTTP 401 from Mapbox"]

  def test_total_failure_is_reported(self):
    engine, _ = self.engine()
    with patch('requests.Session.post', side_effect=requests.ConnectionError):
      engine.calculate_route((0.002, 0.))
    assert engine.route is None and engine.status["state"] == "error" and "no answer from the route server" in engine.status["errors"]
    engine.send_instruction()
    assert not engine.pm.send.call_args.args[1].valid

  def test_upcoming_maneuvers_and_lanes(self):
    engine, _ = self.engine()
    with patch('requests.Session.post', return_value=route_response()):
      engine.calculate_route((0.002, 0.))
    engine.send_instruction()
    ni = sent(engine, 'navInstruction')
    assert [(m.type, m.modifier) for m in ni.allManeuvers] == [('turn', 'right'), ('arrive', 'left')]
    self.assertAlmostEqual(ni.allManeuvers[1].distance, 2 * DISTANCE, delta=0.5)
    assert [lane.active for lane in ni.lanes] == [False, True]
    assert [str(d) for d in ni.lanes[0].directions] == ['left', 'straight'] and str(ni.lanes[1].activeDirection) == 'slightRight'

  def test_the_exit_after_a_long_highway(self):
    """A step of 130 km, with the length that Mapbox gives it: 146 m more than ours"""
    engine, _ = self.engine()
    north, east = 1 / 111195, 1 / (111195 * np.cos(np.radians(41.)))
    highway = [[-100., 40. + i * 100 * north] for i in range(1301)]
    top = highway[-1][1]
    ramp = [[-100. + i * 20 * east, top + i * 5 * north] for i in range(26)]
    route = steps()
    banner = route[0]['bannerInstructions'][0]
    route[0] |= {'geometry': {'coordinates': highway}, 'distance': 130000 * 1.00112, 'bannerInstructions': [
      banner | {'distanceAlongGeometry': 130000 * 1.00112}, banner | {'distanceAlongGeometry': 400 * 1.00112}]}
    route[1] |= {'geometry': {'coordinates': ramp}, 'distance': 515.}
    engine.use_route(route, "mapbox", [])
    shown = []
    for meters in range(1000, -200, -25):  # before the exit, at 56 mph
      onto = max(-meters, 0) / 515
      engine.last_position = (-100. + onto * 500 * east, top + (onto * 125 - max(meters, 0)) * north)
      assert not engine.should_recompute(), f"another route, {meters} m before the exit"
      engine.send_instruction()
      shown.append((meters, sent(engine, 'navInstruction').maneuverDistance, engine.step_idx))
    before = [(meters, said) for meters, said, step in shown if step == 0]
    assert all(abs(meters - said) < 2 for meters, said in before if meters >= 0) and before[-1][0] >= -50, before[-3:]
    assert shown[-1][2] == 1

  def test_steps_without_a_length(self):
    """The last one. Its two points may still differ by the 10 cm of their last digit"""
    engine, _ = self.engine()
    for said, end in ((0., 1e-6), (0., 0.), (0.001, 1e-6), (50., 1e-6), (0.3, 3e-6)):
      route = steps()
      route[1] |= {'geometry': {'coordinates': [[0.001, 0.], [0.001 + end, 0.]]}, 'distance': said, 'bannerInstructions': route[0]['bannerInstructions'][:1]}
      engine.use_route(route, "mapbox", [])
      assert engine.route[1]['distance'] == (said if said != 0.3 else engine.route[1]['distance']), (said, end)
      engine.send_instruction()
      assert engine.pm.send.call_args.args[1].valid

  def drive(self, engine, path, speed=10.):
    """Once a second along (east, north) in meters: whether a new route was wanted, the step, and whether it counted as off the route"""
    seen = []
    for a, b in itertools.pairwise(path):
      length = np.hypot(b[0] - a[0], b[1] - a[1])
      for along in np.arange(0., length, speed):
        x, y = (a[i] + (b[i] - a[i]) * along / length for i in (0, 1))
        engine.last_position, engine.last_speed = (x / 111195, y / 111195), speed
        engine.last_bearing = float(np.degrees(np.arctan2(b[0] - a[0], b[1] - a[1])) % 360)
        wanted = engine.should_recompute()
        engine.send_instruction()
        seen.append((wanted, engine.step_idx, sent(engine, 'whiskersNavState').offRoute))
    return seen

  def on_route(self, *lines):
    engine, _ = self.engine()
    route = []
    for line in [*lines, [lines[-1][-1]] * 2]:
      length = float(sum(np.hypot(b[0] - a[0], b[1] - a[1]) for a, b in itertools.pairwise(line)))
      route.append(steps()[0] | {'geometry': {'coordinates': [[x / 111195, y / 111195] for x, y in line]}, 'distance': length})
    engine.use_route(route, "mapbox", [])
    return engine

  def test_the_next_instruction_after_a_sharp_turn(self):
    """After a long straight street: the distance past its end hardly grows on the first 60 m of the next one"""
    for side in (1, -1):
      engine = self.on_route([(0., 0.), (400., 0.)], [(400., 0.), (400., side * 500.)])
      seen = self.drive(engine, [(300., -3.), (396., -3.), (396., side * 200.)])
      assert not any(wanted or off for wanted, _, off in seen), "it is on the route all the time"
      turned = next(i for i, (_, step, _) in enumerate(seen) if step == 1)
      assert 11 <= turned <= 13, turned  # it turns after 10 s

  def test_a_turn_isnt_over_before_it(self):
    """Past the street into which the route turns only 12 m later, and slowly up to a turn that nearly goes back"""
    engine = self.on_route([(0., 0.), (400., 0.)], [(400., 0.), (0., 100.)])
    assert {step for _, step, _ in self.drive(engine, [(300., 0.), (400., 0.)], 5.)} == {0}
    engine = self.on_route([(0., 0.), (400., 0.)], [(400., 0.), (400., 12.)], [(400., 12.), (800., 12.)])
    assert self.drive(engine, [(300., 0.), (400., 0.), (400., 12.), (460., 12.)], 5.)[-1][1] == 2

  def test_u_turn(self):
    engine = self.on_route([(0., 0.), (400., 0.)], [(400., 0.), (-400., 0.)])
    seen = self.drive(engine, [(300., 0.), (400., 0.), (200., 0.)], 12.)
    assert not any(wanted for wanted, _, _ in seen) and seen[8][1] == 0 and seen[-1][1] == 1

  def test_the_wrong_way(self):
    """In a recorded drive the car turned round and drove back 860 m along the route's line: the distance only grew, and no new route came"""
    engine = self.on_route([(0., 0.), (2000., 0.)], [(2000., 0.), (2000., 500.)])
    seen = self.drive(engine, [(1000., 0.), (900., 0.)])
    assert [wanted for wanted, _, _ in seen[:4]] == [False, False, False, True] and all(off for _, _, off in seen)
    engine = self.on_route([(0., 0.), (2000., 0.)], [(2000., 0.), (2000., 500.)])
    assert not any(wanted or off for wanted, _, off in self.drive(engine, [(1000., 0.), (980., 0.)], 2.)), "backing up, or the heading of a car that stands"

  def test_no_heading_from_a_car_that_stands(self):
    """The first route is asked for in the parking lot, where the GPS gives any heading. At a light it is the one from before"""
    engine, params = self.engine()
    engine.last_bearing = None
    params.put("NavDestination", {'latitude': 0., 'longitude': 0.002}, block=True)
    asked = []
    with patch.object(navd, 'latest_gps_source', return_value='gpsLocation'), patch.object(navd, 'traveled_since_fix', return_value=0.), \
         patch.object(engine, 'ask', lambda provider, request, chosen, first: asked.append(request.bearing) or (steps(), False)):
      for speed, heading in ((0.1, 123.), (8., 90.), (0., 301.)):
        engine.sm.__getitem__.return_value = MagicMock(longitude=0., latitude=0., bearingDeg=heading, speed=speed)
        engine.nav_destination, engine.recompute_hold = None, 0  # asks again
        engine.update()
    assert asked == [None, 90., 90.]

  def test_lanes_that_stay_on_the_route(self):
    """The shape both providers use: an exit we pass on the way, then ours, whose lanes come with the step after it."""
    def intersection(lon, classes, lanes):
      return {'location': [lon, 0.], 'classes': classes, **({'lanes': [{'valid': v, 'indications': ['straight']} for v in lanes]} if lanes else {})}
    route = steps()
    route[0] |= {'geometry': {'coordinates': [[0., 0.], [0.01, 0.]]}, 'distance': 10 * DISTANCE, 'intersections': [
      intersection(0., [], []), intersection(0.001, ['motorway'], []), intersection(0.004, ['motorway'], [True, True, True, False])]}
    route[1] |= {'geometry': {'coordinates': [[0.01, 0.], [0.02, 0.]]}, 'distance': 10 * DISTANCE, 'intersections': [
      intersection(0.01, ['motorway'], [False, False, False, True]), intersection(0.0102, ['motorway_link'], [])]}
    engine, _ = self.engine()
    with patch('requests.Session.post', return_value=response({'code': 'Ok', 'routes': [{'legs': [{'steps': route}]}]})):
      engine.calculate_route((0.02, 0.))
    engine.send_instruction()
    state = sent(engine, 'whiskersNavState')
    assert not state.motorway, "still on the street before it"
    assert [list(g.valid) for g in state.laneGuides] == [[True, True, True, False], [False, False, False, True]]
    for guide, expected in zip(state.laneGuides, (4 * DISTANCE, 10 * DISTANCE), strict=True):
      self.assertAlmostEqual(guide.distance, expected, delta=1.)
    engine.last_position = (0.005, 0.)
    engine.send_instruction()
    state = sent(engine, 'whiskersNavState')
    assert state.motorway and [list(g.valid) for g in state.laneGuides] == [[False, False, False, True]], "past the first exit"
    engine.clear_route()
    engine.pm.send.reset_mock()
    engine.send_instruction()
    assert 'whiskersNavState' not in [c.args[0] for c in engine.pm.send.call_args_list]

  def test_banner_without_lanes(self):
    ni = messaging.new_message('navInstruction').navInstruction
    set_banner(ni, [{'distanceAlongGeometry': 10, 'primary': {'text': 'x'}}], 5)
    assert len(ni.lanes) == 0


class RangeHandler(BaseHTTPRequestHandler):
  """A self-hosted server: byte ranges, but no ETag."""
  archive = make_archive()

  def do_GET(self):
    assert 'If-Match' not in self.headers
    start, end = map(int, re.fullmatch(r'bytes=(\d+)-(\d+)', self.headers['Range']).groups())
    body = self.archive[start:end + 1]
    self.send_response(206)
    self.send_header('Content-Range', f'bytes {start}-{start + len(body) - 1}/{len(self.archive)}')
    self.send_header('Content-Length', str(len(body)))
    self.end_headers()
    self.wfile.write(body)

  def log_message(self, *args):
    pass


class TestTileSources(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    self.enterContext(patch.object(tile_sources, 'media_dir', return_value=self.folder))
    self.enterContext(patch('openpilot.selfdrive.navigation.tiles.Paths.comma_home', return_value=folder.name))
    self.params = Params()
    self.params.put("DongleId", "UnregisteredDevice", block=True)

  def test_nothing_available_says_why(self):
    with self.assertRaisesRegex(OSError, "no map tile source available"):
      tile_sources.open_tiles(self.params)

  def test_local_archive(self):
    (self.folder / "home.pmtiles").write_bytes(make_archive())
    archive, name = tile_sources.open_tiles(self.params)
    self.addCleanup(archive.close)
    assert name == f"local:{self.folder / 'home.pmtiles'}"
    assert archive.get(0, 0, 0)
    archive.prefetch([(0, 0, 0)])

  def test_http_archive_without_etag(self):
    server = ThreadingHTTPServer(('127.0.0.1', 0), RangeHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    self.addCleanup(server.server_close)
    self.addCleanup(server.shutdown)
    self.params.put("NavTilesUrl", f"http://127.0.0.1:{server.server_port}/map.pmtiles", block=True)
    archive, name = tile_sources.open_tiles(self.params)
    self.addCleanup(archive.close)
    assert name.startswith("http:") and archive.get(0, 0, 0)

  def test_corrupt_local_archive_falls_through(self):
    (self.folder / "bad.pmtiles").write_bytes(b"not a map")
    with self.assertRaisesRegex(OSError, "bad.pmtiles"):
      tile_sources.open_tiles(self.params)


class TestMapPosition(OpenpilotTestCase):
  def test_no_map_once_off_the_route(self):
    """A map drawn from a route the car has left must not reach the model."""
    d = MapsD()
    d.renderer = MagicMock()
    d.renderer.render.return_value = (np.full((256, 256), 255, dtype=np.uint8), True)
    route = messaging.new_message('navRoute').navRoute
    route.coordinates = [{'longitude': i * 1e-3, 'latitude': 0.} for i in range(5)]

    def frame(meters_off, updated, speed=0., age=0.):
      gps = messaging.new_message('gpsLocation').gpsLocation
      gps.longitude, gps.latitude, gps.hasFix, gps.speed = 1e-3, meters_off / 111195, True, speed
      sm = MagicMock()
      sm.updated = {'navRoute': updated}
      sm.logMonoTime = {'gpsLocation': 123}
      sm.recv_time = {'gpsLocation': 100. - age}
      sm.__getitem__.side_effect = {'navRoute': route, 'gpsLocation': gps}.get
      with patch('openpilot.selfdrive.navigation.mapsd.latest_gps_source', return_value='gpsLocation'), \
           patch('openpilot.selfdrive.navigation.helpers.time.monotonic', return_value=100.):
        return d.update(sm)
    image, timestamp = frame(10., True)
    assert timestamp == 123 and image.any()
    image, timestamp = frame(MAX_ROUTE_DISTANCE + 5, False)
    assert timestamp == 0 and not image.any()
    assert frame(0., False)[1] == 123, "back on the route"

    # between fixes the map moves on at the car's speed, for a bounded time, and a fix isn't new when it arrives
    def longitude():
      return d.renderer.render.call_args.args[0]
    late = 20. * FIX_AGE['gpsLocation']
    assert late > 0.0
    for age, meters in ((0., 0.), (0.5, 10.), (60., 20. * MAX_ADVANCE_SECONDS)):
      frame(0., False, speed=20., age=age)
      self.assertAlmostEqual((longitude() - 1e-3) * 111195, meters + late, delta=0.1)
    frame(0., False)
    self.assertAlmostEqual(longitude(), 1e-3, places=5)  # the advance never becomes progress along the route


class TestDestinations(OpenpilotTestCase):
  def test_recents_are_deduplicated_and_bounded(self):
    params = Params()
    for i in range(30):
      destinations.set_destination(params, {'latitude': i, 'longitude': 0, 'place_name': str(i)})
    destinations.set_destination(params, {'latitude': 25, 'longitude': 0, 'place_name': 'again'})
    recents = destinations.recents(params)
    assert len(recents) == destinations.MAX_RECENTS and recents[0]['place_name'] == 'again'
    assert sum(r['latitude'] == 25 for r in recents) == 1
    assert destinations.current(params)['latitude'] == 25
    destinations.clear_destination(params)
    assert destinations.current(params) is None

  def test_invalid_coordinates(self):
    for place in ({'latitude': 91, 'longitude': 0}, {'latitude': float('nan'), 'longitude': 0}, {'latitude': 'x', 'longitude': 0}):
      with self.assertRaises(ValueError):
        destinations.set_destination(Params(), place)

  def test_coordinates_never_leave_the_device(self):
    with patch('requests.get') as get:
      places = geocode.search("32.75, -117.17", near=(32.75, -117.18), params=Params())
      get.assert_not_called()
    assert (places[0].latitude, places[0].longitude) == (32.75, -117.17)
    self.assertAlmostEqual(places[0].distance or 0.0, 935, delta=5)

  def test_geocoder_fallback(self):
    nominatim = response([{'lat': '1.5', 'lon': '2.5', 'name': 'Cafe', 'display_name': 'Cafe, Road, Town'}])
    with patch('requests.get', side_effect=[requests.ConnectionError, nominatim]):
      place = geocode.search("cafe", params=Params())[0]
    assert (place.name, place.details, place.latitude) == ('Cafe', 'Road, Town', 1.5)
    with patch('requests.get', side_effect=requests.ConnectionError), self.assertRaises(geocode.GeocodeError):
      geocode.search("cafe", params=Params())

  def test_mapbox_places_and_addresses(self):
    def feature(**properties):
      return {'properties': properties, 'geometry': {'coordinates': [-117.1, 32.7]}}
    found = response({'features': [
      feature(name='Target', feature_type='poi', full_address='1 Main St, Town, CA', place_formatted='Town, CA'),
      feature(name='9 Oak St', feature_type='address', full_address='9 Oak St, Town, CA', place_formatted='Town, CA'),
      feature(name='Town', feature_type='place', place_formatted='CA')]})
    os.environ["MAPBOX_TOKEN"] = "tok"
    with patch('requests.get', return_value=found) as get:
      places = geocode.search("target", (32.75, -117.17), Params())
    assert [(p.name, p.details) for p in places] == [('Target', '1 Main St, Town, CA'), ('9 Oak St', 'Town, CA'), ('Town', 'CA')]
    assert (places[0].latitude, places[0].longitude) == (32.7, -117.1) and get.call_args.kwargs['params']['proximity'] == "-117.17,32.75"


class TestUnfinishedTrip(OpenpilotTestCase):
  """Real parameters and the real navd, with the manager's own clearing when the car is switched off."""
  HERE, STORE, FAR = (-71.50, 43.10), (43.103, -71.50), (43.90, -71.50)

  def setUp(self):
    super().setUp()
    self.params = Params()
    for key in ("NavDestination", unfinished_trip.PARAM, unfinished_trip.GOES_ON, unfinished_trip.SETTING):
      self.params.remove(key)
    self.now = 1_800_000_000.0
    self.enterContext(patch.object(navd, "UnfinishedTrip", lambda params: unfinished_trip.UnfinishedTrip(params, clock=lambda: self.now)))
    self.start()

  def start(self):
    sm = MagicMock()
    sm.frame = 1
    self.engine = RouteEngine(sm, MagicMock(), params=self.params)
    self.engine.last_position = self.HERE

  def drive(self, seconds=3):
    for _ in range(seconds):
      self.engine.remember_trip()
      self.now += 1
    time.sleep(0.1)  # the note is written in the background

  def switch_off(self, minutes=5.0, lives_on=3):
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)
    self.drive(lives_on)
    self.now += minutes * 60
    self.start()
    self.drive(1)
    return destinations.label(self.params.get("NavDestination"))

  def go(self, place, name):
    destinations.set_destination(self.params, destinations.make_place(*place, name))
    self.drive()

  def test_a_gas_station(self):
    self.go(self.FAR, "Far")
    for _ in range(3):
      assert self.switch_off() == "Far"
      self.drive()

  def test_the_driver_is_told_while_it_goes_on(self):
    told = lambda: self.params.get_bool(unfinished_trip.GOES_ON)  # noqa: E731
    self.go(self.FAR, "Far")
    assert not told(), "he has chosen it himself"
    assert self.switch_off() == "Far"
    self.drive()
    assert told()
    self.params.put("NavDestination", self.params.get("NavDestination") | {"via": [[-71.5, 43.0, 0.0]]}, block=True)
    self.drive()
    assert told(), "another way to the same place"
    self.go((43.50, -71.50), "Elsewhere")
    assert not told()
    assert self.switch_off() == "Elsewhere"
    self.drive()
    assert told()
    self.params.remove("NavDestination")
    self.drive(1)
    assert not told(), "he has ended it"

  def test_nobody_is_told_before_there_is_a_position(self):
    self.go(self.STORE, "Store")
    self.params.put(unfinished_trip.PARAM, {"place": destinations.make_place(*self.STORE, "Store"), "time": self.now}, block=True)
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)
    self.start()
    self.engine.last_position = None
    self.drive(5)
    assert self.params.get("NavDestination") is not None and not self.params.get_bool(unfinished_trip.GOES_ON)
    self.engine.last_position = self.HERE
    self.drive(3)
    assert self.params.get("NavDestination") is None and not self.params.get_bool(unfinished_trip.GOES_ON), "it was reached"

  def test_a_chosen_way_does_not_lead_back(self):
    self.go(self.FAR, "Far")
    self.params.put("NavDestination", self.params.get("NavDestination") | {"via": [[-71.5, 43.0, 0.0]]}, block=True)
    self.drive()
    assert self.switch_off() == "Far" and "via" not in self.params.get("NavDestination")

  def test_a_long_stop_or_a_wrong_clock(self):
    for minutes in (91, -600):
      self.go(self.FAR, "Far")
      assert self.switch_off(minutes) == "" and self.params.get(unfinished_trip.PARAM) is None, minutes

  def test_arrived(self):
    self.go(self.STORE, "Store")
    assert self.switch_off() == "", "330 m away: on its parking lot"
    self.engine.route, self.engine.step_idx = [{}, {}], 1
    self.go(self.FAR, "Far")
    assert self.switch_off() == "", "on the last step of the route"

  def test_a_drive_without_gps(self):
    """2026-12-30: 45 minutes with a destination and not one position"""
    for place, name, after in ((self.FAR, "Far", "Far"), (self.STORE, "Store", "")):
      self.engine.last_position = None
      self.go(place, name)
      self.drive(60)
      self.params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)
      self.now += 1200
      self.start()
      self.engine.last_position = None
      self.drive(5)
      assert destinations.label(self.params.get("NavDestination")) == name, "nobody knows yet where the car is"
      self.engine.last_position = self.HERE
      self.drive(5)
      assert destinations.label(self.params.get("NavDestination")) == after and (self.params.get(unfinished_trip.PARAM) is None) == (not after)
      destinations.clear_destination(self.params)

  def test_a_place_nearby_chosen_before_the_first_position_stays(self):
    self.go(self.FAR, "Far")
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)
    self.start()
    self.engine.last_position = None
    self.drive(2)
    assert destinations.label(self.params.get("NavDestination")) == "Far"
    self.go(self.STORE, "Store")
    self.engine.last_position = self.HERE
    self.drive(5)
    assert destinations.label(self.params.get("NavDestination")) == "Store", "only the trip that was put back is taken away"

  def test_the_driver_ended_it(self):
    self.go(self.FAR, "Far")
    destinations.clear_destination(self.params)
    assert self.switch_off() == ""
    self.go(self.FAR, "Far")
    self.params.remove("NavDestination")  # by somebody who doesn't know of the note
    self.drive(unfinished_trip.ENDED_AFTER)
    assert self.switch_off() == ""

  def test_a_new_destination_wins(self):
    self.go(self.FAR, "Far")
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)
    destinations.set_destination(self.params, destinations.make_place(*self.STORE, "Store"))  # on the start screen, before navd runs
    self.start()
    self.drive(1)
    assert destinations.label(self.params.get("NavDestination")) == "Store"

  def test_a_damaged_note(self):
    for note in ({}, {"place": {}, "time": self.now}, {"place": {"latitude": "x", "longitude": 1.0}, "time": self.now}, {"place": None, "time": None}):
      self.params.put(unfinished_trip.PARAM, note, block=True)
      self.start()
      self.drive(1)
      assert self.params.get("NavDestination") is None and self.params.get(unfinished_trip.PARAM) is None, note

  def test_switched_off_in_settings(self):
    self.go(self.FAR, "Far")
    self.params.put_bool(unfinished_trip.SETTING, False, block=True)
    assert self.switch_off() == "" and self.params.get(unfinished_trip.PARAM) is None


class TestPhonePage(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.server = NavServer(('127.0.0.1', 0), self.params)
    threading.Thread(target=self.server.serve_forever, daemon=True).start()
    self.addCleanup(self.server.server_close)
    self.addCleanup(self.server.shutdown)
    self.url = f"http://127.0.0.1:{self.server.server_port}"
    self.headers = {'X-Nav-Token': get_token(self.params)}

  def post(self, path, body, headers=None):
    return requests.post(self.url + path, json=body, headers=self.headers if headers is None else headers, timeout=5)

  def test_page_loads_but_api_needs_the_token(self):
    page = requests.get(self.url, timeout=5)
    assert page.status_code == 200 and "WhiskersPilot" in page.text and self.server.token not in page.text
    assert "{{" not in page.text and page.text.count("data:image/png;base64,iVBOR") == 2 and len(page.content) < 150_000
    for headers in ({}, {'X-Nav-Token': 'wrong'}):
      refused = requests.get(self.url + '/api/status', headers=headers, timeout=5)  # the page shows the reason as it is
      assert refused.status_code == 401 and refused.json()['error'] == 'Scan the QR code on the device again.'
      assert self.post('/api/destination', {'latitude': 1, 'longitude': 2}, headers).status_code == 401
    assert self.params.get("NavDestination") is None

  def test_set_favorite_and_clear(self):
    place = {'latitude': 32.75, 'longitude': -117.17, 'place_name': 'Test <b>place</b>'}
    status = self.post('/api/destination', place).json()
    assert status['destination']['place_name'] == place['place_name'] and len(status['recents']) == 1
    assert self.params.get("NavDestination")['latitude'] == 32.75
    assert self.post('/api/favorite', {'slot': 'home', 'place': place}).json()['favorites']['home']['longitude'] == -117.17
    assert self.post('/api/destination/clear', {'clear': True}).json()['destination'] is None

  def test_bad_requests(self):
    for path, body in (('/api/destination', {}), ('/api/destination', {'latitude': 1000, 'longitude': 0}),
                       ('/api/favorite', {'slot': 'garage', 'place': None}), ('/api/destination', [1])):
      assert self.post(path, body).status_code == 400, (path, body)
    assert self.post('/api/nope', {'a': 1}).status_code == 404
    assert self.post('/api/destination', {'latitude': 1, 'longitude': 2, 'place_name': 'y' * 20000}).status_code == 400
    assert self.params.get("NavDestination") is None

  def test_search(self):
    photon = response({'features': [{'properties': {'name': 'Park', 'city': 'Town'}, 'geometry': {'coordinates': [2., 1.]}}]})
    with patch('openpilot.selfdrive.navigation.geocode._get', return_value=photon.json()):
      places = requests.get(self.url + '/api/search', params={'q': 'park'}, headers=self.headers, timeout=5).json()['places']
    assert places[0]['place_name'] == 'Park' and places[0]['latitude'] == 1.

  def test_mapbox_token(self):
    real_get = requests.get
    codes = {'pk.good': 'TokenValid', 'pk.old': 'TokenRevoked'}
    with patch('openpilot.selfdrive.navigation.geocode.requests.get', side_effect=lambda url, params=None, **kw: (
        response({'code': codes[params['access_token']]}) if 'tokens' in url else real_get(url, params=params, **kw))):
      assert not self.post('/api/mapbox', {'token': 'sk.secret'}).ok and not self.post('/api/mapbox', {'token': 'pk.old'}).ok
      assert self.params.get("MapboxToken") is None
      saved = self.post('/api/mapbox', {'token': ' pk.good '})
    assert saved.json()['mapbox'] and 'pk.good' not in saved.text and self.params.get("MapboxToken") == 'pk.good'
    assert not self.post('/api/mapbox', {'token': ''}).json()['mapbox'] and self.params.get("MapboxToken") is None

  def test_mapbox_check_never_shows_the_token(self):
    with patch('openpilot.selfdrive.navigation.geocode.requests.get', side_effect=requests.ConnectionError("...?access_token=pk.abc")):
      assert 'pk.abc' not in geocode.check_mapbox_token('pk.abc')

  def test_only_private_clients(self):
    assert all(private_address(a) for a in ('127.0.0.1', '192.168.1.5', '10.0.0.2', '172.20.10.3', '::ffff:192.168.1.5', 'fe80::1%wlan0'))
    assert not any(private_address(a) for a in ('8.8.8.8', '100.64.1.1', '::ffff:8.8.8.8', '2001:4860:4860::8888', '0.0.0.0', 'x'))

  def test_token_is_stable(self):
    assert get_token(self.params) == get_token(self.params) and len(self.server.token) >= 16


class TestLiveStatus(OpenpilotTestCase):
  def test_instruction_reaches_the_page(self):
    from openpilot.whiskers.navweb import LiveStatus
    pm = messaging.PubMaster(['navInstruction'])
    live = LiveStatus()
    thread = threading.Thread(target=live.run, daemon=True)
    thread.start()
    time.sleep(0.3)
    msg = messaging.new_message('navInstruction', valid=True)
    msg.navInstruction.maneuverPrimaryText = 'Main St'
    pm.send('navInstruction', msg)
    deadline = time.monotonic() + 5
    while live.instruction is None and time.monotonic() < deadline:
      time.sleep(0.05)
    live.stop.set()
    thread.join()
    assert live.instruction is not None and live.instruction['text'] == 'Main St'
    json.dumps(live.instruction)
    assert np.isfinite(live.instruction['distance'])

  def test_the_page_knows_who_steers(self):
    from openpilot.whiskers.navweb import SERVICES, LiveStatus
    live, sm = LiveStatus(), messaging.SubMaster(SERVICES)
    for active in (True, False):
      for service, name, value in (('whiskersModelState', 'routeConditioned', True), ('selfdriveState', 'active', active), ('carControl', 'latActive', active)):
        msg = messaging.new_message(service, valid=True)
        setattr(getattr(msg, service), name, value)
        sm.update_msgs(time.monotonic(), [msg.as_reader()])
      live.update(sm)
      assert live.model is not None and live.model['routeConditioned'] and live.model['steering'] == active
      json.dumps(live.model)


class TestMissedTurn(OpenpilotTestCase):
  """East for 1 km, south for 1 km, east for 3 km. The car misses the first turn, and nobody has a new route, or not at once."""
  CORNERS = [(0., 0.), (1000., 0.), (1000., -1000.), (4000., -1000.)]

  def setUp(self):
    super().setUp()
    put = Params.put  # these drives take no time, and the writer in the background can lose a value that comes in the moment it ends
    self.enterContext(patch.object(Params, "put", lambda params, key, value, block=False: put(params, key, value, block=True)))
    self.params = Params()
    self.params.put("NavDestination", self.place(4000., -1000.), block=True)
    self.answer = self.way(self.CORNERS)  # or an exception
    self.asked: list[tuple] = []
    self.go = threading.Event()
    self.go.set()
    self.addCleanup(self.go.set)
    self.enterContext(patch.object(navd, "make_providers", return_value=[self]))
    self.enterContext(patch.object(navd, "latest_gps_source", return_value="gpsLocation"))
    self.enterContext(patch.object(navd, "traveled_since_fix", return_value=0.))
    self.enterContext(patch.object(navd, "AT_ONCE", 0.1))
    self.sm = MagicMock()
    self.sm.frame = 1
    self.engine = RouteEngine(self.sm, MagicMock(), params=self.params)

  @staticmethod
  def degrees(east, north):
    return [east * 0.001 / DISTANCE, north * 0.001 / DISTANCE]

  def place(self, east, north):
    longitude, latitude = self.degrees(east, north)
    return {'latitude': latitude, 'longitude': longitude}

  def way(self, corners):
    out = []
    for i, (a, b) in enumerate(itertools.pairwise(corners)):
      n = max(int(np.hypot(b[0] - a[0], b[1] - a[1]) / 100), 1)
      line = [self.degrees(*np.add(a, np.subtract(b, a) * k / n)) for k in range(n + 1)]
      meters = float(np.hypot(b[0] - a[0], b[1] - a[1]))
      out.append({'geometry': {'coordinates': line}, 'distance': meters, 'duration': meters / 10, 'maneuver': {'type': 'turn', 'modifier': 'right'},
                  'bannerInstructions': [{'distanceAlongGeometry': meters, 'primary': {'text': f"Turn {i + 1}", 'type': 'turn', 'modifier': 'right'}}]})
    end = self.degrees(*corners[-1])
    return [*out, {'geometry': {'coordinates': [end, end]}, 'distance': 0, 'duration': 0, 'maneuver': {'type': 'arrive', 'modifier': ''},
                   'bannerInstructions': []}]

  # a provider
  name = "offline"

  def route(self, request):
    self.asked.append(request.destination)
    answer = self.answer
    self.go.wait(20)
    if isinstance(answer, Exception):
      raise answer
    return answer

  def drive(self, *places, speed=20.):
    """Along these places, a second at a time. What was sent for the instruction after each: its text, or None."""
    said = []
    for a, b in itertools.pairwise(places):
      way = np.subtract(b, a)
      heading = float(np.degrees(np.arctan2(*way)))
      for along in np.arange(speed, np.hypot(*way) + 0.1, speed):
        longitude, latitude = self.degrees(*np.add(a, way / np.hypot(*way) * along))
        self.sm.__getitem__.return_value = MagicMock(longitude=longitude, latitude=latitude, bearingDeg=heading % 360, speed=speed)
        self.sm.frame += 1
        began = time.monotonic()
        self.engine.update()
        assert time.monotonic() - began < 1.0, "the directions have to go on"
        message = [c.args[1] for c in self.engine.pm.send.call_args_list if c.args[0] == 'navInstruction'][-1]
        said.append(message.navInstruction.maneuverPrimaryText if message.valid else None)
    return said

  def line(self):
    self.engine.send_route()
    return sent(self.engine, 'navRoute').coordinates

  def test_without_a_connection(self):
    assert set(self.drive((0, 0), (980, 0))) == {"Turn 1"}
    whole = len(self.line())
    self.answer = RoutingError("no answer")
    assert self.drive((980, 0), (1400, 0))[-1] is None
    assert len(self.line()) == whole and self.engine.status == {"state": "lost", "provider": None, "errors": ["no answer"]}
    assert 2 <= len(self.asked) <= 4, "again every ten seconds"
    assert set(self.drive((1400, 0), (1400, -980))) == {None}, "a road beside it"
    assert set(self.drive((1400, -980), (1400, -1300))) == {None}, "only across it"
    assert set(self.drive((1400, -1300), (1600, -1300), (1600, -1000))) == {None}
    said = self.drive((1600, -1000), (1800, -1000))
    assert set(said) == {"Turn 3"}, said
    instruction, line = sent(self.engine, 'navInstruction'), self.line()
    self.assertAlmostEqual(instruction.maneuverDistance, 2200, delta=30)
    self.assertAlmostEqual(instruction.distanceRemaining, 2200, delta=30)
    self.assertAlmostEqual(instruction.timeRemaining, 220, delta=3)
    self.assertAlmostEqual(line[0].longitude, self.degrees(1620, 0)[0], delta=0.0003)
    assert self.engine.status["state"] == "routing" and len(line) < whole, "it starts where the car is"
    self.drive((1800, -1000), (4020, -1000))
    assert self.engine.step_idx == len(self.engine.route) - 1, "arrived"

  def test_parking_beside_the_end(self):
    """As at the end of 0x07 and 0x23 (2026-12-30): off the last street 45 m before the route's end, on to a parking lot, at 12 mph."""
    self.drive((0, 0), (1000, 0), (1000, -1000), (3950, -1000))
    line = len(self.line())
    said = self.drive((3950, -1000), (3950, -1045), speed=5.)
    assert len(self.asked) == 1 and len(self.line()) == line, "no way back to the street"
    assert not self.engine.lost and None not in said
    self.drive((3950, -1045), (3950, -1130), (3920, -1130), speed=5.)
    assert len(self.asked) == 1 and self.engine.route is None and self.params.get("NavDestination") is None, "arrived"

  def test_round_the_block_beside_the_end(self):
    self.drive((0, 0), (1000, 0), (1000, -1000), (3950, -1000), (3950, -1045), speed=5.)
    assert len(self.asked) == 1
    self.drive((3950, -1045), (3850, -1045), (3700, -1045), speed=15.)
    assert len(self.asked) > 1, "he drives away from it"

  def test_not_parking(self):
    for speed, corner in ((15., 3950), (5., 3800)):
      self.params.put("NavDestination", self.place(4000., -1000.), block=True)
      self.engine = RouteEngine(self.sm, MagicMock(), params=self.params)
      self.drive((0, 0), (1000, 0), (1000, -1000), (corner, -1000))
      asked = len(self.asked)
      self.drive((corner, -1000), (corner, -1150), speed=speed)
      assert len(self.asked) > asked, (speed, corner)

  def test_the_wrong_way_along_it(self):
    self.drive((0, 0), (980, 0))
    self.answer = RoutingError("no answer")
    self.drive((980, 0), (2000, 0), (2000, -1000))
    assert set(self.drive((2000, -1000), (1200, -1000))) == {None}

  def test_the_new_route_takes_long(self):
    self.drive((0, 0), (980, 0))
    self.go.clear()
    self.answer = self.way([(1100., 0.), (2500., 0.), (2500., -1000.), (4000., -1000.)])
    with patch.object(navd, "DIRECTIONS_KEPT", 0.05):
      assert self.drive((980, 0), (1300, 0))[-1] is None and self.engine.status["state"] == "lost" and len(self.asked) == 2
    self.go.set()
    time.sleep(0.2)
    self.drive((1300, 0), (1320, 0))
    assert self.drive((1320, 0), (1340, 0)) == ["Turn 1"] and self.engine.status["state"] == "routing"
    self.assertAlmostEqual(sent(self.engine, 'navInstruction').maneuverDistance, 1160, delta=30)

  def test_back_before_the_new_route_comes(self):
    self.drive((0, 0), (400, 0))
    self.go.clear()
    self.answer = self.way([(500., 200.), (4000., 200.), (4000., -1000.)])
    self.drive((400, 0), (400, 200))
    assert len(self.asked) == 2
    self.drive((400, 200), (500, 0))
    self.go.set()
    time.sleep(0.2)
    assert set(self.drive((500, 0), (900, 0))) == {"Turn 1"} and len(self.asked) == 2
    self.assertAlmostEqual(sent(self.engine, 'navInstruction').maneuverDistance, 100, delta=1)

  def test_somewhere_else_meanwhile(self):
    self.drive((0, 0), (980, 0))
    self.go.clear()
    self.drive((980, 0), (1200, 0))
    late, self.answer = self.go, self.way([(1200., 0.), (1200., 3000.)])
    self.go = threading.Event()
    self.go.set()
    self.params.put("NavDestination", self.place(1200., 3000.), block=True)
    late.set()
    self.drive((1200, 0), (1220, 0))
    assert self.asked[-1] == tuple(self.degrees(1200., 3000.)) and len(self.engine.route) == 2
    self.params.remove("NavDestination")
    self.drive((1220, 0), (1240, 0))
    assert self.engine.route is None and self.engine.question is None and self.engine.status["state"] == "idle"

  def test_the_chosen_way_has_no_route_yet(self):
    self.drive((0, 0), (300, 0))
    self.answer = RoutingError("no answer")
    self.params.put("NavDestination", self.place(4000., -1000.) | {"via": [[*self.degrees(500., 0.), 90.]]}, block=True)
    assert set(self.drive((300, 0), (800, 0))) == {"Turn 1"}, "the way before goes on"
    assert len(self.asked) >= 5, "and it is asked for again"
