"""The 3X navigation UI: text, what it claims about route following, geometry, and a headless render of every screen."""
import ast
import datetime
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("RAYLIB_BACKEND", "headless")  # before raylib is imported: without a display it would crash the worker

import numpy as np

from openpilot.common.basedir import BASEDIR
from openpilot.selfdrive.navigation.tight_turns import LIMIT_PARAM
from openpilot.selfdrive.ui.whiskers import nav_text as t


def model(**kwargs):
  base = {'routeConditioned': False, 'activeModel': 'stock', 'pendingModel': '', 'requestedMode': 'auto', 'knavAvailable': True, 'knavError': '',
          'navMapValid': False, 'navInstructionValid': False}
  return SimpleNamespace(**(base | kwargs))


class TestText(unittest.TestCase):
  def test_distance(self):
    assert [t.format_distance(m, False) for m in (-5, 30, 200, 400, 1609, 40000)] == ['0 ft', '100 ft', '650 ft', '0.2 mi', '1.0 mi', '25 mi']
    assert [t.format_distance(m, True) for m in (4, 994, 996, 1500, 40000)] == ['0 m', '990 m', '1.0 km', '1.5 km', '40 km']

  def test_time(self):
    assert [t.format_duration(s) for s in (5, 600, 3600, 3900)] == ['1 min', '10 min', '1 h 00 min', '1 h 05 min']
    now = datetime.datetime(2026, 12, 21, 12, 30)
    assert t.format_arrival(3600, False, now) == '1:30 PM' and t.format_arrival(3600, True, now) == '13:30'

  def drive(self, seconds, left, start=datetime.datetime(2026, 12, 31, 23, 40)):
    """What the panel shows at 20 frames a second, with a time left that comes once a second. left: seconds to go after so many seconds"""
    shown, screen = [], t.TimeLeft()
    for frame in range(int(seconds * 20)):
      at = frame / 20
      with mock.patch.object(t, "wall_time", lambda at=at: start + datetime.timedelta(seconds=at)):
        shown.append((screen.arrival(left(int(at)), False), screen.left(left(int(at)))))
    return [[a for i, a in enumerate(texts) if i == 0 or texts[i - 1] != a] for texts in zip(*shown, strict=True)]

  def test_the_arrival_time_does_not_go_back_and_forth(self):
    # as fast as planned, and there just on the full minute; a little faster and slower in turns, as on every recorded drive
    assert self.drive(120, lambda s: 1200.0 - s)[0] == ['12:00 AM']
    arrival, left = self.drive(600, lambda s: 1200.0 - s + 6 * math.sin(s / 9))
    assert len(arrival) == 1 and left == [f'{m} min' for m in range(20, 9, -1)]

  def test_a_later_arrival_is_told(self):
    # standing at a light for five minutes: later by a minute each minute, never earlier again
    assert self.drive(300, lambda s: 1225.0)[0] == [f'12:0{m} AM' for m in range(6)]
    # another route is there at once
    arrival, left = self.drive(20, lambda s: 1225.0 if s < 10 else 1500.0)
    assert arrival == ['12:00 AM', '12:05 AM'] and left == ['20 min', '25 min'], (arrival, left)

  def test_only_drawable_characters(self):
    assert t.display_text('Café São Paulo → Łódź') == 'Cafe Sao Paulo  odz'
    assert t.display_text('東京') == ''

  def test_titles_for_unnamed_maneuvers(self):
    assert t.instruction_title('turn', 'sharp left', '') == 'Turn left'
    assert t.instruction_title('off ramp', 'slight right', '') == 'Keep right'
    assert t.instruction_title('arrive', '', '') == 'Arrive at your destination'
    assert t.instruction_title('turn', 'left', 'Main St') == 'Main St'

  def test_route_following_is_only_claimed_when_true(self):
    following_model = model(routeConditioned=True, activeModel='knav')
    assert t.route_use_status(following_model, True, True) == ("WhiskersPilot is following the route", True)
    assert t.route_use_status(following_model, True, False) == ("Ready to follow the route", False), "nobody has engaged it"
    not_following = [model(), model(activeModel='knav'), model(activeModel='knav', navMapValid=True), model(pendingModel='knav'),
                     model(requestedMode='stock'), model(knavAvailable=False, knavError='too slow on this device')]
    for m in not_following:
      text, following = t.route_use_status(m, True, True)
      assert not following and 'is following' not in text, text
    assert not t.route_use_status(model(routeConditioned=True), False, True)[1], "a dead modeld follows nothing"
    assert 'too slow' in t.route_use_status(not_following[-1], True, True)[0]
    assert 'Press Cancel once' in t.route_use_status(not_following[3], True, True)[0]

  def test_who_steers(self):
    class SM(dict):
      alive = {'selfdriveState': True, 'carControl': True, 'carState': True}

    def steers(active=True, lat_active=True, standstill=False, **alive):
      sm = SM(selfdriveState=SimpleNamespace(active=active), carControl=SimpleNamespace(latActive=lat_active), carState=SimpleNamespace(standstill=standstill))
      sm.alive = SM.alive | alive
      return t.steers(sm)
    assert steers() and steers(lat_active=False, standstill=True), "it goes on when the light turns green"
    assert not steers(active=False) and not steers(active=False, standstill=True), "disengaged"
    assert not steers(lat_active=False), "paused by the turn signal, or a steering fault"
    assert not steers(selfdriveState=False) and not steers(carControl=False), "nothing is claimed without the messages"


