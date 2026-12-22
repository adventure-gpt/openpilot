"""Destination search for the 3X screen and the phone page (WhiskersPilot).

NavGeocoder = auto | mapbox | photon | nominatim. "auto" uses Mapbox when a token is set, then Photon
(photon.komoot.io) and Nominatim, both OpenStreetMap based, account-free, fair-use services.
A "latitude, longitude" query is parsed locally and never leaves the device.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

import numpy as np
import requests

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.providers import USER_AGENT, mapbox_token, param_str
from openpilot.selfdrive.navigation.route import local_meters

TIMEOUT = 8
MAX_RESULTS = 8
COORDINATES = re.compile(r'\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*')


class GeocodeError(Exception):
  pass


@dataclass
class Place:
  name: str
  details: str
  latitude: float
  longitude: float
  distance: float | None = None  # meters from the search position, straight line

  def to_dict(self) -> dict:
    return asdict(self)


def valid_coordinates(latitude, longitude) -> bool:
  try:
    latitude, longitude = float(latitude), float(longitude)
  except (TypeError, ValueError):
    return False
  return bool(np.isfinite(latitude) and np.isfinite(longitude) and abs(latitude) <= 90 and abs(longitude) <= 180)


def parse_coordinates(query: str) -> Place | None:
  match = COORDINATES.fullmatch(query)
  if match is None or not valid_coordinates(match[1], match[2]):
    return None
  latitude, longitude = float(match[1]), float(match[2])
  return Place(f"{latitude:.5f}, {longitude:.5f}", "Coordinates", latitude, longitude)


def _get(url: str, params: dict):
  try:
    response = requests.get(url, params=params, timeout=TIMEOUT, headers={'User-Agent': USER_AGENT})
    if response.status_code != 200:
      raise GeocodeError(f"HTTP {response.status_code}")
    return response.json()
  except requests.RequestException as e:
    raise GeocodeError(type(e).__name__) from None  # the exception text can contain a token
  except ValueError:
    raise GeocodeError("invalid response") from None


def search_mapbox(query: str, near, token: str) -> list[Place]:
  """Mapbox's Search Box: addresses and businesses. Its older geocoder (v5) knows no businesses."""
  params = {'q': query, 'access_token': token, 'limit': MAX_RESULTS}
  if near is not None:
    params['proximity'] = f"{near[1]},{near[0]}"
  places = []
  for f in _get("https://api.mapbox.com/search/searchbox/v1/forward", params).get('features', []):
    p = f['properties']
    longitude, latitude = f['geometry']['coordinates'][:2]
    # an address is named by its own street line; for a business the street is what tells two of them apart
    details = p.get('place_formatted') if p.get('feature_type') == 'address' else p.get('full_address') or p.get('place_formatted')
    places.append(Place(p.get('name') or query, details or '', latitude, longitude))
  return places


def check_mapbox_token(token: str) -> str | None:
  """Why Mapbox wouldn't accept this token, or None if it does."""
  if not token.startswith('pk.'):
    return "a Mapbox public token starts with pk."
  try:
    code = requests.get("https://api.mapbox.com/tokens/v2", params={'access_token': token}, timeout=TIMEOUT).json().get('code')
  except (requests.RequestException, ValueError, AttributeError) as e:  # never the exception's text: it has the token in it
    return f"Mapbox can't be reached ({type(e).__name__})"
  return None if code == 'TokenValid' else f"Mapbox says {code}"


def search_photon(query: str, near) -> list[Place]:
  params = {'q': query, 'limit': MAX_RESULTS}
  if near is not None:
    params.update(lat=near[0], lon=near[1])
  places = []
  for f in _get('https://photon.komoot.io/api/', params).get('features', []):
    p = f.get('properties', {})
    longitude, latitude = f['geometry']['coordinates'][:2]
    street = ' '.join(x for x in (p.get('housenumber'), p.get('street')) if x)
    name = p.get('name') or street or query
    parts = [street if street != name else '', p.get('city') or p.get('county') or '', p.get('state') or '']
    places.append(Place(name, ', '.join(x for x in parts if x and x != name), latitude, longitude))
  return places


def search_nominatim(query: str, near) -> list[Place]:
  params = {'q': query, 'format': 'jsonv2', 'limit': MAX_RESULTS}
  if near is not None:  # a preference, not a bound
    params['viewbox'] = f"{near[1] - 1},{near[0] + 1},{near[1] + 1},{near[0] - 1}"
  places = []
  for r in _get('https://nominatim.openstreetmap.org/search', params):
    display = r.get('display_name') or query
    name = r.get('name') or display.split(',')[0]
    places.append(Place(name, display.removeprefix(name).lstrip(', '), float(r['lat']), float(r['lon'])))
  return places


def search(query: str, near: tuple[float, float] | None = None, params: Params | None = None) -> list[Place]:
  """Places matching a query, biased to near = (latitude, longitude). Raises GeocodeError if every provider fails."""
  query = query.strip()
  if not query:
    return []
  if (place := parse_coordinates(query)) is not None:
    places = [place]
  else:
    params = params if params is not None else Params()
    choice = (param_str(params, "NavGeocoder") or "auto").lower()
    token = mapbox_token(params)
    providers = []
    if token and choice in ("auto", "mapbox"):
      providers.append(("mapbox", lambda: search_mapbox(query, near, token)))
    if choice in ("auto", "photon"):
      providers.append(("photon", lambda: search_photon(query, near)))
    if choice in ("auto", "nominatim"):
      providers.append(("nominatim", lambda: search_nominatim(query, near)))
    if not providers:
      raise GeocodeError(f"{choice}: no access token")
    errors, places = [], []
    for name, provider in providers:
      try:
        places = provider()
      except GeocodeError as e:
        errors.append(f"{name}: {e}")
      except (KeyError, TypeError, ValueError, IndexError):
        cloudlog.exception(f"geocode: malformed {name} response")
        errors.append(f"{name}: malformed response")
      if places:
        break
    if not places and len(errors) == len(providers):
      raise GeocodeError('; '.join(errors))
  places = [p for p in places if valid_coordinates(p.latitude, p.longitude)]
  if near is not None:
    for p in places:
      p.distance = float(np.linalg.norm(local_meters((p.longitude, p.latitude), (near[1], near[0]))))
  return places
