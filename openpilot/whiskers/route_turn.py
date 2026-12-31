"""Turns of the route at corners: slow down for them in time, and try them (WhiskersPilot).

Until 2026-12-29 nothing slowed down for a turn of the route. On a drive the car went toward a right angle with 33 mph, 64 m before it, and the driving model
planned straight on. A second after the driver had braked it planned the turn. In turns that the car had slowed for by itself, it made them.

Three settings:

* WhiskersTurnSpeed: slows down to what the steering can do in the turn, some 8 to 12 mph at a right angle, and holds that until the model's path is
  straight again. Only when the turn is meant, see Meant. In three of 28 the driver went another way, at 30 mph and more, so for the route alone it only
  slows gently, to 23 mph at least, and lets go 30 m before the turn.
* WhiskersTryTurns: tells the driving model to turn, with the input it was trained with for that. Without it the model often goes straight on.

* WhiskersFinishTurn: the driver begins the turn, with the steering paused for the signal, and lets go. From FINISH_FROM degrees on it is given back.

Why the third setting: from a stop the model begins the turn at the wrong place by a few meters, and then leaves the road. In 9 simulated starts at five
recorded corners it made 3 turns by itself, and none when it was told to turn. Stopping 2 m earlier or later decided it. With this
setting, all of it simulated: when the driver let go at 50 degrees it finished 6 of 6 starts at the same corners, 0.2 to 2.7 m beside his way. At 35
degrees only 4 of 8: the wheel goes back a little before the steering is there, and the model then makes too much of it.

What the second one needs, because the model then turns even where it would have stopped: with a recorded red light ahead it stood by itself, and drove
through the light once it had been told to turn. So it is told only

* with the driver's own turn signal on, like a lane change: the signal says that the way is clear;
* once the driver has held the gas there for GO_SECONDS. At a stop sign that is after the car has stood, elsewhere also while it rolls. The gas
  says that the way is clear, which the car can't see, so it then turns however tight it is. The operator, 2026-12-30: "it waits for your gas as
  confirmation its good to attempt the turn (EVEN IF TIGHT)". If the car has to stand again, as in a queue, it takes the gas again.
* A tap only moves the car up. On 2026-12-31 he tapped it for 0.7 s at a red light and for 1.2 s in front of a road, to see more.
* The brake takes it back, and the next go takes the gas anew.
* Also where the map has neither a light nor a sign. Until then it turned there without being asked: on that same drive it would have done so at 8 mph, out of
  a parking lot onto a road.
* To the left at a light only once the model doesn't want to stand there any more: the gas alone could be for moving up at a red one.

The signal can be on all the time: Pause Steering on Signal leaves the steering alone for a turn that WhiskersPilot is going to make.

NextTurn is what plannerd, modeld and selfdrived share: the turn, from navd's messages once a second and the wheels in between.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers import features
from openpilot.whiskers.steering_torque import TorqueLimit

SPEED_PARAM = "WhiskersTurnSpeed"
TRY_PARAM = "WhiskersTryTurns"
FINISH_PARAM = "WhiskersFinishTurn"
SERVICES = ['whiskersNavState', 'navInstruction']

NONE, LEFT, RIGHT = 0, -1, 1

# which turns
MANEUVERS = ('turn', 'end of road')
LEAST_HEADING = 45.0     # degrees; less is a bend
WIDEST = 25.0            # m
SAME_PLACE = 35.0        # m between the maneuver and the middle of the turn in the map's lines
STALE_SECONDS = 3.0      # navd sends once a second
GPS_SHARE = 0.5          # of what a new message changes, so that its error doesn't jerk
PAST = 25.0              # m after its end, a turn is over in any case

# whether it is meant
MEANT_SECONDS = 7.0      # a turn signal this long before a turn that way, or...
MEANT_DISTANCE = 100.0   # ...this close to it, is for the turn
PLANNED = 0.35           # of the turn that the model's path has in it
LETTING_GO = 1.0         # s without signal and path until it isn't meant any more

# the speed
LATERAL = 1.5            # m/s^2 for the radius from the map, before the model has a path through the turn: 9 mph for 10 m, 10 for 13, 12 for 18
SPEEDS = (3.6, 8.0)      # m/s, never slower for a turn, and never faster in one: 8 and 18 mph
COMMITTED = 0.6          # of the turn is in the model's path: from then on that path says how tight it is. The map makes wide corners too tight
LOOK = 2.5               # s of that path...
TIGHT_FOR = 5            # ...and so many of its points in a row are the tight part
START = 1.0              # m/s^2, begin when slowing down in time takes this much...
HARDEST = 2.3            # ...and never ask for more
HARDEST_IN_TURN = 1.2
ALONE = 1.0              # with only the route's word for it: never harder than this...
ALONE_SPEED = 10.5       # ...never below this, 23 mph...
ALONE_UNTIL = 30.0       # ...and not any more this many meters before the turn. By then a signal or the model's path has said it
OUT = 1.2                # m/s^2 at most, while it is still turning
JERK = (2.5, 1.5)        # m/s^3, on and off
BEFORE = 4.0             # m before the turn starts, where the speed should be reached
EASE = 1.0               # 1/s, the last bit of it gently
STRAIGHT = 12.0          # degrees that are left in the model's path when the turn is done
MIN_OVER = 0.7           # m/s

# The driver's gas in front of a turn or in it. The first three times that this rule slowed the car on the road, on 2026-12-30, he answered with the gas each
# time: it looked at the map only while it had the speed. When he let go of a pedal it began with the turn from before it, one that he had passed long ago,
# or anew in a turn that was over. That is what watch() is for
GAS_SPEED = 9.5          # m/s, 21 mph: the map's radius asks for no less than this after it, only the model's path does
GAS_NEAR = 10.0          # m before the turn: from here on the gas is for it, also when nothing had slowed down yet
SAME_TURN = 35.0         # m before the turn, where counting what the car has turned begins, and that a turn can jump away without being another one
BEGUN = 20.0             # degrees that the car has turned: it is in the turn, also where the map has it a little farther ahead

# what the Sonata's steering motor can hold in a slow turn, from the ones it made without a hand on drives 7 and c to f, 2026-12:
# torque = 120 + 80 * sideways acceleration + 1.0 * degrees at the wheel
MOTOR = (120.0, 80.0, 1.0)
USUAL_TORQUE = 384.0
HOLDS = (0.6, 1.9)       # m/s^2, not less and not more

# telling the model
TELL_DISTANCE = 40.0     # m before the turn. Of four recorded turns the model then made two, with 60 one: it turned too early. With 25 it was too late for one
TELL_SPEED = 13.5        # m/s; faster, the car isn't going to make it
SIGNAL_SECONDS = 12.0     # the driver's signal this close to a turn that way is for the turn, and not for a lane change
SIGNAL_DISTANCE = 200.0  # m
CLEAR = (30.0, 15.0)     # m before the turn's start and after its end in which a light or a sign belongs to it
GO_SECONDS = 1.5         # s that the gas is held for a go. Taps to move up took 0.7 and 1.2 s, his real starts 3 s and more
BEGUN_AT = 5.0           # m into the turn, where nobody has to be asked for the gas any more
STOPS = 2.5              # m/s; a path that is slower than this before the corner is one that stops
STOOD = 0.3              # m/s
STOOD_DISTANCE = 25.0    # m before the turn; standing farther away was for something else
MAP_STALE = 3.0

# finishing the driver's
FINISH_FROM = 45.0       # degrees that the car has turned
NEARLY_DONE = 15.0       # degrees that are left: the model doesn't have to plan those


@dataclass(frozen=True)
class Turn:
  start: float           # m ahead
  end: float
  radius: float          # m
  side: int              # LEFT or RIGHT
  heading: float         # degrees, positive


def signal_side(CS) -> int:
  return LEFT if CS.leftBlinker and not CS.rightBlinker else RIGHT if CS.rightBlinker and not CS.leftBlinker else NONE


class NextTurn:
  """The next turn of the route at a corner, if there is one."""
  def __init__(self, dt: float):
    self.dt = dt
    self.turn: Turn | None = None
    self.age = math.inf

  def _read(self, sm) -> Turn | None:
    state, instruction = sm['whiskersNavState'], sm['navInstruction']
    if state.offRoute or not sm.valid['whiskersNavState']:
      return None
    old, found = self.turn, None
    if sm.valid['navInstruction'] and instruction.maneuverType in MANEUVERS:
      for t in state.turns:
        if not all(map(math.isfinite, (t.start, t.end, t.radius, t.heading))) or abs(t.heading) < LEAST_HEADING or not 0 < t.radius <= WIDEST:
          continue
        side = RIGHT if t.heading > 0 else LEFT
        said = LEFT if 'left' in instruction.maneuverModifier else RIGHT if 'right' in instruction.maneuverModifier else NONE
        if side == said and abs((t.start + t.end) / 2 - instruction.maneuverDistance) < SAME_PLACE:
          found = Turn(t.start, t.end, t.radius, side, abs(t.heading))
          break
    if old is not None and old.start < 10.0 and (found is None or found.start > old.end + 10.0):
      return old if old.end > -PAST else found  # the car is in it, and navd already talks about the next one
    if found is not None and old is not None and old.side == found.side and abs(found.start - old.start) < SAME_PLACE:
      moved = GPS_SHARE * (found.start - old.start)
      return replace(found, start=old.start + moved, end=old.start + moved + found.end - found.start)
    return found

  def update(self, sm, v_ego: float) -> Turn | None:
    self.age += self.dt
    if self.turn is not None:
      moved = max(v_ego, 0.0) * self.dt
      self.turn = replace(self.turn, start=self.turn.start - moved, end=self.turn.end - moved)
    if sm.updated['whiskersNavState']:
      self.age = 0.0
      self.turn = self._read(sm)
    if self.age > STALE_SECONDS or (self.turn is not None and self.turn.end < -PAST):
      self.turn = None
    return self.turn


def planned_share(model, turn: Turn, turned: float = 0.0) -> float:
  """How much of the turn is in the model's path. The car may already be in it: then only the rest can be. turned: degrees that it has done for sure."""
  x, heading = model.position.x, model.orientation.z
  if len(x) < 2 or len(heading) != len(x):
    return 0.0
  left = min(turn.heading * min(max(turn.end, 0.0) / max(turn.end - turn.start, 1.0), 1.0), turn.heading - turned)
  return math.degrees(max(turn.side * h for h in heading)) / max(left, 20.0)


