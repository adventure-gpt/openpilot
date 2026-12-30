"""The map integration: bypass lanes, live traffic, the router on the device, and Mapbox's tiles beyond the offline map. Made-up places only."""
import contextlib
import json
import subprocess
import tempfile
import threading
import time
import traceback
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import requests

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import bypass, live_traffic, mapbox_tiles, navd, offline_router, tile_sources
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation.mapbox_tiles import MapboxTiles, TileOnItsWay
from openpilot.selfdrive.navigation.mapsd import MapsD
from openpilot.selfdrive.navigation.navd import RouteEngine
from openpilot.selfdrive.navigation.providers import RouteRequest, RoutingError, make_providers
from openpilot.selfdrive.navigation.renderer import MAJOR, STREET, road_style
from openpilot.selfdrive.navigation.route import cumulative_distance
from openpilot.selfdrive.navigation.tests.test_navigation import field, make_archive, varint
from openpilot.selfdrive.navigation.vector_tile import decode_roads
from openpilot.selfdrive.ui.whiskers.nav_text import traffic_note
from openpilot.tools.whiskers import map_details as builder
from openpilot.tools.whiskers import maps
from openpilot.whiskers.tests.test_mapinfo import MapTestCase, Town, at

SECRET = "pk.s3cret"


def step(places, kind="turn", speed=10.0, typical=None, **more):
  points = [list(at(*p)) for p in places]
  meters = float(cumulative_distance(np.array(points))[-1])
  return {'geometry': {'coordinates': points}, 'distance': meters, 'duration': meters / speed, 'maneuver': {'type': kind, 'modifier': ''},
          'bannerInstructions': [], **({} if typical is None else {'duration_typical': meters / typical}), **more}


def route(*legs, speed=10.0, **more):
  """A step for each list of (east, north) places, and the arrival."""
  first, *rest = legs
  return [step(first, "depart", speed, **more), *(step(leg, speed=speed, **more) for leg in rest),
          step([legs[-1][-1], legs[-1][-1]], "arrive", speed, **({} if not more else {'typical': 1.0}))]


SOUTH, EAST, MIDDLE = (0, -600), (600, 0), (0, 0)
IN, OUT = (0, -60), (60, 0)
LINK = [IN, (12, -25), (25, -12), OUT]


def corner(**link) -> Town:
  """Main Street north, Oak Avenue east from it, and a link road that cuts the corner."""
  town = Town()
  town.road(SOUTH, IN, MIDDLE, (0, 600), highway="secondary", name="Main Street")
  town.road(MIDDLE, OUT, EAST, highway="secondary", name="Oak Avenue")
  town.road(*LINK, **{"highway": "secondary_link", **link})
  return town


THROUGH = route([SOUTH, IN, MIDDLE], [MIDDLE, OUT, EAST])
OVER_LINK = route([SOUTH, IN], LINK, [OUT, EAST])


class Router:
  """Goes through the middle, and over the link if it has to pass a point on it."""
  name = "fake"

  def __init__(self, over=OVER_LINK, plain=THROUGH):
    self.over, self.plain, self.asked = over, plain, []

  def route(self, request):
    return self.routes(request)[0]

  def routes(self, request):
    self.asked.append(request)
    if request.via and isinstance(self.over, Exception):
      raise self.over
    return [self.over if request.via else self.plain]


REQUEST = RouteRequest(at(*SOUTH), at(*EAST), 0.0, "en")


