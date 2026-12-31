"""Formatting shared by the 3X navigation screens (WhiskersPilot). No raylib, so it is testable on its own."""
from __future__ import annotations

import datetime
import math
import unicodedata

METER_TO_FOOT = 3.28084
METER_TO_MILE = 1 / 1609.344
SAME_PLACE = 30.0  # meters; a turn this close to the maneuver is the maneuver
HOLD = 20.0        # seconds that a time has to be past its minute before the screen shows the next one

# what the UI fonts have glyphs for; anything else is transliterated or dropped instead of drawn as "?"
GLYPHS = {chr(c) for c in range(32, 127)} | set("–‑×°•çêüñ€£¥")


def display_text(text: str) -> str:
  out = []
  for char in text:
    if char in GLYPHS:
      out.append(char)
    else:
      out.extend(c for c in unicodedata.normalize('NFKD', char) if c in GLYPHS)
  return ''.join(out)


def format_distance(meters: float, metric: bool) -> str:
  meters = max(0.0, meters)
  if metric:
    return f"{round(meters / 10) * 10} m" if meters < 995 else f"{meters / 1000:.1f} km" if meters < 9950 else f"{meters / 1000:.0f} km"
  miles = meters * METER_TO_MILE
  if miles < 0.19:
    return f"{round(meters * METER_TO_FOOT / 50) * 50} ft"
  return f"{miles:.1f} mi" if miles < 9.95 else f"{miles:.0f} mi"


def format_duration(seconds: float) -> str:
  minutes = max(1, round(seconds / 60))
  return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def traffic_note(ni) -> str:
  """How much longer than usual the rest of the way takes, if it is worth a line."""
  delay = ni.timeRemaining - ni.timeRemainingTypical
  if ni.timeRemainingTypical <= 0.0 or delay < max(180.0, 0.1 * ni.timeRemainingTypical):
    return ""
  return f"Traffic: {format_duration(delay)} longer than usual"


def wall_time() -> datetime.datetime:
  return datetime.datetime.now()


def format_clock(at: datetime.datetime, metric: bool) -> str:
  return f"{at:%H:%M}" if metric else f"{at:%I:%M %p}".lstrip('0')


def format_arrival(seconds: float, metric: bool, now: datetime.datetime | None = None) -> str:
  return format_clock((now or wall_time()) + datetime.timedelta(seconds=max(0.0, seconds)), metric)


class SteadyMinute:
  """A time in whole minutes that stays on the screen until it is clearly another one. The time left comes once a second and the clock runs on in between,
  so near a full minute the arrival time went back and forth: 153 times in 127 recorded minutes with a route, up to 18 times in 30 s."""
  def __init__(self):
    self.minute: int | None = None

  def of(self, seconds: float) -> int:
    if self.minute is None or not -HOLD <= seconds - 60 * self.minute < 60 + HOLD:
      self.minute = math.floor(seconds / 60)
    return self.minute


class TimeLeft:
  """The arrival time and the time left for the driving screen, both without going back and forth."""
  def __init__(self):
    self._arrival, self._left = SteadyMinute(), SteadyMinute()

  def arrival(self, seconds: float, metric: bool) -> str:
    at = wall_time() + datetime.timedelta(seconds=max(0.0, seconds))
    return format_clock(datetime.datetime.fromtimestamp(60 * self._arrival.of(at.timestamp()), at.tzinfo), metric)

  def left(self, seconds: float) -> str:
    return format_duration(60 * self._left.of(max(0.0, seconds) + 30))  # to the nearest minute


def instruction_title(mtype: str, modifier: str, text: str) -> str:
  """The street or exit to take, or a plain description when the route has no name for it."""
  if text:
    return display_text(text)
  if mtype == 'arrive':
    return "Arrive at your destination"
  if mtype in ('roundabout', 'rotary', 'roundabout turn'):
    return "Take the roundabout"
  if modifier == 'uturn':
    return "Make a U-turn"
  if modifier in ('', 'straight'):
    return "Continue straight"
  side = 'left' if 'left' in modifier else 'right'
  return f"Keep {side}" if mtype in ('fork', 'merge', 'off ramp', 'on ramp') or 'slight' in modifier else f"Turn {side}"


def turn_note(state, state_alive: bool, maneuver_distance: float) -> str:
  """What to say next to the next maneuver when the car may not be able to make it, from whiskersNavState."""
  if state_alive and any(t.tight and t.start - SAME_PLACE < maneuver_distance < t.end + SAME_PLACE for t in state.turns):
    return "Tight turn: you steer"
  return ""


READY_FOR_ROUTE = "Ready to follow the route"


def steers(sm) -> bool:
  """Whether WhiskersPilot has the steering now, or has it again as soon as the car rolls. Not while the turn signal pauses it."""
  if not (sm.alive['selfdriveState'] and sm.alive['carControl'] and sm['selfdriveState'].active):
    return False
  return bool(sm['carControl'].latActive or (sm.alive['carState'] and sm['carState'].standstill))


def route_use_status(model, model_alive: bool, steering: bool) -> tuple[str, bool]:
  """(what WhiskersPilot is doing with the route, whether it is really steering by it), from whiskersModelState and steers()."""
  if not model_alive:
    return "Directions only: model not running", False
  if model.routeConditioned:
    return ("WhiskersPilot is following the route", True) if steering else (READY_FOR_ROUTE, False)
  if model.activeModel == 'knav':
    missing = "map" if not model.navMapValid else "directions"
    return f"Directions only: waiting for the {missing}", False
  if model.pendingModel == 'knav':
    return "Press Cancel once to follow the route", False
  if model.requestedMode == 'stock':
    return "Directions only: stock model selected", False
  if not model.knavAvailable:
    return f"Directions only: {display_text(model.knavError) or 'no route model'}", False
  return "Directions only", False
