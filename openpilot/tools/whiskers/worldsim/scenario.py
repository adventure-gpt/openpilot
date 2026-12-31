"""What happens in a run, in words that a person can type.

  car ahead=80 speed=0                               a car that stands 80 m ahead of the bumper
  car ahead=15 lane=-1@0,-1@2,0@4.5 speed=ego-10mph  one that cuts in from the left within 2.5 s
  car ahead=35 speed=45mph@0,45mph@4,0@8             one that brakes to a stop
  stop-sign ahead=150 map=yes                        with its line; map=yes: the map knows it too
  light ahead=120 state=red@0,green@15
  cyclist ahead=80 speed=12mph side=1.3              at the right edge, 1.3 m to the right of the lane's middle
  person ahead=60 side=5@0,5@1,-5@7                  somebody who crosses, in meters to the right of the lane's middle
  car ahead=70 speed=50mph ramp=5                    on the on-ramp of `ramp = "150:250"`, into our lane after 5 s. ramp=stays: never
  signal left@2 nudge=3                              the driver's turn signal, and a nudge of the wheel a second later

A speed is in m/s unless it says mph or kph. value@time,value@time is a profile: straight lines between the points, times in seconds from the moment
WhiskersPilot takes over. `when=40` starts a profile once the car is 40 m away instead.
"""
from __future__ import annotations

import math
import re
import shlex
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

MPH = 0.44704
UNITS = {"mph": MPH, "kph": 1 / 3.6, "kmh": 1 / 3.6, "m/s": 1.0, "ft": 0.3048, "m": 1.0, "s": 1.0}
NUMBER = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*(mph|kph|kmh|m/s|ft|m|s)?")
YES = ("1", "yes", "true", "on")


def number(text: Any, ego: float = 0.0) -> float:
  """20, 45mph, ego, ego-10mph."""
  text = str(text).strip().lower()
  base = 0.0
  if text.startswith("ego"):
    base, text = ego, text[3:].strip() or "0"
  m = NUMBER.fullmatch(text)
  if m is None:
    raise ValueError(f"not a number: {text!r}")
  return base + float(m[1]) * UNITS.get(m[2] or "m", 1.0)


@dataclass(frozen=True)
class Profile:
  points: tuple[tuple[float, float], ...]  # (time, value)

  @staticmethod
  def read(text: Any, ego: float = 0.0) -> Profile:
    points = []
    for part in str(text).split(","):
      value, _, at = part.partition("@")
      points.append((float(at or 0.0), number(value, ego)))
    if [t for t, _ in points] != sorted(t for t, _ in points):
      raise ValueError(f"times go backwards in {text!r}")
    return Profile(tuple(points))

  def at(self, t: float) -> float:
    return float(np.interp(t, [p[0] for p in self.points], [p[1] for p in self.points]))

  def rate(self, t: float) -> float:
    return (self.at(t + 0.05) - self.at(t - 0.05)) / 0.1 if len(self.points) > 1 else 0.0

  @property
  def last(self) -> float:
    return self.points[-1][0]


EXPECT = ("keeps-speed", "changes-lane", "gentle", "stops-behind", "goes-around", "stops-as-recorded")  # judge.py explains them
THINGS = {"car", "suv", "truck", "person", "cyclist", "cone", "barrier", "stop-sign", "light", "signal", "gas"}
KEYS = {"ahead", "speed", "lane", "side", "when", "color", "map", "state", "yaw", "nudge", "for", "name", "line", "sign", "ramp"}
COLORS = {"silver": (150, 154, 160), "white": (206, 208, 210), "black": (38, 40, 44), "red": (150, 30, 34), "blue": (40, 62, 128), "green": (62, 88, 66),
          "gray": (96, 98, 102)}