class Meant:
  """Whether the car is going to take this turn: the driver signals that way, or the driving model plans it. Signaling the other way says no."""
  def __init__(self, dt: float):
    self.dt = dt
    self.since = math.inf

  def update(self, turn: Turn | None, CS, model, v_ego: float) -> bool:
    self.since += self.dt
    if turn is None:
      self.since = math.inf
      return False
    signal = signal_side(CS)
    if signal == -turn.side:
      self.since = math.inf
    elif (signal == turn.side and turn.start < max(MEANT_DISTANCE, MEANT_SECONDS * v_ego)) or planned_share(model, turn) > PLANNED:
      self.since = 0.0
    return self.since < LETTING_GO or (turn.start < 0.0 and self.since < math.inf)


class TurnSpeed:
  """One of the sources in slowdowns.py."""
  hold = False

  def __init__(self, CP, dt: float):
    self.dt = dt
    self.torque = USUAL_TORQUE * TorqueLimit(CP).at(0.0)
    self.wheel = math.degrees(CP.steerRatio) if CP.steerRatio > 0 else math.degrees(15.3)
    self.wheelbase = CP.wheelbase if CP.wheelbase > 0 else 2.84
    self.next, self.meant = NextTurn(dt), Meant(dt)
    self.turned = self.gas = False
    self.done = 0.0  # degrees that the car has turned that way
    self.last: Turn | None = None
    self.reset()

  def reset(self) -> None:
    """The turn itself isn't forgotten: a driver who gives gas in it is still in it, or past it, when he lets go."""
    self.accel: float | None = None
    self.active = False
    self.speed = self.distance = 0.0
    self.why = ""

  def _follow(self, sm, v_ego: float) -> tuple[Turn | None, bool, bool]:
    """(the turn, whether it is meant, whether the car is turning), and how far it has come in it"""
    model = sm['modelV2']
    turn, last = self.next.update(sm, v_ego), self.last
    meant = self.meant.update(turn, sm['carState'], model, v_ego)
    if turn is None or last is None or turn.side != last.side or turn.start > last.start + SAME_TURN:
      # another one. Slowing down for the last one isn't slowing down for this one: it held the car back for 40 s, from 759 m before the next turn on
      self.active = self.turned = self.gas = False
      self.done = 0.0
    self.last = turn
    turning = turn is not None and turn.side * model.action.desiredCurvature > 0.02
    if turn is not None:
      if turn.start < SAME_TURN:
        self.done = max(self.done + math.degrees(turn.side * sm['controlsState'].curvature * max(v_ego, 0.0) * self.dt), 0.0)
      self.turned = turn.start < 10.0 and (self.turned or turning)
    return turn, meant, turning

  def watch(self, sm, v_ego: float) -> None:
    """With every plan while the driver has the speed"""
    was_active = self.active
    turn, _, _ = self._follow(sm, v_ego)
    if turn is not None and sm['carState'].gasPressed and (was_active or turn.start < GAS_NEAR):
      self.gas = True

  def _holds(self, curvature: float) -> float:
    """m/s: the fastest that the motor can hold the wheel in a turn this tight"""
    curvature = max(curvature, 1e-3)
    at_wheel = math.atan(self.wheelbase * curvature) * self.wheel
    lateral = (self.torque - MOTOR[0] - MOTOR[2] * at_wheel) / MOTOR[1]
    return math.sqrt(min(max(lateral, HOLDS[0]), HOLDS[1]) / curvature)

  def _target(self, turn: Turn, model) -> float:
    most = GAS_SPEED if self.gas else SPEEDS[1]
    if len(model.orientationRate.z) == len(model.velocity.x) == len(ModelConstants.T_IDXS) and planned_share(model, turn, self.done) > COMMITTED:
      far = LOOK if turn.start < 5.0 else 2 * LOOK
      path = [turn.side * r / max(v, 1.0) for t, r, v in zip(ModelConstants.T_IDXS, model.orientationRate.z, model.velocity.x, strict=True) if t <= far]
      speed = self._holds(max(sum(path[i:i + TIGHT_FOR]) / TIGHT_FOR for i in range(len(path) - TIGHT_FOR + 1)))
    elif self.gas:
      return GAS_SPEED
    else:
      speed = math.sqrt(LATERAL * turn.radius)
    return float(np.clip(speed, SPEEDS[0], most))

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    model = sm['modelV2']
    turn, meant, turning = self._follow(sm, v_ego)
    wanted = None
    if turn is not None and sm.valid['modelV2'] and (meant or (turn.start > ALONE_UNTIL and signal_side(sm['carState']) != -turn.side)):
      target, ahead = self._target(turn, model), turn.start - BEFORE
      required = (v_ego ** 2 - target ** 2) / (2 * max(ahead, 1.0))
      left = math.degrees(max((turn.side * h for h in model.orientation.z), default=0.0))
      if ahead > 0 and not (self.turned and self.done > BEGUN):
        if self.active or (v_ego > target + MIN_OVER and required >= START):
          if not meant:
            target, required = max(target, ALONE_SPEED), min(required, ALONE)
          wanted = -min(required, HARDEST, (v_ego - target) * EASE) if v_ego > target else min((target - v_ego) * 0.6, OUT)
      elif turning or (turn.end > 0 and not (self.turned and left < STRAIGHT)):
        wanted = float(np.clip((target - v_ego) * 0.6, -HARDEST_IN_TURN, OUT))
      self.speed, self.distance = target, max(ahead, 0.0)
    if wanted is not None and not self.active:
      self.why = f"{'left' if turn.side == LEFT else 'right'} turn of {round(turn.radius)} m in {round(turn.start)} m"
    self.active = wanted is not None
    if wanted is None:
      if self.accel is None:
        return None
      self.accel += JERK[1] * self.dt
      if self.accel >= planned:
        self.accel = None
      return self.accel
    if self.accel is None:
      self.accel = min(planned, max(a_ego, -0.5))
    step = JERK[0] * self.dt
    self.accel = float(np.clip(wanted, min(self.accel, max(planned, wanted)) - step, self.accel + JERK[1] * self.dt))
    return self.accel

  def fill(self, wish) -> None:
    wish.active, wish.why, wish.accel = self.active, self.why, self.accel if self.accel is not None else 0.0
    if self.active:
      wish.speed, wish.distance = self.speed, self.distance


