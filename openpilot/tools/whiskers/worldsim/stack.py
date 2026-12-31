"""WhiskersPilot itself, one step at a time in one process: the driving model, modeld's glue around it, radard, plannerd and controlsd.

Nothing here decides how to drive. Each part is the repository's own class with real messages in its mailbox, so another branch, model or setting is tested
by running this in its checkout. Because the steps wait for each other, a busy computer makes a run slower but never different.
"""
from __future__ import annotations

import importlib
import math
from collections import defaultdict
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from opendbc.car.structs import car
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.worldsim import signs
from openpilot.whiskers.models import ROUTE_MODELS, STOCK

START = 10**12  # ns, the clock when a run begins
SUBSTEPS = round(DT_MDL / DT_CTRL)
PERSONALITIES = ("aggressive", "standard", "relaxed")


class Mail(dict):
  """The parts of a SubMaster and a PubMaster that the processes use. A message that never came is empty, invalid and not alive."""

  def __init__(self):
    super().__init__()
    self.valid, self.alive, self.seen, self.updated = (defaultdict(bool) for _ in range(4))
    self.recv_frame, self.logMonoTime = defaultdict(int), defaultdict(int)
    self.recv_time: dict[str, float] = defaultdict(float)
    self.frame, self.now = 0, START

  def __missing__(self, service: str):
    message = messaging.new_message(service, 0) if service in ("onroadEvents", "can", "sendcan", "pandaStates") else messaging.new_message(service)
    self[service] = getattr(message.as_reader(), service)
    return self[service]

  @property
  def data(self) -> Mail:  # a SubMaster keeps its messages in there, and some rules ask it whether a service is among them
    return self

  def all_checks(self, *_args, **_kwargs) -> bool:
    return True

  def update(self, *args, **kwargs) -> None:  # a SubMaster's: messages arrive by put()
    pass

  def tick(self) -> None:
    self.frame += 1
    self.now += int(DT_MDL * 1e9)
    self.updated.clear()

  def put(self, message, valid: bool = True) -> None:
    kind = message.which()
    message.logMonoTime = self.now
    reader = message.as_reader() if hasattr(message, "as_reader") else message
    self[kind] = getattr(reader, kind)
    self.valid[kind], self.alive[kind], self.seen[kind], self.updated[kind] = valid, True, True, True
    self.recv_frame[kind], self.logMonoTime[kind], self.recv_time[kind] = self.frame, self.now, self.now * 1e-9

  def send(self, service: str, message) -> None:
    self.put(message, bool(message.valid) or service in ("controlsState", "carControl", "longitudinalPlan"))


@contextmanager
def _mail_for_sockets(mail: Mail):
  """While a process's class is made, it gets the mailbox in place of sockets."""
  before = messaging.SubMaster, messaging.PubMaster
  messaging.SubMaster = messaging.PubMaster = lambda *_a, **_k: mail  # type: ignore[assignment, misc]
  try:
    yield
  finally:
    messaging.SubMaster, messaging.PubMaster = before  # type: ignore[misc]


class _Enough(Exception):
  """Raised in place of a process's loop."""


def as_made_by(process, name: str, mail: Mail):
  """What a process makes of its class `name` before its loop begins, with everything that this version's main() gives it."""
  kind, realtime, made = getattr(process, name), process.config_realtime_process, []

  def make(*args, **kwargs):
    made.append(kind(*args, **kwargs))
    raise _Enough

  setattr(process, name, make)
  process.config_realtime_process = lambda *_a, **_k: None
  try:
    with _mail_for_sockets(mail), suppress(_Enough):
      process.main()
  finally:
    setattr(process, name, kind)
    process.config_realtime_process = realtime
  return made[0]


@dataclass
class Senses:
  """What the car and its driver report at a moment."""
  v: float
  a: float
  curvature: float
  set_speed: float           # m/s
  engaged: bool = True
  signal: str = ""           # "left" or "right"
  nudge: float = 0.0         # the driver's hand on the wheel, to the left positive
  gas: bool = False
  steered: bool = False      # the driver has the wheel
  bank: float = 0.0
  points: list[tuple[int, float, float, float]] = field(default_factory=list)  # (id, ahead of the bumper, right, relative speed) a radar would report
  map: dict | None = None    # whiskersMapInfo's fields, for where the car is now
  cold: float | None = None  # degrees C outside, and...
  wipers: str = ""           # ...what they do, if the car says
  route: tuple[np.ndarray, np.ndarray] | None = None  # (nav_map, navigation) for the route model


