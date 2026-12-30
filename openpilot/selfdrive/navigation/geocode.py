"""Destination search for the 3X screen and the phone page (WhiskersPilot).

NavGeocoder = auto | mapbox | photon | nominatim. "auto" uses Mapbox when a token is set, then Photon
(photon.komoot.io) and Nominatim, both OpenStreetMap based, account-free, fair-use services.
A "latitude, longitude" query is parsed locally and never leaves the device. Businesses, sights and towns come from the map on the device
(places.py) as well as from the services, closest first, and a service that is slow to answer isn't waited for when the device knows. Without a
connection, or when no service finds anything, addresses come from the device too (offline_search.py). An address is checked against what was
asked for (address.py): a service that answers with something else close by is not the last one asked.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import asdict, dataclass

import numpy as np
import requests

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import address, offline_search, places as device_places
from openpilot.selfdrive.navigation.providers import USER_AGENT, mapbox_token, param_str, why
from openpilot.selfdrive.navigation.route import local_meters
from openpilot.whiskers import features

TIMEOUT = 8
MAX_RESULTS = 8
SEARCH_TIME = 12.0  # s: after this, what was found so far is the answer
PATIENCE = 3.5      # s for the services, when the device itself has found what was asked for
LONGEST = 16.0      # s for them when it hasn't: with a weak signal each one takes its whole time
AROUND = 80.0       # km: further than that, the services may know a closer one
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
  note: str = ''  # set on a result that isn't what was asked for
  # what the service says the place is, to check it against the query
  house: str = ''
  street: str = ''
  town: str = ''
  state: str = ''  # see address.state_code
  postcode: str = ''
  kinds: str = ''  # what sort of business a service says it is, '' if none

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
    raise GeocodeError(why(e)) from None  # the exception text can contain a token
  except ValueError:
    raise GeocodeError("invalid response") from None


def _join(*values) -> str:
  return ' '.join(str(v) for v in values if v)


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
    context = p.get('context') or {}
    part = {key: value for key, value in context.items() if isinstance(value, dict)}
    house = part.get('address', {}).get('address_number') or ''
    street = part.get('address', {}).get('street_name') or part.get('street', {}).get('name') or ''
    town = _join(*(part.get(key, {}).get('name') for key in ('place', 'locality', 'neighborhood', 'district')))
    region = part.get('region', {})
    state = address.state_code(region.get('region_code') or region.get('name') or '', part.get('country', {}).get('country_code') or '')
    places.append(Place(p.get('name') or query, details or '', latitude, longitude, house=house, street=street,
                        town=town or p.get('place_formatted') or '', state=state, postcode=part.get('postcode', {}).get('name') or '',
                        kinds=' '.join(p.get('poi_category_ids') or [])))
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
    town = _join(*(p.get(key) for key in ('city', 'district', 'locality', 'county')))
    places.append(Place(name, ', '.join(x for x in parts if x and x != name), latitude, longitude, house=p.get('housenumber') or '',
                        street=p.get('street') or (p.get('name') if p.get('type') == 'street' else '') or '', town=town,
                        state=address.state_code(p.get('state'), p.get('countrycode')), postcode=p.get('postcode') or ''))
  return places


def search_nominatim(query: str, near) -> list[Place]:
  params = {'q': query, 'format': 'jsonv2', 'limit': MAX_RESULTS, 'addressdetails': 1}
  if near is not None:  # a preference, not a bound
    params['viewbox'] = f"{near[1] - 1},{near[0] + 1},{near[1] + 1},{near[0] - 1}"
  places = []
  for r in _get('https://nominatim.openstreetmap.org/search', params):
    display = r.get('display_name') or query
    a = r.get('address') or {}
    name = r.get('name') or display.split(',')[0]
    line = _join(a.get('house_number'), a.get('road'))
    if not r.get('name') and line and display.startswith(f"{a.get('house_number')}, "):  # a bare address: not just "3"
      name, display = line, line + display.removeprefix(f"{a.get('house_number')}, {a.get('road')}")
    town = _join(*(a.get(key) for key in ('city', 'town', 'village', 'hamlet', 'municipality', 'suburb', 'neighbourhood', 'county')))
    places.append(Place(name, display.removeprefix(name).lstrip(', '), float(r['lat']), float(r['lon']), house=a.get('house_number') or '',
                        street=a.get('road') or '', town=town, state=address.state_code(a.get('ISO3166-2-lvl4') or a.get('state'), a.get('country_code')),
                        postcode=a.get('postcode') or ''))
  return places


def _providers(near, params: Params) -> list:
  choice = (param_str(params, "NavGeocoder") or "auto").lower()
  token = mapbox_token(params)
  providers = []
  if token and choice in ("auto", "mapbox"):
    providers.append(("mapbox", lambda query: search_mapbox(query, near, token)))
  if choice in ("auto", "photon"):
    providers.append(("photon", lambda query: search_photon(query, near)))
  if choice in ("auto", "nominatim"):
    providers.append(("nominatim", lambda query: search_nominatim(query, near)))
  if not providers:
    raise GeocodeError(f"{choice}: no access token")
  return providers


def _ask(query: str, providers: list) -> list[tuple[address.Fit, Place]]:
  """Ask one service after another until one has what was asked for; then return everything found, best first.

  Without a house number or a state there is nothing to check, and the first service that knows the name answers."""
  asked = address.parse(query)
  queries = [asked.canonical if asked.specific else query]
  if asked.specific and address.plain(query).split() != address.plain(asked.canonical).split():
    queries.append(query)  # as typed, in case the services read that better
  found: list[tuple[address.Fit, Place]] = []
  errors: dict[str, str] = {}
  start = time.monotonic()
  for text in queries:
    for name, provider in providers:
      try:
        places = [p for p in provider(text) if valid_coordinates(p.latitude, p.longitude)]
      except GeocodeError as e:
        errors[name] = f"{e} from {name.title()}"
        continue
      except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        cloudlog.exception(f"geocode: malformed {name} response")
        errors[name] = f"malformed response from {name.title()}"
        continue
      if not asked.specific and places:
        return [(address.Fit(True, 0.0), p) for p in places]
      found += [(address.fit(asked, p.name, p.house, p.street, p.town, p.state, p.postcode), p) for p in places]
      if any(f.exact for f, _ in found) or (found and time.monotonic() - start > SEARCH_TIME):
        break
    else:
      continue
    break
  if not found and len(errors) == len(providers):
    raise GeocodeError('; '.join(errors.values()))
  return sorted(found, key=lambda x: (not x[0].exact, -x[0].score))  # stable: the services' own order breaks ties


def _offline(query: str, near, params: Params) -> list[Place]:
  """WhiskersPilot: the addresses in the map on this device, if the setting is on. Never in the way of the online search."""
  try:
    if not features.on(params, "WhiskersOfflineSearch"):
      return []
    found = offline_search.search(query, near)
  except Exception:
    cloudlog.exception("offline search failed")
    return []
  return [Place(f.name, f.details, f.latitude, f.longitude, note=f"Closest match: {f.note}" if f.note else '') for f in found]


def _with_roads(query: str, near, params: Params, places: list[Place]) -> list[Place]:
  """WhiskersPilot: nobody knows the house. If a road by that name is near, offer it first, unless one of the places is on it already."""
  if near is None or not address.parse(query).number or (places and not places[0].note):
    return places
  try:
    if not features.on(params, "WhiskersOfflineSearch"):
      return places
    roads = offline_search.roads_near(query, near)
  except Exception:
    cloudlog.exception("offline search for a road failed")
    return places

  def on_it(place: Place, road: offline_search.Found) -> bool:
    away = np.linalg.norm(local_meters((place.longitude, place.latitude), (road.longitude, road.latitude)))
    return bool(away < 3000.0 and set(address.words(road.name)) <= set(address.words(place.name)))
  roads = [road for road in roads if not any(on_it(place, road) for place in places)]
  return ([Place(road.name, road.details, road.latitude, road.longitude, note=f"Closest match: {road.note}") for road in roads] + places)[:MAX_RESULTS]


def _on_device(query: str, near, params: Params) -> list[device_places.Found]:
  """WhiskersPilot: businesses, sights and towns in the map on this device, if the setting is on."""
  try:
    return device_places.search(query, near) if features.on(params, "WhiskersOfflineSearch") else []
  except Exception:
    cloudlog.exception("search for a place on the device failed")
    return []


def _as_place(found: device_places.Found) -> Place:
  return Place(found.name, found.details, found.latitude, found.longitude, note=f"Closest match: nothing here has \"{found.missing}\"" if found.missing else '')


def _merge(query: str, near, online: list[Place], own: list[device_places.Found]) -> list[Place]:
  """What is what was asked for first, the closest first among those, whoever knows it. Then the services' other answers in their order."""
  wanted = device_places.understand(query)

  def answers(p: Place) -> bool:
    if wanted.kind:
      return bool(p.kinds)
    there = address.words(f"{p.name} {p.town} {p.details}")
    return all(any(offline_search.alike(w, t) for t in there) for w in wanted.words) and any(
      offline_search.alike(w, t) for w in wanted.words for t in address.words(p.name))

  def rank(p: Place) -> float:
    away = device_places.kilometers(near, (p.latitude, p.longitude)) if near is not None else 0.0
    own = set(address.words(p.name)) - address.FILLER
    asked = set(wanted.words)
    exact, whole, part = bool(wanted.kind) or own <= asked, not wanted.kind and own == asked, not wanted.kind and own < asked
    begins = tuple(address.words(p.name)[:len(wanted.words)]) == wanted.words
    return device_places.order(device_places.Found(p.name, '', p.latitude, p.longitude, away, exact, begins=begins, whole=whole, part=part))

  good = [(rank(p), p) for p in online if answers(p)]
  for found in own:
    known = next((i for i, (_, p) in enumerate(good) if device_places.same_name(found.name, p.name) and device_places.kilometers(
      (p.latitude, p.longitude), (found.latitude, found.longitude)) < (5.0 if found.town and not p.kinds else device_places.SAME_PLACE)), None)
    if known is None:
      good.append((device_places.order(found), _as_place(found)))
    else:  # the services' entry is the newer one and has the street, but doesn't say that it is a town
      good[known] = min(good[known][0], device_places.order(found)), good[known][1]
  if near is not None:  # without a position the services' order is the better one
    good.sort(key=lambda x: x[0])
  first = [p for _, p in good]
  return (first + [p for p in online if not any(p is q for q in first)])[:MAX_RESULTS]


