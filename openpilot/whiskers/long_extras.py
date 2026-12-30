"""What controlsd adds for Smoother Stops and Real Distance on the Dash (WhiskersPilot).

Both need radarState, which controlsd only subscribes to when one of them is on. With both off nothing here runs and the messages controlsd and card
send are the same as before. A part that fails is left out for the rest of the drive.
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import dash_distance, driving_mode, features
from openpilot.whiskers.smooth_stops import SmoothStops, lead_is_close


class LongExtras:
  def __init__(self, CP, params: Params):
    ours = CP.brand == "hyundai" and CP.openpilotLongitudinalControl
    self.smooth = SmoothStops() if ours and features.on(params, "WhiskersSmoothStops") else None
    self.modes = driving_mode.Modes.create(CP, params)
    self.dash = ours and features.on(params, "WhiskersDashDistance")

  @property
  def services(self) -> list[str]:
    return ["radarState"] if self.smooth is not None or self.dash else []

  @property
  def rolls_in(self) -> bool:
    """The car is to stop, but isn't told to hold yet: its own brakes would grab"""
    return self.smooth is not None and self.smooth.rolls_in

  def accel(self, sm, CS, wanted: float, active: bool, stopping: bool = False) -> float:
    """active: openpilot controls the speed now. stopping: it is to stop"""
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
                                self.modes.pulling_off(sm['selfdriveState'].personality).jerk, stopping)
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
