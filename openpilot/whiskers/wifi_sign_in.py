"""Says that the Wi-Fi wants a sign-in first, as in a restaurant, and what is used until then (WhiskersPilot).

networkd finds out and uses cellular meanwhile. Only a sign-in page is worth a message: a Wi-Fi without any answer is mostly one that the car just leaves.
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.system.networkd import SIGN_IN, WIFI_INTERNET

ALERT_TYPE = "whiskersWifiSignIn/warning"
SHOW_SECONDS = 6.0  # on the screen, once in a drive


class WifiSignIn:
  def __init__(self):
    self.state = ""
    self.shown = 0.0

  def read_settings(self, params: Params) -> None:
    """In selfdrived's params thread, ten times a second: a file in memory."""
    try:
      self.state = WIFI_INTERNET.read_text()
    except (OSError, ValueError):  # not there on a PC, or before networkd has started
      self.state = ""

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    kind, _, other = self.state.partition(" ")
    if kind != SIGN_IN or self.shown >= SHOW_SECONDS:
      return None
    if shown == ALERT_TYPE:
      self.shown += DT_CTRL
    alert = Alert("Wi-Fi Needs a Sign-In", "Using cellular until then" if other else "No internet until then", AlertStatus.normal, AlertSize.mid,
                  Priority.LOWER, VisualAlert.none, AudibleAlert.none, .2)
    alert.alert_type = ALERT_TYPE
    return alert
