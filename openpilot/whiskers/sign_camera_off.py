"""Says that the camera no longer looks for signs and lights (WhiskersPilot).

signsd stops when it would get in the driving model's way, or fails. On 2026-12-30 it did that 15 s into a drive of two hours, and nothing told the driver,
who counted on it. It only says something and changes nothing about the driving.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersSignCameraOff/warning"
SWITCHED_OFF = "Look for Signs and Lights is off"  # signsd's reason then, also when the setting was switched on during the drive: it counts from the next
MOVING = 2.2             # m/s
OFF_SECONDS = 1.0
STARTS_WITHIN = 60.0     # s for signsd to say anything at all. It took 8 in the car
SHOW_SECONDS = 6.0       # on the screen, once in a drive. It may look again after a pause, but then nobody has to count on it


class SignCameraOff:
  def __init__(self):
    self.heard = False
    self.silent = 0.0    # s
    self.off = 0.0       # s
    self.shown = 0.0     # s

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    signs = sm['whiskersRoadSigns']  # valid says nothing here: it is also false when neither the camera nor the map has anything
    if sm.alive['whiskersRoadSigns']:
      self.heard = True
      stopped = not signs.looking and signs.why not in ("", SWITCHED_OFF)
    else:
      self.silent += DT_CTRL
      stopped = self.heard or self.silent > STARTS_WITHIN  # signsd itself is gone, or never came
    self.off = self.off + DT_CTRL if stopped else 0.0
    if shown == ALERT_TYPE:
      self.shown += DT_CTRL
    if self.off < OFF_SECONDS or self.shown >= SHOW_SECONDS or (CS.vEgo <= MOVING and shown != ALERT_TYPE):
      return None
    alert = Alert("Camera Stopped Looking for Signs", "Brake yourself at stop signs and lights", AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER,
                  VisualAlert.none, AudibleAlert.prompt, .2)
    alert.alert_type = ALERT_TYPE
    return alert
