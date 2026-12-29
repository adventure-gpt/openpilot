"""Stop colors, steering bar, stopped timer, side view, the wheel's bookmark and the settings on the phone page."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from itertools import pairwise
from pathlib import Path

os.environ.setdefault("RAYLIB_BACKEND", "headless")  # before raylib is imported: without a display it would crash the worker

import numpy as np
import requests

import openpilot.cereal.messaging as messaging
from opendbc.car import create_button_events, structs
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers import stop_colors, wheel_button
from openpilot.selfdrive.ui.whiskers.overlays import side_view, slowing, steering_bar, stopped_timer
from openpilot.system.manager.process_config import managed_processes
from openpilot.whiskers import approach, features, phone_settings
from openpilot.whiskers.features import FEATURES, Place
from openpilot.whiskers.navweb import NavServer, get_token
from openpilot.whiskers.tests.test_dm_off import sonata_cp

ButtonType = structs.CarState.ButtonEvent.Type
T = np.array(ModelConstants.T_IDXS)


def message(service: str, valid: bool = True, **fields):
  m = messaging.new_message(service, valid=valid)
  target = getattr(m, service)
  for name, value in fields.items():
    setattr(target, name, value)
  return m


def received(sm, *messages, now: float | None = None):
  sm.update_msgs(time.monotonic() if now is None else now, [m.as_reader() for m in messages])
  return sm


def model(speed: float, decel: float):
  m = messaging.new_message('modelV2', valid=True)
  velocity = np.maximum(speed - decel * T, 0.0)
  m.modelV2.velocity.x = velocity.tolist()
  m.modelV2.acceleration.x = np.where(velocity > 0, -decel, 0.0).tolist()
  return m


def plan(speed: float, decel: float):
  m = messaging.new_message('longitudinalPlan', valid=True)
  velocity = np.maximum(speed - decel * T[:17], 0.0)
  m.longitudinalPlan.speeds, m.longitudinalPlan.accels = velocity.tolist(), [-decel] * 17
  return m


class TestStopColors(OpenpilotTestCase):
  # a flat road in front of a camera, 1.2 m above it
  TRANSFORM = np.array([[540., 900., 0.], [300., 0., 900.], [1., 0., 0.]])

  def path(self):
    return np.stack([100 * np.linspace(0, 1, 33) ** 2, np.zeros(33), np.zeros(33)], axis=1)  # close together near the car, as the model's points are

  def gradient(self, colors, speed, decel, plan_message=None):
    import raylib_nb as rl
    sm = messaging.SubMaster(['modelV2', 'longitudinalPlan'])
    for _ in range(20):  # the stop fades in
      received(sm, model(speed, decel), *([plan_message] if plan_message is not None else []))
      colors.update(sm)
    accel = np.array(sm['modelV2'].acceleration.x)
    return colors.gradient(self.path(), accel, self.TRANSFORM, 1.2, 0.0, rl.Rectangle(0, 0, 1080, 1080))

  def test_stopping_amount(self):
    assert stop_colors.stopping_amount([15, 10, 5, 0]) == 1.0
    assert stop_colors.stopping_amount([25, 20, 15, 15]) == 0.0, "slowing is not stopping"
    assert stop_colors.stopping_amount([0, 0, 0]) == 0.0, "standing already"
    assert stop_colors.stopping_amount([1, 0.8, 0]) < 0.4, "creeping"
    for bad in ([], [5], [float('nan'), 0], [10, float('inf')]):
      assert stop_colors.stopping_amount(bad) == 0.0, bad

  def test_on_by_default_red_stripes_for_a_stop_only(self):
    stop = self.gradient(stop_colors.StopColors(), 14, 2.2)
    assert len(stop.colors) == stop_colors.STEPS and all(a <= b for a, b in zip(stop.stops, stop.stops[1:], strict=False))
    assert all(0 <= s <= 1 for s in stop.stops)
    low = [c for c, s in zip(stop.colors, stop.stops, strict=True) if s < 0.6]
    assert len(low) > 50 and all(c.r > 150 and c.g < 80 for c in low), "red"
    edges = sum(max(a.a, b.a) > 1.5 * min(a.a, b.a) for a, b in pairwise(low))
    assert edges >= 2, "and striped: without stripes it only fades out slowly toward the horizon"
    slow = self.gradient(stop_colors.StopColors(), 25, 1.2)
    near = [c for c, s in zip(slow.colors, slow.stops, strict=True) if s < 0.3]
    assert len(near) > 3 and len(slow.colors) <= 33 and all(c.r > 200 and 80 < c.g < 230 for c in near), "solid amber"
    assert len({c.a for c in near}) == 1

  def test_the_plan_counts_too(self):
    """Braking for a car that only the radar follows: the model's own plan goes on."""
    plain = self.gradient(stop_colors.StopColors(), 10, 0.0)
    assert plain.colors[0].g > 200
    braking = self.gradient(stop_colors.StopColors(), 5, 0.0, plan(5, 3.0))
    assert len(braking.colors) == stop_colors.STEPS and braking.colors[0].g < 80

  def test_a_stale_or_invalid_plan_is_ignored(self):
    stale = plan(5, 3.0)
    stale.valid = False
    assert self.gradient(stop_colors.StopColors(), 10, 0.0, stale).colors[0].g > 200

  def test_off_is_upstream(self):
    Params().put_bool("WhiskersStopColors", False, block=True)
    assert self.gradient(stop_colors.StopColors(), 14, 2.2) is None

  def test_bad_input_never_reaches_the_screen(self):
    import raylib_nb as rl
    colors = stop_colors.StopColors()
    colors.update(None)
    assert colors.failed and colors.gradient(self.path(), np.zeros(33), self.TRANSFORM, 1.2, 0.0, rl.Rectangle(0, 0, 100, 100)) is None
    colors = stop_colors.StopColors()
    colors.on = True
    assert colors.gradient(np.empty((0, 3)), np.empty(0), self.TRANSFORM, 1.2, 0.0, rl.Rectangle(0, 0, 100, 100)) is None


