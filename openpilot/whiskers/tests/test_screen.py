"""The calm night screen, the larger text and the colors: the decisions, without a screen. The drawing is checked by ui_shots.py."""
import importlib.util
import os
import unittest
from unittest import mock

os.environ.setdefault("RAYLIB_BACKEND", "headless")  # before raylib is imported

import numpy as np

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.whiskers import brightness, large_text, night
from openpilot.tools.whiskers import color_check

FRAME = 0.05  # 20 frames a second


class Messages:
  """What read_inputs looks at, as a SubMaster gives it."""

  def __init__(self, stale=(), invalid=()):
    self.data = {name: getattr(messaging.new_message(name), name) for name in ('whiskersCarState', 'carState', 'navInstruction')}
    self.alive = {name: name not in stale for name in self.data}
    self.valid = {name: name not in invalid for name in self.data}

  def __getitem__(self, name):
    return self.data[name]


class TestDarkness(unittest.TestCase):
  def run_for(self, darkness, seconds, lights='unknown', light=0.0, start=0.0):
    steps = round(seconds / FRAME)
    for i in range(steps):
      darkness.update(lights, light, start + i * FRAME)
    return start + steps * FRAME

  def test_headlights_that_are_on_come_first(self):
    assert night.Darkness.evidence('on', 35.) is True and night.Darkness.evidence('on', -1.) is True, "in a lit street"
    assert night.Darkness.evidence('on', 55.) is None, "half light"
    assert night.Darkness.evidence('on', 90.) is False, "lights on in the rain by day"
    for lights in ('unknown', 'off'):  # the Sonata says "off" in the dark as well
      assert night.Darkness.evidence(lights, 0.) is True and night.Darkness.evidence(lights, 90.) is False
      assert night.Darkness.evidence(lights, 15.) is None and night.Darkness.evidence(lights, -1.) is None

  def test_a_dark_drive_that_says_lights_off(self):
    d = night.Darkness()
    t = self.run_for(d, night.ENTER_AFTER + 1, lights='off', light=0.)
    assert d.dark
    self.run_for(d, FRAME, lights='off', light=-1., start=t)
    assert not d.dark

  def test_it_takes_a_while_and_an_underpass_does_not_count(self):
    d = night.Darkness()
    t = self.run_for(d, 3., light=90.)
    t = self.run_for(d, night.ENTER_AFTER - 1, light=0., start=t)  # under a bridge
    t = self.run_for(d, 1., light=90., start=t)
    t = self.run_for(d, night.ENTER_AFTER - 1, light=0., start=t)
    assert not d.dark
    t = self.run_for(d, 2., light=0., start=t)
    assert d.dark
    t = self.run_for(d, night.LEAVE_AFTER - 1, light=90., start=t)  # a lit junction
    assert d.dark
    self.run_for(d, 2., light=90., start=t)
    assert not d.dark

  def test_in_between_changes_nothing(self):
    d = night.Darkness()
    t = self.run_for(d, 20., light=15.)
    assert not d.dark
    t = self.run_for(d, 20., light=0., start=t)
    self.run_for(d, 20., light=15., start=t)
    assert d.dark

  def test_dawn_and_dusk_with_the_headlights_on_change_it_once(self):
    """The exposure halves every 4.4 minutes, and every half minute 12 s of road under trees need 1.7 times as much of it"""
    for dawn in (True, False):
      d, seen = night.Darkness(), []
      for i in range(36 * 60 * 2):
        t = i / 2
        exposure = 100. * 2 ** (2. - (t if dawn else 36 * 60 - t) / 264.) * (1.7 if t % 30. < 12. else 1.)
        dark = d.update('on', 100. - min(exposure, 100.), t)
        if not seen or seen[-1] != dark:
          seen.append(dark)
      assert seen == ([False, True, False] if dawn else [False, True]), seen  # it starts with the picture

  def test_nothing_to_go_by_shows_the_picture(self):
    d = night.Darkness()
    t = self.run_for(d, 20., light=0.)
    self.run_for(d, FRAME, light=-1., start=t)
    assert not d.dark

  def test_a_gap_starts_the_waiting_again(self):
    d = night.Darkness()
    d.update('on', 0., 0.)
    d.update('on', 0., 100.)  # the settings were open
    assert not d.dark


