"""WhiskersPilot driver monitoring: off, by design.

Instead of removing driver monitoring from the process graph and muting the health alerts that a dead service
would raise (the approach of Mr One's builds), WhiskersPilot keeps `driverMonitoringState` alive and valid and makes
it neutral:

  * no lockout, no alert level, no force decel, no always-on lockout -> selfdrived raises no DM events and
    controlsd never force-decelerates for DM
  * awareness reported as 100%, policy reported as wheeltouch (no vision DM UI)
  * isRHD from the persisted IsRhdDetected param (False for the operator's LHD Sonata) -> modeld traffic side

Every consumer of driverMonitoringState therefore keeps working unmodified (selfdrived health checks, controlsd,
modeld, UI, onboarding), and nothing else in the stack has to be silenced. dmonitoringmodeld does not run while
driving (process_config), which also frees the 3X GPU for the driving model.

The one exception is the offroad driver camera preview (IsDriverViewEnabled): there the real DM model runs and its
policy output is published in demo mode, so the preview and camera-setup screens still show face detection.

Shadow driver monitoring (WhiskersShadowDm, off by default) runs the same model and the same policy as with driver monitoring on, for the log
alone: what it saw and what it would have done go out as whiskersShadowDriverState and whiskersShadowMonitoringState, which nothing but
loggerd reads. driverMonitoringState stays neutral next to them, so no alert, lockout or slowing can come from it, and the logs say as
plainly as without it that driver monitoring was off.
"""
from __future__ import annotations

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.policy import shadow_dm_enabled

AlertLevel = log.DriverMonitoringState.AlertLevel
MonitoringPolicy = log.DriverMonitoringState.MonitoringPolicy

DM_RATE_HZ = 20.  # same as dmonitoringmodeld -> dmonitoringd upstream (cereal services: 20 Hz)
PARAM_CHECK_FRAMES = 20  # re-read params once a second
INPUTS = ['extrinsicsCalibration', 'carState', 'selfdriveState', 'modelV2']
SHADOW_INPUT, SHADOW_OUTPUT = 'whiskersShadowDriverState', 'whiskersShadowMonitoringState'


def neutral_state_packet(is_rhd: bool = False, valid: bool = True) -> messaging.capnp._DynamicStructBuilder:
  dat = messaging.new_message('driverMonitoringState', valid=valid)
  dm = dat.driverMonitoringState
  dm.lockout = False
  dm.lockoutCount = 0
  dm.lockoutUntilRestart = False
  dm.noResponseForceDecel = False
  dm.alwaysOn = False
  dm.alwaysOnLockout = False
  dm.alertLevel = AlertLevel.none
  dm.activePolicy = MonitoringPolicy.wheeltouch
  dm.isRHD = bool(is_rhd)
  dm.visionPolicyState.awarenessPercent = 100
  dm.visionPolicyState.isDistracted = False
  dm.visionPolicyState.faceDetected = False
  dm.visionPolicyState.uncertainOffroadAlertPercent = 0
  dm.wheeltouchPolicyState.awarenessPercent = 100
  dm.wheeltouchPolicyState.driverInteracting = True
  return dat


class NeutralDriverMonitoring:
  """The per-frame decision, separate from the loop so tests can drive it."""

  def __init__(self, params: Params):
    self.params = params
    self.is_rhd = params.get_bool("IsRhdDetected")
    self.preview = params.get_bool("IsDriverViewEnabled")
    self.frame = 0
    self._preview_dm = None

  def _preview_policy(self):
    if self._preview_dm is None:
      from openpilot.selfdrive.monitoring.policy import DriverMonitoring
      self._preview_dm = DriverMonitoring(rhd_saved=self.is_rhd, always_on=False)
    return self._preview_dm

  def step(self, sm) -> messaging.capnp._DynamicStructBuilder:
    if self.frame % PARAM_CHECK_FRAMES == 0:
      self.is_rhd = self.params.get_bool("IsRhdDetected")
      self.preview = self.params.get_bool("IsDriverViewEnabled")
    self.frame += 1

    onroad = sm.recv_frame['selfdriveState'] > 0 and sm.alive['selfdriveState']
    if self.preview and not onroad and sm.updated['driverStateV2'] and sm.valid['driverStateV2']:
      # offroad camera preview / setup only: show what the DM model sees, never while driving
      dm = self._preview_policy()
      dm.run_step(sm, demo=True)
      return dm.get_state_packet(valid=True)
    if not self.preview:
      self._preview_dm = None
    return neutral_state_packet(self.is_rhd, valid=True)


