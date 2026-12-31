"""Says that WhiskersPilot has taken over the rest of a turn that the driver began (WhiskersPilot): WhiskersFinishTurn, see signal_pause.py.

Nobody asked for the steering in that moment, the hand has only left the wheel. So it is heard, whatever is chosen for the chimes, and it only says
something: signal_pause.py decides.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers.chime_style import ALWAYS

SHOW_SECONDS = 2.0
SOUND_SECONDS = 1.0


def _alert(name: str, sound) -> Alert:
  alert = Alert("Finishing Your Turn", "Hold the wheel to steer yourself", AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none, sound, .2)
  alert.alert_type = f"{ALWAYS}{name}/warning"
  return alert


class TurnTaken:
  def __init__(self):
    self.heard, self.silent = _alert("First", AudibleAlert.engage), _alert("", AudibleAlert.none)
    self.steered = self.was_engaged = False
    self.left = 0.0  # s to show it

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    steers, on = sm['carControl'].latActive, sm['carControl'].enabled
    signal = CS.leftBlinker != CS.rightBlinker
    finishes = sm.alive['whiskersLaneChange'] and sm.valid['whiskersLaneChange'] and sm['whiskersLaneChange'].turnFinish
    if steers and not self.steered and self.was_engaged and signal and finishes:
      self.left = SHOW_SECONDS
    self.steered, self.was_engaged = steers, on
    if not steers or CS.steeringPressed:
      self.left = 0.0
    if self.left <= 0.0:
      return None
    self.left -= DT_CTRL
    return self.heard if self.left > SHOW_SECONDS - SOUND_SECONDS else self.silent