@dataclass
class Thought:
  """What WhiskersPilot made of one picture."""
  model: Any
  radar: Any
  accel_target: float
  should_stop: bool
  source: str
  warning: bool
  outputs: dict


def sonata(params: Params):
  """The car's description with what card.py adds to it."""
  from opendbc.car.car_helpers import interfaces
  from opendbc.car.hyundai.values import CAR
  from openpilot.whiskers import steering_torque
  from openpilot.whiskers.hard_brake import allow_hard_braking
  CP = interfaces[CAR.HYUNDAI_SONATA].get_params(CAR.HYUNDAI_SONATA, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)
  if params.get_bool("WhiskersStrongBraking"):
    allow_hard_braking(CP)
  steering_torque.allow(CP, params)
  return CP


def model_path(name: str) -> Path:
  from openpilot.selfdrive.modeld.helpers import MODELS_DIR
  short = {STOCK: "driving_supercombo"} | {k: v.file for k, v in ROUTE_MODELS.items()}
  path = Path(MODELS_DIR) / f"{short[name.replace('-', '_')]}.onnx" if name.replace("-", "_") in short else Path(name)
  if not path.is_file() or path.stat().st_size < 10_000:
    raise SystemExit(f"{path} isn't the model itself: run git lfs pull")
  return path


def load_model(name: str = STOCK, threads: int | None = None, device: str = "auto"):
  if name == "auto":
    name = STOCK
  if name == "perfect":
    from openpilot.tools.whiskers.worldsim.perfect import PerfectSight
    return PerfectSight()
  from openpilot.tools.whiskers.lab.driver import OnnxDriver
  return OnnxDriver(str(model_path(name)), providers=["CPUExecutionProvider"] if device == "cpu" else None, threads=threads)


@contextmanager
def constants(settings: dict[str, Any]):
  """Settings with a dot are constants in WhiskersPilot's code, for this run only: whiskers.lane_guard.LINE_MARGIN=0.3, or 0.0004:0.0008 for a pair.
  It's the module that uses the constant that counts, which may have it from another one."""
  before = []
  try:
    for key, value in settings.items():
      if "." not in key:
        continue
      place, _, name = key.rpartition(".")
      try:
        module = importlib.import_module(f"{__name__.partition('.')[0]}.{place}")
        old = getattr(module, name)
      except (ImportError, AttributeError) as e:
        raise ValueError(f"no constant called {key}") from e
      new = tuple(float(v) for v in str(value).split(":"))
      if isinstance(old, tuple) and len(old) == len(new):
        changed: Any = new
      elif isinstance(old, (int, float)) and not isinstance(old, bool) and len(new) == 1:
        changed = type(old)(new[0])
      else:
        raise ValueError(f"{key} is {old!r} and can't become {value}")
      before.append((module, name, old))
      setattr(module, name, changed)
    yield
  finally:
    for module, name, old in reversed(before):
      setattr(module, name, old)


