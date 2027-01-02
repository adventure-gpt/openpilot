#!/usr/bin/env python3
import threading
import time
from concurrent.futures import Future, wait
from dataclasses import dataclass, field, replace
from functools import partial

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.helpers import latest_gps_source, traveled_since_fix
from openpilot.selfdrive.navigation.lane_guides import RouteLanes
from openpilot.selfdrive.navigation.live_traffic import CLEAR_OF_TURN, MIN_LEFT, LiveTraffic, Traffic, typical_of
from openpilot.selfdrive.navigation.offline_router import OfflineValhalla
from openpilot.selfdrive.navigation.providers import (MapboxDirections, RouteRequest, RoutingError, make_providers, mapbox_token,
                                                      param_str)
from openpilot.selfdrive.navigation.route import RouteTracker, along_path, apart, cumulative_distance, local_meters, projected
from openpilot.selfdrive.navigation.tight_turns import CarShape, RouteTurns, angle_limit
from openpilot.selfdrive.navigation import bypass, usual_routes
from openpilot.selfdrive.navigation.cancel_button import CancelButton
from openpilot.selfdrive.navigation.destinations import clear_destination
from openpilot.selfdrive.navigation.unfinished_trip import SETTING as CONTINUE_TRIP, UnfinishedTrip
from openpilot.whiskers import features

REROUTE_DISTANCE = 25
MANEUVER_TRANSITION_THRESHOLD = 10
REROUTE_COUNTER_MIN = 3
# WhiskersPilot: along_path hardly grows on the first 30 to 60 m after a sharp turn. In recorded drives the old instruction stayed for 2 to 13 s then, and
# the car counted as off the route
TURN_BEHIND = 40.0  # m from the end of the step, within which a car that drives along the next one has made the turn. After a U-turn it goes back there
WRONG_WAY = 120.0  # degrees between the car's heading and the route's
HEADING_SPEED = 4.0  # m/s, below it a GPS heading says little
# A car that stands gets any heading from the GPS. Six first routes of recorded drives were asked for with one that was 75 to 173 degrees wrong, and one of
# them began the wrong way
STANDS = 2.0  # m/s
# A route ends on the street, and the driver on to a parking lot. In recorded drives that asked for a new route with 41 and 45 m left, at 12 mph, and the screen
# said to turn around while the car was parked, 133 and 137 m from the route's end
PARKING_LEFT = 100.0  # m of the route, after its last turn
PARKING_SPEED = 9.0  # m/s
PARKING_NEAR = 250.0  # m from the route's end as the crow flies
ROUTE_RESEND_PERIOD = 10  # updates (seconds); a restarted mapsd gets the route within this
RECOMPUTE_HOLD = 10  # updates (seconds) between route requests
# WhiskersPilot: seconds for a route from the internet when the 3X can find one by itself. On a connection that is there but dead, Mapbox takes 8 to 16 s to
# fail, and nothing is said to the driver meanwhile. In recorded drives a route took 3.1 s at most. The first one may take longer: the car often stands
ANSWER_WITHIN = 5.0
FIRST_ANSWER_WITHIN = 12.0
AT_ONCE = 0.5  # seconds an update waits for a route. Most take less, and a longer wait held up the directions, for up to half a minute without a connection
# WhiskersPilot: seconds beside the route until its directions stop while the new one is still being looked for. Then there is only the line on the map
DIRECTIONS_KEPT = 8.0
POSITION_SAVE_PERIOD = 30  # updates (seconds) between writes of the last position, used to bias searches while parked


LANE_DIRECTIONS = {'left': 'left', 'sharp left': 'left', 'right': 'right', 'sharp right': 'right', 'straight': 'straight',
                   'slight left': 'slightLeft', 'slight right': 'slightRight'}
MAX_MANEUVERS = 10


@dataclass
class Found:
  """The answer to a route request"""
  steps: list[dict] | None  # None: nobody has a route
  drivers_way: bool = False
  provider: str = ""
  errors: list[str] = field(default_factory=list)