class TestNightScreen(unittest.TestCase):
  def setUp(self):
    self.prefix = OpenpilotPrefix()
    self.prefix.__enter__()
    self.addCleanup(self.prefix.__exit__, None, None, None)
    self.params = Params()
    self.screen = night.NightScreen(self.params)
    self.t = 0.0

  def run_for(self, seconds, lights='on', light=0.0, alert=False, signal=False, turn=False):
    for _ in range(max(round(seconds / FRAME), 1)):
      self.t += FRAME
      self.screen.update(lights, light, alert, signal, turn, self.t)
    return self.screen.level

  def turn_on(self):
    self.params.put_bool("WhiskersNightScreen", True, block=True)

  def test_off(self):
    self.params.put_bool("WhiskersNightScreen", False, block=True)
    assert self.run_for(60.) == 0.0

  def test_fades_in_the_dark(self):
    self.turn_on()
    assert self.run_for(night.ENTER_AFTER - 1) == 0.0
    assert 0 < self.run_for(2.) < 1
    assert self.run_for(3.) == 1.0

  def test_off_again_at_once(self):
    self.turn_on()
    self.run_for(20.)
    self.params.put_bool("WhiskersNightScreen", False, block=True)
    assert self.run_for(1.1) == 0.0

  def test_an_alert_is_on_the_picture_in_the_same_frame(self):
    self.turn_on()
    assert self.run_for(20.) == 1.0
    assert self.run_for(FRAME, alert=True) == 0.0
    assert self.run_for(night.ALERT_HOLD - 0.5) == 0.0
    assert self.run_for(5.) == 1.0

  def test_signal_turn_and_tap_bring_the_picture_back(self):
    self.turn_on()
    for how in ('signal', 'turn', 'tap'):
      assert self.run_for(30.) == 1.0, how
      if how == 'tap':
        assert self.screen.tap(self.t), "the first touch only wakes"
        assert self.run_for(1.) == 0.0
        assert not self.screen.tap(self.t), "the next one does what a touch does"
        assert self.run_for(night.TAP_HOLD - 1) == 0.0
      else:
        assert self.run_for(1., **{how: True}) == 0.0, how

  def test_a_new_drive_starts_with_the_picture(self):
    self.turn_on()
    self.run_for(20.)
    self.screen.reset()
    assert self.screen.level == 0.0 and self.run_for(1.) == 0.0


class TestInputs(unittest.TestCase):
  def test_from_messages(self):
    sm = Messages()
    sm['whiskersCarState'].headlights = 'on'
    sm['carState'].leftBlinker = True
    sm['navInstruction'].maneuverDistance, sm['navInstruction'].maneuverType = 120., 'turn'
    assert night.read_inputs(sm) == ('on', True, True)
    sm['navInstruction'].maneuverDistance = 3000.
    assert night.read_inputs(sm) == ('on', True, False)

  def test_stale_or_invalid_says_nothing(self):
    for kind in ('stale', 'invalid'):
      sm = Messages(**{kind: ('whiskersCarState', 'carState', 'navInstruction')})
      sm['whiskersCarState'].headlights, sm['carState'].rightBlinker, sm['navInstruction'].maneuverDistance = 'on', True, 50.
      assert night.read_inputs(sm) == ('unknown', False, False), kind


class TestCameraColor(unittest.TestCase):
  def test_darkens_by_level(self):
    curve = np.arange(1280, dtype=np.int64).clip(0, 255).astype(np.uint8)
    same, saturation = night.camera_color(curve, 1.0, 0.0)
    assert same is curve and saturation == 1.0
    half, calm = night.camera_color(curve, 1.0, 0.5)[0], night.camera_color(curve, 1.0, 1.0)[0]
    assert half.dtype == np.uint8 and curve.mean() > half.mean() > calm.mean() > 0


class TestLargeText(unittest.TestCase):
  def test_setting(self):
    with OpenpilotPrefix():
      Params().put_bool("WhiskersLargeText", False, block=True)
      large_text.refresh()
      assert not large_text.on() and large_text.size(80) == 80
      Params().put_bool("WhiskersLargeText", True, block=True)
      large_text.refresh()
      assert large_text.on() and large_text.size(80) == 100
    large_text.refresh()

  def test_fit(self):
    assert large_text.fit(100, 300, 400) == 100
    assert large_text.fit(100, 500, 400) == 80