@dataclass(frozen=True)
class Thing:
  """One line of a scenario, still as text, because some of it depends on the car's speed."""
  kind: str
  values: tuple[tuple[str, str], ...] = ()
  word: str = ""

  @staticmethod
  def read(text: str) -> Thing:
    kind, *rest = shlex.split(text)
    if kind not in THINGS:
      raise ValueError(f"unknown: {kind!r}. There are {', '.join(sorted(THINGS))}")
    values, word = {}, ""
    for token in rest:
      key, eq, value = token.partition("=")
      if not eq:
        word = token
      elif key not in KEYS:
        raise ValueError(f"unknown: {key!r} in {text!r}. There are {', '.join(sorted(KEYS))}")
      else:
        values[key] = value
    return Thing(kind, tuple(values.items()), word)

  def get(self, key: str, default: str = "") -> str:
    return dict(self.values).get(key, default)

  def text(self) -> str:
    return " ".join([self.kind, *([self.word] if self.word else []), *(f"{k}={v}" for k, v in self.values)])


@dataclass(frozen=True)
class Scenario:
  name: str
  things: tuple[Thing, ...] = ()
  seconds: float = 20.0
  # where: a generated road...
  road: str = "straight"            # a name in ROADS, or "300:0,200:-250" (meters:radius, left is negative, 0 is straight)
  look: str = "day"
  lanes: str = "1+1"                # ours + oncoming: "2+0" is one side of a highway, with the car in the right one
  lane_width: float = 3.6           # m
  shoulder: float = 1.6             # m of pavement beside the outer lines
  ramp: str = ""                    # an on-ramp from the right: "150:250" reaches our road 150 m ahead, and its lane is there for 250 m
  # ...or a recorded one
  drive: str = ""
  at: float = 0.0                   # s into the drive
  speed: float | None = None        # m/s at the start. A recording starts at its own
  set_speed: float | None = None    # what cruise control is set to. Without it the speed at the start
  offset: float = 0.0               # m to the right of the lane's middle at the start
  heading: float = 0.0              # degrees, clockwise
  wheel: str = "model"              # who steers: the model, or on a recorded drive "recorded", a driver who takes the recorded car's path
  map: bool = True                  # whether there is a map of the road. On a generated one it knows the curves, and signs and lights that say map=yes
  route: bool | None = None         # whether a route is on, so that the route model steers. A recorded drive has one where it had one then
  radar: float = 0.0                # m, how far away another sensor reports cars: the car's radar (most Sonatas' doesn't) or its own camera
  real_radar: bool = False          # that sensor as untidy as the car's own radar: radar.py
  personality: str = "standard"
  settings: tuple[tuple[str, str], ...] = ()
  disturb: float = 0.0              # how much the steering, brakes and wind differ from the usual car. 1 is the spread seen between cars
  seed: int = 0
  expect: tuple[str, ...] = ()      # more to ask for: see judge.py
  about: str = ""

  @property
  def recorded(self) -> bool:
    return bool(self.drive)

  def with_values(self, changes: dict[str, str]) -> Scenario:
    """One of a sweep: `ahead`, `car.speed` and so on change the things, `speed`, `set_speed`, `look`, ... the scenario itself,
    `set.WhiskersLaneGuard` a setting of WhiskersPilot, and `set.whiskers.lane_guard.LINE_MARGIN` a constant in its code."""
    out, things = self, list(self.things)
    for key, value in changes.items():
      kind, dot, name = key.rpartition(".")
      own = not dot and key in SCENARIO_KEYS and key != "ahead"
      if key.startswith("set."):
        out = replace(out, settings=tuple((dict(out.settings) | {key[4:]: str(value)}).items()))
        continue
      if own:
        out = replace(out, **{key: _typed(key, value)})
        continue
      if name not in KEYS:
        raise ValueError(f"nothing to change called {key!r}")
      hit = [i for i, t in enumerate(things) if (t.kind == kind if dot else t.get(name))]
      if not hit:
        raise ValueError(f"nothing in {self.name!r} has {key!r}")
      for i in hit:
        things[i] = replace(things[i], values=tuple((dict(things[i].values) | {name: str(value)}).items()))
    label = ", ".join(f"{k}={v}" for k, v in changes.items())
    return replace(out, things=tuple(things), name=f"{self.name} [{label}]")


ROADS = {
  "straight": [(4000, 0)],
  "gentle": [(200, 0), (300, 700), (150, 0), (300, -600), (3000, 0)],
  "curves": [(150, 0), (220, 260), (120, 0), (240, -230), (120, 0), (220, 200), (3000, 0)],
  "sharp-left": [(170, 0), (90, -55), (3000, 0)],
  "sharp-right": [(170, 0), (90, 55), (3000, 0)],
  "ramp": [(200, 0), (220, 90), (3000, 0)],
}