class Stack:
  def __init__(self, model, settings: dict[str, Any] | None = None, personality: str = "standard", delay: float | None = None,
               right_hand_traffic: bool = True, sign_network: Path | str | None = None):
    """model: lab/driver.py's OnnxDriver, or anything with its step(). settings: WhiskersPilot's Params, for this run only (the caller gives the run a
    Params folder of its own, see runner.py)."""
    from openpilot.selfdrive.controls import controlsd, plannerd, radard
    from openpilot.selfdrive.modeld.fill_model_msg import PublishState
    from openpilot.selfdrive.modeld.modeld import LAT_SMOOTH_SECONDS, LONG_SMOOTH_SECONDS
    from openpilot.whiskers.lane_change import LaneChangeAssist
    self.model = model
    params = Params()
    for key, value in (settings or {}).items():
      if "." not in key:
        write_setting(params, key, value)
    self.CP = sonata(params)
    params.put("CarParams", self.CP.to_bytes(), block=True)
    self.mail = Mail()
    with _mail_for_sockets(self.mail):
      self.controls = controlsd.Controls()
    self.CP = self.controls.CP
    self.radard, self.planner = as_made_by(radard, "RadarD", self.mail), as_made_by(plannerd, "LongitudinalPlanner", self.mail)
    self.lane_change = LaneChangeAssist(self.CP, params)
    self.publish = PublishState()
    self.previous = log.ModelDataV2.Action()
    self.previous_desire = np.zeros(ModelConstants.DESIRE_LEN, dtype=np.float32)
    self.VM = VehicleModel(self.CP)
    self.personality = PERSONALITIES.index(personality)
    self.delay = self.CP.steerActuatorDelay if delay is None else delay
    self.lat_action_t = self.delay + LAT_SMOOTH_SECONDS + 1.5 * DT_MDL
    self.long_action_t = self.CP.longitudinalActuatorDelay + LONG_SMOOTH_SECONDS + 1.5 * DT_MDL
    self.traffic = (1.0, 0.0) if right_hand_traffic else (0.0, 1.0)
    self.map_sent = -math.inf
    self.signs = signs.SignCamera(sign_network) if signs.there_is_one() else None
    model.reset()

  # messages from the car

  def _car_state(self, senses: Senses) -> None:
    message = messaging.new_message("carState", valid=True)
    c = message.carState
    c.vEgo, c.vEgoRaw, c.aEgo, c.standstill, c.canValid = senses.v, senses.v, senses.a, senses.v < 0.01, True
    c.vCruise = c.vCruiseCluster = senses.set_speed * CV.MS_TO_KPH
    c.steeringAngleDeg = math.degrees(self.VM.get_steer_from_curvature(-senses.curvature, max(senses.v, 0.1), senses.bank))
    c.leftBlinker, c.rightBlinker = senses.signal == "left", senses.signal == "right"
    c.steeringPressed, c.steeringTorque, c.gasPressed = bool(senses.nudge) or senses.steered, 150.0 * senses.nudge, senses.gas
    c.gearShifter = "drive"
    # never standstill, as in the Sonata's carstate.py with openpilot's own gas and brakes: with it LongControl doesn't let go of the brakes any more
    c.cruiseState.enabled, c.cruiseState.available, c.cruiseState.standstill = senses.engaged, True, False
    self.mail.put(message)

  def _surroundings(self, senses: Senses) -> None:
    mail = self.mail
    state = messaging.new_message("selfdriveState", valid=True)
    state.selfdriveState.enabled = state.selfdriveState.active = senses.engaged
    state.selfdriveState.state = "enabled" if senses.engaged else "disabled"
    state.selfdriveState.personality = self.personality
    mail.put(state)
    vehicle = messaging.new_message("vehicleParameters", valid=True)
    vehicle.vehicleParameters.steerRatio, vehicle.vehicleParameters.stiffnessFactor, vehicle.vehicleParameters.roll = self.CP.steerRatio, 1.0, senses.bank
    mail.put(vehicle)
    delay = messaging.new_message("lateralDelay", valid=True)
    delay.lateralDelay.lateralDelay = self.delay
    mail.put(delay)
    tracks = messaging.new_message("radarTracks", valid=True)
    tracks.radarTracks.points = [car.RadarData.RadarPoint(trackId=i, dRel=ahead, yRel=-right, vRel=v) for i, ahead, right, v in senses.points]
    mail.put(tracks)
    if senses.gas:
      events = messaging.new_message("onroadEvents", 1, valid=True)
      events.onroadEvents[0].overrideLongitudinal = True
    else:
      events = messaging.new_message("onroadEvents", 0, valid=True)
    mail.put(events)
    if senses.cold is not None or senses.wipers:
      message = messaging.new_message("whiskersCarState", valid=True)
      weather = message.whiskersCarState
      weather.outsideTempValid, weather.outsideTemp = senses.cold is not None, senses.cold or 0.0
      if senses.wipers:
        weather.wipers = senses.wipers
      mail.put(message)
    if senses.map and mail.now * 1e-9 - self.map_sent >= 0.999:  # as mapinfod, once a second
      self.map_sent = mail.now * 1e-9
      message = messaging.new_message("whiskersMapInfo", valid=True)
      fill(message.whiskersMapInfo, senses.map)
      mail.put(message)

  # one picture

  def think(self, images: np.ndarray, senses: Senses, camera: Any = None) -> Thought:
    """camera: runner.py's Eyes, for the parts that don't look through the driving model's."""
    from openpilot.selfdrive.modeld.fill_model_msg import fill_model_msg
    from openpilot.selfdrive.modeld.modeld import get_action_from_model
    from openpilot.selfdrive.modeld.nav_inputs import MAP_SUPPRESSED_DESIRES
    mail = self.mail
    mail.tick()
    self._car_state(senses)
    self._surroundings(senses)
    if self.signs is not None:
      self.signs.deliver(mail)
    v = max(senses.v, 0.0)
    desire = np.zeros(ModelConstants.DESIRE_LEN, dtype=np.float32)
    wanted = int(self.lane_change.desire)
    if 0 < wanted < len(desire):
      desire[wanted] = 1.0
    pulse = np.where(desire - self.previous_desire > 0.99, desire, 0.0).astype(np.float32)
    self.previous_desire = desire
    more = {}
    if senses.route is not None:
      more = dict(zip(("nav_map", "navigation"), senses.route, strict=True))
      if senses.route[0].any():
        pulse[MAP_SUPPRESSED_DESIRES] = 0.0
    outputs = self.model.step(images, (self.lat_action_t, self.long_action_t), self.traffic, desire=pulse.reshape(self.model.inputs["desire"][0]), **more)
    if not senses.engaged or senses.steered:
      self.previous.desiredCurvature = float(senses.curvature)
    action = get_action_from_model(outputs, self.previous, self.lat_action_t, self.long_action_t, v)
    self.previous = action
    message = messaging.new_message("modelV2", valid=True)
    fill_model_msg(message, outputs, action, self.publish, mail.frame, mail.frame, mail.frame, 0.0, mail.now, 0.0, True)
    odds = message.modelV2.meta.desireState
    changing = odds[log.Desire.laneChangeLeft] + odds[log.Desire.laneChangeRight]
    self.lane_change.update(mail["carState"], senses.engaged, changing, message.modelV2, mail)
    message.modelV2.meta.laneChangeState, message.modelV2.meta.laneChangeDirection = self.lane_change.lane_change_state, self.lane_change.lane_change_direction
    mail.put(message)
    self.radard.update(mail, mail["radarTracks"])
    radar = messaging.new_message("radarState", valid=True)
    radar.radarState = self.radard.radar_state
    mail.put(radar)
    self.planner.update(mail)
    self.planner.publish(mail, mail)
    if self.signs is not None and camera is not None:
      self.signs.update(mail, camera)
    plan = mail["longitudinalPlan"]
    return Thought(mail["modelV2"], mail["radarState"], float(plan.aTarget), bool(plan.shouldStop), str(plan.longitudinalPlanSource), bool(plan.fcw), outputs)

  def act(self, senses: Senses) -> tuple[float, float, float]:
    """controlsd's step, a hundredth of a second: (acceleration to ask the car for, curvature to steer, torque)."""
    self._car_state(senses)
    control, lateral = self.controls.state_control()
    self.controls.publish(control, lateral)
    self.steering = control.latActive
    return float(control.actuators.accel) if control.longActive else 0.0, float(self.controls.desired_curvature), float(control.actuators.torque)


