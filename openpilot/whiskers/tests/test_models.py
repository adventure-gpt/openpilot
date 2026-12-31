"""Model selection policy and the k-model's navigation inputs."""
import math
import unittest
from types import SimpleNamespace

import numpy as np

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.nav_inputs import MAP_STALE_SECONDS, NavInputs
from openpilot.selfdrive.navigation.helpers import MAX_ADVANCE_SECONDS
from openpilot.selfdrive.navigation.odin import NAV_VECTOR_LEN, encode_nav_instruction, mapbox_to_odin
from openpilot.whiskers.model_guard import MAX_CRASHES, SETTLED_FRAMES, ModelGuard
from openpilot.whiskers.models import (KNAV, ROUTE_OFF_SECONDS, ROUTE_ON_SECONDS, SLOW_FRAMES, STOCK, ModelSelector, RouteModelFailure, drives_the_car,
                                       normalize_mode)


class TestSelector(unittest.TestCase):
  def test_modes(self):
    assert ModelSelector("stock", True, True).active == STOCK
    assert ModelSelector("knav", True, False).active == KNAV
    assert ModelSelector("auto", True, True).active == KNAV
    assert ModelSelector("auto", True, False).active == STOCK
    assert normalize_mode("nonsense") == normalize_mode(None) == "auto"

  def test_unavailable_knav_is_never_selected(self):
    for mode in ("auto", "knav"):
      s = ModelSelector(mode, False, True)
      for t in range(100):
        assert s.update(True, False, float(t)).active == STOCK

  def test_never_switches_while_engaged(self):
    s = ModelSelector("auto", True)
    for t in range(1000):
      r = s.update(True, True, float(t))
      assert r.active == STOCK and not r.switched
    assert r.pending == KNAV
    r = s.update(True, False, 1000.)
    assert r.switched and r.active == KNAV and r.pending == ""

  def test_what_reaches_the_car(self):
    def drives(enabled=True, long=False, lat=False, speed_control=True, **CS):
      return drives_the_car(SimpleNamespace(enabled=enabled, longActive=long, latActive=lat),
                            SimpleNamespace(**{"standstill": True, "gasPressed": False} | CS), speed_control)
    assert not drives(enabled=False, standstill=False), "off"
    assert not drives(), "only the steering is on, and the car stands"
    assert drives(standstill=False) and drives(standstill=False, lat=True), "it moves"
    assert drives(long=True), "the model may be what holds the car at the light"
    assert drives(gasPressed=True), "it is about to move"
    assert drives(lat=True), "a car that steers while it stands"
    assert drives(speed_control=False), "the car's own cruise control, for which longActive says nothing"

  def test_short_route_dropouts_do_not_switch(self):
    s = ModelSelector("auto", True, True)
    for t in np.arange(0, ROUTE_OFF_SECONDS - 0.1, 0.05):
      assert s.update(False, False, t).active == KNAV
    assert s.update(True, False, ROUTE_OFF_SECONDS).active == KNAV
    t0 = ROUTE_OFF_SECONDS + 1
    assert s.update(False, False, t0).active == KNAV
    assert s.update(False, False, t0 + ROUTE_OFF_SECONDS).active == STOCK

  def test_a_route_that_was_ended_counts_at_once(self):
    """2026-12-31, 0x3a: off since 4:16, the route ended at 4:43.3 with the cancel button, on again at 4:49.3 and until 7:56.7"""
    s = ModelSelector("auto", True, True)
    for t in np.arange(256.0, 283.3, 0.05):
      assert s.update(True, False, t, lambda: False).active == KNAV
    r = s.update(False, False, 283.35, lambda: True)
    assert r.switched and r.active == STOCK and r.pending == ""
    for t in np.arange(289.3, 476.7, 0.05):
      r = s.update(False, True, t, lambda: True)
      assert r.active == STOCK and not r.switched
    assert s.switch_count == 1

  def test_a_lost_route_or_a_new_destination_is_not_an_end(self):
    s = ModelSelector("auto", True, True)
    for t in np.arange(0.0, 10.0, 0.05):  # there is a destination all the time, but no position, or no route to it yet
      assert s.update(False, False, t, lambda: False).active == KNAV
    assert s.update(True, False, 10.0, lambda: False).active == KNAV and s.switch_count == 0

  def test_an_ended_route_still_waits_while_the_model_drives(self):
    s = ModelSelector("auto", True, True)
    for t in np.arange(0.0, 60.0, 0.05):
      assert s.update(False, True, t, lambda: True).active == KNAV
    s = ModelSelector("auto", True, True)
    assert s.update(False, True, 0.0, lambda: True).active == KNAV
    assert s.update(False, False, 1.0, lambda: True).active == STOCK, "the first moment that it doesn't"

  def test_only_asks_for_the_destination_when_it_matters(self):
    def never():
      raise AssertionError("asked")
    ModelSelector("auto", True, True).update(True, False, 0.0, never)   # on a route
    ModelSelector("auto", True, True).update(False, True, 0.0, never)   # driving
    ModelSelector("auto", True, False).update(False, False, 0.0, never)  # already the standard one
    for mode in (KNAV, STOCK):
      s = ModelSelector(mode, True, True)
      before = s.active
      assert s.update(False, False, 0.0, never).active == before
    s = ModelSelector("auto", True, True)
    s.update(False, False, 0.0)
    assert s.update(False, False, ROUTE_OFF_SECONDS, never).active == STOCK  # a dropout this long needs no question

  def test_route_must_settle(self):
    s = ModelSelector("auto", True)
    assert s.update(True, False, 0.).active == STOCK
    assert s.update(True, False, ROUTE_ON_SECONDS - 0.1).active == STOCK
    assert s.update(True, False, ROUTE_ON_SECONDS).active == KNAV

  def test_too_slow_returns_to_stock_when_disengaged(self):
    s = ModelSelector("knav", True)
    for _ in range(10 * SLOW_FRAMES):  # occasional slow frames are fine
      assert not s.note_execution_time(0.06)
      assert not s.note_execution_time(0.03)
    assert [s.note_execution_time(0.06) for _ in range(SLOW_FRAMES)].index(True) == SLOW_FRAMES - 1
    r = s.update(True, True, 1.)
    assert r.active == KNAV and r.pending == STOCK
    assert s.update(True, False, 2.).active == STOCK
    assert not s.note_execution_time(0.06)

  def test_runtime_failure_is_permanent(self):
    s = ModelSelector("knav", True)
    s.mark_knav_failed()
    assert s.update(True, False, 100.).active == STOCK


