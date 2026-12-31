"""Says once that the trip from before a stop goes on (WhiskersPilot): Continue Your Trip After a Stop, navigation/unfinished_trip.py.

Nobody asked for that route in this drive, and with one the car also uses the driving model for routes and gets ready for its turns. So the driver hears of
it, and how to end it. Not where it leads to: what is on the screen gets into the logs, and the map shows it anyway.
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.navigation.unfinished_trip import GOES_ON
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers import features

ALERT_TYPE = "whiskersTripGoesOn/warning"
SHOW_SECONDS = 8.0  # on the screen, once in a drive


class TripGoesOn:
  def __init__(self):
    self.goes_on = self.button = False
    self.shown = 0.0

  def read_settings(self, params: Params) -> None:
    """In selfdrived's params thread, ten times a second"""
    if self.shown < SHOW_SECONDS:
      self.goes_on, self.button = params.get_bool(GOES_ON), features.on(params, "WhiskersCancelButtonRoute")

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    if not self.goes_on or self.shown >= SHOW_SECONDS:
      return None
    if shown == ALERT_TYPE:
      self.shown += DT_CTRL
    alert = Alert("Continuing Your Trip", "Hold Cancel for 5 seconds to end it" if self.button else "End Route in Settings ends it", AlertStatus.normal,
                  AlertSize.mid, Priority.LOWER, VisualAlert.none, AudibleAlert.none, .2)
    alert.alert_type = ALERT_TYPE
    return alert
