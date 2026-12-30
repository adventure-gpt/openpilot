"""Lane changes without a nudge, lane changes for the route, and turn signals for the route (WhiskersPilot).

Three settings. With all of them off, and Pause Steering on Signal not at 10 mph, lane changes are exactly upstream's.

* WhiskersAutoLaneChange: the turn signal alone starts a lane change; upstream also wants a nudge of the steering wheel.
* WhiskersRouteLaneChange: when the route needs another lane, WhiskersPilot asks for the turn signal. The nudge then confirms it, as the operator wants it
  (2026-12-30), unless WhiskersAutoLaneChange is on too. On by default: by itself it only asks.
* WhiskersTurnSignals: WhiskersPilot puts the turn signal on itself for the route's lane changes and turns, on cars whose lamps it
  can work. On the others, the Sonata among them, it asks the driver to.

What always holds:

* No lane change without the car's own turn signal on, whoever put it on. The lamp is read back from the car.
* Upstream's state machine (DesireHelper) still runs every lane change, with its speed and blind spot checks. This class only
  stands in for the driver's nudge, and only when all of `_waiting_for` is satisfied. When it isn't, a nudge still works.
* The driver ends an assisted lane change by steering against it or signaling the other way. After that, or after signaling
  against the route, the route asks for nothing more until its next maneuver.
* WhiskersPilot moves left by itself only where nothing can be oncoming, which the driving model can't tell: for the route on
  motorways, on the turn signal alone also where the map shows a one-way road (roadd).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from types import SimpleNamespace

from opendbc.car.hyundai.values import HyundaiFlags
from openpilot.cereal import custom, log
from openpilot.common.constants import CV
from openpilot.common.hardware import PC
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.selfdrive.navigation.helpers import MAX_ADVANCE_SECONDS
from openpilot.whiskers import features
from openpilot.whiskers.route_turn import SIGNAL_DISTANCE as TURN_AHEAD_DISTANCE, SIGNAL_SECONDS as TURN_AHEAD_SECONDS, NoSignal

LaneChangeState = log.LaneChangeState
LaneChangeDirection = log.LaneChangeDirection
Side = custom.WhiskersLaneChange.Side
Waiting = custom.WhiskersLaneChange.Waiting

NONE, LEFT, RIGHT = "none", "left", "right"

# without a nudge
AUTO_SPEED_MIN = 40 * CV.MPH_TO_MS  # slower than this a turn signal more often means a turn
SIGNAL_STEADY = 1.0        # seconds of turn signal before anything moves
CLEAR_STEADY = 1.0         # seconds the lane has to be there and the blind spot empty
SLOWING = -1.0             # m/s^2; braking harder than this looks like a turn, not a lane change
CANCEL_FOR_CAR = 1.5       # seconds into a lane change in which a car appearing in the blind spot still stops it
SETTLE_SECONDS = 4.0       # between two lane changes

# for the route
REQUEST_SECONDS = 40.0     # start asking this long before the maneuver
REQUEST_MIN_DISTANCE = 400.0
REQUEST_MORE = 25.0        # s earlier for each further lane on a highway: asking, the signal, a gap, the nudge and the lane change itself
MOST_CHANGES = 3
TOO_LATE_SECONDS = 6.0     # closer than this, stay in the lane and let navd find another way
TOO_LATE_DISTANCE = 60.0
REQUEST_STEADY = 0.5       # seconds the need for a lane change has to last
SIGNAL_SECONDS = 5.0       # turn signal for a turn: this long before it...
SIGNAL_DISTANCE = 45.0     # ...and at least the 100 feet most states ask for
# Asking the driver for that signal, where the car can't put it on by itself. On drives 21 and 23 it was asked for 6 and 14 m behind the turn, when he let
# WhiskersPilot drive again, and 0.1 s after the signal had gone out that he had used to get into the exit lane
ASK_UNTIL = (15.0, 1.5)    # m and s before the turn: closer to it, it isn't asked for anew
SIGNALED = 10.0            # s after his own signal to that side it isn't either
SAME_PLACE = 50.0          # meters; a lane guide this close to the maneuver describes it

# maneuvers that need the lane on their side, and those that are signaled
OUTER_LANE_MANEUVERS = ('turn', 'end of road', 'off ramp', 'on ramp')
LANE_MANEUVERS = (*OUTER_LANE_MANEUVERS, 'fork')
SIGNAL_MANEUVERS = (*OUTER_LANE_MANEUVERS, 'exit roundabout', 'exit rotary')

# the lane beside the car, from the driving model
LINE_PROB = 0.5
LANE_WIDTH = (2.6, 4.8)
EDGE_STD = 1.0
LANE_HOLD = 0.3            # seconds; the model loses sight of a line for a frame or a few about ten times a minute
NEAR_POINTS = range(5, 11)  # model points about 5 to 20 m ahead


def turn_signals_supported(CP) -> bool:
  """Whether WhiskersPilot can work this car's turn signals. Upstream has the code for it on CAN FD Hyundais, by impersonating their
  parking-assist computer, but turns it on for no car, and there is no known way on the 2020 Sonata: it gets reminders to signal.
  See docs/whiskerspilot/LANE-CHANGES.md."""
  return CP.brand == "hyundai" and bool(CP.flags & HyundaiFlags.CANFD_ENABLE_BLINKERS)


def route_signals(sm) -> tuple[bool, bool]:
  """(left, right) turn signals WhiskersPilot wants on for the route, for controlsd."""
  side = str(sm['whiskersLaneChange'].signalRequest) if sm.alive['whiskersLaneChange'] and sm.valid['whiskersLaneChange'] else NONE
  return side == LEFT, side == RIGHT


def other(side: str) -> str:
  return {LEFT: RIGHT, RIGHT: LEFT}.get(side, NONE)


def near_offset(line) -> float:
  """How far right of the car a lane line or road edge is, a little ahead."""
  return sum(line.y[i] for i in NEAR_POINTS) / len(NEAR_POINTS) if len(line.y) > NEAR_POINTS[-1] else math.nan


class LaneView:
  """The lanes beside the car, from the model's lane lines and road edges."""

  def __init__(self):
    self.now = {LEFT: -1, RIGHT: -1}    # in this frame: at least this many; -1 when it can't be told
    self.count = {LEFT: -1, RIGHT: -1}  # the same, bridging moments in which it can't be told
    self.unsure = {LEFT: 0.0, RIGHT: 0.0}

  def update(self, model) -> None:
    self.now = self._look(model)
    for side, count in self.now.items():
      self.unsure[side] = self.unsure[side] + DT_MDL if count < 0 else 0.0
      if count >= 0 or self.unsure[side] > LANE_HOLD:
        self.count[side] = count

  def _look(self, model) -> dict[str, int]:
    lines, edges = [near_offset(line) for line in model.laneLines], [near_offset(edge) for edge in model.roadEdges]
    if len(lines) != 4 or len(edges) != 2:
      return {LEFT: -1, RIGHT: -1}
    probs, stds = list(model.laneLineProbs), list(model.roadEdgeStds)
    return {LEFT: self._lanes(-lines[1], -lines[0], -edges[0], probs[1], probs[0], stds[0]),
            RIGHT: self._lanes(lines[2], lines[3], edges[1], probs[2], probs[3], stds[1])}

  @staticmethod
  def _lanes(inner: float, outer: float, edge: float, inner_prob: float, outer_prob: float, edge_std: float) -> int:
    edge_known = edge_std < EDGE_STD and math.isfinite(edge)
    if edge_known and edge - inner < LANE_WIDTH[0] - 0.2:
      return 0  # the road ends before another lane would
    # a shoulder has no line on its far side
    if min(inner_prob, outer_prob) > LINE_PROB and LANE_WIDTH[0] < outer - inner < LANE_WIDTH[1]:
      return 1
    return -1

  def adjacent(self, side: str) -> bool:
    return self.count.get(side, -1) >= 1