class TestStoppedTimer(OpenpilotTestCase):
  def run_clock(self, clock, seconds: float, start: float = 1000.0, drive_started: float = 0.0, standstill=True, gear='drive'):
    sm = messaging.SubMaster(['carState'])
    shown = None
    for i in range(int(seconds * 2) + 1):
      now = start + i * 0.5
      received(sm, message('carState', standstill=standstill, gearShifter=gear), now=now)
      shown = clock.update(sm, now, drive_started)
    return shown

  def test_counts_after_five_seconds(self):
    assert self.run_clock(stopped_timer.StopClock(), 4) is None
    assert self.run_clock(stopped_timer.StopClock(), 75) == 75
    assert stopped_timer.clock_text(75) == "1:15" and stopped_timer.clock_text(3723) == "1:02:03" and stopped_timer.clock_text(5.9) == "0:05"

  def test_not_moving_reverse_park_or_at_the_start(self):
    for kwargs in ({'standstill': False}, {'gear': 'reverse'}, {'gear': 'park'}, {'drive_started': 990.0}):
      assert self.run_clock(stopped_timer.StopClock(), 20, **kwargs) is None, kwargs

  def test_stale_and_gaps_start_again(self):
    clock = stopped_timer.StopClock()
    assert self.run_clock(clock, 30) == 30
    sm = messaging.SubMaster(['carState'])
    received(sm, message('carState', standstill=True, gearShifter='drive'), now=1030.0)
    assert clock.update(received(sm, now=1040.0), 1040.0, 0.0) is None
    assert self.run_clock(clock, 10, start=1100.0) == 10, "what was not watched is not counted"


class TestSlowingReason(OpenpilotTestCase):
  def shown(self, reasons: list[str], enabled: bool = True, holding: bool = False, metric: bool = False) -> list[str]:
    """What is on the screen after each tenth of a second with this reason"""
    sm, reason, out = messaging.SubMaster(['whiskersSpeedPlan', 'selfdriveState']), slowing.Reason(), []
    for i, name in enumerate(reasons):
      plan = messaging.new_message('whiskersSpeedPlan', valid=True)
      approach = plan.whiskersSpeedPlan.approach
      approach.reason, approach.holding, approach.signDistance = name, holding, 91.0
      received(sm, plan, message('selfdriveState', enabled=enabled), now=100.0 + i / 10)
      out.append(reason.update(sm, 100.0 + i / 10, metric))
    return out

  def test_says_what_it_slows_down_for(self):
    for name, text in (("curve", "Slowing for a curve"), ("lead", "Slowing for the car ahead"), ("sign", "Slowing for a stop sign, 300 ft")):
      assert self.shown([name] * 10)[-1] == text
    assert self.shown(["sign"] * 10, metric=True)[-1] == "Slowing for a stop sign, 90 m"
    assert {name for name in approach.Approach(approach.Settings(), 0.05).asked} == set(slowing.WORDS)

  def test_no_flicker(self):
    assert not any(self.shown(["nothing", "curve", "nothing", "even"] * 5)), "too short to be read"
    shown = self.shown(["curve"] * 10 + ["nothing"] * 30)
    assert shown[9] and shown[20] and not shown[-1]

  def test_not_when_the_driver_has_it_or_the_car_stands(self):
    assert not any(self.shown(["curve"] * 10, enabled=False)) and not any(self.shown(["stop"] * 10, holding=True))


