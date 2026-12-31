"""Five small ports: the longer Relaxed gap, easing off at the steering limit, the signal pause, the shutdown time and the chime volume.

Each is tried at its default, on, off, with bad input and with stale messages, with real messages and the Sonata's CarParams.
"""
import os
import tempfile
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car.structs import car
from openpilot.cereal import custom, log
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed, steering_at_limit
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_T_FOLLOW
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.tests.test_following_distance import desired_follow_distance, run_following_distance_simulation
from openpilot.tools.whiskers import dashcam_server
from openpilot.tools.whiskers.lead_scenarios import Messages, scenarios, simulate, sonata
from openpilot.whiskers import chime_volume, shutdown_time
from openpilot.whiskers.signal_pause import SignalPause
from openpilot.whiskers.tests.test_dm_off import sonata_cp

Personality = log.LongitudinalPersonality
AudibleAlert = log.SelfdriveState.AudibleAlert
MPH = CV.MPH_TO_MS


class SM(dict):
  """The parts of a SubMaster that the code under test reads, with real messages in it."""

  def __init__(self, **messages):
    super().__init__(messages)
    names = list(messages)
    self.alive = dict.fromkeys(names, True)
    self.valid = dict.fromkeys(names, True)
    self.updated = dict.fromkeys(names, True)
    self.logMonoTime = dict.fromkeys(names, 0)

  def all_checks(self, services=None) -> bool:
    return True


class TestLongFollow(OpenpilotTestCase):
  def test_time_gaps(self):
    for personality, usual in ((Personality.aggressive, 1.25), (Personality.standard, 1.45), (Personality.relaxed, 1.45)):
      assert get_T_FOLLOW(personality) == get_T_FOLLOW(personality, False) == usual
    assert get_T_FOLLOW(Personality.relaxed, True) == 1.75
    assert get_T_FOLLOW(Personality.standard, True) == 1.45 and get_T_FOLLOW(Personality.aggressive, True) == 1.25

  def test_planner_reads_it_at_the_start(self):
    Params().put_bool("WhiskersLongFollow", False, block=True)
    assert not LongitudinalPlanner(sonata_cp()).long_follow
    Params().put_bool("WhiskersLongFollow", True, block=True)
    planner = LongitudinalPlanner(sonata_cp())
    Params().put_bool("WhiskersLongFollow", False, block=True)
    assert planner.long_follow, "read once, when the drive starts"

  def test_relaxed_really_follows_farther(self):
    Params().put_bool("WhiskersLongFollow", True, block=True)
    for speed in (10., 30.):
      gap = run_following_distance_simulation(speed, personality=Personality.relaxed)
      wanted = desired_follow_distance(speed, speed, 1.75)
      assert abs(gap - wanted) < 0.2 * wanted + 0.5, (speed, gap, wanted)
      assert gap > desired_follow_distance(speed, speed, 1.45) + 0.5 * (1.75 - 1.45) * speed, (speed, gap)

  def test_stopped_and_slow_leads_do_not_get_worse(self):
    chosen = [replace(s, personality=Personality.relaxed) for s in scenarios() if s.name.startswith(("stopped car ahead", "slow car ahead", "cut-in"))]
    assert chosen
    Params().put_bool("WhiskersLongFollow", False, block=True)
    without = [simulate(s, sonata()) for s in chosen]
    Params().put_bool("WhiskersLongFollow", True, block=True)
    for s, before in zip(chosen, without, strict=True):
      after = simulate(s, sonata())
      assert after.collided <= before.collided and after.impact_mph <= before.impact_mph + 0.5, s.name
      if not before.collided:
        assert after.min_gap >= before.min_gap - 0.5, (s.name, before.min_gap, after.min_gap)


def torque_state(active=True, saturated=True, output=1.0):
  msg = messaging.new_message('controlsState', valid=True)
  state = msg.controlsState.lateralControlState.init('torqueState')
  state.active, state.saturated, state.output = active, saturated, output
  return msg.controlsState


