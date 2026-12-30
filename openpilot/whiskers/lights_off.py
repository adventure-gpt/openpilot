"""Says that the headlights are off while driving in the dark (WhiskersPilot).

On 2026-12-29 the car was driven in the dark with its lights off and nobody noticed, because the screen in the car and the instruments are lit all the same.
The switch, the lamps and the car's own light sensor are in whiskersCarState. The sensor alone also says "dark" in the rain by day, so the road camera has to
agree. It only says something and changes nothing about the car: the lights can't be switched on from here.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersLightsOff/warning"
MOVING = 2.2             # m/s
DARK_LIGHT = 8.0         # of 100, as selfdrive/ui/whiskers/night.py reads the camera's exposure
DARK_SECONDS = 3.0
SHOW_SECONDS = 6.0       # on the screen
AGAIN_AFTER = 120.0      # s, while they are still off
GIVE_UP_SECONDS = 30.0   # if other alerts cover it this long, it waits for the next time


class LightsOff:
  def __init__(self):
    self.dark = 0.0                      # s it has been true
    self.wait = 0.0                      # s until it may be said again
    self.showing: float | None = None    # s on the screen so far
    self.due = 0.0

  @staticmethod
  def reason(sm, v_ego: float) -> str:
    """What to say, if anything. Whatever isn't known says nothing."""
    if v_ego <= MOVING or not all(sm.alive[s] and sm.valid[s] for s in ('whiskersCarState', 'wideRoadCameraState')):
      return ""
    car = sm['whiskersCarState']
    light = max(100.0 - sm['wideRoadCameraState'].exposureValPercent, 0.0)
    if car.headlights != 'off' or not car.darkOutside or not light < DARK_LIGHT:
      return ""
    return "Only Parking Lights Are On" if car.lightSwitch == 'parking' else "Headlights Are Off"

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    text = self.reason(sm, CS.vEgo)
    self.dark = self.dark + DT_CTRL if text else 0.0
    self.wait = max(self.wait - DT_CTRL, 0.0)
    if self.showing is None and self.dark >= DARK_SECONDS and self.wait <= 0:
      self.showing, self.due = 0.0, 0.0
    if self.showing is None:
      return None
    self.due += DT_CTRL
    if shown == ALERT_TYPE:
      self.showing += DT_CTRL
    if not text or self.showing >= SHOW_SECONDS or self.due >= GIVE_UP_SECONDS:
      self.showing, self.wait = None, AGAIN_AFTER
      return None
    alert = Alert(text, "", AlertStatus.userPrompt, AlertSize.small, Priority.LOWER, VisualAlert.none, AudibleAlert.prompt, .2)
    alert.alert_type = ALERT_TYPE
    return alert