class TestRouteModelFailure(OpenpilotTestCase):
  def test_failure_while_driving(self):
    f = RouteModelFailure()
    assert not f.update(KNAV, 1, True)
    assert f.update(STOCK, 1, True) and f.update(STOCK, 1, True), "stays until disengaged"
    f.disengaged()
    assert not f.update(STOCK, 1, True)

  def test_intended_switches_are_quiet(self):
    f = RouteModelFailure()
    for model, count in ((STOCK, 0), (KNAV, 1), (KNAV, 1), (STOCK, 2), (KNAV, 3)):
      assert not f.update(model, count, True), "even if the driver engages before the status arrives"
    f = RouteModelFailure()
    f.update(KNAV, 0, False)
    assert not f.update(STOCK, 0, False), "nobody was relying on it"

  def test_selfdrived_soft_disables(self):
    """The real selfdrived: k-model running, engaged, then gone."""
    from openpilot.cereal import messaging
    from openpilot.selfdrive.selfdrived.events import ET, EventName
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
    from openpilot.whiskers.tests.test_dm_off import sonata_cp
    sd = SelfdriveD(CP=sonata_cp())
    sd.initialized = sd.enabled = True

    def events(model):
      msg = messaging.new_message('whiskersModelState')
      msg.whiskersModelState.activeModel = model
      sd.sm.data['whiskersModelState'], sd.sm.updated['whiskersModelState'] = msg.whiskersModelState, True
      sd.update_events(messaging.new_message('carState').carState)
      return sd.events
    assert EventName.bigModelFailed not in events(KNAV).names
    after = events(STOCK)
    assert EventName.bigModelFailed in after.names and after.contains(ET.SOFT_DISABLE)
    sd.enabled = False
    events(STOCK)
    assert EventName.bigModelFailed not in events(STOCK).names


class TestModelGuard(OpenpilotTestCase):
  def start(self, commit="a"):
    return ModelGuard(Params(), commit)

  def test_crash_loop_ends_on_the_stock_model(self):
    """modeld dies in the k-model, is restarted, dies again: from then on it isn't tried."""
    for _ in range(MAX_CRASHES):
      guard = self.start()
      assert not guard.blocked
      guard.arm()  # and the process dies here
      guard = self.start()
      assert guard.blocked, "the restart in the same drive must use the stock model"
    for _ in range(3):
      assert "until the next update" in self.start().blocked
    assert not self.start("b").blocked, "new software gets a new chance"

  def test_old_crashes_are_forgotten_once_it_works(self):
    self.start().arm()
    self.start()
    guard = self.start()
    assert guard.state["crashes"] == 1
    guard.arm()
    for _ in range(SETTLED_FRAMES):
      guard.ran()
    assert guard.state["crashes"] == 0 and not guard.state["armed"]

  def test_one_crash_is_forgiven_next_time(self):
    self.start().arm()
    assert self.start().blocked
    assert not self.start().blocked

  def test_running_fine_or_shutting_down_is_not_a_crash(self):
    guard = self.start()
    guard.arm()
    for _ in range(SETTLED_FRAMES):
      guard.ran()
    guard.arm()  # once settled, the marker isn't written every frame
    self.assertFalse(guard.state["armed"])
    Params().put("WhiskersRouteModelGuard", guard.state, block=True)
    assert not self.start().blocked
    guard = self.start()
    guard.arm()
    ModelGuard.release(Params())  # car turned off a second later
    assert not self.start().blocked and self.start().state["crashes"] == 0