class TestBypass(MapTestCase):
  def details(self, town: Town) -> md.MapDetails:
    details = md.MapDetails(town.write(self.folder / ("test" + md.SUFFIX)))
    self.addCleanup(details.close)
    return details

  def test_takes_the_link(self):
    router = Router()
    assert bypass.take(router, REQUEST, THROUGH, self.details(corner())) is OVER_LINK
    (lon, lat, heading), = router.asked[-1].via
    offset = (np.array([lon, lat]) - at(18, -18)) * md.METERS_PER_DEGREE
    assert np.hypot(*offset) < 5 and abs(heading - 45) < 10 and not router.asked[-1].alternatives

  def test_both_ways(self):
    back = route([EAST, OUT, MIDDLE], [MIDDLE, IN, SOUTH])
    (_, _, heading), = bypass.find(back, self.details(corner()))
    assert abs(heading - 225) < 10

  def test_one_way(self):
    details = self.details(corner(oneway="yes"))
    assert len(bypass.find(THROUGH, details)) == 1
    assert bypass.find(route([EAST, OUT, MIDDLE], [MIDDLE, IN, SOUTH]), details) == [], "against the one-way link"

  def test_a_link_in_pieces(self):
    town = corner()
    town.road((25, -12), (80, -80), highway="service")  # splits it in two
    assert len(bypass.find(THROUGH, self.details(town))) == 1

  def test_no_link_to_take(self):
    straight = route([SOUTH, IN, MIDDLE], [MIDDLE, (0, 600)])
    for name, town, steps in (("straight on", corner(), straight), ("an ordinary road", corner(highway="residential"), THROUGH)):
      with self.subTest(name):
        details = self.details(town)
        router = Router()
        assert bypass.take(router, REQUEST, steps, details) is steps and not router.asked
        details.close()
        (self.folder / ("test" + md.SUFFIX)).unlink()

  def test_longer_than_the_corner(self):
    town = corner(highway="residential")
    town.road(IN, (100, -100), OUT, highway="secondary_link")
    assert bypass.find(THROUGH, self.details(town)) == []

  def test_the_router_has_the_last_word(self):
    details = self.details(corner())
    detour = route([SOUTH, (900, -600), (900, 0)], [(900, 0), EAST])
    slow = [s | {'duration': s['duration'] + 10} for s in OVER_LINK]
    elsewhere = route([SOUTH, (300, -300)], [(300, -300), EAST])
    for name, answer in (("longer", detour), ("slower", slow), ("another way", elsewhere)):
      with self.subTest(name):
        assert bypass.take(Router(answer), REQUEST, THROUGH, details) is THROUGH

  def test_keeps_the_points_of_a_chosen_way(self):
    before, after = (*at(0, -300), 0.0), (*at(300, 0), 90.0)
    router = Router()
    bypass.take(router, replace(REQUEST, via=(before, after)), THROUGH, self.details(corner()))
    assert router.asked[-1].via[0] == before and router.asked[-1].via[2] == after and len(router.asked[-1].via) == 3

  def test_failures_leave_the_route(self):
    with patch.object(bypass, "media_dir", lambda: self.folder):
      router = Router(RoutingError("no answer"))
      assert bypass.improve(router, REQUEST, THROUGH) is THROUGH and not router.asked, "no details file"
      corner().write(self.folder / ("test" + md.SUFFIX))
      assert bypass.improve(router, REQUEST, THROUGH) is THROUGH and len(router.asked) == 1
      assert bypass.improve(Router(), REQUEST, THROUGH) is OVER_LINK
      (self.folder / ("test" + md.SUFFIX)).write_bytes(b"not a database")
      assert bypass.improve(Router(), REQUEST, THROUGH) is THROUGH


# 12 km, and another way of 13 km
OURS = [[(0, 0), (6000, 0)], [(6000, 0), (6000, 6000)]]
OTHER = [[(0, 0), (0, 6500)], [(0, 6500), (6000, 6500), (6000, 6000)]]


def ahead(legs=OURS):
  return np.array([at(*p) for leg in legs for p in leg])


class Mapbox:
  name = "mapbox"

  def __init__(self, routes, via=None):
    self.answer, self.via, self.asked = routes, via, []

  def route(self, request):
    return self.routes(request)[0]

  def routes(self, request):
    self.asked.append(request)
    if isinstance(self.answer, Exception):
      raise self.answer
    return [self.via] if request.via else self.answer