class TestSteerLimitSlowdown(OpenpilotTestCase):
  def test_at_limit(self):
    assert steering_at_limit(torque_state().lateralControlState)
    assert steering_at_limit(torque_state(output=-1.0).lateralControlState)
    assert not steering_at_limit(torque_state(output=0.7).lateralControlState), "saturated by a limit that slowing down is not the answer to"
    assert not steering_at_limit(torque_state(saturated=False).lateralControlState)
    assert not steering_at_limit(torque_state(active=False).lateralControlState)
    other = messaging.new_message('controlsState')
    other.controlsState.lateralControlState.init('pidState').saturated = True
    assert not steering_at_limit(other.controlsState.lateralControlState)

  def test_eases_gently(self):
    curve, plain = CurveSpeed(DT_MDL), CurveSpeed(DT_MDL)
    model = messaging.new_message('modelV2').modelV2
    offsets = [curve.update(model, 0.0, True) for _ in range(40)]
    assert offsets[0] == -0.5 * DT_MDL and offsets[-1] == -0.5
    assert np.abs(np.diff(offsets)).max() <= 0.5 * DT_MDL + 1e-9
    assert plain.update(model, 0.0) == plain.update(model, 0.0, False) == 0.0

  def plan(self, controls_state, valid=True, frames=60) -> float:
    """The planner's acceleration after three seconds at 20 m/s with the set speed far above."""
    planner = LongitudinalPlanner(sonata(), init_v=20.0)
    sm = Messages()
    sm.alive = {'controlsState': True}
    sm.valid = {'controlsState': valid}
    controls_state.longControlState = 'pid'
    model = log.ModelDataV2.new_message()
    model.init('leadsV3', 2)
    sm.receive(modelV2=model, radarState=log.RadarState(), carState=car.CarState(vEgo=20.0, vCruise=130.0),
               controlsState=controls_state, selfdriveState=log.SelfdriveState(personality=Personality.standard, enabled=True),
               vehicleParameters=log.VehicleParameters())
    for _ in range(frames):
      planner.update(sm)
    return float(planner.output_a_target)

  def test_planner(self):
    Params().put_bool("WhiskersSteerLimitSlowdown", False, block=True)
    straight = self.plan(torque_state())
    assert abs(straight) < 0.05, "off"
    Params().put_bool("WhiskersSteerLimitSlowdown", True, block=True)
    assert abs(self.plan(torque_state()) + 0.5) < 0.05
    assert abs(self.plan(torque_state(saturated=False))) < 0.05
    assert abs(self.plan(torque_state(), valid=False)) < 0.05, "never on a message that isn't valid"


def blinking(left=False, right=False, mph=15.0, **kwargs):
  return car.CarState.new_message(leftBlinker=left, rightBlinker=right, vEgo=mph * MPH, **kwargs)


class Drive:
  """A SignalPause with the messages controlsd has, fed step by step."""

  def __init__(self, setting=25):
    Params().put("WhiskersSignalPause", setting, block=True)
    self.pause = SignalPause(Params())
    self.sm = SM(carState=blinking(), modelV2=log.ModelDataV2.new_message(), whiskersLaneChange=custom.WhiskersLaneChange.new_message(),
                 whiskersAttention=custom.WhiskersAttention.new_message())

  def step(self, seconds=DT_CTRL, **signal) -> bool:
    self.sm['carState'] = blinking(**signal)
    paused = False
    for _ in range(round(seconds / DT_CTRL)):
      paused = self.pause.update(self.sm)
    return paused