def fill(builder, values: dict) -> None:
  """What this version has a field for. A recorded drive may be from another one."""
  fields = builder.schema.fields
  for name, value in values.items():
    if name not in fields:
      continue
    if isinstance(value, list):
      items = builder.init(name, len(value))
      for item, content in zip(items, value, strict=True):
        fill(item, content)
    else:
      setattr(builder, name, value)


def write_setting(params: Params, key: str, value: Any) -> None:
  """A setting as typed: 1, 0, true, a number or text, in the form its type wants."""
  try:
    now = params.get(key)
  except Exception as e:
    raise SystemExit(f"{key} isn't a setting of this version") from e
  text = str(value).strip()
  attempts: list[Any] = []
  if text.lower() in ("0", "1", "true", "false", "on", "off", "yes", "no"):
    attempts.append(text.lower() in ("1", "true", "on", "yes"))
  if text.lstrip("-").isdigit():
    attempts.append(int(text))
  if text.replace(".", "", 1).lstrip("-").isdigit():
    attempts.append(float(text))
  for attempt in [*attempts, text, value]:
    try:
      if isinstance(attempt, bool):
        params.put_bool(key, attempt, block=True)
      else:
        params.put(key, attempt, block=True)
      return
    except Exception:
      continue
  raise SystemExit(f"{key} doesn't take {value!r} (now {now!r})")
