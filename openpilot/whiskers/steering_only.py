"""Says that only the steering is on after a brake press, with "steer while braking" (WhiskersPilot, whiskerspilot-panda-options)."""
from __future__ import annotations

from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers.panda_options import BrakePause


class SteeringOnly:
  def __init__(self, CP=None):
    if CP is None:
      stored = Params().get("CarParams")
      CP = messaging.log_from_bytes(stored, car.CarParams) if stored else None
    self.pause = BrakePause(CP) if CP is not None else None

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if self.pause is None or not self.pause.update(CS, engaged):
      return None
    return Alert("Steering Only", "Press Set or Resume for speed control", AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none,
                 AudibleAlert.none, .2)