class TestSignalPause(OpenpilotTestCase):
  def test_off_by_default(self):
    drive = Drive(0)
    assert not drive.step(1.0, left=True, mph=10) and not drive.step(1.0, right=True, mph=0)

  def test_below_the_speed_only(self):
    drive = Drive(25)
    assert not drive.step(left=True, mph=26)
    drive.step()
    assert drive.step(left=True, mph=24)
    assert Drive(20).step(right=True, mph=19) and not Drive(20).step(right=True, mph=21)
    assert Drive(30).step(right=True, mph=29)

  def test_braking_into_the_turn(self):
    drive = Drive()
    assert not drive.step(1.0, right=True, mph=40)
    assert drive.step(right=True, mph=24)

  def test_not_at_a_turn_that_whiskerspilot_makes(self):
    drive = Drive()
    assert drive.step(1.0, right=True, mph=10)
    drive.sm['whiskersLaneChange'].turnOurs = True
    assert not drive.step(1.0, right=True, mph=10), "the signal is on for the others"
    drive.sm['whiskersLaneChange'].turnOurs = False
    assert not drive.step(3.0, right=True, mph=10), "and doesn't take the steering away in the middle of the turn"
    drive.step(2.0)
    assert drive.step(1.0, right=True, mph=10), "the next one does"

  def test_the_rest_of_a_turn_once_he_lets_go(self):
    drive = Drive(10)
    assert drive.step(1.0, right=True, mph=8)
    drive.sm['whiskersLaneChange'].turnFinish = True
    assert drive.step(2.0, right=True, mph=8, steeringPressed=True), "his hand is on the wheel"
    assert drive.step(0.18, right=True, mph=8) and not drive.step(0.05, right=True, mph=8)
    drive.sm['whiskersLaneChange'].turnFinish = False
    assert not drive.step(3.0, right=True, mph=8), "it isn't taken away again in the middle of the turn"
    drive.step(2.0)
    assert drive.step(1.0, right=True, mph=8), "the next signal is the driver's"
    drive.sm['whiskersLaneChange'].turnFinish = True
    drive.sm.valid['whiskersLaneChange'] = False
    assert drive.step(1.0, right=True, mph=8), "an old message says nothing"

  def test_not_while_he_waits_for_somebody(self):
    """He has let go of the wheel, but his foot is on the brake or the car stands."""
    for waits in ({"brakePressed": True}, {"standstill": True, "mph": 0}):
      drive = Drive(10)
      drive.sm['whiskersLaneChange'].turnFinish = True
      assert drive.step(1.0, right=True, mph=8, steeringPressed=True)
      assert drive.step(5.0, right=True, **{"mph": 5, **waits}), waits
      assert drive.step(0.18, right=True, mph=5), "and it counts from when he goes on"
      assert not drive.step(0.05, right=True, mph=5)

  def test_a_stop_in_the_middle_of_it_gives_the_turn_back(self):
    drive = Drive(10)
    drive.sm['whiskersLaneChange'].turnFinish = True
    assert not drive.step(1.0, right=True, mph=8)
    assert not drive.step(1.0, right=True, mph=6, brakePressed=True), "a touch of the brake doesn't drop the wheel in the middle of the turn"
    assert drive.step(3.0, right=True, mph=0, standstill=True)
    assert drive.step(3.0, right=True, mph=5, steeringPressed=True), "he turns by himself now"
    assert not drive.step(0.3, right=True, mph=5)

  def test_no_flapping_around_the_speed(self):
    drive = Drive()
    assert drive.step(left=True, mph=24)
    assert drive.step(left=True, mph=27), "a little faster doesn't end it"
    assert not drive.step(left=True, mph=31), "clearly faster does"

  def test_comes_back_a_second_after(self):
    drive = Drive()
    assert drive.step(2.0, left=True)
    assert drive.step(0.98), "still paused just before a second"
    assert not drive.step(0.03)
    assert not drive.step(1.0)

  def test_a_signal_in_between_keeps_it(self):
    drive = Drive()
    drive.step(left=True)
    drive.step(0.5)
    assert drive.step(right=True, mph=10)
    assert drive.step(0.98, mph=10) and not drive.step(0.05, mph=10)

  def test_hazards(self):
    drive = Drive()
    assert not drive.step(1.0, left=True, right=True)
    drive.step(left=True)
    assert drive.step(0.5, left=True, right=True), "like the end of the signal"
    assert not drive.step(0.6, left=True, right=True)

  def test_lane_change_under_way(self):
    for state in ('laneChangeStarting', 'laneChangeFinishing'):
      drive = Drive()
      drive.sm['modelV2'].meta.laneChangeState = state
      assert not drive.step(1.0, left=True)
    drive = Drive()
    drive.sm['modelV2'].meta.laneChangeState = 'preLaneChange'  # signaled above 20 mph, nothing under way yet
    assert drive.step(left=True, mph=22)

  def test_own_signal_and_route_lane_change(self):
    for field in ('signalRequest', 'routeRequest'):
      drive = Drive()
      setattr(drive.sm['whiskersLaneChange'], field, 'left')
      assert not drive.step(left=True)
      setattr(drive.sm['whiskersLaneChange'], field, 'none')  # the request ends before the lamp does
      assert not drive.step(1.0, left=True), field
      drive.step()
      assert drive.step(left=True), "the next signal is the driver's again"
    drive = Drive()
    drive.sm['whiskersLaneChange'].routeRequest = 'left'
    assert drive.step(right=True), "the other side is not what was asked for"

  def test_asked_for_ahead_of_a_turn(self):
    drive = Drive()  # the Sonata: WhiskersPilot can't signal, it asks
    drive.sm['whiskersLaneChange'].signalPrompt = 'right'
    drive.sm['whiskersLaneChange'].forTurn = True
    assert drive.step(right=True), "at a turn the driver steers"

  def test_stale_lane_change_message(self):
    drive = Drive()
    drive.sm['whiskersLaneChange'].signalRequest = 'left'
    drive.sm.alive['whiskersLaneChange'] = False
    assert drive.step(left=True)

  def test_odd_setting_is_off(self):
    assert not Drive(27).step(left=True) and not Drive(-1).step(left=True)

  def test_a_stop_because_nobody_answered(self):
    """With the signal left on, the car has to keep its lane while it stops."""
    drive = Drive()
    assert drive.step(1.0, left=True)
    for state in ('stopping', 'stopped'):
      drive.sm['whiskersAttention'].state = state
      assert not drive.step(1.0, left=True, mph=10), state
    drive.sm['whiskersAttention'].state = 'fine'
    assert drive.step(left=True), "somebody is there again"
    drive.sm['whiskersAttention'].state = 'stopping'
    drive.sm.alive['whiskersAttention'] = False
    assert drive.step(left=True), "an old message says nothing"

  def test_read_once_when_the_drive_starts(self):
    drive = Drive(0)
    Params().put("WhiskersSignalPause", 25, block=True)
    assert not drive.step(1.1, left=True)
    drive = Drive(25)
    Params().put("WhiskersSignalPause", 0, block=True)
    assert drive.step(1.1, left=True)