@dataclass
class Guidance:
  """The route's next maneuver and lanes, brought up to now."""
  valid: bool = False
  type: str = ""
  modifier: str = ""
  text: str = ""
  distance: float = math.inf
  motorway: bool = False
  off_route: bool = False
  guides: list[tuple[float, list[bool]]] = field(default_factory=list)

  @staticmethod
  def from_messages(sm) -> Guidance:
    if not (sm.valid['navInstruction'] and sm.alive['navInstruction']):
      return Guidance()
    v_ego = max(float(sm['carState'].vEgo), 0.0)

    def traveled(service: str) -> float:
      age = (sm.logMonoTime['carState'] - sm.logMonoTime[service]) * 1e-9
      return v_ego * min(max(age, 0.0), MAX_ADVANCE_SECONDS)

    ni = sm['navInstruction']
    out = Guidance(True, ni.maneuverType, ni.maneuverModifier, ni.maneuverPrimaryText, float(ni.maneuverDistance) - traveled('navInstruction'))
    if sm.valid['whiskersNavState'] and sm.alive['whiskersNavState']:
      state = sm['whiskersNavState']
      gone = traveled('whiskersNavState')
      out.motorway, out.off_route = state.motorway, state.offRoute
      out.guides = [(g.distance - gone, list(g.valid)) for g in state.laneGuides]
    return out

  @property
  def side(self) -> str:
    return LEFT if 'left' in self.modifier or self.modifier == 'uturn' else RIGHT if 'right' in self.modifier else NONE

  @staticmethod
  def lanes_beside(lanes: LaneView, side: str, count: int) -> int:
    """How many lanes there are on that side of the car. The model sees one at most, so it says "at least". Where the road ends right beside the car on
    the other side, it is in the outermost of the lanes that the map counts there."""
    seen = lanes.count[side]
    return max(seen, count - 1) if seen > 0 and lanes.count[other(side)] == 0 else seen

  def lane_change(self, lanes: LaneView, v_ego: float) -> tuple[str, bool]:
    """(the way the route needs a lane change, whether it has to wait for an earlier exit to pass)."""
    side = self.side
    if not self.valid or side == NONE or self.type not in LANE_MANEUVERS or not math.isfinite(self.distance):
      return NONE, False
    if self.distance <= max(TOO_LATE_DISTANCE, TOO_LATE_SECONDS * v_ego):
      return NONE, False
    if side == LEFT and not self.motorway:
      return NONE, False  # what looks like a lane may be for oncoming traffic
    if lanes.count[side] < 1:
      return NONE, False

    def from_side(valid: list[bool]) -> list[bool]:
      return valid if side == LEFT else valid[::-1]

    here = [valid for distance, valid in self.guides if abs(distance - self.distance) < SAME_PLACE]
    if not self.motorway and not any(len(valid) > 1 for valid in here):
      return NONE, False  # off the highway a wide parking lane looks like a lane; the route has to know of a second one too
    if here:
      allowed = [i for i, valid in enumerate(from_side(here[0])) if valid]
    elif self.type in OUTER_LANE_MANEUVERS:
      allowed = [0]
    else:
      return NONE, False  # a fork without lane guidance: no telling which lanes go which way
    # lanes between the car's and the maneuver's side of the road
    ours = self.lanes_beside(lanes, side, len(here[0])) if here and self.motorway else lanes.count[side]
    if not allowed or ours <= max(allowed):
      return NONE, False
    changes = min(ours - max(allowed), MOST_CHANGES)
    if self.distance >= max(REQUEST_MIN_DISTANCE, (REQUEST_SECONDS + REQUEST_MORE * (changes - 1)) * v_ego):
      return NONE, False
    for distance, valid in self.guides:
      if 0.0 < distance < self.distance - SAME_PLACE:
        lane = from_side(valid)
        if ours - 1 < len(lane) and not lane[ours - 1]:
          return side, True
    return side, False

  def signaled_turn(self, seconds: float, distance: float, v_ego: float) -> str:
    """The side to signal for a turn that is this close."""
    if self.valid and self.type in SIGNAL_MANEUVERS and -15.0 < self.distance < max(distance, seconds * v_ego):
      return self.side
    return NONE


