"""Says that the camera no longer looks for signs and lights (WhiskersPilot).

signsd stops when it would get in the driving model's way, or fails. On 2026-12-30 it did that 15 s into a drive of two hours, and nothing told the driver,
who counted on it. It only says something and changes nothing about the driving.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersSignCameraOff/warning"
SWITCHED_OFF = "Look for Signs and Lights is off"  # signsd's reason then, also when the setting was switched on during the drive: it counts from the next
NO_ROOM = "the route model needs the time"  # and this one while the route model drives
MOVING = 2.2             # m/s
OFF_SECONDS = 1.0
STARTS_WITHIN = 60.0     # s for signsd to say anything at all. It took 8 in the car
SHOW_SECONDS = 6.0       # on the screen, and again if the car was stopping for something that the camera saw, or...
LOOKED_SECONDS = 60.0    # ...if it had looked for so long since: a route was set, for which the route model needs the time


# what to do goes first, and in few words: beside the map a title of more than some 15 letters gets smaller, one of 35 smaller than the line below it
OFF = "Sign Camera Off", "Brake yourself at stop signs and lights"
OFF_FOR_THE_ROUTE = "Sign Camera Off", "The route model is on. Brake yourself at stop signs and lights"
LOST = {"signal": ("You Brake", "Light ahead, and the camera stopped looking"), "stopSign": ("You Brake", "Stop sign ahead, and the camera stopped looking")}


def notice(first: str, second: str) -> Alert:
  alert = Alert(first, second, AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER, VisualAlert.none, AudibleAlert.prompt, .2)
  alert.alert_type = ALERT_TYPE
  return alert


class SignCameraOff:
  def __init__(self):
    self.heard = False
    self.silent = 0.0    # s
    self.off = 0.0       # s
    self.shown = 0.0     # s
    self.looked = 0.0    # s
    self.ahead = ""      # what the car stops for because the camera sees it, while it looks
    self.lost = ""       # the same when it stopped looking

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    signs = sm['whiskersRoadSigns']  # valid says nothing here: it is also false when neither the camera nor the map has anything
    if sm.alive['whiskersRoadSigns']:
      self.heard = True
      stopped = not signs.looking and signs.why not in ("", SWITCHED_OFF)
      if signs.looking and sm.updated['whiskersRoadSigns']:
        ahead = [s for s in signs.stops if s.camera and str(s.action) == "stop" and s.distance > 0.0]
        self.ahead = str(min(ahead, key=lambda s: s.distance).kind) if ahead else ""
    else:
      self.silent += DT_CTRL
      stopped = self.heard or self.silent > STARTS_WITHIN  # signsd itself is gone, or never came
    if not stopped:
      self.off, self.lost = 0.0, ""
      self.looked = self.looked + DT_CTRL if signs.looking else 0.0
      if self.looked > LOOKED_SECONDS:
        self.shown = 0.0
    else:
      if self.off == 0.0 and self.ahead and engaged:  # the car lets go of the brakes in some seconds: say it at once, and each time
        self.lost, self.shown = self.ahead, 0.0
      self.ahead, self.looked = "", 0.0
      self.off += DT_CTRL
    if shown == ALERT_TYPE:
      self.shown += DT_CTRL
    if (self.off < OFF_SECONDS and not self.lost) or self.shown >= SHOW_SECONDS or (CS.vEgo <= MOVING and shown != ALERT_TYPE):
      return None
    return notice(*(LOST.get(self.lost, LOST["stopSign"]) if self.lost else OFF_FOR_THE_ROUTE if signs.why == NO_ROOM else OFF))