class FakeClient:
  def __init__(self):
    self.connected, self.frame, self.timestamp_sof, self.connects = False, None, 0, 0

  def is_connected(self):
    return self.connected

  def connect(self, _blocking):
    self.connects += 1

  def recv(self, timeout_ms):
    frame, self.frame = self.frame, None
    return None if frame is None else SimpleNamespace(data=frame)

  def push(self, value, sof=1):
    self.frame, self.timestamp_sof = np.full(256 * 256, value, dtype=np.uint8).tobytes(), sof


class FakeSM(dict):
  def __init__(self, valid=True, alive=True, mtype='turn', modifier='right', distance=100., speed=0., age=0.):
    super().__init__(navInstruction=SimpleNamespace(maneuverType=mtype, maneuverModifier=modifier, maneuverDistance=distance),
                     carState=SimpleNamespace(vEgo=speed))
    self.logMonoTime = {'navInstruction': int(5e9), 'carState': int((5 + age) * 1e9)}
    self.valid, self.alive = {'navInstruction': valid}, {'navInstruction': alive}


class TestNavInputs(unittest.TestCase):
  def setUp(self):
    self.now, self.client = 100., FakeClient()
    shapes = {'nav_map': ((1, 1, 256, 256), np.float32), 'navigation': ((1, 47), np.float32)}
    self.nav = NavInputs(shapes, {'nav_distance_mode': 'log1p', 'nav_include_destination': '1'}, lambda: self.client, lambda: self.now)

  def update(self, sm=None):
    inputs, desire = {}, np.ones(8, dtype=np.float32)
    return self.nav.update(sm or FakeSM(), inputs, desire), inputs, desire

  def test_map_frame_reaches_the_model(self):
    self.client.connected = True
    self.client.push(128)
    ok, inputs, desire = self.update()
    assert ok and self.nav.map_valid
    assert inputs['nav_map'].shape == (1, 1, 256, 256) and np.all(inputs['nav_map'] == 128.)
    np.testing.assert_array_equal(desire, [1, 0, 0, 1, 1, 0, 0, 1])  # lane change desires are untouched

  def test_stale_map_is_zeroed(self):
    self.client.connected = True
    self.client.push(128)
    self.update()
    self.now += MAP_STALE_SECONDS + 0.1
    _, inputs, desire = self.update()
    assert not self.nav.map_valid and not inputs['nav_map'].any() and desire.all()

  def test_mapsd_without_a_map(self):
    self.client.connected = True
    self.client.push(128)
    self.update()
    self.client.push(0, sof=0)
    _, inputs, _ = self.update()
    assert not self.nav.map_valid and not inputs['nav_map'].any()

  def test_no_instruction_without_a_map(self):
    """Off route, mapsd sends no map; "turn right in 40 m" must not reach the model on its own."""
    ok, inputs, _ = self.update()
    assert not ok and not inputs['navigation'].any()

  def test_invalid_instruction_is_zeroed(self):
    self.client.connected = True
    self.client.push(128)
    for sm in (FakeSM(valid=False), FakeSM(alive=False), FakeSM(distance=math.nan)):
      _, inputs, _ = self.update(sm)
      assert not inputs['navigation'].any()
      assert self.nav.odin_type == -1

  def test_instruction_encoding(self):
    self.client.connected = True
    self.client.push(128)
    self.update(FakeSM(distance=100.))
    assert self.nav.odin_type == 10
    self.assertAlmostEqual(self.nav.distance_input, math.log1p(1.), places=5)

  def test_distance_counts_down_between_instructions(self):
    self.client.connected = True
    self.client.push(128)
    for age, distance in ((-1., 100.), (0., 100.), (0.5, 90.), (60., 100. - 20. * MAX_ADVANCE_SECONDS)):
      self.update(FakeSM(distance=100., speed=20., age=age))
      self.assertAlmostEqual(self.nav.distance_input, math.log1p(distance / 100.), places=5)

  def test_reconnect_is_rate_limited(self):
    for _ in range(10):
      self.update()
    assert self.client.connects == 1


class TestOdin(unittest.TestCase):
  def test_left_and_right_differ_for_every_steering_maneuver(self):
    for mtype in ('turn', 'end of road', 'on ramp', 'off ramp', 'fork', 'merge', 'continue', 'new name', 'arrive'):
      assert mapbox_to_odin(mtype, 'left') != mapbox_to_odin(mtype, 'right'), mtype

  def test_vector_shape_and_bounds(self):
    v = encode_nav_instruction('fork', 'slight left', 250.)
    assert v.shape == (1, NAV_VECTOR_LEN) and v[0, :-1].sum() == 1 and v[0, 24] == 1 and v[0, -1] == 2.5

  def test_unknown_maneuver_is_zeros(self):
    assert not encode_nav_instruction('teleport', 'left', 10.).any()

  def test_destination_only_when_the_model_wants_it(self):
    assert not encode_nav_instruction('arrive', '', 10., include_destination=False).any()
    assert encode_nav_instruction('arrive', '', 10., include_destination=True)[0, 4] == 1


if __name__ == "__main__":
  unittest.main()