def set_banner(instruction, banners, distance_to_maneuver):
  """Fill the banner fields from the banner to show now: the last one still ahead of the ego, else the first."""
  if not banners:
    return
  banner = next((b for b in reversed(banners) if distance_to_maneuver < b['distanceAlongGeometry']), banners[0])
  instruction.showFull = distance_to_maneuver < banner['distanceAlongGeometry']
  primary = banner['primary']
  instruction.maneuverPrimaryText = primary.get('text') or ''
  instruction.maneuverType = primary.get('type') or ''
  instruction.maneuverModifier = primary.get('modifier') or ''
  if banner.get('secondary') is not None:
    instruction.maneuverSecondaryText = banner['secondary']['text']
  set_lanes(instruction, banner)


def set_lanes(instruction, banner):
  """WhiskersPilot: lane guidance from the banner's sub components (Mapbox and Valhalla both provide them)."""
  sub = banner.get('sub') or {}
  lanes = [c for c in sub.get('components', []) if c.get('type') == 'lane']
  if not lanes:
    return
  out = instruction.init('lanes', len(lanes))
  for lane, component in zip(out, lanes, strict=True):
    directions = [LANE_DIRECTIONS[d] for d in component.get('directions', []) if d in LANE_DIRECTIONS]
    lane.directions = directions
    lane.active = bool(component.get('active'))
    active_direction = LANE_DIRECTIONS.get(component.get('active_direction') or '')
    if active_direction is not None:
      lane.activeDirection = active_direction


def in_background(question) -> Future:
  answer: Future = Future()

  def work():
    try:
      answer.set_result(question())
    except Exception as e:
      answer.set_exception(e)
  threading.Thread(target=work, name="route", daemon=True).start()
  return answer


def use_own_meters(step: dict, geometry: np.ndarray):
  """WhiskersPilot: a step's length and its banners' distances as along_path measures them.
  Mapbox takes the earth for 0.1% larger. On a step of 130 km of highway that is 146 m: at the exit it said 500 ft to go, never came to the next
  instruction, and had to ask for a new route."""
  own = float(cumulative_distance(geometry)[-1]) if len(geometry) > 1 else 0.0
  said = step['distance']
  if said <= 0.0 or not 0.5 < own / said < 2.0:  # the last step has no length
    return
  for banner in step.get('bannerInstructions') or []:
    banner['distanceAlongGeometry'] *= own / said
  step['distance'] = own


