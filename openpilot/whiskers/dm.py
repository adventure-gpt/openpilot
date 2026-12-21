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
"""
from __future__ import annotations

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper

AlertLevel = log.DriverMonitoringState.AlertLevel
MonitoringPolicy = log.DriverMonitoringState.MonitoringPolicy

DM_RATE_HZ = 20.  # same as dmonitoringmodeld -> dmonitoringd upstream (cereal services: 20 Hz)
PARAM_CHECK_FRAMES = 20  # re-read params once a second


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


def neutral_dmonitoringd_thread(params: Params | None = None) -> None:
  params = params if params is not None else Params()
  pm = messaging.PubMaster(['driverMonitoringState'])
  sm = messaging.SubMaster(['driverStateV2', 'extrinsicsCalibration', 'carState', 'selfdriveState', 'modelV2'])
  neutral = NeutralDriverMonitoring(params)
  rk = Ratekeeper(DM_RATE_HZ, print_delay_threshold=None)
  while True:
    sm.update(0)
    pm.send('driverMonitoringState', neutral.step(sm))
    rk.keep_time()