class TestSteeringBar(OpenpilotTestCase):
  def sm(self, lat_active: bool, valid: bool = True, now: float = 100.0):
    sm = messaging.SubMaster(list(steering_bar.SERVICES))
    messages = [message('carState', valid), message('controlsState', valid), message('carControl', valid, latActive=lat_active),
                message('carOutput', valid)]
    return received(sm, *messages, now=now)

  def test_only_while_steering_on_fresh_messages(self):
    assert steering_bar.steering(self.sm(True))
    assert not steering_bar.steering(self.sm(False))
    assert not steering_bar.steering(self.sm(True, valid=False))
    assert not steering_bar.steering(received(self.sm(True), now=200.0))


class TestSideView(OpenpilotTestCase):
  def side(self, left=False, right=False, size='none', alert_type='', ours=(False, False), lane_change='off', now: float = 100.0):
    sm = messaging.SubMaster(['carState', 'selfdriveState', 'carControl', 'modelV2'])
    m = messaging.new_message('modelV2', valid=True)
    m.modelV2.meta.laneChangeState = lane_change
    received(sm, message('carState', leftBlinker=left, rightBlinker=right), message('selfdriveState', alertSize=size, alertType=alert_type),
             message('carControl', leftBlinker=ours[0], rightBlinker=ours[1]), m, now=100.0)
    return side_view.side(received(sm, now=now))

  def test_the_drivers_signal(self):
    assert self.side(left=True) == "left" and self.side(right=True) == "right"
    assert self.side() is None and self.side(left=True, right=True) is None, "no signal, or the hazard lights"
    assert self.side(left=True, now=200.0) is None, "stale"

  def test_hidden_during_alerts_except_the_lane_change_it_is_for(self):
    for size, alert in (('small', 'belowSteerSpeed/warning'), ('mid', 'steerSaturated/warning'), ('full', 'fcw/permanent'),
                        ('mid', 'preLaneChangeLeft/warning')):
      assert self.side(left=True, size=size, alert_type=alert) is None, alert
    for alert in ('preLaneChangeLeft/warning', 'laneChange/warning', 'laneChangeBlocked/warning'):
      assert self.side(left=True, size='small', alert_type=alert) == "left", alert

  def test_not_for_a_signal_of_our_own(self):
    assert self.side(left=True, ours=(True, False)) is None, "for the route"
    assert self.side(left=True, ours=(True, False), lane_change='laneChangeStarting') == "left", "the lane change the driver signaled"

  def test_crop(self):
    for width, height in ((1928, 1208), (1344, 760)):
      crops = {which: side_view.crop(width, height, which) for which in ("left", "right")}
      for x, y, size in crops.values():
        assert not (x % 2 or y % 2 or size % 2) and 0 <= x <= width - size and 0 <= y <= height - size
      assert crops["left"][0] > width / 2 > crops["right"][0], "the car's left window is on the picture's right"
    assert side_view.crop(1928, 1208, "left") == (1280, 248, 580)

  def test_needs_no_driver_monitoring(self):
    params, CP = Params(), sonata_cp()
    params.put_bool("WhiskersSideView", False, block=True)
    before = {name for name, p in managed_processes.items() if p.should_run(True, params, CP)}
    params.put_bool("WhiskersSideView", True, block=True)
    assert before == {name for name, p in managed_processes.items() if p.should_run(True, params, CP)}
    assert "camerad" in before and not {"dmonitoringmodeld"} & before, "the camera streams while driving, and no DM model runs"
    assert "IsDriverViewEnabled" not in Path(side_view.__file__).read_text(encoding="utf-8")


