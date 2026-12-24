"""Says what roadinfod found on the way: roadwork and severe weather (WhiskersPilot).

Once for each, by its id: road closures and severe weather as soon as they are known, other roadwork within a mile or so. With a chime only for
the severe ones. It is shown until it has been on the screen long enough to be read, so one that another alert covered comes afterwards.
"""
from __future__ import annotations

import math

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = f"roadConditions/{ET.PERMANENT}"
ROADWORK_AHEAD = 2000.0  # meters, a mile and a bit
PANEL_AHEAD = 5000.0     # in the navigation panel, about 3 miles
SHOW_SECONDS = 6.0
STALE_SECONDS = 45.0     # roadinfod sends every 10 s
HERE = 100.0             # meters; closer than this it is "here"


def distance_text(meters: float, metric: bool) -> str:
  if metric:
    return f"{round(meters / 100) * 100:.0f} m" if meters < 950 else f"{meters / 1000:.{1 if meters < 9950 else 0}f} km"
  miles = meters / 1609.344
  return f"{max(round(meters * 3.28084 / 100), 1) * 100} ft" if miles < 0.2 else f"{miles:.{1 if miles < 9.95 else 0}f} mi"


def panel_note(state, alive: bool, metric: bool) -> str:
  """The line in the navigation panel: the first severe thing, or roadwork that is coming up."""
  if not alive:
    return ""
  for n in state.notices:
    if n.severe or 0 <= n.distance <= PANEL_AHEAD:
      title = n.title.partition(" on ")[0]
      return f"{title} in {distance_text(n.distance, metric)}" if n.distance >= HERE else title
  return ""


class RoadNotices:
  def __init__(self):
    self.notices: list[tuple[str, str, str, float, bool]] = []  # (id, kind, title, place on the odometer or nan, severe)
    self.odometer = 0.0
    self.age = math.inf
    self.told: set[str] = set()
    self.saying: str | None = None
    self.heard = 0.0

  def _track(self, sm, CS) -> None:
    self.odometer += max(CS.vEgo, 0.0) * DT_CTRL
    self.age += DT_CTRL
    if sm.updated['whiskersRoadConditions']:
      self.age = 0.0
      self.notices = [(n.id, str(n.kind), n.title, self.odometer + n.distance if n.distance >= 0 else math.nan, bool(n.severe))
                      for n in sm['whiskersRoadConditions'].notices if math.isfinite(n.distance) and n.id]
    if self.age > STALE_SECONDS or not sm.valid['whiskersRoadConditions']:
      self.notices = []

  def _due(self, notice) -> bool:
    _, _, _, at, severe = notice
    return severe or (not math.isnan(at) and at - self.odometer <= ROADWORK_AHEAD)

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    self._track(sm, CS)
    waiting = [n for n in self.notices if n[0] not in self.told and self._due(n)]
    # the one that is being said stays, unless it is gone
    notice = next((n for n in waiting if n[0] == self.saying), waiting[0] if waiting else None)
    if notice is None:
      self.saying, self.heard = None, 0.0
      return None
    identity, kind, title, at, severe = notice
    if identity != self.saying:
      self.saying, self.heard = identity, 0.0
    if shown == ALERT_TYPE:
      self.heard += DT_CTRL
      if self.heard >= SHOW_SECONDS:
        self.told.add(identity)
        self.saying, self.heard = None, 0.0
        return None

    name, _, road = title.partition(" on ")
    if math.isnan(at):
      detail = "On your route"
    elif at - self.odometer < HERE:
      detail = "Here"
    elif kind == "weather":  # the names are long: the distance goes below
      detail = f"In {distance_text(at - self.odometer, metric)} on your route"
    else:
      name = f"{name} in {distance_text(at - self.odometer, metric)}"
      detail = ""
    if road:
      detail = f"On {road}" if not detail else f"{detail}, on {road}"
    elif not detail:
      detail = "Weather on your route" if kind == "weather" else "On your route"
    # a chime once, at the start of what is heard
    sound = AudibleAlert.prompt if severe and self.heard < 0.5 else AudibleAlert.none
    alert = Alert(name, detail[:48], AlertStatus.normal, AlertSize.mid, Priority.LOWER, VisualAlert.none, sound, .2)
    alert.alert_type, alert.event_type = ALERT_TYPE, ET.PERMANENT
    return alert
