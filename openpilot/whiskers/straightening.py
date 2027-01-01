"""Says on the screen that the parked car turns its wheel by itself (WhiskersPilot). What does it is straighten_wheel.py, in card."""
from __future__ import annotations

from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert


class Straightening:
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    name = 'whiskersCarState'
    if not (sm.alive[name] and sm.valid[name] and sm[name].wheelStraightens):
      return None
    alert = Alert("Straightening Wheel", "", AlertStatus.normal, AlertSize.small, Priority.LOWER, VisualAlert.none, AudibleAlert.none, .2)
    alert.alert_type = "whiskersStraightening/warning"
    return alert