class TestWheelButton(OpenpilotTestCase):
  PRESS = create_button_events(1, 0, {1: ButtonType.lkas})
  RELEASE = create_button_events(0, 1, {1: ButtonType.lkas})

  def setUp(self):
    super().setUp()
    self.pm = messaging.PubMaster(['carState'])
    self.presses = []
    self.button = wheel_button.WheelButton(lambda: self.presses.append(1))
    started, ui_state.started = ui_state.started, True
    self.addCleanup(setattr, ui_state, 'started', started)

  def drive(self, *events, valid=True, age=0.0, button=None):
    for buttons in events:
      m = message('carState', valid)
      m.carState.buttonEvents = buttons
      m.logMonoTime = time.monotonic_ns() - int(age * 1e9)
      self.pm.send('carState', m)
    time.sleep(0.05)
    (button or self.button).update()
    return len(self.presses)

  def test_one_bookmark_for_each_press_on_release(self):
    assert self.drive(self.PRESS) == 0
    assert self.drive(self.RELEASE) == 1
    assert self.drive(self.PRESS, [], self.RELEASE, [], self.PRESS, self.RELEASE) == 3, "none is missed between two frames"

  def test_other_buttons(self):
    for button in (ButtonType.cancel, ButtonType.gapAdjustCruise, ButtonType.mainCruise, ButtonType.accelCruise):
      assert self.drive(create_button_events(1, 0, {1: button}), create_button_events(0, 1, {1: button})) == 0

  def test_off_and_back_on(self):
    Params().put_bool("WhiskersWheelBookmark", False, block=True)
    assert self.drive(self.PRESS, self.RELEASE) == 0
    Params().put_bool("WhiskersWheelBookmark", True, block=True)
    self.button._read_at = 0.0
    assert self.drive([]) == 0, "nothing from while it was off"

  def test_stale_invalid_or_parked(self):
    assert self.drive(self.RELEASE, age=5.0) == 0
    assert self.drive(self.RELEASE, valid=False) == 0
    ui_state.started = False
    assert self.drive(self.RELEASE) == 0

  def test_a_failure_stays_here(self):
    def fail():
      raise RuntimeError
    button = wheel_button.WheelButton(fail)
    self.drive(self.RELEASE, button=button)
    assert button._failed
    button.update()

  def test_default_on_and_hooked_to_the_flag(self):
    assert features.on(Params(), "WhiskersWheelBookmark")
    main = (Path(BASEDIR) / "openpilot/selfdrive/ui/layouts/main.py").read_text()
    assert "WheelButton(self._on_bookmark_clicked).update" in main