class TestLiveTraffic(unittest.TestCase):
  def test_time_left(self):
    traffic = live_traffic.ask(Mapbox([route(*OURS, speed=10.0, typical=15.0)]), REQUEST, ahead())
    assert traffic.faster is None
    self.assertAlmostEqual(traffic.left, 1200, delta=5)
    self.assertAlmostEqual(traffic.typical, 800, delta=5)
    steps = route(*OURS, speed=10.0, typical=15.0)
    del steps[1]['duration_typical'], steps[2]['duration_typical']
    self.assertAlmostEqual(live_traffic.typical_of(steps), 1000, delta=5)
    assert live_traffic.typical_of(route(*OURS)) == 0.0

  def test_a_faster_way(self):
    ours, other = route(*OURS, speed=5.0), route(*OTHER, speed=20.0)
    traffic = live_traffic.ask(Mapbox([other, ours]), REQUEST, ahead())
    assert traffic.faster is other and traffic.saves > 1500
    around_a_block = route([(0, 0), (3000, 0), (3000, 200), (3200, 200), (3200, 0), (6000, 0)], OURS[1], speed=5.0)
    assert live_traffic.ask(Mapbox([other, around_a_block]), REQUEST, ahead()).faster is other
    better = route(*OTHER, speed=21.0)
    assert live_traffic.ask(Mapbox([other, ours]), REQUEST, ahead(), lambda *_: better).faster is better
    close = route(*OTHER, speed=5.5)
    assert live_traffic.ask(Mapbox([close, ours]), REQUEST, ahead()).faster is None, "not worth it"

  def test_asks_about_our_own_way(self):
    ours, other = route(*OURS, speed=5.0), route(*OTHER, speed=20.0)
    mapbox = Mapbox([other], via=ours)
    traffic = live_traffic.ask(mapbox, REQUEST, ahead())
    assert mapbox.asked[-1].via and traffic.faster is other and traffic.left > 2000
    assert live_traffic.ask(Mapbox([other], via=other), REQUEST, ahead()) is None, "nothing is known about our way"

  def test_when_it_asks(self):
    live, mine, work = live_traffic.LiveTraffic(start=lambda w: works.append(w)), object(), None
    works = []
    question = lambda: (Mapbox([route(*OURS)]), REQUEST, ahead())  # noqa: E731
    live.new_route(100.0, live=True)
    assert live.update(100.0 + live_traffic.PERIOD - 1, mine, question) is None and not works
    live.update(100.0 + live_traffic.PERIOD, mine, question)
    live.update(100.0 + 3 * live_traffic.PERIOD, mine, question)
    assert len(works) == 1, "one question at a time"
    work = works.pop()
    work()
    assert live.update(100.0 + live_traffic.PERIOD + 1, object(), question) is None, "it is about another route"
    live.new_route(0.0, live=False)
    live.update(live_traffic.FIRST, mine, question)
    works.pop()()
    assert live.update(live_traffic.FIRST + 1, mine, question).left > 0

  def test_failures_are_quiet(self):
    for error in (RoutingError("no connection"), ValueError("x")):
      live = live_traffic.LiveTraffic(start=lambda w: w())
      live.update(1.0, self, lambda e=error: (Mapbox(e), REQUEST, ahead()))
      assert live.answer is None and not live.busy

  def test_note(self):
    ni = messaging.new_message('navInstruction').navInstruction
    for left, typical, expected in ((1500, 0, ""), (1500, 1400, ""), (6600, 6200, ""), (1500, 900, "Traffic: 10 min longer than usual")):
      ni.timeRemaining, ni.timeRemainingTypical = left, typical
      assert traffic_note(ni) == expected