def road_pieces(text: str) -> list[tuple[float, float]]:
  if text in ROADS:
    return [(float(a), float(b)) for a, b in ROADS[text]]
  try:
    pieces = [(float(a), float(b)) for a, b in (p.split(":") for p in text.split(","))]
  except ValueError as e:
    raise ValueError(f"unknown road {text!r}. There are {', '.join(ROADS)}, or 300:0,200:-250") from e
  return [*pieces, (3000.0, 0.0)]


def ramp_at(text: str) -> tuple[float, float]:
  """m ahead to where it reaches our road, and how long its lane is there"""
  try:
    start, length = (float(p) for p in text.split(":"))
  except ValueError as e:
    raise ValueError(f"a ramp is like 150:250, not {text!r}") from e
  return start, length


JOINS = 3.0  # s for the change from the ramp's lane into ours


def _typed(key: str, value: Any) -> Any:
  if key in ("speed", "set_speed"):
    return number(value)
  if key in ("seconds", "at", "offset", "heading", "disturb", "lane_width", "shoulder"):
    return clock(value) if key == "at" else number(value)
  if key == "seed":
    return int(value)
  if key == "radar":
    text = str(value).lower()
    return RADAR if text in (*YES, "true") else 0.0 if text in ("no", "false", "off") else number(value)
  if key in ("map", "route", "real_radar"):
    return value if isinstance(value, bool) else str(value).lower() in YES
  if key == "settings":
    return tuple((str(k), str(v)) for k, v in dict(value).items())
  if key == "expect":
    return (value,) if isinstance(value, str) else tuple(value)
  if key == "things":
    return tuple(t if isinstance(t, Thing) else Thing.read(t) for t in value)
  return str(value)


RADAR = 150.0  # m, a car's front radar
SCENARIO_KEYS = tuple(Scenario.__dataclass_fields__)


def clock(value: Any) -> float:
  """Seconds, or minute:second as the drives are numbered."""
  minute, colon, second = str(value).partition(":")
  return float(minute) * 60 + float(second) if colon else float(value)


def make(**values: Any) -> Scenario:
  if "add" in values:
    values["things"] = values.pop("add")
  if unknown := set(values) - set(SCENARIO_KEYS):
    raise ValueError(f"unknown in a scenario: {', '.join(sorted(unknown))}")
  out = Scenario(**{k: _typed(k, v) for k, v in values.items()})
  for thing in out.things:
    Cast(thing, 20.0)  # says now what is wrong with it, not in the middle of a run
  if not out.recorded:
    road_pieces(out.road)
  if out.ramp:
    ramp_at(out.ramp)
  if (out.recorded and out.ramp) or (not out.ramp and any(t.get("ramp") for t in out.things)):
    raise ValueError("a ramp is on a generated road, and a car on it needs one: ramp = \"150:250\"")
  if wrong := set(out.expect) - set(EXPECT):
    raise ValueError(f"unknown expectation: {', '.join(sorted(wrong))}. There are {', '.join(EXPECT)}")
  if out.wheel not in ("model", "recorded") or (out.wheel == "recorded" and not out.recorded):
    raise ValueError("wheel is model, or on a recorded drive recorded")
  return out


def load(path: Path) -> list[Scenario]:
  """A suite: [defaults], and a [[scenario]] for each."""
  data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
  out = [make(**(data.get("defaults", {}) | s)) for s in data.get("scenario", [])]
  if len({s.name for s in out}) != len(out):
    raise ValueError(f"two scenarios in {path} have the same name")
  return out


# *** the things, moving ***

