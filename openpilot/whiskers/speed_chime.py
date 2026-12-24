"""One chime when the car has been well over the speed limit for a few seconds (WhiskersPilot).

The limit is the one the car's own navigation shows (whiskersCarState), else the map's (whiskersMapInfo), and only while it is fresh. One chime for
each limit: again only after the speed has been below it, or when the limit changes. It never changes the speed.
"""
from __future__ import annotations

import math

from openpilot.common.constants import CV
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers import features

ALERT_TYPE = f"speedChime/{ET.PERMANENT}"

OVER_SECONDS = 5.0         # over the limit plus the margin for this long
BELOW_SECONDS = 2.0        # this long below it again...
BELOW_BY = 1.0             # ...by this much, m/s, and the next time over is a new one
SHOW_SECONDS = 2.0
STALE_SECONDS = 3.0        # the car sends at 10 Hz and the map at 1 Hz
SAME_LIMIT = 1.0           # m/s
MAX_LIMIT = 45.0           # m/s, about 100 mph. Anything above is not a speed limit


class SpeedChime:
  def __init__(self):
    self.margin = 0.0                  # m/s, 0: off
    self.ages = {'whiskersCarState': math.inf, 'whiskersMapInfo': math.inf}
    self.over = self.below = 0.0
    self.chimed: list[float] = []      # limits that had their chime since the speed was last below
    self.showing: float | None = None
    self.limit = 0.0

  def read_settings(self, params) -> None:
    """From selfdrived's params thread, see notices.py."""
    self.margin = float(features.value(params, "WhiskersSpeedChime")) * CV.MPH_TO_MS

  def _limit(self, sm) -> float:
    for name in self.ages:
      self.ages[name] = 0.0 if sm.updated[name] else self.ages[name] + DT_CTRL
    for name, field in (('whiskersCarState', 'dashSpeedLimit'), ('whiskersMapInfo', 'speedLimit')):
      if self.ages[name] <= STALE_SECONDS and sm.valid[name]:
        limit = getattr(sm[name], field)
        if 0 < limit <= MAX_LIMIT:
          return limit
    return 0.0

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    limit = self._limit(sm)
    if not self.margin or not limit:
      self.over, self.below, self.showing = 0.0, 0.0, None
      return None
    threshold = limit + self.margin
    self.below = self.below + DT_CTRL if CS.vEgo < threshold - BELOW_BY else 0.0
    if self.below >= BELOW_SECONDS:
      self.chimed = []
    # a moment under the limit is not the end of it, and a limit that has just changed starts over
    if abs(limit - self.limit) >= SAME_LIMIT:
      self.limit, self.over = limit, 0.0
    self.over = self.over + DT_CTRL if CS.vEgo > threshold else 0.0
    if self.over >= OVER_SECONDS and not any(abs(limit - other) < SAME_LIMIT for other in self.chimed):
      self.chimed.append(limit)
      self.showing = 0.0
    if self.showing is None or self.showing >= SHOW_SECONDS:
      self.showing = None
      return None
    self.showing += DT_CTRL
    text = f"Limit {round(limit * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH))} {'km/h' if metric else 'mph'}"
    alert = Alert("Over the Speed Limit", text, AlertStatus.normal, AlertSize.mid, Priority.LOWER, VisualAlert.none, AudibleAlert.preAlert, .2)
    alert.alert_type, alert.event_type = ALERT_TYPE, ET.PERMANENT
    return alert
