"""Tells the driver early about a turn on the route that the car may not be able to steer, and at the turn if it isn't turning (WhiskersPilot).

navd says which turns those are, see selfdrive/navigation/tight_turns.py. This class, in selfdrived, only decides when to say so. It returns an
alert for the screen and the speaker; nothing about the driving depends on it.

* Only while WhiskersPilot is steering. Whoever drives by hand doesn't need to be told to steer.
* One chime for each turn, when it is announced. Turns that follow each other closely share one.
* The text stays until the turn is done, but not while the car stands, nor once the driver steers. After the chime there is always time to read it.
* No chime while the driver has the wheel in hand. If they still have it at the turn, they are taking it.
* Any other alert goes first, see PRIORITY. A chime that was drowned out by one comes after it. Right after engaging only the text is there.
* With "Try Tight Turns" on, the car may well turn, so the text asks to be ready instead.

YourTurn is the other half: at the corner, with nothing of the turn in the driving model's path, it says so. On 2026-12-29 the car drove straight on at such a
place, and nothing told the driver before they braked.
"""
from __future__ import annotations

import math

from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.selfdrived.events import ET, Alert, AlertSize, AlertStatus, AudibleAlert, Priority, VisualAlert
from openpilot.whiskers import features
from openpilot.whiskers.route_turn import PLANNED, TRY_PARAM, NextTurn, planned_share, signal_side

ALERT_TYPE = f"tightTurn/{ET.WARNING}"
PRIORITY = Priority.LOWER  # below "Take Control", collision warnings, lane changes and everything else for the moment

LEAD_SECONDS = 10.0        # how early a turn is announced...
LEAD_DISTANCE = (180.0, 400.0)  # ...and at least and at most how many meters before it; the first is 600 feet
CHIME_SECONDS = 0.3        # shown for this long, the announcement has been heard: soundd plays a chime to its end
READ_SECONDS = 3.0         # the text stays this long after the chime. On drive 23 it was gone 0.3 s after it, three times: he had touched the wheel before
ENGAGE_SECONDS = 1.0       # after engaging, so that this chime doesn't cut that one off
SAME_WARNING = 50.0        # meters after a turn in which another one is still part of the same announcement. Covers the GPS error too
HANDS_ON_SECONDS = 3.0     # after the driver last steered
STILL_STEERING = 0.5       # s. The same for the chime, short: whoever lets go before the turn has to hear it at once
STALE_SECONDS = 3.0        # navd sends once a second. Without news for longer, nothing is known about the road ahead
HERE = 15.0                # meters; closer than this a distance says nothing

NOT_TURNING = f"notTurning/{ET.WARNING}"
PRESS_GAS = f"gasToTurn/{ET.WARNING}"
LATE_SECONDS = 2.5         # before the turn, the model should have begun to plan it...
LATE_DISTANCE = 12.0       # ...or this many meters before it
SURE_SECONDS = 0.3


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
    self.to_read = 0.0           # s
    self.engaged_for = 0.0       # s
    self.tries = False

  def read_settings(self, params: Params) -> None:
    self.tries = features.on(params, TRY_PARAM)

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
    self.engaged_for = self.engaged_for + DT_CTRL if engaged else 0.0
    self.to_read = max(self.to_read - DT_CTRL, 0.0)
    lead = min(max(CS.vEgo * LEAD_SECONDS, LEAD_DISTANCE[0]), LEAD_DISTANCE[1])
    # a turn stays the one to talk about when the GPS moves it a little further away, or the car slows down for it
    saying = self.saying
    reach = max(self.odometer + lead, self.warned_to, -math.inf if saying is None else saying + SAME_WARNING)
    ahead = [(start, end) for start, end in self.turns if end > self.odometer and start < reach]
    if not ahead or not engaged:
      self.heard, self.saying, self.to_read = 0.0, None, 0.0
      return None
    # nor does the GPS interrupt an announcement by bringing back the turn before it
    start, end = ahead[0] if saying is None else min(ahead, key=lambda turn: abs(turn[0] - saying))
    chime = start > self.warned_to
    if chime and self.since_steered < STILL_STEERING and start - self.odometer <= HERE:
      chime, self.warned_to = False, end + SAME_WARNING
    if chime:
      if self.since_steered < STILL_STEERING:
        return None
      self.saying = start
      chime = self.engaged_for >= ENGAGE_SECONDS
      self.heard += DT_CTRL if chime and shown == ALERT_TYPE else 0.0
      if self.heard >= CHIME_SECONDS:
        self.warned_to, self.heard, self.saying, self.to_read = end + SAME_WARNING, 0.0, None, READ_SECONDS
    else:
      self.heard, self.saying = 0.0, None
      self.warned_to = max(self.warned_to, end + SAME_WARNING)
      if CS.standstill or (self.since_steered < HANDS_ON_SECONDS and self.to_read <= 0.0):
        return None
    distance = start - self.odometer
    alert = Alert("Be Ready to Steer" if self.tries else "You Steer",
                  f"Tight Turn in {distance_text(distance, metric)}" if distance > HERE else "Tight Turn", AlertStatus.userPrompt, AlertSize.mid,
                  PRIORITY, VisualAlert.none, AudibleAlert.prompt if chime else AudibleAlert.none, .2)
    alert.alert_type, alert.event_type = ALERT_TYPE, ET.WARNING
    return alert


def press_gas(side: int) -> Alert:
  """In two lines: in one it was small print beside the navigation, just when the driver looks for traffic."""
  alert = Alert(f"Press the Gas to Turn {'Left' if side < 0 else 'Right'}", "Once the way is clear", AlertStatus.normal, AlertSize.small, PRIORITY,
                VisualAlert.none, AudibleAlert.none, .2)
  alert.alert_type, alert.event_type = PRESS_GAS, ET.WARNING
  return alert


class YourTurn:
  """The car is at a turn of the route and is about to drive straight on."""

  def __init__(self):
    self.next = NextTurn(DT_CTRL)
    self.missing = 0.0   # s
    self.saying = self.chimed = False

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    turn = self.next.update(sm, CS.vEgo)
    if turn is None or turn.start > max(LATE_SECONDS * CS.vEgo, LATE_DISTANCE) or turn.end < 0.0:
      self.missing, self.saying, self.chimed = 0.0, False, False
      return None
    signal = signal_side(CS)
    if engaged and sm.valid['whiskersLaneChange'] and sm['whiskersLaneChange'].turnWaits:
      self.missing, self.saying = 0.0, False
      return press_gas(turn.side)
    planned = max(planned_share(sm['modelV2'], turn), 0.0) > PLANNED or turn.side * sm['modelV2'].action.desiredCurvature > 0.02
    if not engaged or CS.steeringPressed or CS.standstill or planned or not sm.valid['modelV2'] or signal == -turn.side or turn.start < -HERE:
      self.missing, self.saying = 0.0, False
      return None
    self.missing += DT_CTRL
    self.saying = self.saying or self.missing >= SURE_SECONDS
    if not self.saying:
      return None
    # without the driver's signal they may well want to go straight on, so nothing is heard
    chime = signal == turn.side and not self.chimed
    self.chimed = self.chimed or (chime and shown == NOT_TURNING)
    alert = Alert("You Turn", "Not Turning by Itself", AlertStatus.userPrompt, AlertSize.mid, PRIORITY, VisualAlert.none,
                  AudibleAlert.prompt if chime else AudibleAlert.none, .2)
    alert.alert_type, alert.event_type = NOT_TURNING, ET.WARNING
    return alert