@dataclass
class Settings:
  auto: bool = False
  route: bool = False
  signals: bool = False

  @staticmethod
  def read(params: Params) -> Settings:
    return Settings(params.get_bool("WhiskersAutoLaneChange"), params.get_bool("WhiskersRouteLaneChange"), params.get_bool("WhiskersTurnSignals"))

  @property
  def any(self) -> bool:
    return self.auto or self.route or self.signals


class LaneChangeAssist(DesireHelper):
  def __init__(self, CP, params: Params | None = None):
    super().__init__()
    self.sim_blind_spots = PC and bool(os.environ.get("WHISKERS_SIM_BSM"))  # the simulated car has no sensors
    self.blind_spots_watched = False
    self.one_way = False         # the map shows a road without oncoming traffic
    self.signals_supported = turn_signals_supported(CP)
    self.params = params if params is not None else Params()
    self.settings = Settings()
    pause = float(features.value(self.params, "WhiskersSignalPause")) * CV.MPH_TO_MS  # like controlsd, once a drive
    if pause:  # below it the driver steers for a corner; from there on the signal is for the lane, also below upstream's 20 mph
      self.speed_min = min(self.speed_min, pause)
    self.frame = 0
    self.signal_for_turn = False  # from modeld: the driver signals for a turn of the route that is here
    self.lanes = LaneView()
    self._forget()

  def _forget(self) -> None:
    """Nothing is pending, and no turn signal has been seen."""
    # the turn signal now on
    self.signal = NONE
    self.signal_time = 0.0
    self.used_signal = NONE      # the one that started the last lane change, nudged or not: the driver's next one needs a new signal
    self.early_signal = False    # it was on while WhiskersPilot wasn't steering, so it wasn't meant for WhiskersPilot
    self.signal_ours = False     # it came on because WhiskersPilot asked the car to
    self.braked = False
    self.clear_time = 0.0
    self.since_signal = {LEFT: math.inf, RIGHT: math.inf}  # s since the driver last had it on
    # the lane change under way
    self.assisted = False        # started without a nudge
    self.assisted_time = 0.0
    self.since_change = math.inf
    self.waiting = "nothing"
    self.armed = False
    self._forget_route()
    self.declined = False        # by the driver, until the next maneuver
    self.maneuver: tuple[str, str, str] = ("", "", "")
    self.maneuver_distance = math.inf

  def _forget_route(self) -> None:
    self.request = NONE
    self.request_time = 0.0
    self.request_waits = False   # for an earlier exit
    self.turn = NONE             # turn to signal for now
    self.asking = False          # the driver, for that signal

  @property
  def changing(self) -> bool:
    return bool(self.lane_change_state == LaneChangeState.laneChangeStarting)

  @property
  def change_side(self) -> str:
    return LEFT if self.lane_change_direction == LaneChangeDirection.left else RIGHT

  # what the driver and the car are doing

  def _track_signal(self, CS, lateral_active: bool) -> None:
    signal = LEFT if CS.leftBlinker and not CS.rightBlinker else RIGHT if CS.rightBlinker and not CS.leftBlinker else NONE
    if signal != self.signal:
      self.signal_ours = signal != NONE and self.controls_signals and signal == self.wanted_signal[0]
      self.signal, self.signal_time = signal, 0.0
      self.braked = self.early_signal = False
    else:
      self.signal_time += DT_MDL
    self.early_signal |= signal != NONE and not lateral_active
    for side in self.since_signal:
      self.since_signal[side] = 0.0 if side == signal and not self.signal_ours else self.since_signal[side] + DT_MDL
    if not (CS.leftBlinker or CS.rightBlinker) or self.signal == other(self.used_signal):
      self.used_signal = NONE  # hazard lights in between don't make it a new one
    self.braked |= bool(CS.brakePressed)

  @staticmethod
  def _steers_against(CS, side: str) -> bool:
    return bool(CS.steeringPressed and ((side == LEFT and CS.steeringTorque < 0) or (side == RIGHT and CS.steeringTorque > 0)))

  @staticmethod
  def _blind_spot(CS, side: str) -> bool:
    return bool((side == LEFT and CS.leftBlindspot) or (side == RIGHT and CS.rightBlindspot))

  # what the route needs

  def _track_route(self, guidance: Guidance, v_ego: float) -> None:
    maneuver = (guidance.type, guidance.modifier, guidance.text)
    if maneuver != self.maneuver or guidance.distance > self.maneuver_distance + SAME_PLACE:
      self.declined = False
    self.maneuver, self.maneuver_distance = maneuver, guidance.distance

    wanted, waits = NONE, False
    if self.settings.route and v_ego >= self.speed_min and not self.declined and not self.changing and self.since_change >= SETTLE_SECONDS:
      wanted, waits = guidance.lane_change(self.lanes, v_ego)
    if self.declined or self.changing:
      self.request, self.request_time = NONE, 0.0
    elif wanted == self.request:
      self.request_time = min(self.request_time + DT_MDL, REQUEST_STEADY)
    else:  # one frame without a lane line is not the end of a request
      self.request_time -= DT_MDL
      if self.request_time <= 0.0:
        self.request, self.request_time = wanted, 0.0
    self.request_waits = waits
    self.turn = guidance.signaled_turn(SIGNAL_SECONDS, SIGNAL_DISTANCE, v_ego) if self.settings.signals else NONE
    self.asking = (self.turn != NONE and not guidance.off_route and guidance.distance > (0.0 if self.asking else max(ASK_UNTIL[0], ASK_UNTIL[1] * v_ego)) and
                   self.since_signal[self.turn] > SIGNALED)

  @property
  def requested(self) -> str:
    """The lane change the route asks for, once it is sure and no earlier exit is in the way."""
    return self.request if self.request_time >= REQUEST_STEADY and not self.request_waits else NONE

  @property
  def controls_signals(self) -> bool:
    return self.settings.signals and self.signals_supported

  @property
  def wanted_signal(self) -> tuple[str, bool]:
    """(the turn signal WhiskersPilot needs, whether it is for a turn)."""
    if self.changing and self.signal_ours:
      return self.change_side, False  # until the lane change is done
    if self.requested != NONE:
      return self.requested, False
    return self.turn, self.turn != NONE

  # deciding

  def _waiting_for(self, CS, guidance: Guidance) -> str | None:
    """What keeps the signaled lane change from starting without a nudge. None when a nudge is simply how it is done."""
    if self.early_signal:
      return None
    by_route = self.request == self.signal and self.request_time >= REQUEST_STEADY
    if not (by_route or (self.settings.auto and self.signal != self.used_signal)):
      return None
    if by_route and self.request_waits:
      return "exit"
    if not self.settings.auto:
      return None  # the nudge confirms it
    if not by_route and guidance.signaled_turn(TURN_AHEAD_SECONDS, TURN_AHEAD_DISTANCE, CS.vEgo) == self.signal:
      return "turn"
    if not self.blind_spots_watched:
      return "blindSpotSensors"
    if self.signal == LEFT and not (self.one_way or guidance.motorway):
      return "oncoming"
    if CS.vEgo < (self.speed_min if by_route else AUTO_SPEED_MIN):
      return "speed"
    if self.braked or CS.aEgo < SLOWING:
      return "slowing"
    if self._blind_spot(CS, self.signal):
      return "blindSpot"
    if not self.lanes.adjacent(self.signal):
      return "lane"
    return "nothing"

  def _cancelled(self, CS) -> bool:
    """Whether an assisted lane change has to stop."""
    # when the driver switches sides, some cars report both signals for a moment
    other_signal = CS.rightBlinker if self.change_side == LEFT else CS.leftBlinker
    if self._steers_against(CS, self.change_side) or other_signal:
      self.declined = True
      return True
    return self.assisted_time < CANCEL_FOR_CAR and self._blind_spot(CS, self.change_side)

  def update(self, carstate, lateral_active, lane_change_prob, model=None, sm=None):
    if self.frame % round(1 / DT_MDL) == 0:
      settings = Settings.read(self.params)
      if settings != self.settings:
        self._forget()
      self.settings = settings
    self.frame += 1
    if not self.settings.any or model is None or sm is None:
      super().update(NoSignal(carstate) if self.signal_for_turn else carstate, lateral_active, lane_change_prob)
      return

    guidance = Guidance.from_messages(sm)
    self.blind_spots_watched = self.sim_blind_spots or bool(sm.alive['whiskersCarState'] and sm.valid['whiskersCarState'] and
                                                            sm['whiskersCarState'].blindSpotsWatched)
    self.one_way = bool(sm.alive['whiskersRoad'] and sm.valid['whiskersRoad'] and sm['whiskersRoad'].oneWay)
    self.lanes.update(model)
    self.since_change += DT_MDL
    self._track_signal(carstate, lateral_active)
    if lateral_active:
      self._track_route(guidance, carstate.vEgo)
      if self.request != NONE and self.signal == other(self.request):
        self.declined = True  # the driver is going the other way
        self._forget_route()
    else:
      self._forget_route()

    waiting = self._waiting_for(carstate, guidance) if self.signal != NONE and lateral_active else None
    clear = self.blind_spots_watched and self.lanes.adjacent(self.signal) and not self._blind_spot(carstate, self.signal)
    self.clear_time = self.clear_time + DT_MDL if clear else 0.0
    self.waiting = waiting or "nothing"
    ready = waiting == "nothing" and not self._steers_against(carstate, self.signal)
    go = (ready and self.lane_change_state == LaneChangeState.preLaneChange and self.signal_time >= SIGNAL_STEADY and
          self.clear_time >= CLEAR_STEADY and self.since_change >= SETTLE_SECONDS and self.lanes.now[self.signal] >= 1)

    CS = SimpleNamespace(vEgo=carstate.vEgo, leftBlinker=carstate.leftBlinker, rightBlinker=carstate.rightBlinker,
                         leftBlindspot=carstate.leftBlindspot, rightBlindspot=carstate.rightBlindspot,
                         steeringPressed=carstate.steeringPressed, steeringTorque=carstate.steeringTorque)
    if (self.signal_for_turn and self.request != self.signal) or (self.signal_ours and (self.changing or self.wanted_signal != (self.signal, False))):
      # WhiskersPilot's own signal, for a turn, no longer needed, or for the lane change under way. Upstream must not take it for
      # the driver asking for another lane change, least of all because a pending one keeps the lamp on.
      CS.leftBlinker = CS.rightBlinker = False
    elif go:
      self.prev_steering_pressed = False  # the nudge upstream waits for
      CS.steeringPressed, CS.steeringTorque = True, 1.0 if self.signal == LEFT else -1.0

    cancel = self.assisted and self._cancelled(carstate)
    was_changing, was_pending = self.changing, self.lane_change_state == LaneChangeState.preLaneChange
    super().update(CS, lateral_active and not cancel, lane_change_prob)

    if self.changing and was_pending:
      self.assisted, self.assisted_time = go, 0.0
      self.used_signal = self.signal
    elif self.changing:
      self.assisted_time += DT_MDL
    elif was_changing:
      self.assisted, self.since_change = False, 0.0
    self.armed = ready and self.lane_change_state == LaneChangeState.preLaneChange

  def fill(self, message) -> None:
    """The WhiskersLaneChange message, for controlsd (lamps), selfdrived (alerts) and the UI."""
    signal, for_turn = self.wanted_signal
    message.routeRequest = self.request
    message.signalRequest = signal if self.controls_signals else NONE
    message.signalPrompt = signal if self.signal == NONE and not self.controls_signals and (self.asking or not for_turn) else NONE
    message.forTurn = for_turn
    message.armed = self.armed
    message.waitingFor = self.waiting
    message.assisted = self.assisted
    message.lanesLeft, message.lanesRight = self.lanes.count[LEFT], self.lanes.count[RIGHT]
