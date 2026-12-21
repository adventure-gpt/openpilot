"""Driver monitoring is off in WhiskersPilot: neutral state, no DM events, DM model not run while driving."""
import os
import time
from unittest import mock

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR as HYUNDAI
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import EventName
from openpilot.system.manager.process_config import managed_processes, dm_model
from openpilot.whiskers.dm import NeutralDriverMonitoring, neutral_state_packet
from openpilot.whiskers.policy import driver_monitoring_enabled

AlertLevel = log.DriverMonitoringState.AlertLevel
DM_EVENTS = {EventName.tooDistracted, EventName.driverDistracted1, EventName.driverDistracted2, EventName.driverDistracted3,
             EventName.driverUnresponsive1, EventName.driverUnresponsive2, EventName.driverUnresponsive3, EventName.sleepWarning}


def sonata_cp():
  CarInterface = interfaces[HYUNDAI.HYUNDAI_SONATA]
  return CarInterface.get_non_essential_params(HYUNDAI.HYUNDAI_SONATA)


class FakeSM:
  def __init__(self, onroad=False, dsv2=False):
    self.recv_frame = {'selfdriveState': 1 if onroad else 0}
    self.alive = {'selfdriveState': onroad}
    self.updated = {'driverStateV2': dsv2}
    self.valid = {'driverStateV2': dsv2}


class TestDMPolicy(OpenpilotTestCase):
  def test_off_by_default(self):
    os.environ.pop("WHISKERS_DM", None)
    assert not driver_monitoring_enabled(Params())

  def test_param_opt_in(self):
    os.environ.pop("WHISKERS_DM", None)
    Params().put_bool("WhiskersDriverMonitoring", True, block=True)
    assert driver_monitoring_enabled(Params())

  def test_env_override(self):
    with mock.patch.dict(os.environ, {"WHISKERS_DM": "1"}):
      assert driver_monitoring_enabled(Params())
    with mock.patch.dict(os.environ, {"WHISKERS_DM": "0"}):
      Params().put_bool("WhiskersDriverMonitoring", True, block=True)
      assert not driver_monitoring_enabled(Params())

  def test_dm_model_process_gate(self):
    os.environ.pop("WHISKERS_DM", None)
    params = Params()
    cp = sonata_cp()
    assert not dm_model(True, params, cp), "DM model must not run while driving with DM off"
    assert not dm_model(False, params, cp)
    params.put_bool("IsDriverViewEnabled", True, block=True)
    assert dm_model(False, params, cp), "offroad driver camera preview still runs the DM model"
    params.put_bool("IsDriverViewEnabled", False, block=True)
    params.put_bool("WhiskersDriverMonitoring", True, block=True)
    assert dm_model(True, params, cp)


class TestNeutralState(OpenpilotTestCase):
  def test_packet_is_neutral(self):
    dm = neutral_state_packet(is_rhd=False).driverMonitoringState
    assert not dm.lockout and not dm.lockoutUntilRestart and not dm.alwaysOnLockout
    assert not dm.noResponseForceDecel
    assert dm.alertLevel == AlertLevel.none
    assert dm.activePolicy == log.DriverMonitoringState.MonitoringPolicy.wheeltouch
    assert dm.visionPolicyState.awarenessPercent == 100 and dm.wheeltouchPolicyState.awarenessPercent == 100
    assert dm.visionPolicyState.uncertainOffroadAlertPercent == 0
    assert not dm.isRHD

  def test_rhd_follows_param(self):
    Params().put_bool("IsRhdDetected", True, block=True)
    n = NeutralDriverMonitoring(Params())
    assert n.step(FakeSM()).driverMonitoringState.isRHD

  def test_onroad_is_always_neutral_even_with_preview(self):
    Params().put_bool("IsDriverViewEnabled", True, block=True)
    n = NeutralDriverMonitoring(Params())
    for _ in range(50):
      dm = n.step(FakeSM(onroad=True, dsv2=True)).driverMonitoringState
      assert dm.alertLevel == AlertLevel.none and not dm.lockout and not dm.noResponseForceDecel

  def test_offroad_preview_runs_real_policy(self):
    Params().put_bool("IsDriverViewEnabled", True, block=True)
    n = NeutralDriverMonitoring(Params())
    sm = FakeSM(onroad=False, dsv2=True)
    with mock.patch.object(NeutralDriverMonitoring, "_preview_policy") as pp:
      pp.return_value.get_state_packet.return_value = "policy"
      assert n.step(sm) == "policy"
      pp.return_value.run_step.assert_called_once_with(sm, demo=True)


class TestDmonitoringdProcess(OpenpilotTestCase):
  def test_publishes_neutral_valid_state_without_dm_model(self):
    """The daemon publishes ~20 Hz valid neutral state with no driverStateV2 input at all."""
    os.environ.pop("WHISKERS_DM", None)
    sock = messaging.sub_sock('driverMonitoringState', conflate=False, timeout=100)
    managed_processes['dmonitoringd'].start()
    try:
      msgs = []
      start = time.monotonic()
      while time.monotonic() - start < 3.0:
        msgs += messaging.drain_sock(sock)
        time.sleep(0.05)
    finally:
      managed_processes['dmonitoringd'].stop()
    tail = [m for m in msgs if m.logMonoTime > msgs[0].logMonoTime + 1e9] if msgs else []
    assert len(tail) > 25, f"expected ~20 Hz, got {len(tail)} msgs in ~2s"
    for m in msgs:
      assert m.valid
      dm = m.driverMonitoringState
      assert dm.alertLevel == AlertLevel.none and not dm.lockout and not dm.noResponseForceDecel


class TestSelfdrivedNoDMEvents(OpenpilotTestCase):
  def _events_with_dm_state(self, dm_on: bool):
    with mock.patch.dict(os.environ, {"WHISKERS_DM": "1" if dm_on else "0"}):
      from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
      sd = SelfdriveD(CP=sonata_cp())
    sd.initialized = True
    msg = messaging.new_message('driverMonitoringState')
    dm = msg.driverMonitoringState
    dm.lockout = True
    dm.alertLevel = AlertLevel.three
    dm.activePolicy = log.DriverMonitoringState.MonitoringPolicy.vision
    sd.sm.data['driverMonitoringState'] = dm
    sd.sm.updated['driverMonitoringState'] = True
    CS = messaging.new_message('carState').carState
    sd.update_events(CS)
    return set(sd.events.names), sd

  def test_dm_on_raises_dm_events(self):
    names, _ = self._events_with_dm_state(dm_on=True)
    assert names & DM_EVENTS, "control: with DM opted in, a lockout + level 3 state must raise DM events"

  def test_dm_off_raises_no_dm_events(self):
    names, _ = self._events_with_dm_state(dm_on=False)
    assert not (names & DM_EVENTS), f"DM events raised with DM off: {names & DM_EVENTS}"
    assert not Params().get_bool("DriverTooDistracted")

  def test_dm_off_cabin_camera_not_required(self):
    _, sd = self._events_with_dm_state(dm_on=False)
    assert 'cabinCameraState' in sd.sm.ignore_alive and 'cabinCameraState' in sd.sm.ignore_valid
    _, sd_on = self._events_with_dm_state(dm_on=True)
    assert 'cabinCameraState' not in sd_on.sm.ignore_alive
