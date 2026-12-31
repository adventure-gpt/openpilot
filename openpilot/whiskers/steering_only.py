"""What the screen and the speaker say while only the steering is on: Keep Steering After Braking (WhiskersPilot), brake_pause.py."""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

SOUND_SECONDS = 1.0


def _alert(name: str, text_1: str, text_2: str, sound=AudibleAlert.none) -> Alert:
  alert = Alert(text_1, text_2, AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none, sound, .2)
  alert.alert_type, alert.event_type = f"{name}/{ET.PERMANENT}", ET.PERMANENT
  return alert


BRAKING = ("Speed Control Off", "Steering comes back after braking")
STEERING = ("Steering Only", "Set or Resume for speed, Cancel for off")


class SteeringOnly:
  """Says what is on. The brake sounds like switching off, as always. The first time the steering comes back it sounds like switching on, so that nobody
  takes it for off. Braking again after that is quiet, and the text stays."""

  def __init__(self):
    self.alerts = {(text, sound): _alert(name + ("First" if sound != AudibleAlert.none else ""), *text, sound)
                   for name, text, first in (("brakePause", BRAKING, AudibleAlert.disengage), ("steeringOnly", STEERING, AudibleAlert.engage))
                   for sound in (first, AudibleAlert.none)}
    self._reset()

  def _reset(self) -> None:
    self._braking = self._steering = 0.0  # s

  def update(self, paused: bool, brake: bool) -> Alert | None:
    if not paused:
      self._reset()
      return None
    if brake:
      self._braking += DT_CTRL
      return self.alerts[BRAKING, AudibleAlert.disengage if self._braking < SOUND_SECONDS and not self._steering else AudibleAlert.none]
    self._steering += DT_CTRL
    return self.alerts[STEERING, AudibleAlert.engage if self._steering < SOUND_SECONDS else AudibleAlert.none]
