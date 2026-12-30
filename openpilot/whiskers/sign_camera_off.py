"""Says that the camera no longer looks for signs and lights (WhiskersPilot).

signsd stops for the rest of the drive when it would get in the driving model's way, or fails. On 2026-12-30 it did that 15 s into a drive of two hours, and
nothing told the driver, who counted on it. It only says something and changes nothing about the driving.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersSignCameraOff/warning"
SWITCHED_OFF = "Look for Signs and Lights is off"  # signsd's reason then, also when the setting was switched on during the drive: it counts from the next
MOVING = 2.2             # m/s
OFF_SECONDS = 1.0
SHOW_SECONDS = 6.0       # on the screen, once: the camera part doesn't come back in this drive


class SignCameraOff:
  def __init__(self):
    self.looked = False
    self.off = 0.0       # s
    self.shown = 0.0     # s

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    signs = sm['whiskersRoadSigns']  # valid says nothing here: it is also false when neither the camera nor the map has anything
    if sm.alive['whiskersRoadSigns']:
      self.looked = self.looked or signs.looking
      stopped = not signs.looking and signs.why not in ("", SWITCHED_OFF)
    else:
      stopped = self.looked  # signsd itself is gone
    self.off = self.off + DT_CTRL if stopped else 0.0
    if shown == ALERT_TYPE:
      self.shown += DT_CTRL
    if self.off < OFF_SECONDS or self.shown >= SHOW_SECONDS or (CS.vEgo <= MOVING and shown != ALERT_TYPE):
      return None
    alert = Alert("Camera Stopped Looking for Signs", "Brake yourself at stop signs and lights", AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER,
                  VisualAlert.none, AudibleAlert.prompt, .2)
    alert.alert_type = ALERT_TYPE
    return alert
