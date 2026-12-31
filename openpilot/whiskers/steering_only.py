"""What the screen and the speaker say while only the steering is on: Keep Steering After Braking (WhiskersPilot), brake_pause.py.

The car steers then, so it feels as if it drives by itself, but nothing brakes until Set or Resume: not for a car ahead, a sign or a light. When braking
is needed, this says so loudly and goes on until the driver's foot is on the brake or the reason is gone. It only tells the driver, it never brakes.

* A car ahead: by the distance and speeds that the radar or the camera gives, for one that stands or slows as well.
* A stop, a light, a turn: when the driving model would brake. It looks at the road also while the driver has the pedals, the planner starts over at every
  step then. A light that the model doesn't see isn't told here.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers.brake_pause import BY_HAND

SOUND_SECONDS = 1.0


LEAST_SPEED = 2.0      # m/s, slower than that the car nearly stands
CLOSING = 0.5          # m/s, less is the noise of the measurement
ROOM = 3.0             # m to the car ahead that should be left...
REACTION = 1.0         # ...s until the driver brakes
CAR_NEEDS = 1.0        # m/s^2 of braking from then on. Letting the car roll gives about 0.3
MODEL_WANTS = -1.0     # m/s^2
ON_PURPOSE = 2.5       # times as much for the car ahead while the driver is on the gas, and then not for the model
CONFIRM = {"car": 0.3, "stop": 0.5}  # s
HOLD = 1.0             # s that it goes on after the reason is gone, so that it doesn't flicker


def _alert(name: str, text_1: str, text_2: str, sound=AudibleAlert.none, loud=False) -> Alert:
  look = (AlertStatus.userPrompt, AlertSize.mid, Priority.MID) if loud else (AlertStatus.normal, AlertSize.small, Priority.LOWER)
  alert = Alert(text_1, text_2, *look, VisualAlert.none, sound, .2)
  alert.alert_type, alert.event_type = f"{name}/{ET.PERMANENT}", ET.PERMANENT
  return alert


BRAKING = ("Speed Control Off", "Steering comes back after braking")
STEERING = ("Steering Only", "Set or Resume for speed, Cancel for off")
NOT_BRAKING = {"car": _alert("notBrakingCar", "Not Braking for the Car Ahead", "Press the brake", AudibleAlert.promptRepeat, loud=True),
               "stop": _alert("notBrakingStop", "Not Braking", "Slow down yourself", AudibleAlert.promptRepeat, loud=True)}


def braking_needed(lead, v_ego: float) -> float:
  """m/s^2 to stay ROOM behind the car ahead, if the driver begins after REACTION"""
  closing = -lead.vRel
  if not lead.present or closing < CLOSING:
    return 0.0
  own = min(max(-lead.aLeadK, 0.0), 4.0) if lead.vLead > 1.0 else 0.0  # what the car ahead brakes with has to be matched on top
  return closing ** 2 / (2 * max(lead.dRel - ROOM - REACTION * closing, 0.3)) + own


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
    self._needed = dict.fromkeys(NOT_BRAKING, 0.0)  # s
    self._warns: str | None = None
    self._over = 0.0

  def _not_braking(self, CS, sm) -> Alert | None:
    moving, wants = CS.vEgo > LEAST_SPEED, sm['modelV2'].action
    now = {"car": moving and braking_needed(sm['radarState'].leadOne, CS.vEgo) > CAR_NEEDS * (ON_PURPOSE if CS.gasPressed else 1.0),
           "stop": moving and not CS.gasPressed and (wants.shouldStop or wants.desiredAcceleration < MODEL_WANTS)}
    for reason, needed in now.items():
      self._needed[reason] = self._needed[reason] + DT_CTRL if needed else 0.0
    reason = next((r for r in now if self._needed[r] >= CONFIRM[r]), None)
    self._over = 0.0 if reason is not None else self._over + DT_CTRL
    if reason is not None:
      self._warns = reason
    elif self._over > HOLD or not moving:
      self._warns = None
    return NOT_BRAKING[self._warns] if self._warns is not None else None

  def update(self, paused: bool, CS, sm) -> Alert | None:
    if not paused:
      self._reset()
      return None
    if CS.brakePressed:
      self._needed, self._warns = dict.fromkeys(NOT_BRAKING, 0.0), None
      self._braking += DT_CTRL
      return self.alerts[BRAKING, AudibleAlert.disengage if self._braking < SOUND_SECONDS and not self._steering else AudibleAlert.none]
    if CS.steeringPressed and abs(CS.steeringAngleDeg) > BY_HAND and not self._steering:
      # They turn by themselves as they let go of the brake, and half a second of that ends the steering. On 2026-12-31 (0x35, 2:12) it chimed on and off
      # within 0.1 s at a stop sign
      return self._not_braking(CS, sm) or self.alerts[BRAKING, AudibleAlert.none]
    self._steering += DT_CTRL
    if (warning := self._not_braking(CS, sm)) is not None:
      return warning
    return self.alerts[STEERING, AudibleAlert.engage if self._steering < SOUND_SECONDS else AudibleAlert.none]