class TestPhoneSettings(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)
    self.server = NavServer(('127.0.0.1', 0), self.params)
    threading.Thread(target=self.server.serve_forever, daemon=True).start()
    self.addCleanup(self.server.server_close)
    self.addCleanup(self.server.shutdown)
    self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
    self.headers = {'X-Nav-Token': get_token(self.params)}

  def get(self, headers=None):
    return requests.get(self.url + '/api/settings', headers=self.headers if headers is None else headers, timeout=5)

  def post(self, param, value, headers=None):
    return requests.post(self.url + '/api/settings', json={'param': param, 'value': value}, headers=self.headers if headers is None else headers,
                         timeout=5)

  def test_token(self):
    for headers in ({}, {'X-Nav-Token': 'wrong'}):
      assert self.get(headers).status_code == 401
      assert self.post('WhiskersSteeringBar', True, headers).status_code == 401
    assert not self.params.get_bool("WhiskersSteeringBar")

  def test_another_site_cannot(self):
    """A page elsewhere can't add the token's header: a preflight gets no permission, and a plain form post has no token."""
    preflight = requests.options(self.url + '/api/settings', headers={'Origin': 'https://example.com',
                                                                       'Access-Control-Request-Headers': 'x-nav-token'}, timeout=5)
    assert preflight.status_code >= 400 and 'Access-Control-Allow-Origin' not in preflight.headers
    plain = requests.post(self.url + '/api/settings', data='{"param": "WhiskersSteeringBar", "value": true}',
                          headers={'Origin': 'https://example.com', 'Content-Type': 'text/plain'}, timeout=5)
    assert plain.status_code == 401 and not self.params.get_bool("WhiskersSteeringBar")
    assert 'Access-Control-Allow-Origin' not in self.get().headers

  def test_lists_the_features_and_nothing_else(self):
    listed = self.get().json()['settings']
    assert [s['param'] for s in listed] == [f.param for f in FEATURES if f.param != "WhiskersPhoneSettings"]
    text = str(listed)
    for secret in (get_token(self.params), "WhiskersDriverMonitoring", "WhiskersStrongBraking", "WhiskersCommaServers", "MapboxToken"):
      assert secret not in text

  def test_a_good_change(self):
    assert self.post('WhiskersSteeringBar', True).status_code == 200 and self.params.get_bool("WhiskersSteeringBar")
    r = self.post('WhiskersSpeedChime', 5)
    assert r.status_code == 200 and self.params.get("WhiskersSpeedChime") == 5
    assert [s['value'] for s in r.json()['settings'] if s['param'] == 'WhiskersSpeedChime'] == [5]

  def test_bad_requests(self):
    for param, value in (('NavWebToken', 'x'), ('WhiskersDriverMonitoring', True), ('WhiskersStrongBraking', True), ('WhiskersPhoneSettings', True),
                         ('WhiskersPhoneSettings', False), ('Nope', True), (None, True), (['WhiskersSteeringBar'], True),
                         ('WhiskersSteeringBar', 1), ('WhiskersSteeringBar', 'true'), ('WhiskersSteeringBar', None), ('WhiskersSpeedChime', 7),
                         ('WhiskersSpeedChime', '5'), ('WhiskersSpeedChime', True), ('WhiskersSpeedChime', 5.0), ('WhiskersChimeVolume', 'silent')):
      assert self.post(param, value).status_code == 400, (param, value)
    assert requests.post(self.url + '/api/settings', data='[1]', headers=self.headers, timeout=5).status_code == 400
    assert not self.params.get_bool("WhiskersSteeringBar") and self.params.get("WhiskersSpeedChime") in (None, 0)

  def test_off_refuses_everything(self):
    self.params.put_bool("WhiskersPhoneSettings", False, block=True)
    assert self.get().status_code == 403
    for param in ('WhiskersSteeringBar', 'WhiskersPhoneSettings'):
      assert self.post(param, True).status_code == 403
    assert not features.on(self.params, "WhiskersPhoneSettings") and not self.params.get_bool("WhiskersSteeringBar")

  def test_while_the_car_is_on(self):
    for offroad in (False, None):  # driving, or not known
      self.params.put_bool("IsOffroad", False, block=True) if offroad is False else self.params.remove("IsOffroad")
      for feature in FEATURES:
        if feature.param == "WhiskersPhoneSettings" or feature.param in phone_settings.ON_DEVICE or feature.waits_for:
          continue
        value = feature.choices[-1][0] if feature.choices else not feature.default
        status = phone_settings.change(self.params, {'param': feature.param, 'value': value})[0]
        assert status == (409 if feature.parked or feature.place == Place.DRIVING else 200), (feature.param, offroad)

  def test_microphone_and_network_only_on_the_device(self):
    self.params.put_bool("IsOffroad", True, block=True)
    listed = {s['param']: s for s in self.get().json()['settings']}
    for param in phone_settings.ON_DEVICE:
      assert self.post(param, True).status_code == 409 and not self.params.get_bool(param), param
      assert listed[param]['locked'], "the page says why"

  def test_waits_for(self):
    for feature in FEATURES:
      if feature.waits_for:
        assert self.post(feature.param, True).status_code == 409 and not self.params.get_bool(feature.param)

  def test_the_page(self):
    page = requests.get(self.url + '/', timeout=5).text
    assert 'id="settings-box"' in page and "/api/settings" in page


class TestScreens(unittest.TestCase):
  def test_on_the_driving_screen(self):
    """With a made-up road and cabin. It checks by itself that the side view shows the right window, mirrored, and when it is hidden."""
    with tempfile.TemporaryDirectory() as out:
      run = subprocess.run([sys.executable, os.path.join(BASEDIR, "openpilot/tools/whiskers/portsui_shots.py"), out], capture_output=True, text=True,
                           env=os.environ | {"RAYLIB_BACKEND": "headless"}, timeout=240)
      assert run.returncode == 0, run.stderr[-3000:]


if __name__ == "__main__":
  unittest.main()