@dataclass
class Cast:
  """A thing on its way along the road."""
  thing: Thing
  ego: float  # m/s, the car's speed when it starts
  s: float = 0.0         # of its rear end's middle, in the direction it looks
  d: float = 0.0
  v: float = 0.0
  side_v: float = 0.0
  clock: float = 0.0
  started: bool = False
  turned: float = 0.0
  walked: float = 0.0
  parts: list = field(default_factory=list)

  def __post_init__(self):
    t = self.thing
    self.kind = t.kind
    self.ahead = number(t.get("ahead", "50"))
    self.speed = Profile.read(t.get("speed", "0"), self.ego)
    self.side = Profile.read(t.get("side", "0"))
    self.lane = Profile.read(t.get("lane", "0"))
    self.when = number(t.get("when")) if t.get("when") else None
    self.joins = {"": None, "stays": math.inf}[t.get("ramp")] if t.get("ramp") in ("", "stays") else number(t.get("ramp"))
    self.on_ramp = None  # m along the road -> m to the right, from the scene
    self.color = COLORS.get(t.get("color", "silver"), COLORS["silver"])
    self.on_map = t.get("map", "no").lower() in YES
    self.states = [(float(at or 0), state) for state, _, at in (p.partition("@") for p in t.get("state", "red").split(","))]
    self.painted = t.get("line", "yes").lower() in YES
    self.posted = t.get("sign", "yes").lower() in YES
    self.v = self.speed.at(0.0)
    self.turned = math.radians(float(t.get("yaw", "0")))
    self.name = t.get("name") or f"{t.kind} {t.get('ahead')}".strip()
    if self.kind == "light" and any(s not in ("red", "yellow", "green") for _, s in self.states):
      raise ValueError(f"a light is red, yellow or green: {t.text()}")

  @property
  def moves(self) -> bool:
    return self.kind in ("car", "suv", "truck", "person", "cyclist")

  @property
  def is_line(self) -> bool:
    """A place to stop at."""
    return self.kind in ("stop-sign", "light")

  @property
  def solid(self) -> bool:
    return self.kind in ("car", "suv", "truck", "person", "cyclist", "cone", "barrier")

  def state(self, t: float) -> str:
    now = self.states[0][1]
    for at, name in self.states:
      if t >= at:
        now = name
    return now

  def place(self, front: float, lane_width: float) -> None:
    """At the moment the run starts: `ahead` of the car's front bumper, to its nearest point."""
    body = self.body(0.0)
    self.s = front + self.ahead
    if self.v < 0:
      self.s += body.length
    self.d = self.across(lane_width)

  def across(self, lane_width: float) -> float:
    d = self.side.at(self.clock) + self.lane.at(self.clock) * lane_width
    if self.joins is None or self.on_ramp is None:
      return d
    done = min(max((self.clock - self.joins) / JOINS, 0.0), 1.0)
    done = done * done * (3 - 2 * done)
    return (1 - done) * float(self.on_ramp(self.s)) + done * d

  def step(self, dt: float, t: float, gap: float, lane_width: float) -> None:
    if not self.moves:
      return
    if t >= 0 and (self.when is None or gap <= self.when):
      self.started = True
    if self.started:
      self.clock += dt
    self.v = self.speed.at(self.clock)
    self.s += self.v * dt
    d = self.across(lane_width)
    self.side_v = (d - self.d) / dt if dt else 0.0
    self.d = d
    self.walked += math.hypot(self.v, self.side_v) * dt

  @property
  def yaw(self) -> float:
    """Where it looks, from the road's direction."""
    if self.kind == "person":
      return math.atan2(self.side_v, self.v) if abs(self.side_v) + abs(self.v) > 0.1 else self.turned
    if abs(self.v) > 0.3 or abs(self.side_v) > 1.5:
      return math.atan2(self.side_v, self.v)
    return self.turned

  def body(self, t: float):
    from openpilot.tools.whiskers.worldsim import shapes
    if self.kind in ("car", "suv", "truck"):
      braking = self.v == 0.0 or self.speed.rate(self.clock) < -0.5
      return shapes.car("sedan" if self.kind == "car" else self.kind, self.color, braking)
    if self.kind == "person":
      return shapes.person((60, 70, 120), int(self.walked / 0.35) % 4)
    if self.kind == "cyclist":
      return shapes.cyclist(self.color, int(self.walked / 1.4) % 4)
    if self.kind == "stop-sign":
      return shapes.stop_sign()
    if self.kind == "light":
      return shapes.traffic_light(self.state(t))
    return {"cone": shapes.cone, "barrier": shapes.barrier}[self.kind]()


BUILT_IN = Path(__file__).with_name("suite.toml")
