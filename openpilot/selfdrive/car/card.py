#!/usr/bin/env python3
import os
import time
import threading

import openpilot.cereal.messaging as messaging

from openpilot.cereal import log
from opendbc.car.structs import car

from openpilot.common.params import Params
from openpilot.whiskers.policy import developer_features_locked
from openpilot.common.realtime import config_realtime_process, Priority, Ratekeeper
from openpilot.common.swaglog import cloudlog, ForwardingHandler

from opendbc.car import DT_CTRL, structs
from opendbc.car.can_definitions import CanData, CanRecvCallable, CanSendCallable
from opendbc.car.carlog import carlog
from opendbc.car.fw_versions import ObdCallback
from opendbc.car.hyundai.values import radar_moved_to_camera_side, use_camera_objects, use_radar_lead
from opendbc.car.car_helpers import get_car, interfaces
from opendbc.car.interfaces import CarInterfaceBase, RadarInterfaceBase
from openpilot.selfdrive.pandad import can_capnp_to_list, can_list_to_can_capnp
from openpilot.selfdrive.car.cruise import VCruiseHelper
from openpilot.whiskers import (brake_pause, camera_objects, last_meters, radar_setting, spas_parked_test, spas_steering, spas_sweep_test,
                                 steering_torque, straighten_wheel)
from openpilot.whiskers.car_state import CarSignals, blind_spots_watched
from openpilot.whiskers.hard_brake import allow_hard_braking
from openpilot.whiskers.limit_press import LimitPress
from openpilot.whiskers.box_cmd import BoxSender
from openpilot.whiskers.set_speed import allow as allow_set_speed_buttons

REPLAY = "REPLAY" in os.environ

EventName = log.OnroadEvent.EventName

# forward
carlog.addHandler(ForwardingHandler(cloudlog))


def obd_callback(params: Params) -> ObdCallback:
  def set_obd_multiplexing(obd_multiplexing: bool):
    if params.get_bool("ObdMultiplexingEnabled") != obd_multiplexing:
      cloudlog.warning(f"Setting OBD multiplexing to {obd_multiplexing}")
      params.remove("ObdMultiplexingChanged")
      params.put_bool("ObdMultiplexingEnabled", obd_multiplexing, block=True)
      params.get_bool("ObdMultiplexingChanged", block=True)
      cloudlog.warning("OBD multiplexing set successfully")
  return set_obd_multiplexing


def can_comm_callbacks(logcan: messaging.SubSocket, sendcan: messaging.PubSocket) -> tuple[CanRecvCallable, CanSendCallable]:
  def can_recv(wait_for_one: bool = False) -> list[list[CanData]]:
    """
    wait_for_one: wait the normal logcan socket timeout for a CAN packet, may return empty list if nothing comes

    Returns: CAN packets comprised of CanData objects for easy access
    """
    ret = []
    for can in messaging.drain_sock(logcan, wait_for_one=wait_for_one):
      ret.append([CanData(msg.address, msg.dat, msg.src) for msg in can.can])
    return ret

  def can_send(msgs: list[CanData]) -> None:
    sendcan.send(can_list_to_can_capnp(msgs, msgtype='sendcan'))

  return can_recv, can_send