class TestControls(OpenpilotTestCase):
  """controlsd itself: latActive, which is what the car gets."""

  def lat_active(self, setting: int, **signal) -> bool:
    from openpilot.selfdrive.controls.controlsd import Controls
    params = Params()
    params.put("WhiskersSignalPause", setting, block=True)
    params.put("CarParams", sonata().to_bytes(), block=True)  # with openpilot longitudinal
    controls = Controls()
    controls.sm = SM(carState=blinking(**signal), vehicleParameters=log.VehicleParameters.new_message(steerRatio=15.0, stiffnessFactor=1.0),
                     lateralTorqueParameters=log.LateralTorqueParameters.new_message(), longitudinalPlan=log.LongitudinalPlan.new_message(),
                     modelV2=log.ModelDataV2.new_message(), selfdriveState=log.SelfdriveState.new_message(enabled=True, active=True),
                     onroadEvents=messaging.new_message('onroadEvents', 0).onroadEvents, lateralManeuverPlan=log.LateralManeuverPlan.new_message(),
                     lateralDelay=log.LateralDelay.new_message(), whiskersLaneChange=custom.WhiskersLaneChange.new_message(),
                     whiskersAttention=custom.WhiskersAttention.new_message())
    controls.sm.valid['lateralManeuverPlan'] = False
    CC, _ = controls.state_control()
    assert CC.enabled and CC.longActive, "speed control goes on"
    return bool(CC.latActive)

  def test_pause(self):
    assert self.lat_active(0, left=True)
    assert not self.lat_active(25, left=True)
    assert self.lat_active(25)
    assert self.lat_active(25, left=True, mph=45)


class TestShutdownTime(OpenpilotTestCase):
  def shuts_down(self, hours_off: float, voltage_mv: float = 12.4e3) -> bool:
    from openpilot.system.hardware.power_monitoring import PowerMonitoring
    monitor = PowerMonitoring()
    monitor.car_voltage_mV = voltage_mv
    monitor.car_battery_capacity_uWh = 20e6
    with patch("time.monotonic", return_value=1e6):
      return bool(monitor.should_shutdown(ignition=False, in_car=True, offroad_timestamp=1e6 - hours_off * 3600, started_seen=True))

  def test_each_choice(self):
    assert not self.shuts_down(29.9) and self.shuts_down(30.1), "the default is upstream's"
    for hours in (1, 3, 8, 30):
      Params().put("WhiskersShutdownHours", hours, block=True)
      assert not self.shuts_down(hours - 0.1) and self.shuts_down(hours + 0.1), hours

  def test_odd_value_means_30(self):
    for odd in (0, 5, -3, 1000):
      Params().put("WhiskersShutdownHours", odd, block=True)
      assert not self.shuts_down(29) and self.shuts_down(31), odd

  def test_low_voltage_always_wins(self):
    for hours in (1, 30):
      Params().put("WhiskersShutdownHours", hours, block=True)
      assert self.shuts_down(0.2, voltage_mv=11.5e3)

  def test_copy_to_the_computer(self):
    Params().put("WhiskersShutdownHours", 1, block=True)
    marker = self._marker()
    with patch.object(shutdown_time, "PC_COPY_MARKER", marker), patch.object(dashcam_server, "COPYING", marker):
      with patch("time.monotonic", return_value=1e6 - 30):
        dashcam_server.note_copying()
      assert not self.shuts_down(2) and self.shuts_down(31) and self.shuts_down(0.2, voltage_mv=11.5e3)
      with patch("time.monotonic", return_value=1e6 - 600):  # that copy ended
        dashcam_server.note_copying()
      assert self.shuts_down(2)
      with open(marker, "w") as f:
        f.write("rubbish")
      assert self.shuts_down(2)

  def _marker(self) -> str:
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    return os.path.join(folder.name, "copying")

  def test_copy_to_the_cloud(self):
    params = Params()
    params.put("WhiskersShutdownHours", 1, block=True)
    params.put_bool("WhiskersCloud", True, block=True)
    params.put("WhiskersCloudStatus", {"state": "uploading"}, block=True)
    assert not self.shuts_down(2) and self.shuts_down(31)
    params.put("WhiskersCloudStatus", {"state": "done"}, block=True)
    assert self.shuts_down(2)
    params.put("WhiskersCloudStatus", {"state": "uploading"}, block=True)
    params.put_bool("WhiskersCloud", False, block=True)
    assert self.shuts_down(2), "a status that was left behind"


