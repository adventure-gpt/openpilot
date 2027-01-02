"""What controlsd adds for Smoother Stops, Real Distance on the Dash and Steady Speed on Hills (WhiskersPilot).

The first two need radarState, which controlsd only subscribes to when one of them is on. With all of them off nothing here runs and the messages
controlsd and card send are the same as before. A part that fails is left out for the rest of the drive.
"""
from __future__ import annotations

import numpy as np

from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers import dash_distance, driving_mode, features
from openpilot.whiskers.hill_speed import AHEAD, HillSpeed
from openpilot.whiskers.smooth_stops import LEAD_GOES, SmoothStops, lead_is_close


class LongExtras:
  def __init__(self, CP, params: Params):
    ours = CP.brand == "hyundai" and CP.openpilotLongitudinalControl
    self.smooth = SmoothStops(limo=features.on(params, "WhiskersLimoStop")) if ours and features.on(params, "WhiskersSmoothStops") else None
    self.modes = driving_mode.Modes.create(CP, params)
    self.hills = HillSpeed(DT_CTRL) if ours and features.on(params, "WhiskersHillSpeed") else None
    self.climb: float | None = None  # rad that the road's pitch will have changed by in AHEAD s, as the driving model sees it
    self.dash = ours and features.on(params, "WhiskersDashDistance")

  @property
  def services(self) -> list[str]:
    return ["radarState"] if self.smooth is not None or self.dash else []

  @property
  def limo(self) -> bool:
    return self.smooth is not None and self.smooth.limo

  def stop_state(self, state):
    """What the car is told. Not yet to stop and hold while it still rolls, or its own brakes grab, and steadily once it stands"""
    if self.smooth is None or not self.smooth.halting or state not in (LongCtrlState.pid, LongCtrlState.stopping):
      return state
    return LongCtrlState.pid if self.smooth.rolls_in else LongCtrlState.stopping

  def accel(self, sm, CS, wanted: float, active: bool, stopping: bool = False, pitch: float = 0.0) -> float:
    """active: openpilot controls the speed now. stopping: it is to stop. pitch: rad, uphill is positive"""
    wanted = self._smooth(sm, CS, wanted, active, stopping, pitch)
    if self.hills is None:
      return wanted
    try:
      return self.hills.update(CS.vEgo, wanted, active and not stopping, pitch, self._climb(sm))
    except Exception:
      cloudlog.exception("steady speed on hills failed, and is off for this drive")
      self.hills = None
      return wanted

  def _climb(self, sm) -> float | None:
    if not (sm.alive['modelV2'] and sm.valid['modelV2']):
      self.climb = None
    elif sm.updated['modelV2']:
      pitches = sm['modelV2'].orientation.y
      self.climb = float(np.interp(AHEAD, ModelConstants.T_IDXS, pitches)) if len(pitches) == len(ModelConstants.T_IDXS) else None
    return self.climb

  def _smooth(self, sm, CS, wanted: float, active: bool, stopping: bool, pitch: float) -> float:
    if self.smooth is None:
      return wanted
    try:
      if not active:
        self.smooth.reset()
        return wanted
      known = sm.alive['radarState'] and sm.valid['radarState'] and sm.alive['longitudinalPlan']
      lead = sm['radarState'].leadOne
      close = not known or (lead.present and lead_is_close(lead.dRel, -lead.vRel))
      plan = sm['longitudinalPlan']
      return self.smooth.update(CS.vEgo, wanted, plan.aTarget, plan.fcw, close,
                                self.modes.pulling_off(sm['selfdriveState'].personality).jerk, stopping,
                                lead.present and lead.vLead > LEAD_GOES, pitch, CS.aEgo)
    except Exception:
      cloudlog.exception("smooth stops failed, and are off for this drive")
      self.smooth = None
      return wanted

  def hud(self, sm, hud) -> None:
    if not self.dash:
      return
    try:
      if sm.alive['radarState'] and sm.valid['radarState']:
        dash_distance.fill(hud, sm['radarState'])
    except Exception:
      cloudlog.exception("the dash distance failed, and is off for this drive")
      self.dash = False
