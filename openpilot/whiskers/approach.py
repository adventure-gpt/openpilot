"""One rule for everything the car slows down for: stops, curves and cars ahead, and for not dawdling when there is nothing (WhiskersPilot).

Why: on the operator's first drives (2026-12-28, 86 minutes engaged) the driving model's own plan showed a stop 100 m ahead and more, while the
acceleration it asked for stayed at -0.1 to -0.6 m/s^2 and only came to -2 in the last 40 m. It also rolled through stops, and held 4 to 7 mph under
the set speed for a third of the first drive, on clear road. The brakes and the engine did what they were asked. docs/whiskerspilot/APPROACH.md.

Approach is part of the longitudinal planner. cap() is the most acceleration that stops, curves and the car ahead allow. It never asks for more than
the plan, and never for more braking than HARDEST. floor() is the only thing here that speeds up, and it limits the model alone, before the planner
takes the lowest of model, cruise and lead: it can't pass the set speed or overrule the lead planner. It says nothing while cap() has any reason.

Each part has its own setting. With all of them off the planner doesn't use this at all.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers import features

T = np.array(ModelConstants.T_IDXS)
HARDEST = 2.5            # m/s^2 of braking. More is the planner's and Stronger Emergency Braking's business
JERK_ON, JERK_OFF = 1.5, 2.0  # m/s^3

# braking evenly for what the model plans
PLAN_FROM = 14           # index in the plan, 1.9 s on: nearer points say what the model does now, not what it is coming to
EVEN_START = 0.6         # m/s^2, begin when an even slowdown takes this much...
EVEN_KEEP = 0.3          # ...and go on until it takes less than this
AGREED = 6               # frames in a row that have to say so. The mildest of them counts
WORTH = 2.0              # m/s, smaller slowdowns are left to the model

# curves
# m/s^2 sideways, by how many seconds ahead the bend is. curve_speed.py steps in at 2.8. The farther ahead, the straighter the model plans a bend: on
# the first drives a plan showed 1.4 to 2.0 five seconds before bends that came to 2.3 to 3.2
LATERAL = np.interp(T, [1.5, 4.0], [1.9, 1.4])
CURVE_START = 0.35       # m/s^2
CURVE_HARDEST = 1.5
CURVE_MIN = 5.0          # m/s, never slower than this for a curve
CURVE_POINTS = 28        # of the plan, 7.7 s

# a complete stop
# m/s, a plan that comes down to this is a stop. The model plans to roll through many: on the first drives every plan this low, some 20 places, was at a
# red light, a stop sign or the end of a road, and one that stops completely (0.7) came only 8 to 17 m before the line. Corners without a stop are
# taken at 3 and more
STOP_PLANNED = 2.0
STOP_SLOWER = 0.7        # and only if it comes down to this share of the speed, or pulling away slowly would be a stop too
STOP_PLANNED_MAP = 4.5   # m/s, instead of STOP_PLANNED with a stop sign on the map at that place
STOP_WITHIN = 45.0       # m, farther stops can still change
STOP_FRAMES = 6
STOP_ENTRY = 13.0        # m/s
MAP_NEAR = 15.0          # m between the model's stop and the map's
GIVE_UP_SPEED = 3.0      # m/s, faster than this a stop is called off when the model wants to go...
GIVE_UP_FRAMES = 10      # ...for this long, as when a light turns green
GO_PLANNED = 5.0         # m/s, the slowest point of a plan that goes
LAST_METERS = 0.8        # m/s^2, at least, once the car should stand, or crawls...
LAST_DISTANCE = 3.0      # ...this close to where it should
STANDING = 0.3           # m/s, as openpilot's own should_stop: held only from here on, or the brakes would clamp
STOOD = 0.5              # s of standing without anybody ahead that is a stop as well
AFTER_GAS = 12.0         # m that the driver's gas pedal is good for: the same line doesn't stop the car again
MAP_STALE = 3.0          # s

# the car ahead
LEAD_ROOM = 0.35         # s more behind the car ahead than openpilot keeps, here and in the lead planner
LEAD_GAP = 5.0           # m, standing
LEAD_START = 0.5         # m/s^2
LEAD_KEEP = 0.2
LEAD_HARDEST = 2.0
LEAD_HISTORY = 25        # frames of distance, from which the closing speed is checked
LEAD_NEAR_STOP = 10.0    # m, a car this close to where the car would stop is why it stops
LEAD_LOST = 3.0          # s that a standing car ahead still counts after the camera lost it. Behind one it did so for up to 1.4 s at a time

# not dawdling
FLOOR_PUSH = 0.4         # m/s^2 at most
FLOOR_GAIN = 0.25        # 1/s
FLOOR_JERK = 0.4         # m/s^3 on, and twice that off. With a reason to be slow it is off at once
FLOOR_SPEED = 8.0        # m/s
FLOOR_LATERAL = LATERAL - 0.2  # m/s^2 sideways that the faster speed may give
FLOOR_CLEAR = 1.5        # s without any reason
FLOOR_MODEL = -0.6       # m/s^2, a model that brakes more than this has a reason
FLOOR_FADE = (-0.5, -0.2)  # m/s^2, over about a second: less push the more the model objects, and none at the first. A plain limit would surge
FLOOR_PLAN = 0.85        # and so has one that plans to come down to this share of the speed
FLOOR_TURN = 200.0       # m to the route's next maneuver
FLOOR_HINT = 0.2         # the camera's certainty of a car ahead
FLOOR_LINE = 200.0       # m to a stop sign, light, yield or crossing on the map


@dataclass
class World:
  """What there is to know in one frame."""
  v: float
  a_model: float                    # the model's own request, before anything is added
  v_set: float
  x: np.ndarray                     # the model's plan at T: meters, m/s, radians/s
  speeds: np.ndarray
  yaw_rates: np.ndarray
  roll: float = 0.0
  leads: tuple = ()                 # (distance, speed) of the cars that radard is sure of
  hint: float = 0.0                 # the camera's certainty of a car ahead, before radard believes it
  follow: float = 1.45              # s that openpilot keeps to the car ahead
  busy: bool = False                # the driver signals, steers or uses the gas, a lane change is under way, or the planner already eases off
  turn: float = math.inf            # m to the route's next maneuver
  signs: tuple = ()                 # m to the stop signs on the map that face us
  lines: tuple = ()                 # m to anything on the map that may stop us


@dataclass
class Settings:
  stop: bool = True
  even: bool = True
  curve: bool = True
  lead: bool = True
  floor: bool = True

  PARAMS = {"stop": "WhiskersFullStop", "even": "WhiskersEarlyBraking", "curve": "WhiskersCurveSpeed", "lead": "WhiskersLeadRoom",
            "floor": "WhiskersKeepSpeed"}

  @classmethod
  def read(cls, params: Params) -> Settings:
    return cls(**{name: features.on(params, param) for name, param in cls.PARAMS.items()})

  @property
  def any(self) -> bool:
    return any(getattr(self, name) for name in self.PARAMS)


@dataclass
class Demand:
  """One reason to slow down, with its own memory, so that one bad frame starts nothing."""
  start: float
  keep: float
  recent: list = field(default_factory=list)
  active: bool = False

  def update(self, need: float) -> float:
    """need: m/s^2 of braking. Returns what is asked for, 0 for nothing."""
    self.recent = [*self.recent[-(AGREED - 1):], need]
    agreed = min(self.recent) if len(self.recent) == AGREED else 0.0
    middle = float(np.median(self.recent))
    was, self.active = self.active, agreed >= self.start or (self.active and middle >= self.keep)
    return (middle if was else agreed) if self.active else 0.0  # once it goes on, one frame without doesn't let the brakes off


class Approach:
  def __init__(self, settings: Settings, dt: float):
    self.on, self.dt = settings, dt
    self.past_line = 0.0  # m that are left of the driver's gas pedal
    self.moved = False    # driven by WhiskersPilot since it was engaged: only then a stop is one it made
    self._clear()

  def _clear(self) -> None:
    self.demands = {"even": Demand(EVEN_START, EVEN_KEEP), "curve": Demand(CURVE_START, EVEN_KEEP), "lead": Demand(LEAD_START, LEAD_KEEP)}
    self.asked = dict.fromkeys((*self.demands, "stop"), 0.0)
    self.stop_at: float | None = None  # m left to where the car has to stand. None: no stop is being made
    self.stop_seen = self.go_seen = 0
    self.holding = False
    self.stood = self.clear_for = 0.0
    self.push = self.feels = 0.0       # feels: the model's request over the last second
    self.lead_left = 0.0               # s that a standing car ahead still counts
    self.out: float | None = None      # what cap() asks for, also while it eases off
    self.reason = "nothing"
    self.curve_speed = 0.0
    self.lead_history: list[tuple[float, float]] = []

  def reset(self, v_ego: float = 0.0, gas: bool = False) -> None:
    """The driver has the speed. Called with every frame of it."""
    if gas:
      self.past_line = AFTER_GAS
    else:
      self.past_line = max(self.past_line - max(v_ego, 0.0) * self.dt, 0.0)
    self.moved = False
    self._clear()

  # *** what there is to slow down for: m/s^2 of braking, 0 for nothing ***

  def _even(self, w: World) -> float:
    x, planned = w.x[PLAN_FROM:], np.maximum(w.speeds[PLAN_FROM:], 0.0)
    slower = planned < w.v - WORTH
    if not slower.any():
      return 0.0
    return float(np.max(np.where(slower, (w.v ** 2 - planned ** 2) / (2 * np.maximum(x, 3.0)), 0.0)))

  def _curve(self, w: World) -> float:
    x, planned = w.x[:CURVE_POINTS], np.maximum(w.speeds[:CURVE_POINTS], 3.0)
    allowed = self._curve_speeds(w, LATERAL)[:CURVE_POINTS]
    # nothing gets slower at once: a bend that is here already counts as a second away
    need = np.where(allowed < np.maximum(w.v, planned) - 0.5, (w.v ** 2 - allowed ** 2) / (2 * np.maximum(x, max(8.0, w.v))), 0.0)
    self.curve_speed = float(allowed.min())
    return float(np.clip(need.max(), 0.0, CURVE_HARDEST))

  @staticmethod
  def _curve_speeds(w: World, lateral: np.ndarray) -> np.ndarray:
    """The speed for each point of the plan at which the bend there gives this much sideways. A banked road takes or gives its share."""
    curvature = w.yaw_rates / np.maximum(w.speeds, 3.0)
    banked = np.clip(lateral + np.sign(curvature) * ACCELERATION_DUE_TO_GRAVITY * w.roll, 0.5 * lateral, 1.25 * lateral)
    return np.maximum(np.sqrt(banked / np.maximum(np.abs(curvature), 1e-5)), CURVE_MIN)

  def _lead(self, w: World) -> float:
    need = 0.0
    self.lead_history = [*self.lead_history[-(LEAD_HISTORY - 1):], (w.leads[0][0], w.v)] if w.leads else []
    for i, (distance, speed) in enumerate(w.leads):
      speed = max(min(speed, self._lead_speed(speed, w.v)) if i == 0 else speed, 0.0)
      if speed < w.v:
        room = distance - LEAD_GAP - (w.follow + LEAD_ROOM) * speed
        need = max(need, (w.v - speed) ** 2 / (2 * max(room, 1.0)))
    return min(need, LEAD_HARDEST)

  def _lead_speed(self, said: float, v_ego: float) -> float:
    """The camera takes a car that is far away to be faster than it is. How fast the distance shrinks says so too, once there is enough of it.
    Halfway between the two, and never more than a jump of the camera to another car explains."""
    if len(self.lead_history) < LEAD_HISTORY:
      return said
    distance = np.array([d for d, _ in self.lead_history])
    if np.abs(np.diff(distance)).max() > max(0.12 * distance.max(), 3.0):
      return said
    slope = float(np.polyfit(np.arange(LEAD_HISTORY) * self.dt, distance, 1)[0])
    seen = float(np.mean([v for _, v in self.lead_history])) + slope
    return said + float(np.clip(seen - said, -6.0, 0.0)) / 2

  def _stop(self, w: World, planned: float) -> float:
    """A stop that the model plans, made complete: once it is settled, the car stands before it goes on."""
    if self.holding:
      return LAST_METERS
    planned_speeds = np.maximum(w.speeds, 0.0)
    slowest = float(planned_speeds.min())
    where = float(w.x[int(planned_speeds.argmin())])
    sign = min((s for s in w.signs if -2.0 < s and abs(s - where) < MAP_NEAR), default=None)
    near = [speed for distance, speed in w.leads if distance < max(where, 0.0) + LEAD_NEAR_STOP]  # that is the other car's stop, not ours
    if near:
      self.lead_left = LEAD_LOST if min(near) < 1.0 else 0.0  # one that drives off is gone
    else:
      self.lead_left = max(self.lead_left - self.dt, 0.0)
    behind = bool(near) or (self.lead_left > 0.0 and w.v < 2.0)

    if behind or self.past_line > 0.0:
      self.stop_at, self.stop_seen = None, 0
    else:
      low = min(STOP_PLANNED if sign is None else STOP_PLANNED_MAP, STOP_SLOWER * w.v)
      stops = slowest < low and where < STOP_WITHIN and w.v < STOP_ENTRY
      self.stop_seen = self.stop_seen + 1 if stops else 0
      if stops and self.stop_seen >= STOP_FRAMES:
        self.stop_at = max(where, 0.0) if sign is None else max(sign, 0.0)

    if self.stop_at is not None:
      self.go_seen = self.go_seen + 1 if w.v > GIVE_UP_SPEED and slowest > min(GO_PLANNED, 0.8 * w.v) else 0
      if self.go_seen >= GIVE_UP_FRAMES:
        self.stop_at = None

    # standing in the first row counts as well, however it came to that, such as moving up after the car ahead has gone
    self.stood = self.stood + self.dt if w.v < STANDING and not behind and planned < 0.1 else 0.0
    if w.v < STANDING and self.moved and not behind and self.past_line <= 0.0 and (self.stop_at is not None or self.stood >= STOOD):
      self.holding = True
    if self.holding:
      return LAST_METERS
    if self.stop_at is None:
      return 0.0
    even = w.v ** 2 / (2 * max(self.stop_at, 0.5))
    # far from the line this is the same even braking as for any slowdown. The last meters are where a rolling stop is made a full one
    last = self.stop_at < 1.0 or (w.v < 2.0 and self.stop_at < LAST_DISTANCE)
    return min(max(even, LAST_METERS if last else 0.0), HARDEST) if even > EVEN_KEEP or w.v < 4.0 else 0.0

  # *** what the planner uses ***

  def cap(self, w: World, planned: float) -> float:
    """The acceleration to ask for, never more than planned."""
    self.moved = self.moved or w.v > 1.0
    self.past_line = max(self.past_line - max(w.v, 0.0) * self.dt, 0.0)
    if self.stop_at is not None:
      self.stop_at = max(self.stop_at - max(w.v, 0.0) * self.dt, 0.0)

    self.asked["even"] = min(self.demands["even"].update(self._even(w) if self.on.even else 0.0), HARDEST)
    self.asked["curve"] = self.demands["curve"].update(self._curve(w) if self.on.curve else 0.0)
    self.asked["lead"] = self.demands["lead"].update(self._lead(w) if self.on.lead else 0.0)
    self.asked["stop"] = self._stop(w, planned) if self.on.stop else 0.0

    reason = max(self.asked, key=lambda name: self.asked[name])
    wanted = -self.asked[reason] if self.asked[reason] > 0.0 else None
    if wanted is None and self.out is None:
      self.reason = "nothing"
      return planned
    # from the plan on, or from where it was. A plan that already brakes for more takes this along, but only as far as this wants to go itself:
    # braking harder than that ends when the plan's does
    goal = wanted if wanted is not None else planned + 1.0
    last = max(min(planned, 0.0), -HARDEST) if self.out is None else min(self.out, max(planned + JERK_ON * self.dt, goal))
    self.out = float(np.clip(goal, last - JERK_ON * self.dt, last + JERK_OFF * self.dt))
    if self.holding:
      self.out = min(self.out, -0.3)
    if wanted is None and self.out >= planned:
      self.out = None
      self.reason = "nothing"
      return planned
    self.reason = reason if self.out < planned and wanted is not None else "nothing"
    return min(planned, self.out)

  @property
  def hold(self) -> bool:
    return self.holding

  def floor(self, w: World) -> float | None:
    """The least that the model may ask for on clear road, or None. Runs after cap() of the frame before: a reason there keeps it off."""
    if not self.on.floor:
      return None
    curve = float(self._curve_speeds(w, FLOOR_LATERAL).min())
    target = min(w.v_set, curve)
    planned = np.maximum(w.speeds, 0.0)
    self.feels += (w.a_model - self.feels) * self.dt / 1.0
    reasons = (
      w.v < FLOOR_SPEED, w.busy, bool(w.leads), w.hint > FLOOR_HINT, w.turn < FLOOR_TURN, any(-10.0 < s < FLOOR_LINE for s in w.lines),
      self.out is not None, self.stop_at is not None, self.holding, w.a_model < FLOOR_MODEL, bool(planned.min() < FLOOR_PLAN * w.v),
      not math.isfinite(w.v_set))
    if any(reasons):
      self.clear_for = self.push = 0.0
      return None
    self.clear_for += self.dt
    wanted = float(np.clip(FLOOR_GAIN * (target - w.v), 0.0, FLOOR_PUSH) * np.interp(self.feels, FLOOR_FADE, (0.0, 1.0)))
    if self.clear_for < FLOOR_CLEAR:
      return None
    self.push = float(np.clip(wanted, self.push - 2 * FLOOR_JERK * self.dt, self.push + FLOOR_JERK * self.dt))
    return self.push if self.push > 0.0 else None


SERVICES = ['whiskersMapInfo', 'navInstruction']  # what plannerd receives for it, and may go without


class PlannerApproach:
  """Approach with real messages, for longitudinal_planner.py. If it fails, it is left out for the rest of the drive.
  Only for Hyundai with openpilot's gas and brake, as Smoother Stops: it was made and measured on the operator's Sonata."""

  def __init__(self, CP, dt: float, params: Params | None = None):
    settings = Settings.read(params if params is not None else Params())
    self.settings = settings
    ours = CP.brand == "hyundai" and CP.openpilotLongitudinalControl
    self.rule: Approach | None = Approach(settings, dt) if settings.any and ours else None
    self.dt = dt
    self.world: World | None = None
    self.map_age = math.inf
    self.stops: list[tuple[float, str, bool]] = []

  @property
  def enabled(self) -> bool:
    return self.rule is not None

  @property
  def lead_room(self) -> float:
    """s more for the lead planner"""
    return LEAD_ROOM if self.rule is not None and self.settings.lead else 0.0

  @property
  def hold(self) -> bool:
    return self.rule is not None and self.rule.hold

  def _failed(self) -> None:
    cloudlog.exception("the approach rule failed, and is off for this drive")
    self.rule = None

  def reset(self, sm) -> None:
    if self.rule is not None:
      self.rule.reset(sm['carState'].vEgo, sm['carState'].gasPressed)

  def _map(self, sm, v: float) -> None:
    self.map_age += self.dt
    self.stops = [(distance - max(v, 0.0) * self.dt, kind, ours) for distance, kind, ours in self.stops]
    if 'whiskersMapInfo' in getattr(sm, 'data', {}) and sm.updated['whiskersMapInfo']:
      self.map_age = 0.0 if sm.valid['whiskersMapInfo'] else math.inf
      self.stops = [(s.distance, str(s.kind), s.facesUs) for s in sm['whiskersMapInfo'].stops if math.isfinite(s.distance)]
    if self.map_age > MAP_STALE:
      self.stops = []

  def _look(self, sm, v_set: float, follow: float) -> World:
    CS, model, radar = sm['carState'], sm['modelV2'], sm['radarState']
    v = CS.vEgo
    self._map(sm, v)
    x, speeds, yaw_rates = v * T, np.full(len(T), v), np.zeros(len(T))  # without a plan only the car ahead counts
    if len(model.position.x) == len(model.velocity.x) == len(model.orientationRate.z) == len(T):
      plan = np.array([model.position.x, model.velocity.x, model.orientationRate.z])
      if np.isfinite(plan).all():
        x, speeds, yaw_rates = plan
    turn = math.inf
    if 'navInstruction' in getattr(sm, 'data', {}) and sm.alive['navInstruction'] and sm.valid['navInstruction']:
      turn = sm['navInstruction'].maneuverDistance
    return World(
      v=v, a_model=model.action.desiredAcceleration, v_set=v_set, x=x, speeds=speeds, yaw_rates=yaw_rates, roll=sm['vehicleParameters'].roll,
      leads=tuple((lead.dRel, lead.vLead) for lead in (radar.leadOne, radar.leadTwo) if lead.present),
      hint=model.leadsV3[0].prob if len(model.leadsV3) else 0.0, follow=follow,
      busy=CS.leftBlinker or CS.rightBlinker or CS.steeringPressed or CS.gasPressed or str(model.meta.laneChangeState) != 'off',
      turn=turn, signs=tuple(d for d, kind, ours in self.stops if kind == 'stopSign' and ours), lines=tuple(d for d, _, _ in self.stops))

  def floor(self, sm, v_set: float, follow: float, a_model: float, eased: bool) -> float:
    """The model's request, raised on clear road. Comes first in a frame.
    eased: the planner has lowered it for a sharp curve or for the steering's limit, which must not be undone here"""
    if self.rule is None:
      return a_model
    try:
      self.world = self._look(sm, v_set, follow)
      self.world.busy = self.world.busy or eased
      least = self.rule.floor(self.world)
      return a_model if least is None else max(a_model, least)
    except Exception:
      self._failed()
      return a_model

  def cap(self, planned: float) -> float:
    if self.rule is None or self.world is None:
      return planned
    try:
      return self.rule.cap(self.world, planned)
    except Exception:
      self._failed()
      return planned

  def fill(self, message) -> None:
    """Into whiskersSpeedPlan.approach"""
    rule = self.rule
    if rule is None:
      return
    message.reason, message.holding, message.push = rule.reason, rule.holding, rule.push
    message.stopping, message.stopDistance = rule.stop_at is not None, rule.stop_at or 0.0
    message.even, message.curve, message.lead, message.stop = (rule.asked[name] for name in ("even", "curve", "lead", "stop"))
    message.curveSpeed = rule.curve_speed