class TestColors(unittest.TestCase):
  def test_every_pair_is_readable_and_states_differ(self):
    table, failures = color_check.check(color_check.load())
    assert not failures, "\n".join(failures)
    assert len(table) > 40

  def test_the_check_notices(self):
    colors = color_check.load()
    colors["theme.TEXT"] = colors["theme.PANEL"]
    assert color_check.check(colors)[1]
    self.assertAlmostEqual(color_check.contrast((0, 0, 0, 255), (255, 255, 255, 255)), 21., places=3)


@unittest.skipUnless(importlib.util.find_spec("raylib_nb"), "needs the built UI")
class TestLayoutCheck(unittest.TestCase):
  def test_finds_what_does_not_fit(self):
    from openpilot.tools.whiskers.layout_check import Box, LayoutCheck, Text
    check = LayoutCheck(1000, 500)
    check._on_rect(100, 100, 200, 80, 255)
    box = Box(90, 120, 300, 40)
    check._texts.append(Text("too wide for the button", box, box, check._rects[0]))
    check._texts.append(Text("on top of it", box, box, None))
    check._on_rect(350, 100, 100, 80, 255)
    found = " ".join(check.check("screen"))
    assert "sticks out" in found and "overlaps" in found and "drawn over" in found
    assert not LayoutCheck(1000, 500).check("empty")



class TestBrightness(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params, self.now = Params(), 100.0
    self.choose(0, 0)
    self.source = brightness.Brightness(self.params)

  def choose(self, day, at_night):
    self.params.put(brightness.DAY, day, block=True)
    self.params.put(brightness.NIGHT, at_night, block=True)

  def run_for(self, seconds, light, automatic=60.0, lights="off"):
    levels = []
    for _ in range(round(seconds * 10)):
      self.now += 0.1
      levels.append(self.source.update(lights, light, automatic, self.now))
    return levels

  def test_automatic_without_a_choice(self):
    assert set(self.run_for(20, 90.0) + self.run_for(20, 0.0)) == {60.0}

  def test_day_and_night_apart(self):
    self.choose(100, 18)
    assert set(self.run_for(20, 90.0)) == {100.0}
    levels = self.run_for(20, 0.0)
    assert levels[0] == 100.0 and levels[-1] == 18.0, "a bridge isn't night"
    assert self.run_for(20, 90.0)[-1] == 100.0
    self.choose(0, 45)
    assert self.run_for(20, 90.0)[-1] == 60.0 and self.run_for(20, 0.0)[-1] == 45.0

  def test_a_choice_shows_at_once(self):
    self.run_for(5, 90.0)
    self.choose(75, 0)
    changes = 0
    for _ in range(20):
      self.run_for(0.1, 90.0)
      changes += self.source.changed
    assert changes == 1

  def test_the_device_uses_it(self):
    """Through openpilot's own backlight code, with the darkening below what the display does."""
    from openpilot.selfdrive.ui import ui_state as module
    device, state = module.Device(), module.ui_state
    before = state.started, state.light_sensor
    self.addCleanup(lambda: (setattr(state, "started", before[0]), setattr(state, "light_sensor", before[1])))
    state.started, state.light_sensor = True, 90.0
    with mock.patch.object(module.gui_app, "set_dim") as dim, mock.patch.object(module.time, "monotonic", side_effect=lambda: self.now):
      for day, expected in ((50, 50), (100, 100)):
        self.choose(day, 18)
        self.now += 2
        device._update_brightness()
        self.now += 2
        device._update_brightness()
        assert device._brightness_target == expected
        assert dim.call_args.args[0] <= 0
      state.light_sensor = 0.0
      for _ in range(3000):
        self.now += 0.05
        device._update_brightness()
      assert device._brightness_target == module.BACKLIGHT_MIN
      self.assertAlmostEqual(dim.call_args.args[0], 0.4, places=1)


if __name__ == "__main__":
  unittest.main()
