"""Routing providers for navd (WhiskersPilot).

Every provider returns the first leg's steps in the Mapbox Directions v5 step format navd already consumes
(distance, duration, geometry.coordinates, maneuver, bannerInstructions), so the route engine is provider-agnostic.

* mapbox:   Mapbox Directions (driving-traffic). Needs a token: the MapboxToken param or $MAPBOX_TOKEN.
* valhalla: any Valhalla server in OSRM-compatible output with banner instructions. Default: the public FOSSGIS
            instance (valhalla1.openstreetmap.de, OpenStreetMap data, fair use, no account). Self-hostable.
* offline:  Valhalla on this device, with a map of the region: no connection, and nobody is told. See offline_router.py.

NavRoutingProvider = auto | mapbox | valhalla | offline. "auto" and "mapbox" try mapbox (if a token is set), then one's own Valhalla server
(NavValhallaUrl), then the router on this device (if it is installed), then the public server: live traffic with a connection, and a route
without a token, when Mapbox or one's own server fails, and without a connection. "valhalla" asks only the server of NavValhallaUrl and this
device. "offline" asks nobody but this device. Upstream's provider, comma's Mapbox proxy, is not used: see policy.comma_servers_allowed().
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

from openpilot.common.params import Params

USER_AGENT = "WhiskersPilot/0.1 (openpilot fork; github.com/adventure-gpt/openpilot)"
TIMEOUT = (4, 10)  # seconds to connect, and to answer. Several providers may have to fail one after another
DEFAULT_VALHALLA = "https://valhalla1.openstreetmap.de"


def why(error: requests.RequestException) -> str:
  """For the screen. Never the exception's text, which can contain a token."""
  return "no answer" if isinstance(error, (requests.ConnectionError, requests.Timeout)) else type(error).__name__


class RoutingError(Exception):
  pass


@dataclass
class RouteRequest:
  origin: tuple[float, float]       # (longitude, latitude)
  destination: tuple[float, float]  # (longitude, latitude)
  bearing: float | None = None      # degrees clockwise from north
  language: str | None = None
  # WhiskersPilot: (longitude, latitude, heading) to pass through, for a usual or a chosen way, and whether other ways are wanted too
  via: tuple[tuple[float, float, float], ...] = ()
  alternatives: bool = False


def _check_routes(data) -> list[list[dict]]:
  """The first leg's steps of each route. Via points don't start a new leg."""
  routes = [_check_steps(data['routes'][0]['legs'][0]['steps'])]
  for route in data['routes'][1:3]:
    try:
      routes.append(_check_steps(route['legs'][0]['steps']))
    except (RoutingError, KeyError, IndexError, TypeError):
      continue  # an unusable alternative is just not offered
  return routes


def _check_steps(steps) -> list[dict]:
  if not isinstance(steps, list) or not steps:
    raise RoutingError("route has no steps")
  for step in steps:
    if 'distance' not in step or 'duration' not in step or 'geometry' not in step:
      raise RoutingError("malformed route step")
    coords = step['geometry'].get('coordinates') if isinstance(step['geometry'], dict) else None
    if not coords:
      raise RoutingError("route step without geojson geometry")
    step.setdefault('bannerInstructions', [])
  return steps


class RoutingProvider:
  name = "base"

  def route(self, req: RouteRequest) -> list[dict]:
    return self.routes(req)[0]

  def routes(self, req: RouteRequest) -> list[list[dict]]:
    """The best route first, then others if they were asked for and there are any."""
    raise NotImplementedError


class MapboxDirections(RoutingProvider):
  """Mapbox Directions v5."""
  name = "mapbox"

  def __init__(self, token: str):
    self.token = token

  def routes(self, req: RouteRequest) -> list[list[dict]]:
    params = {
      'access_token': self.token,
      'geometries': 'geojson',
      'overview': 'full',
      'steps': 'true',
      'banner_instructions': 'true',
      'alternatives': 'true' if req.alternatives else 'false',
    }
    if req.language:
      params['language'] = req.language
    bearing = "" if req.bearing is None else f"{(req.bearing + 360) % 360:.0f},90"
    if bearing or req.via:
      params['bearings'] = ';'.join([bearing, *(f"{heading % 360:.0f},60" for _, _, heading in req.via), ""])
    if req.via:
      params['waypoints'] = f"0;{len(req.via) + 1}"  # the points between are passed through, without an arrival
    coords = ';'.join(f'{lon},{lat}' for lon, lat in (req.origin, *((v[0], v[1]) for v in req.via), req.destination))
    url = f"https://api.mapbox.com/directions/v5/mapbox/driving-traffic/{coords}"
    try:
      resp = requests.get(url, params=params, timeout=TIMEOUT, headers={'User-Agent': USER_AGENT})
      if resp.status_code != 200:
        raise RoutingError(f"HTTP {resp.status_code} from Mapbox")
      resp.raise_for_status()
    except requests.RequestException as e:
      raise RoutingError(f"{why(e)} from Mapbox") from None  # exception text would contain the token
    data = resp.json()
    if not data.get('routes'):
      raise RoutingError(f"{data.get('code', 'no route')} from Mapbox")
    return _check_routes(data)