class TestNavd(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    self.enterContext(patch.object(bypass, "media_dir", lambda: self.folder))
    self.params = Params()
    self.params.put("MapboxToken", SECRET, block=True)
    sm = MagicMock()
    sm.frame = 1
    self.engine = RouteEngine(sm, MagicMock(), params=self.params)
    self.engine.last_position, self.engine.last_bearing = at(*SOUTH), 0.0

  def calculate(self, router, destination=EAST):
    self.engine.nav_destination = at(*destination)
    with patch("openpilot.selfdrive.navigation.navd.make_providers", return_value=[router]):
      self.engine.calculate_route(at(*destination))

  def test_bypass_lanes(self):
    corner().write(self.folder / ("test" + md.SUFFIX))
    self.calculate(Router())
    assert self.engine.route is OVER_LINK
    self.params.put_bool("WhiskersBypassLanes", False, block=True)
    router = Router()
    self.calculate(router)
    assert self.engine.route is THROUGH and len(router.asked) == 1

  def test_a_dead_connection(self):
    """Nobody waits for Mapbox to give up while the 3X can find a way by itself. It takes 8 to 16 seconds."""
    self.params.put_bool("WhiskersBypassLanes", False, block=True)
    go = threading.Event()
    self.addCleanup(go.set)

    class Slow(Router):
      def route(self, request):
        go.wait(20)
        return super().route(request)

    class Nothing(Router):
      def route(self, request):
        raise RoutingError("not on this map")

    def ask(own):
      mapbox, here, public = Slow(plain=route(*OTHER)), own(), Router(plain=route(*OURS))
      mapbox.name, here.name, public.name = "mapbox", "offline", "valhalla"
      with patch("openpilot.selfdrive.navigation.navd.make_providers", return_value=[mapbox, here, public]):
        self.engine.calculate_route(at(*EAST))

    with patch.object(navd, "ANSWER_WITHIN", 0.1), patch.object(navd, "FIRST_ANSWER_WITHIN", 1.0):
      for least, most in ((1.0, 15.0), (0.1, 0.9)):  # the first route, then one after a missed turn
        began = time.monotonic()
        ask(Router)
        assert least <= time.monotonic() - began < most
        assert self.engine.provider == "offline" and self.engine.route is THROUGH and self.engine.status["errors"] == ["mapbox takes long"]
      threading.Timer(0.3, go.set).start()
      ask(Nothing)
      assert self.engine.provider == "mapbox" and self.engine.route is not THROUGH, "where the 3X's map ends, a late answer is still wanted"
    ask(Nothing)
    assert self.engine.provider == "mapbox" and self.engine.status["errors"] == []

  def drive(self, mapbox, plain=None, provider="mapbox"):
    self.engine.last_position = at(0, 0)
    first = Router(plain=plain or route(*OURS, speed=10.0, typical=10.0))
    first.name = provider
    self.calculate(first, (6000, 6000))
    self.engine.live_traffic.start = lambda work: work()
    self.engine.live_traffic.next = 0.0
    with patch("openpilot.selfdrive.navigation.navd.MapboxDirections", return_value=mapbox) as made:
      made.name = "mapbox"
      self.engine.update_traffic()
      self.engine.update_traffic()
    return self.engine.remaining(0.0)

  def test_arrival_time(self):
    _, left, typical = self.drive(Mapbox([route(*OURS, speed=5.0, typical=10.0)]))
    self.assertAlmostEqual(left, 2400, delta=10)
    self.assertAlmostEqual(typical, 1200, delta=10)
    self.engine.send_instruction()
    sent = [c.args[1] for c in self.engine.pm.send.call_args_list if c.args[0] == 'navInstruction'][-1].navInstruction
    self.assertAlmostEqual(sent.timeRemaining, left, delta=1)
    self.assertAlmostEqual(sent.timeRemainingTypical, typical, delta=1)

  def test_traffic_for_a_route_from_elsewhere(self):
    _, left, typical = self.drive(Mapbox([route(*OURS, speed=5.0, typical=10.0)]), route(*OURS), provider="offline")
    self.assertAlmostEqual(left, 2400, delta=10)
    self.assertAlmostEqual(typical, 1200, delta=10)

  def test_a_faster_way_only_if_wanted(self):
    ours, other = route(*OURS, speed=5.0), route(*OTHER, speed=20.0)
    self.drive(Mapbox([other, ours]))
    assert self.engine.route is not other, "by default only the time"
    self.params.put("WhiskersLiveTraffic", "reroute", block=True)
    self.drive(Mapbox([other, ours]))
    assert self.engine.route is other and self.engine.step_idx == 0
    self.engine.via = [[*at(3000, 0), 90.0]]
    self.engine.routed_for = None
    self.drive(Mapbox([other, ours]))
    assert self.engine.route is not other, "the driver chose this way"

  def test_nobody_is_asked(self):
    for param, value in (("WhiskersLiveTraffic", "off"), ("NavRoutingProvider", "offline"), ("NavRoutingProvider", "valhalla")):
      before = self.params.get(param)
      self.params.put(param, value, block=True)
      mapbox = Mapbox([route(*OURS)])
      self.drive(mapbox)
      assert not mapbox.asked, (param, value)
      self.params.put(param, before or "auto", block=True)
    self.params.remove("MapboxToken")
    self.engine.mapbox_token = None
    mapbox = Mapbox([route(*OURS)])
    self.drive(mapbox)
    assert not mapbox.asked


STUB = '''
import json, os, signal, sys, time
class ValhallaError(Exception): pass
def get_config(tile_extract, tile_dir): return {"mjolnir": {"tile_extract": tile_extract}}
class Actor:
  def __init__(self, config): assert config["mjolnir"]["max_cache_size"] > 0 and os.path.isfile(config["mjolnir"]["tile_extract"])
  def route(self, request):
    how = open(os.path.join(os.path.dirname(__file__), "how")).read()
    if how == "none": raise ValhallaError("No path could be found for input")
    if how == "crash": os.kill(os.getpid(), signal.SIGKILL)
    if how == "hang": time.sleep(30)
    a, b = request["locations"][0], request["locations"][-1]
    step = {"geometry": {"coordinates": [[a["lon"], a["lat"]], [b["lon"], b["lat"]]]}, "distance": 1, "duration": 1}
    return {"code": "Ok", "routes": [{"legs": [{"steps": [step]}]}]}
'''


class TestOfflineRouter(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.media = Path(folder.name)
    self.enterContext(patch.object(offline_router, "media_dir", lambda: self.media))

  def install(self, how="ok") -> Path:
    folder = self.media / offline_router.FOLDER
    (folder / "python/valhalla").mkdir(parents=True, exist_ok=True)
    (folder / "python/valhalla/__init__.py").write_text(STUB)
    (folder / "python/valhalla/how").write_text(how)
    (folder / "tiles.tar").touch()
    (folder / "router.json").write_text(json.dumps({"format": 1, "valhalla": "3", "made": "2026-01-02", "bounds": [-96, 39, -94, 41]}))
    return folder

  def test_a_route(self):
    self.install()
    steps, = offline_router.OfflineValhalla().routes(REQUEST)
    assert steps[0]['geometry']['coordinates'] == [list(REQUEST.origin), list(REQUEST.destination)]

  def test_failures(self):
    offline = offline_router.OfflineValhalla()
    with self.assertRaisesRegex(RoutingError, "no router"):
      offline.route(REQUEST)
    for how, text in (("none", "No path could be found"), ("crash", "failed")):
      self.install(how)
      with self.assertRaisesRegex(RoutingError, text):
        offline.route(REQUEST)
    self.install("hang")
    with patch.object(offline_router, "TIMEOUT", 1.0), self.assertRaisesRegex(RoutingError, "no answer"):
      offline.route(REQUEST)
    with self.assertRaisesRegex(RoutingError, "outside the map"):
      offline.route(replace(REQUEST, destination=(10.0, 50.0)))

  def test_what_counts_as_installed(self):
    folder = self.install()
    assert offline_router.installed().made == "2026-01-02"
    for text in ("", "[]", "{}", '{"format": 2, "valhalla": "3", "made": "x", "bounds": [0, 0, 1, 1]}'):
      (folder / "router.json").write_text(text)
      assert offline_router.installed() is None, text
    self.install()
    (folder / "tiles.tar").unlink()
    assert offline_router.installed() is None

  def test_order(self):
    names = lambda *args: [p.name for p in make_providers(*args)]  # noqa: E731
    assert names("offline", "tok", "http://own.example") == ["offline"], "nobody else, also when it isn't installed"
    self.install()
    assert names("auto", "tok", None) == ["mapbox", "offline", "valhalla"]
    assert names("auto", None, None) == ["offline", "valhalla"]
    assert [getattr(p, "url", p.name) for p in make_providers("auto", "tok", "http://own.example")] == \
      ["mapbox", "http://own.example", "offline",
       "https://valhalla1.openstreetmap.de"]
    assert names("valhalla", "tok", "http://own.example") == ["valhalla", "offline"]


def mapbox_tile(*roads) -> bytes:
  """A tile in Mapbox's schema with one horizontal line per dict of tags."""
  keys, values, features = [], [], b''
  for tags in roads:
    pairs = []
    for key, value in tags.items():
      keys.append(key)
      values.append(value)
      pairs += [len(keys) - 1, len(values) - 1]
    geometry = b''.join(varint(v) for v in [9, 0, 4096, 10, 8192, 0])
    features += field(2, field(2, b''.join(varint(v) for v in pairs)) + field(3, 2) + field(4, geometry))
  layer = field(15, 2) + field(1, b'road') + features + b''.join(field(3, k.encode()) for k in keys) + \
    b''.join(field(4, field(1, v.encode())) for v in values) + field(5, 4096)
  return field(3, layer)


class TestMapboxTiles(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    self.enterContext(patch.object(mapbox_tiles.Paths, "comma_home", lambda: str(self.folder / "home")))
    self.enterContext(patch.object(tile_sources, "media_dir", lambda: self.folder))
    self.now = time.time() + 60  # noqa: TID251 - files get the real time, and are never newer than the clock outside of a test
    self.answers: list = []
    self.asked: list[str] = []

  def tiles(self, wait=True) -> MapboxTiles:
    tiles = MapboxTiles(SECRET, wait, clock=lambda: self.now)
    self.addCleanup(tiles.close)

    def get(url, params, **_):
      assert params == {'access_token': SECRET} and SECRET not in url
      self.asked.append(url.removeprefix(mapbox_tiles.URL))
      answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
      if isinstance(answer, Exception):
        raise answer
      return SimpleNamespace(status_code=answer if isinstance(answer, int) else 200, content=answer if isinstance(answer, bytes) else b'')
    tiles.session = SimpleNamespace(get=get, close=lambda: None)
    return tiles

  def test_roads_look_the_same(self):
    data = mapbox_tile({'class': 'motorway', 'structure': 'bridge', 'oneway': 'true'}, {'class': 'street', 'structure': 'tunnel', 'oneway': 'false'},
                       {'class': 'path', 'type': 'footway'}, {'class': 'major_rail'}, {'class': 'ferry'})
    highway, street = decode_roads(data)
    assert (road_style(highway), highway.bridge, highway.oneway) == (MAJOR, True, True)
    assert (road_style(street), street.tunnel, street.oneway) == (STREET, True, False)

  def test_cache(self):
    tiles, self.answers = self.tiles(), [b'tile']
    assert [tiles.get(15, 1, 2) for _ in range(3)] == [b'tile'] * 3 and self.asked == ["/15/1/2.mvt"]
    self.now += mapbox_tiles.FRESH + 60
    self.answers = [b'newer']
    assert tiles.get(15, 1, 2) == b'newer'
    self.now += mapbox_tiles.FRESH + 60
    self.answers = [requests.ConnectionError(SECRET)]
    assert tiles.get(15, 1, 2) == b'newer', "older is better than nothing without a connection"
    self.now += mapbox_tiles.KEEP
    with self.assertRaises(OSError):
      self.tiles().get(15, 1, 2)

  def test_limit(self):
    tiles, self.answers = self.tiles(), [bytes(range(256))]
    for x in range(10):
      tiles.get(15, x, 0)
    with patch.object(mapbox_tiles, "CACHE_LIMIT", 1000):
      assert 1 <= len(list(self.tiles().cache.iterdir())) <= 3

  def test_errors_never_show_the_token(self):
    tiles = self.tiles()
    for answer in (401, 429, 500, requests.ConnectionError(f"https://x?access_token={SECRET}"), requests.Timeout(SECRET)):
      self.answers = [answer]
      with self.assertRaises(OSError) as e:
        tiles.get(15, 1, 2)
      assert SECRET not in "".join(traceback.format_exception(e.exception)), "as the log has it"
    self.answers = [404]
    assert tiles.get(15, 1, 2) is None

  def test_never_waits(self):
    tiles, go = self.tiles(wait=False), threading.Event()
    self.answers = [b'tile']
    fetch = tiles._fetch
    with patch.object(tiles, "_fetch", side_effect=lambda t: (go.wait(5), fetch(t))[1]):
      tiles.prefetch([(15, x, 0) for x in range(3)])
      for _ in range(3):
        with self.assertRaises(TileOnItsWay):
          tiles.get(15, 0, 0)
      go.set()
      tiles.pool.shutdown(wait=True)
    assert tiles.get(15, 0, 0) == b'tile' and len(self.asked) == 3

  def test_gives_up_without_a_connection(self):
    tiles, self.answers = self.tiles(wait=False), [requests.ConnectionError()]
    tiles.prefetch([(15, x, 0) for x in range(200)])
    tiles.pool.shutdown(wait=True)
    assert mapbox_tiles.GIVE_UP <= len(self.asked) <= mapbox_tiles.GIVE_UP + mapbox_tiles.WORKERS

  def test_beyond_the_offline_map(self):
    (self.folder / "home.pmtiles").write_bytes(make_archive())  # one tile, at zoom 0
    params = Params()
    params.put("MapboxToken", SECRET, block=True)
    archive, name = tile_sources.open_tiles(params)
    self.addCleanup(archive.close)
    archive.other, self.answers = self.tiles(), [b'tile']
    assert name.endswith("home.pmtiles + mapbox") and archive.get(0, 0, 0) and not self.asked, "what is here isn't asked for"
    assert archive.get(1, 1, 1) == b'tile' and archive.failed == set()
    self.answers = [requests.ConnectionError()]
    assert archive.get(1, 0, 1) is None and tile_sources.failed_tiles(archive) == {(1, 0, 1)} and archive.get(0, 0, 0), "the offline map goes on"
    self.answers = [404]
    assert archive.get(1, 0, 1) is None and not archive.failed

  def test_the_map_on_the_device_stands_in_for_mapbox(self):
    """A valley without a signal, with Mapbox's map chosen."""
    (self.folder / "home.pmtiles").write_bytes(make_archive())  # one tile, at zoom 0
    params = Params()
    params.put("MapboxToken", SECRET, block=True)
    params.put("NavTilesSource", "mapbox", block=True)
    archive, name = tile_sources.open_tiles(params)
    self.addCleanup(archive.close)
    now, here = [100.0], archive.other.get(0, 0, 0)
    archive.first, archive.clock = self.tiles(), lambda: now[0]
    assert here and name.startswith("mapbox + local:")
    self.answers = [b'theirs']
    assert archive.get(1, 1, 1) == b'theirs' and archive.get(0, 0, 0) == b'theirs', "with a connection it is Mapbox's"
    for path in archive.first.cache.glob("0-0-0"):
      path.unlink()
    self.answers = [requests.ConnectionError()]
    assert archive.get(0, 0, 0) == here
    asked = len(self.asked)
    assert archive.get(0, 0, 0) == here and archive.get(1, 1, 1) == b'theirs' and len(self.asked) == asked, "each tile, what was fetched stays"
    assert archive.get(1, 0, 1) is None and not tile_sources.failed_tiles(archive)
    now[0] += archive.RETRY + 1
    with self.assertRaises(OSError):  # neither has it: asked for again later, as before
      archive.get(1, 0, 0)
    now[0] += archive.RETRY + 1
    self.answers = [b'theirs again']
    assert archive.get(0, 0, 0) == b'theirs again'

  def slow_mapbox(self):
    """Mapbox's map as the screen opens it, with the map on the device behind it, and Mapbox answering when it is told to."""
    (self.folder / "home.pmtiles").write_bytes(make_archive())  # one tile, at zoom 0
    params = Params()
    params.put("MapboxToken", SECRET, block=True)
    params.put("NavTilesSource", "mapbox", block=True)
    archive, _ = tile_sources.open_tiles(params, wait=False)
    self.addCleanup(archive.close)
    now, go = [100.0], threading.Event()
    self.addCleanup(go.set)
    archive.first, archive.clock = self.tiles(wait=False), lambda: now[0]
    fetch = archive.first._fetch
    archive.first._fetch = lambda tile: (go.wait(20), fetch(tile))[1]
    return archive, now, go

  def wait_for(self, archive, *tile):
    deadline = time.monotonic() + 5
    while not archive.arrived(*tile):
      assert time.monotonic() < deadline
      time.sleep(0.01)

  def test_the_map_on_the_device_stands_in_while_mapbox_is_slow(self):
    archive, now, go = self.slow_mapbox()
    here = archive.other.get(0, 0, 0)
    self.answers = [b'theirs']
    for _ in range(3):
      with self.assertRaises(TileOnItsWay):  # with a good signal it is here in a moment, and nothing is drawn twice
        archive.get(0, 0, 0)
    now[0] += archive.PATIENCE
    assert archive.get(0, 0, 0) == here and tile_sources.standing_in(archive) == {(0, 0, 0)} and not archive.arrived(0, 0, 0)
    go.set()
    self.wait_for(archive, 0, 0, 0)
    assert archive.get(0, 0, 0) == b'theirs' and not tile_sources.standing_in(archive) and len(self.asked) == 1

  def test_failures_of_an_outage_end_with_it(self):
    """Six questions that failed together are one outage of 30 seconds, not six in a row."""
    archive, now, go = self.slow_mapbox()
    self.answers = [requests.ConnectionError()]
    tiles = [(3, x, 0) for x in range(6)]
    for tile in tiles:
      with self.assertRaises(TileOnItsWay):
        archive.get(*tile)
    go.set()
    for tile in tiles:
      self.wait_for(archive, *tile)
    with self.assertRaises(OSError):  # neither has it
      archive.get(*tiles[0])
    now[0] += archive.RETRY + 1
    self.answers = [b'theirs']
    for tile in tiles:
      with contextlib.suppress(TileOnItsWay):
        archive.get(*tile)
      self.wait_for(archive, *tile)
      assert archive.get(*tile) == b'theirs'

  def test_the_driving_model_gets_the_map_on_the_device(self):
    """Whatever the screen shows. Without such a map it gets Mapbox's."""
    params = Params()
    params.put("MapboxToken", SECRET, block=True)
    for choice in ("auto", "mapbox"):
      params.put("NavTilesSource", choice, block=True)
      archive, name = tile_sources.open_tiles(params, wait=False, driving=True)
      archive.close()
      assert name == "mapbox" and isinstance(archive, MapboxTiles), choice
    (self.folder / "home.pmtiles").write_bytes(make_archive())
    for choice in ("auto", "mapbox"):
      params.put("NavTilesSource", choice, block=True)
      archive, name = tile_sources.open_tiles(params, wait=False, driving=True)
      archive.close()
      assert name.startswith("local:") and name.endswith(" + mapbox"), choice
    source = patch('openpilot.selfdrive.navigation.mapsd.latest_gps_source', return_value=None)
    with source, patch.object(tile_sources, "candidates", side_effect=OSError) as asked:
      d = MapsD()
      d.tracker = MagicMock()
      d.update(MagicMock(updated={'navRoute': False}))
    assert asked.call_args.args[3] is True, "mapsd asks for the model's map"

  def test_who_gets_it(self):
    params = Params()
    params.put("MapboxToken", SECRET, block=True)
    archive, name = tile_sources.open_tiles(params)
    archive.close()
    assert name == "mapbox"
    with self.assertRaisesRegex(OSError, "no map tile source"):  # the check behind lane changes to the left
      tile_sources.open_tiles(params, osm_only=True)
    (self.folder / "home.pmtiles").write_bytes(make_archive())
    for choice, osm_only, expected in (("auto", True, ["local"]), ("local", False, ["local"]), ("mapbox", False, ["mapbox", "local"]),
                                       ("mapbox", True, ["local"]),  # the picture is Mapbox's, one-way roads are still known
                                       ("auto", False, ["local", "mapbox"])):
      params.put("NavTilesSource", choice, block=True)
      archive, name = tile_sources.open_tiles(params, osm_only=osm_only)
      archive.close()
      assert [part.split(":")[0] for part in name.split(" + ")] == expected, (choice, osm_only)
    names = lambda: [n.split(":")[0] for n, _ in tile_sources.candidates(params)]  # noqa: E731
    params.put("NavTilesSource", "auto", block=True)
    for provider in ("offline", "valhalla"):
      params.put("NavRoutingProvider", provider, block=True)
      assert names() == ["local"], "Mapbox isn't to be told about the trip"
    params.put("NavRoutingProvider", "auto", block=True)
    assert names() == ["local", "mapbox"]
    params.put_bool("WhiskersMapboxMap", False, block=True)
    assert names() == ["local"]
    params.put_bool("WhiskersMapboxMap", True, block=True)
    params.remove("MapboxToken")
    assert names() == ["local"]

  def test_mapsd_goes_on_while_a_tile_is_on_its_way(self):
    d = MapsD()
    d.renderer = MagicMock()
    d.renderer.render.side_effect = TileOnItsWay
    d.renderer.archive = SimpleNamespace(failed=set(), close=lambda: None)
    line = messaging.new_message('navRoute').navRoute
    line.coordinates = [{'longitude': i * 1e-3, 'latitude': 0.} for i in range(5)]
    gps = messaging.new_message('gpsLocation').gpsLocation
    gps.longitude, gps.hasFix = 1e-3, True
    sm = MagicMock(updated={'navRoute': True}, logMonoTime={'gpsLocation': 123}, recv_time={'gpsLocation': 100.})
    sm.__getitem__.side_effect = {'navRoute': line, 'gpsLocation': gps}.get
    with patch('openpilot.selfdrive.navigation.mapsd.latest_gps_source', return_value='gpsLocation'):
      assert d.update(sm)[1] == 0 and d.renderer is not None and d.retry_at <= time.monotonic()
      image = np.full((256, 256), 255, dtype=np.uint8)
      d.renderer.render.side_effect = [(image, True), (image, False)]
      assert d.update(sm)[1] == 123
      d.renderer.archive.failed = {(15, 1, 1)}
      assert d.update(sm)[1] == 0 and d.renderer is None and d.retry_at > time.monotonic(), "asked for again later"


class TestTools(MapTestCase):
  def test_details_of_neighbors(self):
    """Both files have the road across the border."""
    def osm(name, *ways):
      nodes = "".join(f'<node id="{i}" lat="40.0" lon="{-95 + i * 0.001}"/>' for i in range(1, 10))
      path = self.folder / name
      path.write_text("<osm>" + nodes + "".join(
        f'<way id="{i}">' + "".join(f'<nd ref="{r}"/>' for r in refs) + '<tag k="highway" v="residential"/></way>' for i, refs in ways) + "</osm>")
      return path
    one, two = osm("one.osm", (1, (1, 2)), (2, (2, 3))), osm("two.osm", (2, (2, 3)), (3, (3, 4)))
    edges = lambda *sources: builder.build(list(sources), self.folder / "out.details.sqlite")["edges"]  # noqa: E731
    assert (edges(one), edges(two), edges(one, two)) == (2, 2, 3)

  def test_a_broken_download_leaves_nothing(self):
    out = self.folder / "home.pmtiles"
    args = SimpleNamespace(pmtiles="pmtiles", source="https://example.invalid/x.pmtiles", bbox="-95,40,-94,41", center=None, out=out, dry_run=False)

    def run(command, **_):
      Path(command[3]).write_bytes(b"half of it")
      return subprocess.CompletedProcess(command, 1)
    with patch.object(maps.subprocess, "run", side_effect=run) as runs, patch.object(maps.time, "sleep"), self.assertRaises(SystemExit):
      maps.extract(args)
    assert runs.call_count == maps.ATTEMPTS and not list(self.folder.iterdir())

  def test_only_the_wheel_that_was_tested(self):
    wheel, tiles = self.folder / "wheel.whl", self.folder / "tiles.tar"
    wheel.write_bytes(b"something else")
    tiles.touch()
    args = SimpleNamespace(out=self.folder / "valhalla", bbox="-95,40,-94,41", tiles=tiles, extracts=[], wheel=wheel, jobs=1)
    with self.assertRaisesRegex(SystemExit, "not the file"):
      maps.router(args)
    assert {p.name for p in self.folder.iterdir()} == {"wheel.whl", "tiles.tar"}


if __name__ == "__main__":
  unittest.main()
