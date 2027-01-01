"""Says that the power steering doesn't steer by angle for a while, or not in this drive any more (WhiskersPilot). Without it tight turns need the driver.

spas_steering.py decides it: whiskersCarState.angleSteering. A pause is a quiet text. Off for the drive comes with a chime, and if the steering isn't on then,
it waits until it is. After that the driving screen goes on showing it: overlays/angle_steering.py. too_tight.py still speaks before a turn that is too tight
for torque. It only says something and changes nothing about the driving.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersAngleOff/warning"
PAUSE_TYPE = "whiskersAnglePaused/warning"
PAUSE_SECONDS = 4.0
PAUSE_FROM = 3.0         # s: a shorter pause is over before anybody has read it. The driving screen shows it all the same, and why
OFF_SECONDS = 6.0        # on the screen
STARTS_WITHIN = 13.0     # s: a pause that wasn't shown by then isn't news any more

WHY = {
  "offFault": "Power steering fault: angle steering is off for this drive",
  "offDropouts": "Angle steering kept dropping out: off for this drive",
  "offRefused": "The power steering refuses angles: off for this drive",
  "offError": "Angle steering failed: off for this drive",
}


def off_alert(why: str) -> Alert:
  alert = Alert("Steer Tight Turns", WHY[why], AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER, VisualAlert.none, AudibleAlert.prompt, .2)
  alert.alert_type = ALERT_TYPE
  return alert


def pause_alert() -> Alert:
  """How long it takes nobody knows: after the wait it also depends on the road. So no time is promised"""
  alert = Alert("Steer Tight Turns for Now", "Angle steering keeps trying", AlertStatus.normal, AlertSize.small, Priority.LOWER,
                VisualAlert.none, AudibleAlert.none, .2)
  alert.alert_type = PAUSE_TYPE
  return alert


class AngleOff:
  def __init__(self):
    self.was = "unknown"
    self.pause = pause_alert()
    self.since_pause = 0.0   # s
    self.pause_shown = self.off_shown = 0.0  # s

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    car = sm['whiskersCarState']
    if not sm.alive['whiskersCarState']:
      return None
    now = str(car.angleSteering)
    if now == "waits" and self.was != "waits":
      self.since_pause = self.pause_shown = 0.0
    self.was = now
    self.since_pause += DT_CTRL
    if now in WHY:
      self.off_shown += DT_CTRL * (shown == ALERT_TYPE)
      return off_alert(now) if engaged and self.off_shown < OFF_SECONDS else None
    self.pause_shown += DT_CTRL * (shown == PAUSE_TYPE)
    if now != "waits" or not engaged or self.pause_shown >= PAUSE_SECONDS or not PAUSE_FROM <= self.since_pause <= STARTS_WITHIN:
      return None
    return self.pause