class RouteEngine:
  def __init__(self, sm, pm, params=None):
    self.sm = sm
    self.pm = pm
    self.params = params if params is not None else Params()

    self.last_position = None  # (longitude, latitude)
    self.last_bearing = None  # WhiskersPilot: while it last drove. None until then, and the router may begin either way
    self.last_speed = 0.0  # WhiskersPilot
    self.traveled = 0.0  # WhiskersPilot: meters driven since the last fix

    self.nav_destination = None
    self.via = None  # WhiskersPilot: of the destination, a way chosen in the trip preview
    self.routed_for = None  # WhiskersPilot: the destination that has had its first route
    self.recorder: usual_routes.TripRecorder | None = None  # WhiskersPilot: only while the usual routes setting is on
    self.step_idx = None
    self.route = None
    self.route_geometry = None  # an (n, 2) array of (longitude, latitude) per step
    self.route_lanes: RouteLanes | None = None  # WhiskersPilot
    self.route_turns: RouteTurns | None = None  # WhiskersPilot

    self.trip: UnfinishedTrip | None = None  # WhiskersPilot
    self.recompute_hold = 0
    self.reroute_counter = 0

    # WhiskersPilot: routing providers (mapbox / valhalla) with fallback instead of comma's proxy, see providers.py
    self.mapbox_token = mapbox_token(self.params)
    self.provider: str | None = None
    self.status: dict | None = None
    self.live_traffic = LiveTraffic()
    self.drivers_way = False  # the route is a way that the driver chose or usually takes: no faster one replaces it
    self.off_route = 0.0  # meters
    self.question: Future | None = None  # for the way to nav_destination
    self.asked_at = 0.0
    self.missed = False  # it was asked because the car left the route
    self.last_via = None  # before the question
    # beside the route, and no other was found so far. The old one stays on the map, without directions, and goes on where the car comes back to it
    self.lost = False

  def update(self):
    self.sm.update(0)

    source = latest_gps_source(self.sm)
    self.traveled = traveled_since_fix(self.sm, source) if source is not None else 0.0
    if source is not None:
      gps = self.sm[source]
      self.last_position, self.last_speed = (gps.longitude, gps.latitude), gps.speed
      if gps.speed > STANDS:
        self.last_bearing = gps.bearingDeg
      if self.sm.frame % POSITION_SAVE_PERIOD == 0:
        self.params.put("NavLastPosition", {'latitude': gps.latitude, 'longitude': gps.longitude})
      self.record_drive(gps)
    self.remember_trip()
    route = self.route
    try:
      self.recompute_route(gps_ok=source is not None)
      self.send_instruction()
      self.update_traffic()
    except Exception:
      cloudlog.exception("navd.failed_to_compute")
    # mapsd dedupes repeats, so a periodic resend is how a restarted mapsd gets the route
    if self.route is not route or self.sm.frame % ROUTE_RESEND_PERIOD == 0:
      self.send_route()

  def remember_trip(self):
    """WhiskersPilot: so that it goes on after a stop. Nothing that goes wrong with it may reach the route."""
    try:
      on = features.on(self.params, CONTINUE_TRIP)
      if self.trip is None:
        self.trip = UnfinishedTrip(self.params)
        if self.trip.go_on(on):
          cloudlog.warning("navd: goes on with the trip from before the stop")
      if on:
        self.trip.update(self.last_position, self.route is not None and not self.lost and self.step_idx == len(self.route) - 1)
    except Exception as e:
      cloudlog.error(f"unfinished trip: {type(e).__name__}")

  def record_drive(self, gps):
    """WhiskersPilot: for the usual routes. Nothing that goes wrong with it may reach the route."""
    try:
      # while there is none, every second, so that the last drive is filed before the first route asks for it
      if self.recorder is None or self.sm.frame % POSITION_SAVE_PERIOD == 0:
        on = features.on(self.params, "WhiskersUsualRoutes")
        self.recorder = (self.recorder or usual_routes.TripRecorder()) if on else None
      if self.recorder is not None:
        self.recorder.add(gps.latitude, gps.longitude)
    except Exception as e:
      cloudlog.error(f"usual routes: recording failed ({type(e).__name__})")
      self.recorder = None

  def recompute_route(self, gps_ok: bool):
    if self.last_position is None:
      return

    destination = self.params.get("NavDestination")
    if destination is None:
      self.clear_route()
      self.question = None
      self.routed_for = None
      self.set_status("idle", [])
      self.recompute_hold = 0
      return
    via = destination.get('via')
    new_destination = (destination['longitude'], destination['latitude'])

    if self.question is not None:
      if new_destination == self.nav_destination and via == self.via:
        self.take_answer(0.0)
        if self.question is not None:
          return
        self.recompute_hold = RECOMPUTE_HOLD
      else:
        self.question, self.recompute_hold = None, 0  # the driver wants to go somewhere else by now
    if self.lost and gps_ok and self.back_on_route():
      return

    # Don't recompute when GPS drifts in tunnels
    if not gps_ok and self.step_idx is not None:
      return

    self.recompute_hold -= 1
    if (self.should_recompute() or new_destination != self.nav_destination or (via != self.via and self.step_idx is not None)) and self.recompute_hold <= 0:
      self.recompute_hold = RECOMPUTE_HOLD
      self.missed = self.step_idx is not None and new_destination == self.nav_destination and via == self.via
      self.last_via, self.via = self.via, via
      self.ask_for_route(new_destination)
      self.take_answer(AT_ONCE)
      self.reroute_counter = 0

  def calculate_route(self, destination):
    """Waits for it, however long that takes."""
    self.ask_for_route(destination)
    self.take_answer(None)

  def ask_for_route(self, destination):
    assert self.last_position is not None
    cloudlog.warning(f"Calculating route to {destination}")  # WhiskersPilot: no position in the log
    if self.nav_destination not in (None, destination):
      self.clear_route()  # it leads somewhere else
    self.nav_destination = destination

    lang = self.params.get('LanguageSetting')
    if lang is not None:
      lang = lang.replace('main_', '')

    request = RouteRequest(self.last_position, destination, self.last_bearing, lang)
    # WhiskersPilot: a chosen or usual way is for the first route to a destination only. After a missed turn, the router's own
    first = self.routed_for != (destination, str(self.via))
    chosen = usual_routes.chosen_via(self.via) if first else ()
    self.asked_at = time.monotonic()
    self.question = in_background(partial(self.find_route, request, chosen, first))

  def find_route(self, request: RouteRequest, chosen, first: bool) -> Found:
    """Runs on a thread: it changes nothing here."""
    providers = make_providers(param_str(self.params, "NavRoutingProvider"), self.mapbox_token, param_str(self.params, "NavValhallaUrl"))
    questions = [(p, partial(self.ask, p, request, chosen, first)) for p in providers]
    own = next((i for i, p in enumerate(providers) if p.name == OfflineValhalla.name), 0)
    patience = FIRST_ANSWER_WITHIN if first else ANSWER_WITHIN
    errors = []
    for i, (provider, question) in enumerate(questions):
      try:
        if i < own:
          answer = in_background(question)
          if not wait([answer], patience).done:
            questions.insert(own + 1, (provider, answer.result))  # still wanted if the 3X has no route: its map ends somewhere
            raise RoutingError(f"{provider.name} takes long")
          question = answer.result
        steps, drivers_way = question()
      except RoutingError as e:
        cloudlog.event("route request failed", provider=provider.name, error=str(e))
        errors.append(str(e))
        continue
      except Exception:
        cloudlog.exception(f"route request failed ({provider.name})")
        errors.append(f"{provider.name}: unexpected error")
        continue
      return Found(steps, drivers_way, provider.name, errors)
    return Found(None, errors=errors or ["no routing provider available"])

  def take_answer(self, patience: float | None):
    """The new route if it is there by then. Without one the old route stays, if it leads to the same place."""
    assert self.question is not None
    if not wait([self.question], patience).done:
      if self.route is not None and not self.lost and time.monotonic() - self.asked_at > DIRECTIONS_KEPT and self.beside_route():
        self.lose_route([])
      return
    question, self.question = self.question, None
    try:
      found = question.result()
    except Exception as e:
      cloudlog.error(f"navd: looking for a route failed ({type(e).__name__})")
      found = Found(None, errors=["unexpected error"])
    if self.missed and self.route is not None and not self.lost and not self.beside_route():
      return  # the car is back on it by now, and the new one begins with the way there
    if found.steps is not None:
      self.routed_for = (self.nav_destination, str(self.via))
      self.drivers_way = found.drivers_way
      self.use_route(found.steps, found.provider, found.errors)
      return
    cloudlog.warning("failed to get route")
    if self.route is None:
      self.clear_route()
      self.set_status("error", found.errors)
    elif self.lost or self.beside_route():
      self.lose_route(found.errors)
    else:
      self.via = self.last_via  # another way was chosen: the one before goes on, and it is asked for again

  def beside_route(self) -> bool:
    assert self.route_geometry is not None and self.step_idx is not None and self.last_position is not None
    return along_path(self.route_geometry[self.step_idx], self.last_position)[1] > REROUTE_DISTANCE or self.wrong_way()

  def lose_route(self, errors: list[str]):
    if not self.lost:
      cloudlog.warning("navd: beside the route, and there is no new one yet")
    self.lost = True
    self.set_status("lost", errors)

  def back_on_route(self) -> bool:
    """After a missed turn without a connection, the driver finds the way back: the old route goes on from there."""
    assert self.route is not None and self.route_geometry is not None and self.last_position is not None
    heading = self.heading()
    whole = np.concatenate(self.route_geometry)
    if heading is None or len(whole) < 2:
      return False
    starts = np.cumsum([0] + [len(geometry) for geometry in self.route_geometry])
    tracker = RouteTracker(whole)
    assert self.step_idx is not None
    tracker.progress = float(tracker.distance[starts[self.step_idx]])
    if not tracker.find(*self.last_position, heading, REROUTE_DISTANCE):
      return False
    # the step that it is in. The arrival is a step without length: never that one
    i = max(j for j in range(max(len(self.route) - 1, 1)) if j == 0 or tracker.distance[starts[j]] <= tracker.progress)
    cut = tracker.progress - float(tracker.distance[starts[i]])
    here, geometry = np.array([tracker.pose(tracker.progress)[:2]]), self.route_geometry[i]
    left = np.concatenate([here, geometry[cumulative_distance(geometry) > cut + 1.0]]) if len(geometry) > 1 else geometry
    if len(left) < 2:
      return False  # just before a turn. A second later it is in the next step
    step = self.route[i]
    part = min(max(1.0 - cut / max(step['distance'], 1), 0.0), 1.0)
    shorter = {key: step[key] * part for key in ('distance', 'duration', 'duration_typical') if step.get(key) is not None}
    cloudlog.warning("navd: back on the old route")
    self.use_route([step | shorter | {'geometry': step['geometry'] | {'coordinates': left.tolist()}}, *self.route[i + 1:]], self.provider or "", [])
    return True

  def ask(self, provider, request: RouteRequest, chosen, first: bool) -> tuple[list[dict], bool]:
    """(the route, whether it is a way that the driver chose or usually takes). May run on a thread: it changes nothing here."""
    asked = replace(request, via=chosen)
    try:
      steps = provider.route(asked)
    except RoutingError:
      if not chosen:
        raise
      asked = request
      steps = provider.route(asked)
    drivers_way, usual = bool(asked.via) or (first and self.via is not None), steps
    if first and self.via is None and features.on(self.params, "WhiskersUsualRoutes"):  # an empty list: the router's own was chosen
      usual = usual_routes.prefer(provider, request, steps)
      drivers_way = usual is not steps
    # a usual way has points of its own that only usual_routes knows
    return self.improve_route(provider, asked, steps) if usual is steps else usual, drivers_way

  def improve_route(self, provider, request: RouteRequest, steps: list[dict]) -> list[dict]:
    return bypass.improve(provider, request, steps) if features.on(self.params, "WhiskersBypassLanes") else steps

  def use_route(self, steps: list[dict], provider: str, errors: list[str]):
    self.route = steps
    self.route_geometry = [np.array(step['geometry']['coordinates'], dtype=np.float64).reshape((-1, 2)) for step in self.route]
    for step, geometry in zip(self.route, self.route_geometry, strict=True):
      use_own_meters(step, geometry)
    self.route_lanes = RouteLanes(self.route, self.route_geometry)
    self.route_turns = RouteTurns(self.route, self.route_geometry, CarShape.read(self.params))
    self.step_idx = 0
    self.lost = False
    self.off_route = 0.0
    self.provider = provider
    self.live_traffic.new_route(time.monotonic(), live=provider == MapboxDirections.name)
    self.set_status("routing", errors)

  def remaining(self, along: float) -> tuple[float, float, float]:
    """(meters, seconds, seconds without today's traffic or 0) from `along` meters into the current step to the destination."""
    assert self.route is not None and self.step_idx is not None
    step, future = self.route[self.step_idx], self.route[self.step_idx + 1:]
    part = 1.0 - along / max(step['distance'], 1)
    meters, seconds = (step[key] * part + sum(s[key] for s in future) for key in ('distance', 'duration'))
    return meters, seconds, typical_of([step, *future], part)

  def update_traffic(self):
    """WhiskersPilot: the arrival time in today's traffic, and a faster way if that is wanted. See live_traffic.py."""
    wanted = features.value(self.params, "WhiskersLiveTraffic")
    if self.step_idx is None or self.lost or not self.mapbox_token or wanted == "off" or self.off_route > REROUTE_DISTANCE:
      return
    if (param_str(self.params, "NavRoutingProvider") or "auto") not in ("auto", "mapbox"):
      return  # Mapbox isn't to be asked about this trip
    assert self.route is not None and self.route_geometry is not None and self.last_position is not None and self.nav_destination is not None
    geometry = self.route_geometry[self.step_idx]
    along = along_path(geometry, self.last_position)[0]
    if self.remaining(along)[1] < MIN_LEFT:
      return

    def question():
      rest = geometry[cumulative_distance(geometry) > along]
      ahead = np.concatenate([np.array([self.last_position]), rest, *self.route_geometry[self.step_idx + 1:]])
      language = self.params.get('LanguageSetting')
      request = RouteRequest(self.last_position, self.nav_destination, self.last_bearing, language.replace('main_', '') if language else None)
      return MapboxDirections(self.mapbox_token), request, ahead

    traffic = self.live_traffic.update(time.monotonic(), self.route, question, self.improve_route)
    if traffic is not None:
      self.use_traffic(traffic, along, wanted == "reroute")

  def use_traffic(self, traffic: Traffic, along: float, reroute: bool):
    assert self.route is not None and self.step_idx is not None
    before = self.remaining(along)[1]
    if before <= 0.0 or traffic.left <= 0.0:
      return
    if reroute and traffic.faster and not self.drivers_way and self.route[self.step_idx]['distance'] - along > CLEAR_OF_TURN:
      cloudlog.event("live traffic: faster way taken", saves=round(traffic.saves))
      self.use_route(traffic.faster, MapboxDirections.name, [])
      return
    for step in self.route[self.step_idx:]:
      step['duration'] *= traffic.left / before
      if traffic.typical > 0.0:
        step['duration_typical'] = step['duration'] * traffic.typical / traffic.left

  def set_status(self, state: str, errors: list[str]):
    """NavStatus for the UI and the phone page, written only on change."""
    status = {"state": state, "provider": self.provider if state == "routing" else None, "errors": errors[-3:]}
    if status != self.status:
      self.status = status
      try:
        self.params.put("NavStatus", status)
      except Exception:
        cloudlog.exception("failed to write NavStatus")

  def send_instruction(self):
    msg = messaging.new_message('navInstruction', valid=True)

    if self.step_idx is None or self.lost:
      msg.valid = False
      self.pm.send('navInstruction', msg)
      return

    assert self.route is not None and self.route_geometry is not None and self.last_position is not None
    step = self.route[self.step_idx]
    along_geometry, off_route = along_path(self.route_geometry[self.step_idx], self.last_position)
    self.off_route = off_route
    distance_to_maneuver_along_geometry = step['distance'] - along_geometry

    # Banner instructions are for the following maneuver step, don't use empty last step
    banner_step = step
    if not len(banner_step['bannerInstructions']) and self.step_idx == len(self.route) - 1:
      banner_step = self.route[max(self.step_idx - 1, 0)]

    # Current instruction
    msg.navInstruction.maneuverDistance = distance_to_maneuver_along_geometry - self.traveled
    set_banner(msg.navInstruction, banner_step['bannerInstructions'], distance_to_maneuver_along_geometry)

    # Total remaining distance and time: the rest of this step, then every step after it
    future = self.route[self.step_idx + 1:]
    msg.navInstruction.distanceRemaining, msg.navInstruction.timeRemaining, msg.navInstruction.timeRemainingTypical = self.remaining(along_geometry)

    # WhiskersPilot: the upcoming maneuvers, for the UI's preview of what comes after the next one
    maneuvers = []
    ahead = distance_to_maneuver_along_geometry
    for s in future[:MAX_MANEUVERS]:
      maneuver = s.get('maneuver') or {}
      maneuvers.append({'distance': max(float(ahead), 0.0), 'type': maneuver.get('type') or '', 'modifier': maneuver.get('modifier') or ''})
      ahead += s['distance']
    msg.navInstruction.allManeuvers = maneuvers

    self.pm.send('navInstruction', msg)
    self.send_nav_state(along_geometry + self.traveled, off_route <= REROUTE_DISTANCE and not self.wrong_way())

    # Transition to next route segment
    if distance_to_maneuver_along_geometry < -MANEUVER_TRANSITION_THRESHOLD or self.turned():
      if self.step_idx + 1 < len(self.route):
        self.step_idx += 1
        self.recompute_hold = 0
      else:
        cloudlog.warning("Destination reached")

        # Clear route if driving away from destination
        if np.linalg.norm(local_meters(self.last_position, self.nav_destination)) > REROUTE_DISTANCE:
          clear_destination(self.params)
          self.clear_route()

  def heading(self) -> float | None:
    return self.last_bearing if self.last_bearing is not None and self.last_speed > HEADING_SPEED else None

  def turned(self) -> bool:
    """WhiskersPilot: the car has made the turn at the end of this step and drives along the next one."""
    assert self.route_geometry is not None and self.step_idx is not None
    heading = self.heading()
    here, *following = self.route_geometry[self.step_idx:self.step_idx + 2]
    if heading is None or not following or min(len(here), len(following[0])) < 2:
      return False
    _, left, _, before = projected(here, self.last_position)
    along, more, off, after = projected(following[0], self.last_position)
    if along + more < 1.0:  # the last step has no length and no heading
      return False
    return left < TURN_BEHIND and along >= min(MANEUVER_TRANSITION_THRESHOLD, along + more) and off <= REROUTE_DISTANCE and \
           apart(heading, after) < apart(heading, before)

  def wrong_way(self) -> bool:
    """WhiskersPilot: back along the route's own line, where the distance to the next turn only grew and no new route ever came."""
    assert self.route_geometry is not None and self.step_idx is not None
    heading, here = self.heading(), self.route_geometry[self.step_idx]
    return heading is not None and len(here) > 1 and apart(heading, projected(here, self.last_position)[3]) > WRONG_WAY

  def send_nav_state(self, along: float, on_route: bool):
    """WhiskersPilot: the lanes that stay on the route, for lane changes, and the turns that the car may be unable to make."""
    if self.route_lanes is None or self.route_turns is None or self.step_idx is None:
      return
    msg = messaging.new_message('whiskersNavState', valid=True)
    state = msg.whiskersNavState
    state.motorway = self.route_lanes.motorway(self.step_idx, along)
    state.laneGuides = [{'distance': distance, 'valid': valid} for distance, valid in self.route_lanes.ahead(self.step_idx, along)]
    state.offRoute = not on_route
    if self.step_idx + 1 < len(self.route):
      state.roundaboutExit = min(max(int((self.route[self.step_idx + 1].get('maneuver') or {}).get('exit') or 0), 0), 255)
    limit = state.steeringAngleLimit = angle_limit(self.params)
    if on_route:
      state.turns = [{'start': turn.start, 'end': turn.end, 'radius': turn.radius, 'heading': turn.heading, 'steeringAngle': turn.angle,
                      'tight': 0 < limit < turn.angle} for turn in self.route_turns.ahead(self.step_idx, along)]
    self.pm.send('whiskersNavState', msg)

  def send_route(self):
    coords = np.concatenate(self.route_geometry) if self.route_geometry is not None else np.empty((0, 2))
    msg = messaging.new_message('navRoute', valid=True)
    msg.navRoute.coordinates = [{'longitude': lon, 'latitude': lat} for lon, lat in coords.tolist()]
    self.pm.send('navRoute', msg)

  def clear_route(self):
    self.provider = None
    self.route = None
    self.route_geometry = None
    self.route_lanes = None
    self.route_turns = None
    self.step_idx = None
    self.lost = False
    self.nav_destination = None

  def parking(self) -> bool:
    """WhiskersPilot: the car leaves the last street of the route slowly, right before its end. That isn't a wrong turn. Going away again is."""
    assert self.route is not None and self.route_geometry is not None and self.step_idx is not None and self.last_position is not None
    if self.step_idx != len(self.route) - 2 or self.route[-1]['distance'] > 1.0 or self.last_speed > PARKING_SPEED:
      return False
    here = self.route_geometry[self.step_idx]
    return projected(here, self.last_position)[1] < PARKING_LEFT and np.linalg.norm(local_meters(self.last_position, here[-1])) < PARKING_NEAR

  def should_recompute(self):
    if self.step_idx is None or self.lost:
      return True

    assert self.route is not None and self.route_geometry is not None and self.last_position is not None
    # Don't recompute in last segment, assume destination is reached
    if self.step_idx == len(self.route) - 1:
      return False

    if (along_path(self.route_geometry[self.step_idx], self.last_position)[1] > REROUTE_DISTANCE or self.wrong_way()) and not self.parking():
      self.reroute_counter += 1
    else:
      self.reroute_counter = 0
    return self.reroute_counter > REROUTE_COUNTER_MIN


def cancel_with_button(params, button: CancelButton, messages) -> None:
  """WhiskersPilot: ends the route when the driver held the cancel button. Nothing that goes wrong with it may reach the route."""
  try:
    if button.held((m.logMonoTime * 1e-9, m.carState) for m in messages) and features.on(params, "WhiskersCancelButtonRoute"):
      if params.get("NavDestination") is not None:
        cloudlog.warning("navd: the driver ended the route with the cancel button")
        clear_destination(params)
  except Exception:
    cloudlog.exception("navd: the cancel button")


def main():
  pm = messaging.PubMaster(['navInstruction', 'navRoute', 'whiskersNavState'])
  sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal'])

  rk = Ratekeeper(1.0)
  route_engine = RouteEngine(sm, pm)
  car_state, button = messaging.sub_sock('carState'), CancelButton()
  while True:
    began = time.monotonic()
    cancel_with_button(route_engine.params, button, messaging.drain_sock(car_state))
    route_engine.update()
    # WhiskersPilot: a new route is used when it comes, not up to a second later
    question = route_engine.question
    if question is not None and wait([question], max(0.95 - (time.monotonic() - began), 0.0)).done:
      continue
    rk.keep_time()


if __name__ == "__main__":
  main()
