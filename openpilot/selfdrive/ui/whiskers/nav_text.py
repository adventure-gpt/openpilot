"""Formatting shared by the 3X navigation screens (WhiskersPilot). No raylib, so it is testable on its own."""
from __future__ import annotations

import datetime
import unicodedata

METER_TO_FOOT = 3.28084
METER_TO_MILE = 1 / 1609.344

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


def format_arrival(seconds: float, metric: bool, now: datetime.datetime | None = None) -> str:
  arrival = (now or datetime.datetime.now()) + datetime.timedelta(seconds=max(0.0, seconds))
  return f"{arrival:%H:%M}" if metric else f"{arrival:%I:%M %p}".lstrip('0')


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


def route_use_status(model, model_alive: bool) -> tuple[str, bool]:
  """(what openpilot is doing with the route, whether it is actually using it), from whiskersModelState."""
  if not model_alive:
    return "Directions only: driving model not running", False
  if model.routeConditioned:
    return "openpilot is following the route", True
  if model.activeModel == 'knav':
    missing = "map" if not model.navMapValid else "directions"
    return f"Directions only: route model is waiting for the {missing}", False
  if model.pendingModel == 'knav':
    return "Disengage once to start following the route", False
  if model.requestedMode == 'stock':
    return "Directions only: stock driving model selected", False
  if not model.knavAvailable:
    return f"Directions only: route model {display_text(model.knavError) or 'unavailable'}", False
  return "Directions only", False
