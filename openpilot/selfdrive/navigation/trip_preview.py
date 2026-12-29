"""A trip before it is driven: the ways there, how long, and what will be in the way (WhiskersPilot).

For the destination that is set. It runs only when somebody asks for it, on the 3X's screen or the phone page, and sends the router the same things
as a route does: where the car is and where it is going.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import bypass, destinations, usual_routes
from openpilot.selfdrive.navigation.providers import RouteRequest, RoutingError, make_providers, mapbox_token, param_str
from openpilot.selfdrive.navigation.route import cumulative_distance
from openpilot.selfdrive.navigation.tight_turns import CarShape, angle_limit, find_turns
from openpilot.whiskers import features
from openpilot.whiskers.roadinfo import Item, RoadInfo, RouteIndex

MAX_LINE = 400  # points of a way, for drawing


class PreviewError(Exception):
  """Text for the driver."""


@dataclass
class Option:
  label: str                 # "Fastest", "Your usual way", "Other way"
  distance: float            # meters
  duration: float            # seconds
  summary: str               # the longest roads
  toll: bool
  ferry: bool
  line: np.ndarray           # (longitude, latitude) rows
  via: list | None           # what NavDestination gets when this is chosen; None: the router's choice
  tight_turns: list[tuple[float, tuple[float, float]]] = field(default_factory=list)  # (meters along, (lon, lat))
  road: list[Item] = field(default_factory=list)

  @property
  def problems(self) -> bool:
    return bool(self.tight_turns or self.road)


@dataclass
class Preview:
  name: str
  options: list[Option]
  conditions: str                              # "off", "ok" or "unavailable"
  forecast: tuple[float, str] | None = None    # (degrees Fahrenheit, words) at the destination when you get there
  steers: bool = True                          # whether turns are checked at all


def summary_of(steps: list[dict]) -> str:
  length: dict[str, float] = {}
  for step in steps:
    name = str(step.get('name') or step.get('ref') or '').split(';')[0].strip()
    if name:
      length[name] = length.get(name, 0.0) + float(step['distance'])
  longest = sorted(length, key=length.get, reverse=True)[:2]  # type: ignore[arg-type]
  return ", ".join(name for name in length if name in longest)[:80]


def has_class(steps: list[dict], wanted: str) -> bool:
  try:
    return any(step.get('mode') == wanted or any(wanted in (i.get('classes') or []) for i in step.get('intersections') or []) for step in steps)
  except (AttributeError, TypeError):
    return False


def downsample(line: np.ndarray, count: int = MAX_LINE) -> np.ndarray:
  return line if len(line) <= count else line[np.round(np.linspace(0, len(line) - 1, count)).astype(int)]


def make_option(label: str, steps: list[dict], via: list | None, params: Params) -> Option:
  path = usual_routes.path_of(steps)
  option = Option(label, float(sum(s['distance'] for s in steps)), usual_routes.duration_of(steps), summary_of(steps),
                  has_class(steps, 'toll'), has_class(steps, 'ferry'), path, via)
  limit = angle_limit(params)
  if limit:
    near_side = next((s['driving_side'] for s in steps if s.get('driving_side') in ('left', 'right')), 'right')
    distance = cumulative_distance(path)
    for turn in find_turns(path, CarShape.read(params), near_side):
      if turn.angle > limit:
        spot = tuple(float(np.interp(turn.start, distance, path[:, axis])) for axis in (0, 1))
        option.tight_turns.append((max(turn.start, 0.0), spot))
  return option


def ways(params: Params, request: RouteRequest) -> list[tuple[str, list[dict], list | None]]:
  """(label, steps, via) from the first provider that answers, the one navd would drive first."""
  errors = []
  for provider in make_providers(param_str(params, "NavRoutingProvider"), mapbox_token(params), param_str(params, "NavValhallaUrl")):
    try:
      routes = provider.routes(request)
    except RoutingError as e:
      errors.append(str(e))
      continue
    except Exception as e:
      cloudlog.error(f"trip preview: {provider.name} failed ({type(e).__name__})")
      errors.append(f"{provider.name}: unexpected error")
      continue
    if features.on(params, "WhiskersBypassLanes"):  # as navd does
      routes[0] = bypass.improve(provider, request, routes[0])
    plain = usual_routes.path_of(routes[0])
    found: list[tuple[str, list[dict], list | None]] = [("Fastest", routes[0], None)]
    if features.on(params, "WhiskersUsualRoutes"):
      usual = usual_routes.prefer(provider, request, routes[0])
      if usual is not routes[0]:
        found = [("Your usual way", usual, None), ("Fastest", routes[0], [])]
    for other in routes[1:]:
      # an alternative is chosen by the points that pull the route onto it, the same way navd then asks for it
      via = usual_routes.via_points(plain, usual_routes.path_of(other))
      if via:
        found.append(("Other way", other, [list(v) for v in via]))
    return found[:3]
  raise PreviewError("No route: " + ("; ".join(errors[-2:]) or "no routing provider available"))


def preview(params: Params, position: tuple[float, float] | None = None, info: RoadInfo | None = None) -> Preview:
  """position is (latitude, longitude) as destinations.last_position gives it; the last one navd saw, without it."""
  destination = destinations.current(params)
  if not destination:
    raise PreviewError("Set a destination first.")
  position = position or destinations.last_position(params)
  if position is None:
    raise PreviewError("Where the car is isn't known yet. It is after the first drive with GPS.")
  language = params.get('LanguageSetting')
  request = RouteRequest((position[1], position[0]), (destination['longitude'], destination['latitude']),
                         language=language.replace('main_', '') if language else None, alternatives=True)
  options = [make_option(label, steps, via, params) for label, steps, via in ways(params, request)]
  result = Preview(destinations.label(destination), options, "off", steers=bool(angle_limit(params)))
  if features.on(params, "WhiskersRoadConditions"):
    try:
      info = info or RoadInfo()
      known = []
      for option in options:
        option.road = info.lookup(RouteIndex(option.line if len(option.line) >= 2 else np.array([request.origin, request.destination])), request.origin)
        known.append(info.weather_known)
      result.conditions = "ok" if all(known) else "unavailable"
      result.forecast = info.forecast(request.destination, info.cache.clock() + options[0].duration)
    except Exception as e:
      cloudlog.error(f"trip preview: road conditions failed ({type(e).__name__})")
      result.conditions = "unavailable"
  return result


def choose(params: Params, via: list | None) -> None:
  """Takes the destination again, through these points. None: whatever the router says."""
  destination = destinations.current(params)
  if not destination:
    raise ValueError("no destination")
  destination = {k: v for k, v in destination.items() if k != 'via'}
  if via is not None:
    chosen = usual_routes.chosen_via(via)
    if via and not chosen:
      raise ValueError("not a way")
    destination['via'] = [list(v) for v in chosen]
  params.put("NavDestination", destination, block=True)
