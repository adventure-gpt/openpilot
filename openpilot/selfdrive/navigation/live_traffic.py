"""Live traffic from Mapbox during a drive (WhiskersPilot, the WhiskersLiveTraffic setting).

A route is asked for once, and its arrival time is as old as that. Every few minutes this asks Mapbox again from where the car is, on a thread, so
that navd never waits. What comes back:

* the time left on the way that is being driven, in today's traffic and in the usual one. That corrects the arrival time, also when the route
  itself came from another router because there was no connection then
* a faster way, if there is one. It is only taken with the setting on "reroute", and never instead of a way that the driver chose

Without a token, a connection or an answer nothing changes.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.providers import RouteRequest, RoutingError, RoutingProvider
from openpilot.selfdrive.navigation.route import cumulative_distance
from openpilot.selfdrive.navigation.usual_routes import distances, duration_of, path_of, via_points

PERIOD = 240.0              # seconds between questions
FIRST = 45.0                # ...and after a route that isn't Mapbox's own
MIN_LEFT = 300.0            # seconds of driving left; nearer than that it doesn't matter
SAME_WAY = 80.0, 0.9        # meters, and the part of both ways that has to be that close. Around a block or through an interchange routers differ
SAVES = 180.0, 0.1          # seconds, and part of the time left, that a faster way has to save
CLEAR_OF_TURN = 500.0       # meters before the next maneuver within which the route isn't changed
POINTS = 400                # that two ways are compared at

Improve = Callable[[RoutingProvider, RouteRequest, list[dict]], list[dict]]


@dataclass
class Traffic:
  left: float               # seconds on the way that is being driven
  typical: float            # the same without today's traffic, 0 if it isn't known
  faster: list[dict] | None  # the steps of a way that saves enough
  saves: float = 0.0        # seconds


def thin(path: np.ndarray) -> np.ndarray:
  """Points at equal distances: a map has many in a ramp and few on a straight road."""
  along = cumulative_distance(path)
  at = np.linspace(0.0, along[-1], POINTS)
  return np.column_stack([np.interp(at, along, path[:, 0]), np.interp(at, along, path[:, 1])])


def same_way(a: np.ndarray, b: np.ndarray) -> bool:
  return all((distances(thin(x), y) <= SAME_WAY[0]).mean() >= SAME_WAY[1] for x, y in ((a, b), (b, a)))


def typical_of(steps: list[dict], first: float = 1.0) -> float:
  """Seconds without today's traffic, 0 if no step says so; one that doesn't has none. first: the part of the first step that counts."""
  known = [isinstance(s.get('duration_typical'), (int, float)) for s in steps]
  if not any(known):
    return 0.0
  seconds = [float(s['duration_typical'] if k else s['duration']) for s, k in zip(steps, known, strict=True)]
  return seconds[0] * first + sum(seconds[1:])


def ask(provider: RoutingProvider, request: RouteRequest, ahead: np.ndarray, improve: Improve | None = None) -> Traffic | None:
  """ahead: the rest of the way that is being driven, from the car on, as (longitude, latitude) rows. improve: what navd does with every new route."""
  routes = provider.routes(replace(request, via=(), alternatives=True))
  best = routes[0]
  ours = next((r for r in routes if same_way(path_of(r), ahead)), None)
  if ours is None and (via := via_points(path_of(best), thin(ahead))):
    # none of Mapbox's own ways: ask what it says about ours
    asked = provider.route(replace(request, via=via, alternatives=False))
    ours = asked if same_way(path_of(asked), ahead) else None
  if ours is None:
    return None
  left, saved = duration_of(ours), duration_of(ours) - duration_of(best)
  if saved < max(SAVES[0], SAVES[1] * left):
    return Traffic(left, typical_of(ours), None)
  return Traffic(left, typical_of(ours), improve(provider, replace(request, via=()), best) if improve is not None else best, saved)


class LiveTraffic:
  """Asks in the background. The answer is for the route it was asked about, and for no other."""

  def __init__(self, start: Callable[[Callable[[], None]], None] | None = None):
    self.start = start or (lambda work: threading.Thread(target=work, daemon=True, name="live traffic").start())
    self.next = 0.0
    self.busy = False
    self.answer: tuple[object, Traffic] | None = None

  def new_route(self, now: float, live: bool) -> None:
    """live: the route has just come from Mapbox."""
    self.next = now + (PERIOD if live else FIRST)
    self.answer = None

  def update(self, now: float, route: object, question: Callable[[], tuple], improve: Improve | None = None) -> Traffic | None:
    """What has come back about this route since the last call. Asks again when it is time; question gives ask() its first three arguments."""
    answer, self.answer = self.answer, None
    if not self.busy and now >= self.next:
      self.next, self.busy = now + PERIOD, True
      asked = question()

      def work():
        try:
          traffic = ask(*asked, improve)
          if traffic is not None:
            self.answer = route, traffic
        except RoutingError as e:
          cloudlog.event("live traffic: no answer", error=str(e))
        except Exception as e:
          cloudlog.error(f"live traffic failed ({type(e).__name__})")
        finally:
          self.busy = False
      self.start(work)
    return answer[1] if answer is not None and answer[0] is route else None