class TestChimeVolume(OpenpilotTestCase):
  def sounds(self) -> dict[int, np.ndarray]:
    """What the speaker gets for the first three quarters of a second of every alert."""
    from openpilot.selfdrive.ui.soundd import Soundd, sound_list
    out = {}
    for alert in [a for a in sound_list if a >= 0]:
      soundd = Soundd()
      soundd.current_volume = 0.5
      soundd.update_alert(alert)
      out[alert] = soundd.get_sound_data(36000)
    return out

  def test_every_setting(self):
    usual = self.sounds()
    assert all(np.abs(data).max() > 0 for data in usual.values())
    for setting, engage, disengage in (("normal", 1.0, 1.0), ("quiet", 0.4, 0.4), ("off_only", 0.0, 1.0), ("nonsense", 1.0, 1.0)):
      Params().put("WhiskersChimeVolume", setting, block=True)
      sounds = self.sounds()
      for alert, data in sounds.items():
        if alert == AudibleAlert.engage:
          assert np.allclose(data, usual[alert] * engage), setting
        elif alert == AudibleAlert.disengage:
          assert np.allclose(data, usual[alert] * disengage) and np.abs(data).max() > 0, f"{setting}: turning off is never silent"
        else:
          assert data.tobytes() == usual[alert].tobytes(), (setting, alert)

  def test_a_warning_after_a_quiet_chime_is_full(self):
    from openpilot.selfdrive.ui.soundd import Soundd
    Params().put("WhiskersChimeVolume", "off_only", block=True)
    soundd = Soundd()
    soundd.update_alert(AudibleAlert.engage)
    soundd.update_alert(AudibleAlert.warningImmediateSystem)
    assert soundd.chime_gain == 1.0

  def test_failure_means_usual(self):
    with patch.object(chime_volume.features, "value", side_effect=OSError):
      assert chime_volume.gain(AudibleAlert.engage) == 1.0


class TestBadge(OpenpilotTestCase):
  """What the screen says, from what controlsd really does."""

  def said(self, *, left=True, lat_active=False, active=True, setting=True, seconds_after=0.0, fault=False) -> bool:
    from openpilot.selfdrive.ui.whiskers.overlays import signal_pause
    sm = SM(carState=blinking(left=left, steerFaultTemporary=fault), carControl=car.CarControl.new_message(latActive=lat_active),
            selfdriveState=log.SelfdriveState.new_message(active=active))
    badge = signal_pause.SignalPauseBadge(None)
    badge.on = {"WhiskersSignalPause": setting}
    with patch.object(signal_pause, "ui_state", SimpleNamespace(sm=sm, started=True)):
      shown = badge.update()
      if seconds_after:
        sm['carState'] = blinking()
        sm.logMonoTime['carState'] = int(seconds_after * 1e9)
        shown = badge.update()
    return shown

  def test_says_it_only_when_it_is_so(self):
    assert self.said()
    assert not self.said(lat_active=True), "steering: a lane change, or our own signal"
    assert not self.said(active=False), "not engaged"
    assert not self.said(setting=False)
    assert not self.said(left=False)
    assert not self.said(fault=True), "a steering fault has its own alert"
    assert self.said(seconds_after=1.0) and not self.said(seconds_after=2.0)