class ValhallaRouting(RoutingProvider):
  name = "valhalla"

  def __init__(self, url: str = DEFAULT_VALHALLA, session: requests.Session | None = None):
    self.url = (url or DEFAULT_VALHALLA).rstrip('/')
    self.session = session or requests.Session()

  @staticmethod
  def body(req: RouteRequest) -> dict:
    origin = {'lon': req.origin[0], 'lat': req.origin[1]}
    if req.bearing is not None:
      origin.update(heading=round((req.bearing + 360) % 360), heading_tolerance=60)
    through = [{'lon': lon, 'lat': lat, 'type': 'through', 'heading': round(heading % 360), 'heading_tolerance': 60} for lon, lat, heading in req.via]
    body = {
      'locations': [origin, *through, {'lon': req.destination[0], 'lat': req.destination[1]}],
      'costing': 'auto',
      'format': 'osrm',
      'shape_format': 'geojson',
      'banner_instructions': True,
      'voice_instructions': False,
      'units': 'kilometers',  # OSRM output distances are meters regardless
    }
    if req.language:
      body['language'] = req.language
    if req.alternatives and not req.via:
      body['alternates'] = 2
    return body

  def routes(self, req: RouteRequest) -> list[list[dict]]:
    try:
      resp = self.session.post(f"{self.url}/route", json=self.body(req), timeout=TIMEOUT, headers={'User-Agent': USER_AGENT})
    except requests.RequestException as e:
      raise RoutingError(f"{why(e)} from the route server") from None
    if resp.status_code != 200:
      try:
        detail = resp.json().get('error', '')
      except ValueError:
        detail = ''
      raise RoutingError(f"HTTP {resp.status_code} from the route server. {detail}".rstrip(". "))
    data = resp.json()
    if data.get('code', 'Ok') != 'Ok' or not data.get('routes'):
      raise RoutingError(f"{data.get('code', 'no route')} from the route server")
    return _check_routes(data)


def param_str(params: Params, key: str) -> str:
  value = params.get(key)
  if isinstance(value, bytes):
    value = value.decode(errors="ignore")
  return (value or "").strip() if isinstance(value, str) else ""


def mapbox_token(params: Params) -> str | None:
  return param_str(params, "MapboxToken") or os.environ.get("MAPBOX_TOKEN", "").strip() or None


def make_providers(choice: str, token: str | None, valhalla_url: str | None,
                   session: requests.Session | None = None) -> list[RoutingProvider]:
  """Providers to try, in order, for a NavRoutingProvider choice."""
  from openpilot.selfdrive.navigation.offline_router import OfflineValhalla, installed
  choice = (choice or "auto").strip().lower()
  url = (valhalla_url or DEFAULT_VALHALLA).rstrip('/')
  if choice == "offline":
    return [OfflineValhalla()]  # says so if it isn't installed
  here: list[RoutingProvider] = [OfflineValhalla()] if installed() is not None else []
  own = ValhallaRouting(url, session)
  if choice == "valhalla":
    return [own, *here]  # someone who chose their own server may not want the trip told to another
  providers: list[RoutingProvider] = [MapboxDirections(token)] if token else []
  if url != DEFAULT_VALHALLA:
    providers.append(own)
  return [*providers, *here, ValhallaRouting(DEFAULT_VALHALLA, session)]


def valhalla_address(text: str) -> str:
  """A typed server address as NavValhallaUrl takes it: with a scheme, "" for none. Raises ValueError if it can't be one."""
  text = text.strip().rstrip('/')
  if not text:
    return ""
  if "://" not in text:
    text = "https://" + text
  parts = urlsplit(text)
  if parts.scheme not in ("http", "https") or not parts.hostname or any(c.isspace() for c in text) or parts.query or parts.username:
    raise ValueError("not a server address")
  parts.port  # noqa: B018, raises ValueError for one that is no number
  return text
