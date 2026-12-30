"""Setting, clearing and remembering destinations (WhiskersPilot).

One implementation for every entry point (3X screen, phone page); comma connect keeps writing NavDestination
through athena as upstream does. NavDestination stays upstream's {latitude, longitude}, plus optional
place_name/place_details that navd ignores.
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.selfdrive.navigation import unfinished_trip
from openpilot.selfdrive.navigation.geocode import valid_coordinates

MAX_RECENTS = 20
FAVORITE_SLOTS = ('home', 'work')
MAX_TEXT = 200


def make_place(latitude, longitude, name: str = '', details: str = '') -> dict:
  if not valid_coordinates(latitude, longitude):
    raise ValueError("invalid coordinates")
  return {'latitude': float(latitude), 'longitude': float(longitude),
          'place_name': str(name or '')[:MAX_TEXT], 'place_details': str(details or '')[:MAX_TEXT]}


def same_place(a: dict, b: dict) -> bool:
  return abs(a['latitude'] - b['latitude']) < 1e-4 and abs(a['longitude'] - b['longitude']) < 1e-4  # ~10 m


def label(place: dict | None) -> str:
  if not place:
    return ''
  return place.get('place_name') or f"{place['latitude']:.5f}, {place['longitude']:.5f}"


def current(params: Params) -> dict | None:
  return params.get("NavDestination")


def set_destination(params: Params, place: dict) -> None:
  place = make_place(place['latitude'], place['longitude'], place.get('place_name', ''), place.get('place_details', ''))
  params.put("NavDestination", place, block=True)
  params.put("NavRecents", ([place] + [r for r in _stored_recents(params) if not same_place(r, place)])[:MAX_RECENTS], block=True)


def clear_destination(params: Params) -> None:
  params.remove("NavDestination")
  unfinished_trip.forget(params)


def _stored_recents(params: Params) -> list[dict]:
  value = params.get("NavRecents")
  return value if isinstance(value, list) else []


def recents(params: Params) -> list[dict]:
  """Where one has been and, with usual routes on, the named places one often drives to.

  Behind the next calendar appointment while there is one (it is never saved in the list)."""
  from openpilot.whiskers import appointments, features
  stored = _stored_recents(params)
  if features.on(params, "WhiskersUsualRoutes"):
    from openpilot.selfdrive.navigation import usual_routes
    learned = [make_place(p['latitude'], p['longitude'], p['name']) for p in usual_routes.named_places()]
    stored = (stored + [p for p in learned if not any(same_place(r, p) for r in stored)])[:MAX_RECENTS]
  if (upcoming := appointments.suggestion(params)) is None:
    return stored
  place = make_place(upcoming['latitude'], upcoming['longitude'], upcoming['place_name'], upcoming['place_details'])
  return [place] + [r for r in stored if not same_place(r, place)]


def favorites(params: Params) -> dict[str, dict]:
  value = params.get("NavFavorites")
  return {k: v for k, v in value.items() if k in FAVORITE_SLOTS} if isinstance(value, dict) else {}


def set_favorite(params: Params, slot: str, place: dict | None) -> None:
  if slot not in FAVORITE_SLOTS:
    raise ValueError(f"unknown favorite {slot!r}")
  saved = favorites(params)
  if place is None:
    saved.pop(slot, None)
  else:
    saved[slot] = make_place(place['latitude'], place['longitude'], place.get('place_name', ''), place.get('place_details', ''))
  params.put("NavFavorites", saved, block=True)


def last_position(params: Params) -> tuple[float, float] | None:
  """(latitude, longitude) navd last saw, for biasing searches while parked."""
  value = params.get("NavLastPosition")
  if not isinstance(value, dict) or not valid_coordinates(value.get('latitude'), value.get('longitude')):
    return None
  return value['latitude'], value['longitude']
