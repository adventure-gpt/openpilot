"""Says that there is no GPS, or that the map's process is gone (WhiskersPilot).

Without them there is no navigation and nothing from the map: no stop signs, speed limits or bends. On 2026-12-30 a drive of 45 minutes had no GPS from
its start, and only the navigation panel hinted at it. It only says something and changes nothing about the driving.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = "whiskersNoGps/warning"
MOVING = 2.2         # m/s
NEVER_YET = 45.0     # s of driving without a position since the start. In 24 recorded drives with GPS the first one always came before the car moved
LOST = 150.0         # s of driving after the last position: longer than a tunnel
MAP_GONE = 20.0      # s of driving without a word from the map's process, which sends every second, also without a map
SHOW_SECONDS = 6.0   # on the screen, once for each reason in a drive
SECOND = "No stop signs or limits from the map: brake yourself"
GPS, MAP = frozenset({"qcomgpsd", "ubloxd"}), frozenset({"mapinfod"})


def expected(sm, names: frozenset[str]) -> bool:
  """Whether one of these should be running, says manager. Also when it has crashed or hangs."""
  return any(p.shouldBeRunning for p in sm['managerState'].processes if p.name in names)


class NoGps:
  def __init__(self):
    self.fixed = False     # there was a position in this drive
    self.without = 0.0     # s of driving since the last one
    self.silent = 0.0      # s of driving since the map's process said something
    self.shown = {"No GPS": 0.0, "GPS Lost": 0.0, "The Map Stopped Working": 0.0}

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    moving = CS.vEgo > MOVING
    if any(sm.alive[s] and sm[s].hasFix for s in ('gpsLocation', 'gpsLocationExternal') if s in sm.data):
      self.fixed, self.without = True, 0.0
    elif moving:
      self.without += DT_CTRL
    if sm.alive['whiskersMapInfo']:
      self.silent = 0.0
    elif moving:
      self.silent += DT_CTRL

    # only where they belong: a replay, a simulation or a PC has no such process
    if self.without > (LOST if self.fixed else NEVER_YET) and expected(sm, GPS):
      reason = "GPS Lost" if self.fixed else "No GPS"
    elif self.silent > MAP_GONE and expected(sm, MAP):
      reason = "The Map Stopped Working"
    else:
      return None
    if shown == ALERT_TYPE:
      self.shown[reason] += DT_CTRL
    if self.shown[reason] >= SHOW_SECONDS or (not moving and shown != ALERT_TYPE):
      return None
    alert = Alert(reason, SECOND, AlertStatus.userPrompt, AlertSize.mid, Priority.LOWER, VisualAlert.none, AudibleAlert.prompt, .2)
    alert.alert_type = ALERT_TYPE
    return alert