class Car:
  CI: CarInterfaceBase
  RI: RadarInterfaceBase
  CP: car.CarParams

  def __init__(self, CI=None, RI=None) -> None:
    self.can_sock = messaging.sub_sock('can', timeout=20)
    self.sm = messaging.SubMaster(['pandaStates', 'carControl', 'onroadEvents', 'whiskersMapInfo', 'vehicleParameters', 'modelV2', 'lateralDelay',
                                   *last_meters.SERVICES])
    self.pm = messaging.PubMaster(['sendcan', 'carState', 'carParams', 'carOutput', 'radarTracks', 'whiskersCarState'])

    self.can_rcv_cum_timeout_counter = 0

    self.CC_prev = car.CarControl.new_message()
    self.CS_prev = car.CarState.new_message()
    self.initialized_prev = False

    self.last_actuators_output = structs.CarControl.Actuators()

    self.params = Params()

    self.can_callbacks = can_comm_callbacks(self.can_sock, self.pm.sock['sendcan'])

    is_release = developer_features_locked(self.params.get_bool("IsReleaseBranch"))  # WhiskersPilot: never locked

    if CI is None:
      # wait for one pandaState and one CAN packet
      print("Waiting for CAN messages...")
      while True:
        can = messaging.recv_one_retry(self.can_sock)
        if len(can.can) > 0:
          break

      alpha_long_allowed = self.params.get_bool("AlphaLongitudinalEnabled")

      cached_params = None
      cached_params_raw = self.params.get("CarParamsCache")
      if cached_params_raw is not None:
        with car.CarParams.from_bytes(cached_params_raw) as _cached_params:
          cached_params = _cached_params

      self.CI = get_car(*self.can_callbacks, obd_callback(self.params), alpha_long_allowed, is_release, cached_params)
      if self.params.get_bool("WhiskersRadarOnCameraSide") and radar_moved_to_camera_side(self.CI.CP):
        self.CI = interfaces[self.CI.CP.carFingerprint](self.CI.CP)  # reads other buses now
      if self.params.get_bool(radar_setting.IGNORE):
        radar_setting.ignore_points(self.CI.CP)
      if self.params.get_bool("WhiskersFactoryCameraLead") or camera_objects.only_for_slowdown(self.params):
        use_camera_objects(self.CI.CP)
      if self.params.get_bool("WhiskersRadarLead"):
        use_radar_lead(self.CI.CP)
      if self.params.get_bool(radar_setting.ASK):
        radar_setting.read_once(self.params, self.CI.CP, *self.can_callbacks)
      self.RI = interfaces[self.CI.CP.carFingerprint].RadarInterface(self.CI.CP)
      self.CP = self.CI.CP

      # continue onto next fingerprinting step in pandad
      self.params.put_bool("FirmwareQueryDone", True, block=True)
    else:
      assert RI is not None
      self.CI, self.CP = CI, CI.CP
      self.RI = RI

    self.car_signals = CarSignals(self.CI)  # WhiskersPilot

    if self.params.get_bool("WhiskersStrongBraking"):
      allow_hard_braking(self.CP)
    allow_set_speed_buttons(self.CP, self.params)  # WhiskersPilot
    steering_torque.allow(self.CP, self.params)  # WhiskersPilot
    brake_pause.allow(self.CP)  # WhiskersPilot: only in the simulator
    self.can_now: list = []
    # WhiskersPilot, TEST VERSION ONLY: None unless one is switched on. The parked test comes first, and gives way to the usual angle steering after it
    self.parked = spas_parked_test.create(self.CP, self.params)
    self.sweep = spas_sweep_test.create(self.CP, self.params) if self.parked is None else None
    self.spas_usual = spas_steering.create(self.CP, self.params) if self.sweep is None else None
    self.spas = self.parked or self.sweep or self.spas_usual  # WhiskersPilot
    self.straighten = straighten_wheel.create(self.CP, self.params) if self.spas_usual is not None else None  # WhiskersPilot: after parking

    self.box = BoxSender()  # WhiskersPilot: commands for the EPS speed box, only in Park

    self.last_meters = last_meters.LastMeters(self.params.get_bool(last_meters.PARAM))  # WhiskersPilot
    self.torque_taken = False  # WhiskersPilot: since the last whiskersCarState

    # WhiskersPilot: 0 but for a test, speed_steps.py. panda only gets it now, and the usual angle steering comes back after the parked test
    self.CP.alternativeExperience = self.spas_usual.one.alternative_experience if self.spas_usual is not None else 0
    openpilot_enabled_toggle = self.params.get_bool("OpenpilotEnabledToggle")
    controller_available = self.CI.CC is not None and openpilot_enabled_toggle and not self.CP.dashcamOnly
    self.CP.passive = not controller_available or self.CP.dashcamOnly
    if self.CP.passive:
      safety_config = structs.CarParams.SafetyConfig()
      safety_config.safetyModel = structs.CarParams.SafetyModel.noOutput
      self.CP.safetyConfigs = [safety_config]

    if self.CP.secOcRequired:
      # Copy user key if available
      try:
        with open("/cache/params/SecOCKey") as f:
          user_key = f.readline().strip()
          if len(user_key) == 32:
            self.params.put("SecOCKey", user_key, block=True)
      except Exception:
        pass

      secoc_key = self.params.get("SecOCKey")
      if secoc_key is not None:
        saved_secoc_key = bytes.fromhex(secoc_key.strip())
        if len(saved_secoc_key) == 16:
          self.CP.secOcKeyAvailable = True
          self.CI.CS.secoc_key = saved_secoc_key
          if controller_available:
            self.CI.CC.secoc_key = saved_secoc_key
        else:
          cloudlog.warning("Saved SecOC key is invalid")

    # Write previous route's CarParams
    prev_cp = self.params.get("CarParamsPersistent")
    if prev_cp is not None:
      self.params.put("CarParamsPrevRoute", prev_cp, block=True)

    # Write CarParams for controls and radard
    cp_bytes = self.CP.to_bytes()
    self.params.put("CarParams", cp_bytes, block=True)
    self.params.put("CarParamsCache", cp_bytes)
    self.params.put("CarParamsPersistent", cp_bytes)

    self.v_cruise_helper = VCruiseHelper(self.CP)
    self.v_cruise_helper.limit_press = LimitPress(self.params, not self.CP.pcmCruise)  # WhiskersPilot

    self.is_metric = self.params.get_bool("IsMetric")
    self.initial_cruise_speed = self.params.get("InitialCruiseSpeedKph", return_default=True)

    # card is driven by can recv, expected at 100Hz
    self.rk = Ratekeeper(100, print_delay_threshold=None)

  def state_update(self) -> tuple[car.CarState, structs.RadarDataT | None]:
    """carState update loop, driven by can"""

    can_strs = messaging.drain_sock_raw(self.can_sock, wait_for_one=True)
    can_list = can_capnp_to_list(can_strs)

    # Update carState from CAN
    CS = self.CI.update(can_list)
    self.car_signals.update(can_list)  # WhiskersPilot

    # Update radar tracks from CAN
    RD: structs.RadarDataT | None = self.RI.update(can_list)

    self.sm.update(0)
    if self.parked is not None and self.parked.over and str(CS.gearShifter) != "park":  # WhiskersPilot
      self.parked, self.spas = None, self.spas_usual
    if self.spas is not None:  # WhiskersPilot
      self.can_now = [m for _, msgs in can_list for m in msgs]
      self.spas.see_hand(CS)
      self.torque_taken |= bool(self.CI.CS.steer_state)
      if self.spas.take_over:
        CS.steerFaultPermanent = True

    can_rcv_valid = len(can_strs) > 0

    # Check for CAN timeout
    if not can_rcv_valid:
      self.can_rcv_cum_timeout_counter += 1

    if can_rcv_valid and REPLAY:
      self.can_log_mono_time = messaging.log_from_bytes(can_strs[0]).logMonoTime

    speed_control = self.v_cruise_helper.has_speed_control(self.sm['carControl'].enabled)
    limit = self.v_cruise_helper.limit_press.update(self.sm, CS.vEgo, self.v_cruise_helper.v_cruise_kph, speed_control, self.is_metric)
    if limit is not None:
      self.v_cruise_helper.v_cruise_kph = limit
    self.v_cruise_helper.initial_speed = self.initial_cruise_speed  # WhiskersPilot
    self.v_cruise_helper.update_v_cruise(CS, self.sm['carControl'].enabled, self.is_metric)
    if self.sm['carControl'].enabled and not self.CC_prev.enabled:
      # Use CarState w/ buttons from the step selfdrived enables on
      self.v_cruise_helper.initialize_v_cruise(self.CS_prev, self.initial_cruise_speed)

    if self.sweep is not None:  # WhiskersPilot: 5 mph at most when engaged slowly. Every step, it has to see the one before the engagement too
      kph = self.sweep.set_speed(self.v_cruise_helper.v_cruise_kph, CS, self.sm['carControl'].enabled)
      if self.v_cruise_helper.v_cruise_initialized and kph != self.v_cruise_helper.v_cruise_kph:
        self.v_cruise_helper.v_cruise_kph = self.v_cruise_helper.v_cruise_cluster_kph = kph

    # TODO: mirror the carState.cruiseState struct?
    CS.vCruise = float(self.v_cruise_helper.v_cruise_kph)
    CS.vCruiseCluster = float(self.v_cruise_helper.v_cruise_cluster_kph)

    return CS, RD

  def state_publish(self, CS: car.CarState, RD: structs.RadarDataT | None):
    """carState and carParams publish loop"""

    # carParams - logged every 50 seconds (> 1 per segment)
    if self.sm.frame % int(50. / DT_CTRL) == 0:
      cp_send = messaging.new_message('carParams')
      cp_send.valid = True
      cp_send.carParams = self.CP
      self.pm.send('carParams', cp_send)

    # publish new carOutput
    co_send = messaging.new_message('carOutput')
    co_send.valid = self.sm.all_checks(['carControl'])
    co_send.carOutput.actuatorsOutput = self.last_actuators_output
    self.pm.send('carOutput', co_send)

    # kick off controlsd step while we actuate the latest carControl packet
    cs_send = messaging.new_message('carState')
    cs_send.valid = CS.canValid
    cs_send.carState = CS
    cs_send.carState.canErrorCounter = self.can_rcv_cum_timeout_counter
    cs_send.carState.cumLagMs = -self.rk.remaining * 1000.
    self.pm.send('carState', cs_send)

    # WhiskersPilot
    if self.sm.frame % 10 == 0:
      whiskers_send = messaging.new_message('whiskersCarState', valid=CS.canValid)
      whiskers_send.whiskersCarState.blindSpotsWatched = blind_spots_watched(self.CI)
      self.car_signals.fill(whiskers_send.whiskersCarState)
      whiskers_send.whiskersCarState.setSpeedOffer = float(self.v_cruise_helper.limit_press.offer)
      whiskers_send.whiskersCarState.setSpeedByLimit = self.v_cruise_helper.limit_press.by_itself
      whiskers_send.whiskersCarState.angleSteeringDropped = self.spas is not None and self.spas.dropped
      whiskers_send.whiskersCarState.steersByAngle = self.spas is not None and self.spas.by_angle
      whiskers_send.whiskersCarState.angleOffPath = self.spas is not None and self.spas.cannot_follow
      if self.spas is not None:
        whiskers_send.whiskersCarState.angleSteering = self.spas.status
        whiskers_send.whiskersCarState.angleSteeringAgainIn = self.spas.again_in_seconds
        whiskers_send.whiskersCarState.angleSteeringWhy = self.spas.why
      whiskers_send.whiskersCarState.wheelStraightens = self.straighten is not None and self.straighten.turns
      whiskers_send.whiskersCarState.steersByTorque, self.torque_taken = self.torque_taken, False
      test = self.parked or self.sweep
      if test is not None:
        whiskers_send.whiskersCarState.sweepTitle, whiskers_send.whiskersCarState.sweepText = test.text
        whiskers_send.whiskersCarState.sweepUrgent = self.parked is not None and self.parked.urgent
      self.pm.send('whiskersCarState', whiskers_send)

    if RD is not None:
      tracks_msg = messaging.new_message('radarTracks')
      # only CAN errors are invalid like carState, selfdrived handles the radar's own errors
      tracks_msg.valid = not RD.errors.canError
      tracks_msg.radarTracks = RD
      self.pm.send('radarTracks', tracks_msg)

  def controls_update(self, CS: car.CarState, CC: car.CarControl):
    """control update loop, driven by carControl"""

    if not self.initialized_prev:
      # Initialize CarInterface, once controls are ready
      # TODO: this can make us miss at least a few cycles when doing an ECU knockout
      self.CI.init(self.CP, *self.can_callbacks)
      # signal pandad to switch to car safety mode
      self.params.put_bool("ControlsReady", True)

    if self.sm.all_alive(['carControl']):
      # send car controls over can
      now_nanos = self.can_log_mono_time if REPLAY else int(time.monotonic() * 1e9)
      spas_sends = []
      if self.spas is not None:  # WhiskersPilot: by angle where the power steering takes it, by torque otherwise
        known = self.sm.all_alive(['vehicleParameters']) and self.sm.all_valid(['vehicleParameters'])
        vp, paused = self.sm['vehicleParameters'] if known else None, self.v_cruise_helper.brake_pause.paused
        straightens = self.straighten is not None and self.straighten.owns  # only in Park
        spas_sends = self.spas.update(CS, CC, vp, self.can_now, bool(self.CI.CS.steer_state), paused or straightens,
                                      self.sm['modelV2'] if self.sm.updated['modelV2'] else None, self.last_meters.update(self.sm, CS),
                                      self.sm['lateralDelay'].lateralDelay if self.sm.seen['lateralDelay'] else None)
        self.spas.give_back(CS)  # the controller reads the same object
        if self.straighten is not None and self.parked is None:  # not while the parked test has the wheel
          spas_sends = [*spas_sends, *self.straighten.update(CS, CC, vp, self.can_now, self.spas.state != "off", paused)]
        if self.spas.owns:
          CC = CC.as_builder()
          CC.latActive, CC.actuators.torque = False, 0.0
          CC = CC.as_reader()
        self.spas.tell_torque(self.CI.CC)
      self.last_actuators_output, can_sends = self.CI.apply(CC, now_nanos)
      # WhiskersPilot: panda takes torque only behind the 7 that ends the angle, and the angle only behind the last torque
      can_sends = [*can_sends, *spas_sends] if self.spas is None or self.spas.owns else [*spas_sends, *can_sends]
      can_sends = self.box.update(CS, CC.enabled, can_sends)  # WhiskersPilot
      self.pm.send('sendcan', can_list_to_can_capnp(can_sends, msgtype='sendcan', valid=CS.canValid))

      self.CC_prev = CC
    elif self.spas is not None:  # WhiskersPilot
      spas_sends = [*self.spas.lost_control(CS), *(self.straighten.lost_control(CS) if self.straighten is not None and self.parked is None else [])]
      if spas_sends:
        self.pm.send('sendcan', can_list_to_can_capnp(spas_sends, msgtype='sendcan', valid=CS.canValid))

  def step(self):
    CS, RD = self.state_update()

    self.state_publish(CS, RD)

    initialized = (not any(e.name == EventName.selfdriveInitializing for e in self.sm['onroadEvents']) and
                   self.sm.seen['onroadEvents'])
    if not self.CP.passive and initialized:
      self.controls_update(CS, self.sm['carControl'])

    self.initialized_prev = initialized
    self.CS_prev = CS

  def params_thread(self, evt):
    while not evt.is_set():
      self.is_metric = self.params.get_bool("IsMetric")
      self.initial_cruise_speed = self.params.get("InitialCruiseSpeedKph", return_default=True)
      self.box.poll(self.params)  # WhiskersPilot
      if self.spas_usual is not None:  # WhiskersPilot: the speed test waits for the driver's yes
        self.spas_usual.ask_driver(self.params)
      time.sleep(0.1)

  def card_thread(self):
    e = threading.Event()
    t = threading.Thread(target=self.params_thread, args=(e, ))
    try:
      t.start()
      while True:
        self.step()
        self.rk.monitor_time()
    finally:
      e.set()
      t.join()


def main():
  config_realtime_process(4, Priority.CTRL_HIGH)
  car = Car()
  car.card_thread()


if __name__ == "__main__":
  main()