class TestPose(unittest.TestCase):
  def test_extrapolates_then_stops(self):
    from openpilot.selfdrive.ui.whiskers.nav_panel import MAX_EXTRAPOLATION, Pose
    pose = Pose()
    assert pose.at(0.) is None
    pose.update_fix(0., 0., 90., 10., 0.)
    self.assertAlmostEqual(pose.at(1.)[0] * 111195, 10., delta=0.1)
    self.assertAlmostEqual(pose.at(60.)[0] * 111195, 10. * MAX_EXTRAPOLATION, delta=0.1)

  def test_snaps_to_the_route_only_nearby(self):
    from openpilot.selfdrive.ui.whiskers.nav_panel import Pose
    pose = Pose()
    pose.set_route(np.array([[0., 0.], [0.01, 0.]]))
    pose.update_fix(0.001, 10 / 111195, 45., 5., 0.)  # 10 m off
    self.assertAlmostEqual(pose.at(0.)[1], 0., places=7)
    pose.update_fix(0.002, 80 / 111195, 45., 5., 0.)
    self.assertAlmostEqual(pose.at(0.)[1] * 111195, 80, delta=0.1)

  def test_heading_is_held_when_stopped_and_wraps(self):
    from openpilot.selfdrive.ui.whiskers.nav_panel import Pose
    pose = Pose()
    pose.update_fix(0., 0., 359., 10., 0.)
    pose.at(0.)
    pose.update_fix(0., 0., 180., 0.2, 1.)  # noise at a standstill
    assert pose.fix[2] == 359.
    pose.update_fix(0., 0., 3., 10., 2.)
    assert pose.at(2.)[2] in (0., 360.) or pose.at(2.)[2] < 10 or pose.at(2.)[2] > 350


class TestTileLoader(unittest.TestCase):
  def test_failure_is_reported_and_never_blocks(self):
    from openpilot.selfdrive.ui.whiskers.map_view import TileLoader

    def broken():
      raise OSError("no tiles here")
    loader = TileLoader(broken)
    start = time.monotonic()
    assert loader.get([(1, 1)]) == []
    assert time.monotonic() - start < 0.1
    deadline = time.monotonic() + 3
    while not loader.error and time.monotonic() < deadline:
      time.sleep(0.01)
    assert loader.error == "no tiles here"
    loader.close()
    loader._thread.join(2)
    assert not loader._thread.is_alive()


  def test_a_slow_signal(self):
    """The whole view is asked for at once, the map on the device stands in, and Mapbox's replaces it. Nothing is read again while it is on its way."""
    from openpilot.selfdrive.navigation.tile_sources import TileOnItsWay
    from openpilot.selfdrive.ui.whiskers import map_view

    class Slow:
      min_zoom, max_zoom = 0, 15

      def __init__(self):
        self.standing_in, self.read, self.asked, self.here, self.patient = set(), [], set(), False, True

      def arrived(self, *tile):
        return self.here

      def get(self, *tile):
        self.asked.add(tile)
        if not self.here and self.patient:
          raise TileOnItsWay("on its way")
        self.read.append(tile)
        (self.standing_in.discard if self.here else self.standing_in.add)(tile)
        return b''

      def close(self):
        pass

    archive, view = Slow(), [(x, 7) for x in range(12)]
    loader = map_view.TileLoader(lambda: (archive, "slow"))
    self.addCleanup(loader.close)

    def until(done):
      deadline = time.monotonic() + 5
      while not done():
        assert time.monotonic() < deadline
        loaded = loader.get(view)
        time.sleep(0.005)
      return loaded

    with mock.patch.object(map_view, "LOOK_SECONDS", 0.02):
      until(lambda: len(archive.asked) == 12)
      assert not loader._tiles and not loader.error
      archive.patient = False
      until(lambda: len(loader._tiles) == 12)
      version, began = loader.version, time.monotonic()
      until(lambda: time.monotonic() - began > 0.2)
      assert len(archive.read) == 12 and loader.version == version == 12
      archive.here = True
      until(lambda: loader.version == 24)
      began = time.monotonic()
      assert len(until(lambda: time.monotonic() - began > 0.1)) == 12
      assert len(archive.read) == 24 and not loader._later, "and then it is done"


