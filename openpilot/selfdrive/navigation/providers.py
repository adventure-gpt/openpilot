"""Routing providers for navd (WhiskersPilot).

Every provider returns the first leg's steps in the Mapbox Directions v5 step format navd already consumes
(distance, duration, geometry.coordinates, maneuver, bannerInstructions), so the route engine is provider-agnostic.

* mapbox:   Mapbox Directions (driving-traffic). Needs a token: the MapboxToken param or $MAPBOX_TOKEN.
* comma:    comma's Mapbox proxy (API_HOST/v1/nav), authenticated with the device's comma JWT. Needs a registered
            device and comma's servers.
* valhalla: any Valhalla server in OSRM-compatible output with banner instructions. Default: the public FOSSGIS
            instance (valhalla1.openstreetmap.de, OpenStreetMap data, fair use, no account). Self-hostable.

NavRoutingProvider = auto | mapbox | comma | valhalla. "auto" tries, in order: mapbox (if a token is set), comma (if
the device is registered), valhalla.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

import requests

from openpilot.common.api import API_HOST
from openpilot.common.params import Params

USER_AGENT = "WhiskersPilot/0.1 (openpilot fork; github.com/adventure-gpt/openpilot)"
TIMEOUT = 10
DEFAULT_VALHALLA = "https://valhalla1.openstreetmap.de"
UNREGISTERED_DONGLE_ID = "UnregisteredDevice"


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
  """Mapbox Directions v5, directly or through comma's proxy."""

  def __init__(self, name: str, host: str, token: Callable[[], str | None]):
    self.name = name
    self.host = host.rstrip('/')
    self.token = token

  def route(self, req: RouteRequest) -> list[dict]:
    token = self.token()
    if not token:
      raise RoutingError(f"{self.name}: no access token")
    params = {
      'access_token': token,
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
    url = f"{self.host}/directions/v5/mapbox/driving-traffic/{coords}"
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


def device_registered(params: Params) -> bool:
  dongle_id = param_str(params, "DongleId")
  return dongle_id != UNREGISTERED_DONGLE_ID


def make_providers(choice: str, token: str | None, comma_token: Callable[[], str | None] | None, valhalla_url: str | None,
                   session: requests.Session | None = None) -> list[RoutingProvider]:
  """Providers to try, in order, for a NavRoutingProvider choice."""
  choice = (choice or "auto").strip().lower()
  mapbox = MapboxDirections("mapbox", "https://api.mapbox.com", lambda: token) if token else None
  comma = MapboxDirections("comma", API_HOST.rstrip('/') + '/v1/nav', comma_token) if comma_token is not None else None
  valhalla = ValhallaRouting(valhalla_url or DEFAULT_VALHALLA, session)
  if choice == "mapbox":
    return [mapbox] if mapbox else []
  if choice == "comma":
    return [comma] if comma else []
  if choice == "valhalla":
    return [valhalla]
  return [p for p in (mapbox, comma, valhalla) if p is not None]
