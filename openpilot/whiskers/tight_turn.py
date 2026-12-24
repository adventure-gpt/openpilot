"""Tells the driver early about a turn on the route that the car may not be able to steer (WhiskersPilot).

navd says which turns those are, see selfdrive/navigation/tight_turns.py. This class, in selfdrived, only decides when to say so. It returns an
alert for the screen and the speaker; nothing about the driving depends on it.

* Only while WhiskersPilot is steering. Whoever drives by hand doesn't need to be told to steer.
* One chime for each turn, when it is announced. Turns that follow each other closely share one.
* The text stays until the turn is done, but not while the car stands, nor once the driver steers.
* Any other alert goes first, see PRIORITY. A chime that was drowned out by one comes after it.
"""
from __future__ import annotations

import math

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert

ALERT_TYPE = f"tightTurn/{ET.WARNING}"
PRIORITY = Priority.LOWER  # below "Take Control", collision warnings, lane changes and everything else for the moment

LEAD_SECONDS = 10.0        # how early a turn is announced...
LEAD_DISTANCE = (180.0, 400.0)  # ...and at least and at most how many meters before it; the first is 600 feet
CHIME_SECONDS = 1.0        # shown for this long, the announcement has been heard
SAME_WARNING = 50.0        # meters after a turn in which another one is still part of the same announcement. Covers the GPS error too
HANDS_ON_SECONDS = 3.0     # after the driver last steered
STALE_SECONDS = 3.0        # navd sends once a second. Without news for longer, nothing is known about the road ahead
HERE = 15.0                # meters; closer than this a distance says nothing


def distance_text(meters: float, metric: bool) -> str:
  if metric:
    return f"{max(round(meters / 20), 1) * 20} m"  # the maneuver next to it is shown to 10 m
  return f"{max(round(meters * 3.28084 / 100), 1) * 100} ft"


class TightTurnWarning:
  def __init__(self):
    self.turns: list[tuple[float, float]] = []  # (start, end) on the odometer
    self.odometer = 0.0
    self.age = math.inf          # seconds since navd's last message
    self.since_steered = math.inf
    self.warned_to = -math.inf   # on the odometer: turns that start before this have been announced
    self.saying: float | None = None  # on the odometer, the start of the turn that is being announced
    self.heard = 0.0             # seconds that the announcement under way was on the screen

  def _track(self, sm, CS) -> None:
    self.odometer += max(CS.vEgo, 0.0) * DT_CTRL
    self.since_steered = 0.0 if CS.steeringPressed else self.since_steered + DT_CTRL
    self.age += DT_CTRL
    if sm.updated['whiskersNavState']:
      self.age = 0.0
      self.turns = [(self.odometer + turn.start, self.odometer + turn.end) for turn in sm['whiskersNavState'].turns
                    if turn.tight and math.isfinite(turn.start) and math.isfinite(turn.end)]
    if self.age > STALE_SECONDS or not sm.valid['whiskersNavState']:
      self.turns = []

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    """The alert to show now, if any, given the type of the one that is on the screen."""
    self._track(sm, CS)
    lead = min(max(CS.vEgo * LEAD_SECONDS, LEAD_DISTANCE[0]), LEAD_DISTANCE[1])
    # a turn stays the one to talk about when the GPS moves it a little further away, or the car slows down for it
    saying = self.saying
    reach = max(self.odometer + lead, self.warned_to, -math.inf if saying is None else saying + SAME_WARNING)
    ahead = [(start, end) for start, end in self.turns if end > self.odometer and start < reach]
    if not ahead or not engaged:
      self.heard, self.saying = 0.0, None
      return None
    # nor does the GPS interrupt an announcement by bringing back the turn before it
    start, end = ahead[0] if saying is None else min(ahead, key=lambda turn: abs(turn[0] - saying))
    chime = start > self.warned_to
    if chime:
      self.saying = start
      self.heard = self.heard + DT_CTRL if shown == ALERT_TYPE else 0.0
      if self.heard >= CHIME_SECONDS:
        self.warned_to, self.heard, self.saying = end + SAME_WARNING, 0.0, None
    else:
      self.heard, self.saying = 0.0, None
      self.warned_to = max(self.warned_to, end + SAME_WARNING)
      if CS.standstill or self.since_steered < HANDS_ON_SECONDS:
        return None
    distance = start - self.odometer
    alert = Alert("You Steer", f"Tight Turn in {distance_text(distance, metric)}" if distance > HERE else "Tight Turn", AlertStatus.userPrompt, AlertSize.mid,
                  PRIORITY, VisualAlert.none, AudibleAlert.prompt if chime else AudibleAlert.none, .2)
    alert.alert_type, alert.event_type = ALERT_TYPE, ET.WARNING
    return alert