class TestMapInPieces(unittest.TestCase):
  """On the 3X a redraw of the map is spread over several frames of the screen."""
  PLACE = (-71.0655, 42.3550, 30.0, 12.0)

  @classmethod
  def setUpClass(cls):
    import raylib_nb as rl

    import openpilot.system.ui.lib.application  # noqa: F401 - as on the device, before there is a window. After it, target_raylib() fails
    if not rl.is_window_ready():
      rl.init_window(500, 400, "")  # going back to drawing on the screen needs one
      cls.addClassCleanup(rl.close_window)

  def view(self):
    from openpilot.selfdrive.navigation.renderer import MAJOR, STREET, mercator
    from openpilot.selfdrive.ui.whiskers.map_view import MapView
    longitude, latitude = self.PLACE[:2]
    starts = mercator(np.array([[longitude - 0.002, latitude], [longitude, latitude - 0.002], [longitude + 0.001, latitude - 0.002]]))
    ends = mercator(np.array([[longitude + 0.002, latitude], [longitude, latitude + 0.002], [longitude + 0.001, latitude + 0.002]]))
    tile = (starts, ends, np.array([MAJOR, STREET, STREET]), np.zeros(3, dtype=int))
    view = MapView(SimpleNamespace(zoom=15, version=1, get=lambda tiles: [tile]))
    view.set_route(np.array([[longitude, latitude - 0.001], [longitude, latitude + 0.0005]]))
    view._buffer, view._next = np.zeros((400, 500, 4), dtype=np.uint8), np.zeros((400, 500, 4), dtype=np.uint8)
    return view

  def test_the_same_picture_and_only_when_complete(self):
    whole, pieces = self.view(), self.view()
    whole._redraw = whole._steps(whole._next, *self.PLACE)
    whole._advance(math.inf)
    assert whole._redraw is None and whole._buffer.std() > 5 and whole._pin_at is not None
    pieces._redraw = pieces._steps(pieces._next, *self.PLACE)
    steps = 0
    while pieces._redraw is not None:
      assert not pieces._buffer.any() and pieces._pin_at is None, "an unfinished map is shown"
      pieces._advance(0.0)
      steps += 1
    assert steps > 4
    np.testing.assert_array_equal(pieces._buffer, whole._buffer)
    assert pieces._pin_at == whole._pin_at

  def test_takes_what_the_rest_of_the_screen_leaves(self):
    """More than about 45 ms of work in a frame and the next one comes 17 ms late."""
    from openpilot.selfdrive.ui.whiskers import map_view
    view = self.view()
    with mock.patch.object(map_view, "STEP_SECONDS", 0.005), mock.patch.object(map_view, "gui_app", SimpleNamespace(frame_work=0.0)) as app:
      for rest, share in ((0.028, 0.005), (0.0405, 0.0025), (0.048, map_view.LEAST_SECONDS)):  # by day without a route, as recorded with one, busy
        for took in (0.0, 0.004):  # what the map itself took the last time is no reason to take less
          app.frame_work, view._took = rest + took, took
          self.assertAlmostEqual(view._share(), share)
      app.frame_work, view._took = 0.06, 0.0
      longitude, latitude, bearing, speed = self.PLACE
      view._drawn_at = -math.inf
      view._redraw = view._steps(view._next, longitude, latitude, bearing, speed)
      frames = 0
      while view._redraw is not None and frames < 40:  # it always gets on
        view._advance(view._share())
        frames += 1
      assert view._redraw is None
    assert math.isinf(view._share()) or map_view.STEP_SECONDS < 1  # on a computer it is drawn at once

  def test_the_same_route_again_is_not_read_again(self):
    from openpilot.selfdrive.ui.whiskers.nav_panel import route_key
    reads = []

    class Points(list):
      def __getitem__(self, i):
        reads.append(i)
        return super().__getitem__(i)

    def route(n, move=0.0):
      return Points(SimpleNamespace(longitude=-71 - i * 1e-3 + move * (i >= n // 2), latitude=43 + i * 1e-3) for i in range(n))
    key = route_key(route(9000))
    assert len(reads) < 40
    self.assertEqual(key, route_key(route(9000)))
    self.assertNotEqual(key, route_key(route(8999)))
    self.assertNotEqual(key, route_key(route(9000, 0.01)))
    self.assertEqual(route_key(Points()), (0,))
    assert route_key(route(1)) and route_key(route(2))


class TestSettings(unittest.TestCase):
  def test_every_setting_has_a_place(self):
    """Each param of this fork that is meant to be chosen on the screen."""
    source = (Path(BASEDIR) / "openpilot/selfdrive/ui/whiskers/settings.py").read_text()
    for param in ("WhiskersDrivingModel", "WhiskersAutoLaneChange", "WhiskersRouteLaneChange", "WhiskersTurnSignals", "WhiskersStrongBraking",
                  "WhiskersDriverMonitoring", "WhiskersOsDownload", "NavigationEnabled", "NavRoutingProvider"):
      assert f'"{param}"' in source, param
    assert LIMIT_PARAM == "WhiskersTightTurnAngle" and "put(LIMIT_PARAM" in source
    assert '"WhiskersBrakeTest"' in (Path(BASEDIR) / "openpilot/selfdrive/ui/layouts/settings/developer.py").read_text()
    shell = (Path(BASEDIR) / "openpilot/selfdrive/ui/layouts/settings/settings.py").read_text()
    assert "PanelType.WHISKERS: PanelInfo(" in shell and "NAVIGATION" not in shell


class TestCharacters(unittest.TestCase):
  def test_the_font_has_what_the_screens_say(self):
    """Only listed characters are loaded. Any other one is drawn as a question mark, which nothing else notices."""
    from openpilot.system.ui.lib.application import EXTRA_FONT_CHARS
    from openpilot.system.ui.lib.multilang import FONT_FALLBACK_LANGUAGES, TRANSLATIONS_DIR, multilang
    loaded = set(EXTRA_FONT_CHARS).union(*(TRANSLATIONS_DIR.joinpath(f"app_{code}.po").read_text(encoding="utf-8")
                                           for code in multilang.languages.values() if code not in FONT_FALLBACK_LANGUAGES))
    base = Path(BASEDIR) / "openpilot"
    for file in (*(base / "selfdrive/ui/whiskers").glob("*.py"), base / "selfdrive/ui/layouts/settings/developer.py", base / "whiskers/brake_test_text.py"):
      said = {c for node in ast.walk(ast.parse(file.read_text())) if isinstance(node, ast.Constant) and isinstance(node.value, str) for c in node.value}
      assert not {c for c in said - loaded if not c.isascii()}, file.name


class TestArtwork(unittest.TestCase):
  def test_images_are_images(self):
    """Not LFS pointers: the objects would have to be in comma's bucket, and the screen would stay black on the device."""
    from openpilot.whiskers import theme
    names = [value for name, value in vars(theme).items() if name.isupper() and isinstance(value, str)]
    assert len(names) >= 7
    for name in names:
      assert (Path(BASEDIR) / "openpilot/selfdrive/assets" / name).read_bytes().startswith(b"\x89PNG"), name


class TestScreens(unittest.TestCase):
  def test_every_screen_renders(self):
    with tempfile.TemporaryDirectory() as folder:
      out = os.environ.get("WHISKERS_UI_SHOTS", folder)  # to look at them afterwards
      env = os.environ | {"RAYLIB_BACKEND": "headless"}
      run = subprocess.run([sys.executable, os.path.join(BASEDIR, "openpilot/tools/whiskers/ui_shots.py"), out], env=env, capture_output=True, text=True,
                           timeout=600)
      assert run.returncode == 0, run.stderr[-6000:]  # also what the layout check found
      assert len(list(Path(out).glob("*.png"))) >= 50


if __name__ == "__main__":
  unittest.main()