def _online(query: str, near, params: Params, own: list[device_places.Found], by_house: bool) -> list[tuple[address.Fit, Place]]:
  """_ask(), but no longer than makes sense: a weak signal must not keep back what the device knows. Raises GeocodeError."""
  providers = _providers(near, params)
  answer: list = []
  done = threading.Event()

  def ask():
    try:
      answer.append(_ask(query, providers))
    except GeocodeError as e:
      answer.append(e)
    except Exception as e:
      cloudlog.exception("geocode failed")
      answer.append(GeocodeError(type(e).__name__))
    done.set()

  threading.Thread(target=ask, daemon=True).start()
  known = any(not f.missing and (f.away is None or f.away < AROUND) for f in own)
  if not done.wait(PATIENCE):
    if not known and by_house:
      known = any(not p.note for p in _offline(query, near, params))
    if known or not done.wait(LONGEST - PATIENCE):
      raise GeocodeError("the connection is too slow")
  if isinstance(answer[0], GeocodeError):
    raise answer[0]
  return answer[0]


def search(query: str, near: tuple[float, float] | None = None, params: Params | None = None) -> list[Place]:
  """Places matching a query, biased to near = (latitude, longitude). Raises GeocodeError if every provider fails.

  If nothing is what was asked for, the first result carries a note saying how it differs."""
  query = query.strip()
  if not query:
    return []
  if (place := parse_coordinates(query)) is not None:
    places = [place]
  else:
    params = params if params is not None else Params()
    query = device_places.clean(query)
    by_house = bool(address.parse(query).number)
    own = _on_device(query, near, params)
    if by_house and any(f.missing for f in own):
      own = []  # an address, not the name of a business with a number in it
    try:
      ranked = _online(query, near, params, own, by_house)
    except GeocodeError:
      ranked, places = [], [_as_place(f) for f in own[:MAX_RESULTS]]
      if not places or places[0].note:
        places = _offline(query, near, params) or places
      places = _with_roads(query, near, params, places)  # no connection: what the map on the device knows
      if not places:
        raise
    else:
      places = []
      for _, p in ranked:
        if len(places) >= MAX_RESULTS:
          break
        # two services (or two spellings) know the same place: list it once
        if not any(abs(p.latitude - q.latitude) < 3e-4 and abs(p.longitude - q.longitude) < 3e-4 and
                   address.words(p.name) == address.words(q.name) for q in places):
          places.append(p)
      if ranked and not ranked[0][0].exact:
        places[0].note = ranked[0][0].note
      house_found = by_house and bool(ranked) and ranked[0][0].exact
      if own and not house_found and not (own[0].missing and places):  # what the device knows only in part is for when nobody knows more
        places = _merge(query, near, places, own)
      if not places:
        places = _offline(query, near, params)
      places = _with_roads(query, near, params, places)
  if near is not None:
    for p in places:
      p.distance = float(np.linalg.norm(local_meters((p.longitude, p.latitude), (near[1], near[0]))))
  return places