class NoMemory:
  """In the place of Params. The real policy remembers lockouts from drive to drive; the shadow's are not to be found by it later."""

  def get_bool(self, key: str) -> bool:
    return False

  def get(self, key: str) -> None:
    return None

  def put(self, key: str, value) -> None:
    pass


class ShadowDriverMonitoring:
  """What driver monitoring would do. Call step() with every update of a SubMaster that has INPUTS and SHADOW_INPUT."""

  def __init__(self, params: Params):
    from openpilot.selfdrive.monitoring.policy import DriverMonitoring
    self.params = params
    self.policy = DriverMonitoring(rhd_saved=params.get_bool("IsRhdDetected"), always_on=params.get_bool("AlwaysOnDM"), params=NoMemory())
    self.frame = 0
    self.failed = False

  def step(self, sm) -> messaging.capnp._DynamicStructBuilder | None:
    if self.failed or not sm.updated[SHADOW_INPUT]:
      return None
    try:
      if self.frame % (2 * PARAM_CHECK_FRAMES) == 0:
        self.policy.always_on = self.params.get_bool("AlwaysOnDM")
      self.frame += 1
      valid = all(sm.alive[s] and sm.valid[s] for s in (*INPUTS, SHADOW_INPUT))
      if valid:
        self.policy.run_step({**{s: sm[s] for s in INPUTS}, 'driverStateV2': sm[SHADOW_INPUT]})
      msg = messaging.new_message(SHADOW_OUTPUT, valid=valid)
      msg.whiskersShadowMonitoringState = self.policy.get_state_packet().driverMonitoringState
      return msg
    except Exception:  # it is only for the log, and the process it runs in is needed to drive
      cloudlog.exception("shadow driver monitoring failed, off for the rest of the drive")
      self.failed = True
      return None


class DriverStateOutput:
  """Where dmonitoringmodeld's output goes: to the driver monitoring that is on, to the camera preview, or only to the log."""

  def __init__(self, params: Params):
    self.params = params
    self.frame = 0
    self.shadow = False

  def route(self, packet: messaging.capnp._DynamicStructBuilder) -> tuple[str, messaging.capnp._DynamicStructBuilder]:
    if self.frame % PARAM_CHECK_FRAMES == 0:
      self.shadow = shadow_dm_enabled(self.params) and not self.params.get_bool("IsDriverViewEnabled")
    self.frame += 1
    if not self.shadow:
      return 'driverStateV2', packet
    msg = messaging.new_message(SHADOW_INPUT, valid=packet.valid)
    msg.logMonoTime = packet.logMonoTime
    msg.whiskersShadowDriverState = packet.driverStateV2
    return SHADOW_INPUT, msg


def neutral_dmonitoringd_thread(params: Params | None = None) -> None:
  params = params if params is not None else Params()
  shadow = ShadowDriverMonitoring(params) if shadow_dm_enabled(params) else None
  pm = messaging.PubMaster(['driverMonitoringState'] + ([SHADOW_OUTPUT] if shadow else []))
  sm = messaging.SubMaster(['driverStateV2', *INPUTS] + ([SHADOW_INPUT] if shadow else []))
  neutral = NeutralDriverMonitoring(params)
  rk = Ratekeeper(DM_RATE_HZ, print_delay_threshold=None)
  while True:
    sm.update(0)
    pm.send('driverMonitoringState', neutral.step(sm))
    if shadow is not None and (msg := shadow.step(sm)) is not None:
      pm.send(SHADOW_OUTPUT, msg)
    rk.keep_time()
