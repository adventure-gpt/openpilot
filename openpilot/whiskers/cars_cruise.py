"""Says that the car's own cruise control has the speed, not WhiskersPilot (WhiskersPilot).

With "WhiskersPilot Longitudinal Control" off the car still steers, holds the set speed and follows the car ahead, so it feels the same. But nothing stops
it for a light or a stop sign, or slows it for a bend. On 2026-12-31 the setting was off after a test in the parked car, and nothing on the screen said so.
It only says something and changes nothing about the driving.
"""
from __future__ import annotations

import openpilot.cereal.messaging as messaging
from opendbc.car.structs import car
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersCarsCruise/warning"
SHOW_SECONDS = 8.0  # on the screen, in all, from the first time in a drive that it steers


class CarsCruise:
  def __init__(self):
    self.cars_own = False
    self.shown = 0.0

  def read_settings(self, params) -> None:
    """What this drive began with: a setting that is changed on the way counts from the next one on"""
    raw = params.get("CarParams")
    if raw:
      CP = messaging.log_from_bytes(raw, car.CarParams)
      self.cars_own = CP.alphaLongitudinalAvailable and not CP.openpilotLongitudinalControl  # else the car never lets WhiskersPilot have the speed

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if shown == ALERT_TYPE:
      self.shown += DT_CTRL
    if not self.cars_own or not engaged or self.shown >= SHOW_SECONDS:
      return None
    alert = Alert("The Car's Own Cruise Control Is On", "No stops for lights or signs: brake yourself", AlertStatus.userPrompt, AlertSize.mid,
                  Priority.LOWER, VisualAlert.none, AudibleAlert.prompt, .2)
    alert.alert_type = ALERT_TYPE
    return alert
