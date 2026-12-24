"""Routing providers for navd (WhiskersPilot).

Every provider returns the first leg's steps in the Mapbox Directions v5 step format navd already consumes
(distance, duration, geometry.coordinates, maneuver, bannerInstructions), so the route engine is provider-agnostic.

* mapbox:   Mapbox Directions (driving-traffic). Needs a token: the MapboxToken param or $MAPBOX_TOKEN.
* valhalla: any Valhalla server in OSRM-compatible output with banner instructions. Default: the public FOSSGIS
            instance (valhalla1.openstreetmap.de, OpenStreetMap data, fair use, no account). Self-hostable.

NavRoutingProvider = auto | mapbox | valhalla. "auto" and "mapbox" try mapbox (if a token is set), then the Valhalla server of NavValhallaUrl,
then the public one, so there is a route without a token and when Mapbox or one's own server fails. "valhalla" asks only the server of
NavValhallaUrl. Upstream's provider, comma's Mapbox proxy, is not used: see policy.comma_servers_allowed().
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

from openpilot.common.params import Params

USER_AGENT = "WhiskersPilot/0.1 (openpilot fork; github.com/adventure-gpt/openpilot)"
TIMEOUT = 10
DEFAULT_VALHALLA = "https://valhalla1.openstreetmap.de"


class RoutingError(Exception):
  pass


@dataclass
class RouteRequest:
  origin: tuple[float, float]       # (longitude, latitude)
  destination: tuple[float, float]  # (longitude, latitude)
  bearing: float | None = None      # degrees clockwise from north
  language: str | None = None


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
    raise NotImplementedError


class MapboxDirections(RoutingProvider):
  """Mapbox Directions v5."""
  name = "mapbox"

  def __init__(self, token: str):
    self.token = token

  def route(self, req: RouteRequest) -> list[dict]:
    params = {
      'access_token': self.token,
      'geometries': 'geojson',
      'overview': 'full',
      'steps': 'true',
      'banner_instructions': 'true',
      'alternatives': 'false',
    }
    if req.language:
      params['language'] = req.language
    if req.bearing is not None:
      params['bearings'] = f"{(req.bearing + 360) % 360:.0f},90;"
    coords = ';'.join(f'{lon},{lat}' for lon, lat in (req.origin, req.destination))
    url = f"https://api.mapbox.com/directions/v5/mapbox/driving-traffic/{coords}"
    try:
      resp = requests.get(url, params=params, timeout=TIMEOUT, headers={'User-Agent': USER_AGENT})
      if resp.status_code != 200:
        raise RoutingError(f"{self.name}: HTTP {resp.status_code}")
      resp.raise_for_status()
    except requests.RequestException as e:
      raise RoutingError(f"{self.name}: {type(e).__name__}") from None  # exception text would contain the token
    data = resp.json()
    if not data.get('routes'):
      raise RoutingError(f"{self.name}: {data.get('code', 'no route')}")
    return _check_steps(data['routes'][0]['legs'][0]['steps'])


class ValhallaRouting(RoutingProvider):
  name = "valhalla"

  def __init__(self, url: str = DEFAULT_VALHALLA, session: requests.Session | None = None):
    self.url = (url or DEFAULT_VALHALLA).rstrip('/')
    self.session = session or requests.Session()

  def route(self, req: RouteRequest) -> list[dict]:
    origin = {'lon': req.origin[0], 'lat': req.origin[1]}
    if req.bearing is not None:
      origin.update(heading=round((req.bearing + 360) % 360), heading_tolerance=60)
    body = {
      'locations': [origin, {'lon': req.destination[0], 'lat': req.destination[1]}],
      'costing': 'auto',
      'format': 'osrm',
      'shape_format': 'geojson',
      'banner_instructions': True,
      'voice_instructions': False,
      'units': 'kilometers',  # OSRM output distances are meters regardless
    }
    if req.language:
      body['language'] = req.language
    try:
      resp = self.session.post(f"{self.url}/route", json=body, timeout=TIMEOUT, headers={'User-Agent': USER_AGENT})
    except requests.RequestException as e:
      raise RoutingError(f"valhalla: {type(e).__name__}") from None
    if resp.status_code != 200:
      try:
        detail = resp.json().get('error', '')
      except ValueError:
        detail = ''
      raise RoutingError(f"valhalla: HTTP {resp.status_code} {detail}".strip())
    data = resp.json()
    if data.get('code', 'Ok') != 'Ok' or not data.get('routes'):
      raise RoutingError(f"valhalla: {data.get('code', 'no route')}")
    return _check_steps(data['routes'][0]['legs'][0]['steps'])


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
  choice = (choice or "auto").strip().lower()
  url = (valhalla_url or DEFAULT_VALHALLA).rstrip('/')
  own = ValhallaRouting(url, session)
  if choice == "valhalla":
    return [own]  # someone who chose their own server may not want the trip told to another
  providers: list[RoutingProvider] = [MapboxDirections(token)] if token else []
  providers.append(own)
  if url != DEFAULT_VALHALLA:
    providers.append(ValhallaRouting(DEFAULT_VALHALLA, session))
  return providers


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