class TurnDesire:
  """In modeld: tells the driving model to turn, and keeps a turn signal for a turn from being taken for a lane change."""
  def __init__(self, params: Params):
    self.tries = self.finishes = self.on = False
    try:
      self.tries = features.on(params, TRY_PARAM)
      self.finishes = features.on(params, FINISH_PARAM)
      self.on = self.tries or self.finishes or features.on(params, SPEED_PARAM)
    except Exception:
      cloudlog.exception("route_turn: no settings, and off for this drive")
    self.next = NextTurn(DT_MDL)
    self.map_age = math.inf
    self.stood = False
    self.go = False       # the driver's gas has said that the way is clear
    self.gas = True       # it was pressed in the last frame, without the brake
    self.held = -1.0      # s that it has been held for this turn; less than 0: not pressed, or since before the turn was near
    self.told = NONE
    self.takes = False    # the driver's signal is for a turn that WhiskersPilot is going to make...
    self.waits = False    # ...once the gas is pressed
    self.finish = False   # the driver has begun it, and the model plans the rest
    self.done = 0.0       # degrees that the car has turned in it
    self.last: Turn | None = None

  def _corner(self, sm, turn: Turn) -> set[str] | None:
    """What stands at the corner. None: nobody knows, without the map."""
    if self.map_age > MAP_STALE or not sm.valid['whiskersMapInfo']:
      return None
    return {str(s.kind) for s in sm['whiskersMapInfo'].stops
            if turn.start - CLEAR[0] < s.distance - sm['carState'].vEgo * self.map_age < turn.end + CLEAR[1]} & {'signal', 'stopSign', 'railroad'}

  def _listen_for_gas(self, CS, turn: Turn | None, corner: set[str] | None) -> None:
    down = CS.gasPressed and not CS.brakePressed
    pressed, self.gas = down and not self.gas, down
    if turn is None or turn.start > TELL_DISTANCE or turn.end < 0.0 or CS.brakePressed:
      self.go, self.held = False, -1.0
    elif not down:
      self.held = -1.0
      self.go = self.go and CS.vEgo >= STOOD
    elif pressed or (self.held < 0.0 and self.stood):
      self.held = 0.0
    elif self.held >= 0.0:
      self.held += DT_MDL
      self.go = self.go or (self.held >= GO_SECONDS and (self.stood or corner in ({'signal'}, set())))

  def _may_finish(self, sm, model, turn: Turn | None, sees_route: bool) -> bool:
    last, self.last = self.last, turn
    if turn is None or last is None or turn.side != last.side or turn.start > last.start + SAME_TURN or turn.start > SAME_TURN:
      self.done = 0.0
      return False
    self.done = max(self.done + math.degrees(turn.side * sm['controlsState'].curvature * max(sm['carState'].vEgo, 0.0) * DT_MDL), 0.0)
    if not (self.finishes and sees_route and model is not None and signal_side(sm['carState']) == turn.side and self.done >= FINISH_FROM):
      return False
    return turn.heading - self.done < NEARLY_DONE or planned_share(model, turn, self.done) > COMMITTED

  def _stops(self, model, turn: Turn) -> bool:
    if len(model.velocity.x) != len(model.position.x) or len(model.position.x) < 2 or model.action.shouldStop:
      return True
    before = [v for x, v in zip(model.position.x, model.velocity.x, strict=True) if x < max(turn.start, 0.0) + 2.0]
    return min(before, default=0.0) < STOPS or float(model.position.x[-1]) < turn.start

  def update(self, sm, model, lat_active: bool, sees_route: bool, signal_ours: bool = False) -> int:
    """With every picture. model: the last message about the one before. sees_route: the driving model that runs has the route's map. The usual one doesn't
    know where the corner is, and nobody has tried telling it. signal_ours: WhiskersPilot asked the car for the signal, not the
    driver. Returns the desire for the next picture, or none."""
    if not self.on:
      return log.Desire.none
    CS, self.takes, self.waits = sm['carState'], False, False
    v = max(CS.vEgo, 0.0)
    self.map_age = 0.0 if sm.updated['whiskersMapInfo'] else self.map_age + DT_MDL
    turn = self.next.update(sm, v)
    self.finish = self._may_finish(sm, model, turn, sees_route)
    if turn is None or turn.start > STOOD_DISTANCE:
      self.stood = False
    elif v < STOOD:
      self.stood = True
    corner = self._corner(sm, turn) if turn is not None else set()
    self._listen_for_gas(CS, turn, corner)
    tell = NONE
    asked = signal_side(CS) if not signal_ours else NONE
    tries = self.tries and sees_route and lat_active
    if self.tries and sees_route and turn is not None and asked == turn.side and turn.end > 0.0 and self.for_turn(CS):
      self.takes = True
      self.waits = (corner == {'signal'} or self.stood or (corner == set() and turn.start < TELL_DISTANCE)) and not self.go and turn.start > -BEGUN_AT
    if tries and turn is not None and asked == turn.side and turn.end > 0.0 and turn.start < TELL_DISTANCE and v < TELL_SPEED:
      # once it is told, it stays told: the model only hears the beginning. Standing and the brake end it
      moving = v > 2 * STOOD and not CS.brakePressed
      red = turn.side == LEFT and corner is not None and 'signal' in corner and (model is None or self._stops(model, turn))
      if moving and (self.told == turn.side or (self.go and not red)):
        tell = turn.side
    self.told = tell
    return {NONE: log.Desire.none, LEFT: log.Desire.turnLeft, RIGHT: log.Desire.turnRight}[tell]

  def for_turn(self, CS) -> bool:
    """Whether the turn signal is for the route's turn, and not for a lane change."""
    turn = self.next.turn
    return bool(self.on and turn is not None and signal_side(CS) == turn.side and turn.start < max(SIGNAL_DISTANCE, SIGNAL_SECONDS * CS.vEgo))


class NoSignal:
  """carState as if no turn signal were on, for the lane change logic."""
  leftBlinker = rightBlinker = False

  def __init__(self, CS):
    self._CS = CS

  def __getattr__(self, name):
    return getattr(self._CS, name)
