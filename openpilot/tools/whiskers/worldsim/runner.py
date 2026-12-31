"""One run: a scene, the software, the car, twenty times a second, until it is over."""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from openpilot.selfdrive.navigation.map_details import METERS_PER_DEGREE
from openpilot.selfdrive.navigation.road_ahead import find_curves
from openpilot.tools.whiskers.worldsim import judge as j
from openpilot.tools.whiskers.worldsim import shapes, signs
from openpilot.tools.whiskers.worldsim.ego import Differences, Ego
from openpilot.tools.whiskers.worldsim.radar import RealRadar
from openpilot.tools.whiskers.worldsim.roads import made
from openpilot.tools.whiskers.worldsim.scenario import RADAR, Cast, Scenario, road_pieces
from openpilot.tools.whiskers.worldsim.space import MODEL_VIEWS, SCREEN, Pose, View, model_input, to_rgb
from openpilot.whiskers.models import KNAV, STOCK, normalize_mode, route_model_for

DT = 0.05
WARM = 100            # pictures before WhiskersPilot takes over, so that the driving model knows the scene
MADE_START = 120.0    # m along a generated road
STANDS_FOR = 4.0      # s, then nothing more happens
OFF_ROAD = 5.5        # m from the lane's middle


@dataclass
class Options:
  data: Path = Path("realdata")
  cache: Path | None = None
  model: str = "auto"       # as in the car: the route model while a route is on, and the standard one otherwise
  device: str = "auto"
  threads: int | None = 2
  video: bool = False
  out: Path | None = None
  world_model: Any = None   # dream.py's, to dream the pictures instead
  sign_network: Path | str | None = None  # for the version's sign camera, instead of its own; or signs.PERFECT or signs.BLIND


@dataclass
class Run:
  scenario: Scenario
  rows: list[j.Row] = field(default_factory=list)
  events: list[j.Event] = field(default_factory=list)
  result: dict = field(default_factory=dict)


def sign_network(options: Options) -> Path | str | None:
  """Perfect sight goes for the sign camera, too, unless a network is chosen."""
  return signs.PERFECT if options.sign_network is None and options.model == "perfect" else options.sign_network


def minutes_for(available: list[int], at: float, seconds: float) -> list[int]:
  first, last = int(max(at - WARM * DT - 1, 0) // 60), int((at + seconds + 12) // 60)
  start = int(at // 60)
  if start not in available:
    raise ValueError(f"no video of minute {start}")
  while first not in available:
    first += 1
  minutes = [first]
  while minutes[-1] < last and minutes[-1] + 1 in available:
    minutes.append(minutes[-1] + 1)
  return minutes


class Scene:
  """The world, the things in it and the car's way through it before the run."""

  def __init__(self, scenario: Scenario, options: Options):
    self.scenario = s = scenario
    self.recording, self.first = None, 0
    if s.recorded:
      from openpilot.tools.whiskers.worldsim.recorded import RecordedWorld, Recording, drives_in
      known = drives_in(options.data)
      drive = next((d for d in known if d == s.drive or d.startswith(s.drive)), None)
      if drive is None:
        raise ValueError(f"no video of drive {s.drive} in {options.data}")
      rec = Recording(options.data, drive, minutes_for(known[drive], s.at, s.seconds), options.cache)
      start = rec.index_at(int(s.at // 60), s.at % 60)
      self.recording, self.first = rec, start
      v0 = s.speed if s.speed is not None else float(rec.v[start])
      if s.speed is None:
        first = start - WARM
        if first < 0:
          raise ValueError("too near the drive's beginning: the driving model needs five seconds before the run")
        self.warm = [(rec.pose(i), float(rec.v[i]), float(rec.rows["curvature"][i])) for i in range(first, start)]
      else:  # at another speed along the same road, before the run too
        back = rec.s[start] - v0 * DT * np.arange(WARM, 0, -1)
        if back[0] < 0:
          raise ValueError("too near the drive's beginning for this speed")
        keep = np.r_[True, np.diff(rec.s) > 1e-3]
        x, y, yaw = (np.interp(back, rec.s[keep], c[keep]) for c in (rec.x, rec.y, rec.yaw))
        self.warm = [(Pose(float(a), float(b), float(c)), v0, float(rec.rows["curvature"][min(int(np.searchsorted(rec.s, d)), len(rec) - 1)]))
                     for a, b, c, d in zip(x, y, yaw, back, strict=True)]
        first = max(int(np.searchsorted(rec.s, back[0], side="right")) - 1, 0)
      self.world = RecordedWorld(rec, first, s.look)
      self.world.track = self.track = rec.lanes()
      self.start = rec.pose(start)
      seen = rec.rows["set_kph"][start:start + round(s.seconds / DT)]
      seen = seen[(seen > 20) & (seen < 200)]
      self.set_speed = s.set_speed or (float(np.median(seen)) / 3.6 if len(seen) and s.speed is None else max(v0, float(rec.v[start:start + 400].max())))
      self.bank, self.delay = float(rec.rows["bank"][start]), float(np.clip(rec.rows["delay"][start], 0.1, 0.6))
      self.curvature = float(rec.rows["curvature"][start])
    else:
      from openpilot.tools.whiskers.worldsim.made import MadeWorld
      ours, _, against = s.lanes.partition("+")
      self.track = made(road_pieces(s.road), s.lane_width, lanes_left=int(ours) - 1, oncoming=int(against or 0) > 0)
      # the pieces are counted from where the run starts
      self.track.s = self.track.s + MADE_START
      before = np.arange(0, MADE_START, 0.5)
      self.track = _lead_in(self.track, before)
      self.world = MadeWorld(self.track, s.look, s.seed + 1, s.shoulder)
      v0 = s.speed if s.speed is not None else 20.0
      poses = [MADE_START - v0 * DT * k for k in range(WARM, 0, -1)]
      self.warm = [(Pose(*map(float, self.track.at(at)), self.track.heading(at)), v0, float(np.interp(at, self.track.s, self.track.curvature))) for at in poses]
      self.start = Pose(*map(float, self.track.at(MADE_START)), self.track.heading(MADE_START))
      self.set_speed, self.bank, self.delay, self.curvature = s.set_speed or v0, 0.0, None, 0.0
    self.v0 = v0
    if s.offset or s.heading:
      x, y = self.start.ahead(0.0, s.offset)
      self.start = Pose(x, y, self.start.yaw + math.radians(s.heading))
    near = MADE_START if not s.recorded else float(rec.s[start])
    self.s0, self.d0 = self.track.locate(self.start.x, self.start.y, near)
    self.cast = [Cast(t, v0) for t in s.things if t.kind not in ("signal", "gas")]
    for c in self.cast:
      c.place(self.s0 + j.FRONT, self.width(self.s0))
      c.home = c.s
    if not s.recorded:
      self.world.cross([c.s for c in self.cast if c.is_line])
    self.bends = [] if s.recorded else bends(self.track)
    self.signals = [self._signal(t) for t in s.things if t.kind == "signal"]
    self.presses = [(float(t.word.lstrip("@") or 0), float(t.word.lstrip("@") or 0) + float(t.get("for", "1.5"))) for t in s.things if t.kind == "gas"]

  @staticmethod
  def _signal(t) -> tuple[str, float, float, float]:
    side, _, at = t.word.partition("@")
    if side not in ("left", "right"):
      raise ValueError(f"signal left@2 or right@2, not {t.text()!r}")
    begin = float(at or 0)
    return side, begin, begin + float(t.get("for", "5")), float(t.get("nudge", "-1"))

  def width(self, s: float) -> float:
    return sum(self.track.lines(s))

  def before(self, t: float) -> None:
    """Where the things were t seconds before the run (t is negative): they came at the speed they start with."""
    for c in self.cast:
      c.s = c.home + (c.speed.at(0.0) * t if c.moves else 0.0)

  def along_the_recording(self, pose: Pose, v: float) -> float:
    """The curvature that a driver holds who takes the recorded car's path."""
    rec = self.recording
    at = rec.s[self.world.j] + self.world.off(pose)[0] + max(1.1 * v, 5.0)
    moving = np.r_[True, np.diff(rec.s) > 1e-3]
    forward, right = pose.to_local(np.array([np.interp(at, rec.s[moving], rec.x[moving]), np.interp(at, rec.s[moving], rec.y[moving])]))
    return float(np.clip(2 * right / max(forward ** 2 + right ** 2, 1.0), -0.15, 0.15))

  def map_ahead(self, pose: Pose, s: float) -> dict | None:
    """What mapinfod would say here. On a recorded drive what it said then, for where this car is."""
    ours = [{"distance": c.s - s - j.FRONT, "kind": "stopSign" if c.kind == "stop-sign" else "signal", "facesUs": True}
            for c in self.cast if c.is_line and c.on_map and c.s - s > -30]
    if self.recording is not None:
      said = self.recording.map_at(self.world.j, self.world.off(pose)[0])
      if said is None:
        return {"onRoute": False, "stops": ours} if ours else None
      return said | {"stops": sorted([*said.get("stops", []), *ours], key=lambda x: x["distance"])}
    curves = [{"start": a - s, "end": b - s, "radius": r * self.scenario.map_radius, "heading": h} for a, b, r, h in self.bends if b > s and a < s + 600]
    return {"onRoute": True, "reach": 1000.0, "stops": sorted(ours, key=lambda x: x["distance"]), "curves": curves}

  def _put(self, body: shapes.Body, pose: Pose, s: float, d: float, yaw: float = 0.0) -> list[shapes.Placed]:
    x, y = self.track.at(s, d)
    forward, right, turned = Pose(float(x), float(y), self.track.heading(s) + yaw).seen_from(pose)
    if not -body.length - 3 < forward < 300:
      return []
    down, slope = self.world.ground_at(max(forward, 0.0))
    return [shapes.Placed(body, forward, right, down, turned, slope)]

  def placed(self, pose: Pose, t: float) -> list[shapes.Placed]:
    out = [thing for _, thing in self.posted(pose, t)]
    for c in self.cast:
      if c.is_line and c.painted:
        left, right = self.track.lines(c.s)
        out += self._put(shapes.stop_line(round(left + right - 0.3, 1)), pose, c.s, (right - left) / 2)
      elif not c.is_line:
        out += self._put(c.body(t), pose, c.s, c.d, c.yaw)
    return out

  def posted(self, pose: Pose, t: float) -> list[tuple[Cast, shapes.Placed]]:
    """The stop signs, right of the lane, and the lights, over it behind the junction."""
    out = []
    for c in self.cast:
      if c.kind == "light":
        out += [(c, thing) for thing in self._put(c.body(t), pose, c.s + 14.0, 0.0)]
      elif c.is_line and c.posted:
        out += [(c, thing) for thing in self._put(c.body(t), pose, c.s + 1.0, self.track.lines(c.s)[1] + 2.4)]
    return out

  def nearest(self, s: float, d: float, v: float) -> tuple[float, float, str]:
    """(gap, speed, name) of the nearest solid thing in the car's way."""
    front, best = s + j.FRONT, (math.inf, 0.0, "")
    for c in self.cast:
      if not c.solid:
        continue
      body = c.body(0.0)
      box = j.corners(c.s, c.d, c.yaw, 0.0, body.length, body.width)
      if box[:, 1].min() < d + j.CAR_WIDTH / 2 + 0.1 and box[:, 1].max() > d - j.CAR_WIDTH / 2 - 0.1 and box[:, 0].max() > front - 1.0:
        gap = float(box[:, 0].min()) - front
        if gap < best[0]:
          best = (gap, c.v, c.name)
    return best


def _lead_in(track, before: np.ndarray):
  from openpilot.tools.whiskers.worldsim.roads import Track
  n = len(before)
  xy = np.stack((before - before[-1] - 0.5, np.zeros(n)), axis=1) + track.xy[0]
  half = track.left[0]
  sides = np.full(n + len(track.s), half)
  return Track(np.r_[before, track.s], np.vstack((xy, track.xy)), np.r_[np.zeros(n), track.yaw], sides, sides.copy(),
               track.lanes_left, track.lanes_right, track.oncoming)


def model_for(s: Scenario, options: Options) -> str:
  """Which driving model steers in a scenario."""
  if options.model != "auto":
    return options.model
  mode = normalize_mode(dict(s.settings).get("WhiskersDrivingModel"))
  if mode in (STOCK, KNAV):
    return mode
  route = s.route
  if route is None and s.recorded:
    from openpilot.tools.whiskers.worldsim.recorded import route_was_on
    route = route_was_on(options.data, s.drive, s.at, options.cache)
  return route_model_for(mode) if route else STOCK


@dataclass
class Eyes:
  """The car's cameras at one moment."""
  scene: Scene
  pose: Pose
  near: float
  t: float

  def __call__(self, view: View):
    return look(self.scene, view, self.pose, self.near, self.t)

  def signs(self) -> list[signs.Drawn]:
    """The drawn stop signs and lights, for a sign camera that recognizes everything."""
    return [drawn for c, thing in self.scene.posted(self.pose, self.t) if (drawn := signs.where(c.kind, c.state(self.t), thing)) is not None]


def look(scene: Scene, view: View, pose: Pose, near: float, t: float):
  picture = scene.world.look(view, pose, near)
  things = scene.placed(pose, t)
  return shapes.draw(picture, view, things, scene.world.light)[0] if things else picture


def run(scenario: Scenario, model, options: Options) -> Run:
  """The caller has given this process a Params folder of its own (see `isolated`)."""
  from openpilot.tools.whiskers.worldsim.stack import constants
  with constants(dict(scenario.settings)):
    return _run(scenario, model, options)


def _run(scenario: Scenario, model, options: Options) -> Run:
  from openpilot.tools.whiskers.worldsim.stack import SUBSTEPS, Senses, Stack
  began, spent = time.perf_counter(), Counter()
  scene = Scene(scenario, options)
  stack = Stack(model, dict(scenario.settings), scenario.personality, scene.delay, sign_network=sign_network(options))
  route = None
  if getattr(model, "takes_route", False) and scenario.route is not False:
    from openpilot.tools.whiskers.worldsim.route import RouteMap
    route = RouteMap(scene.track, model.metadata, scene.s0, scene.recording if scenario.route is None else None)

  def told(pose: Pose, s: float) -> tuple[np.ndarray, np.ndarray] | None:
    return route.at(s, getattr(scene.world, "j", 0), scene.world.off(pose)[0]) if route is not None else None
  out = Run(scenario)
  film = None
  if options.video and options.out is not None:
    from openpilot.tools.whiskers.worldsim.film import Film
    film = Film(options.out / f"{slug(scenario)}.mp4", scenario)
  dream = options.world_model.start(scene) if options.world_model is not None else None

  def images(pose: Pose, near: float, t: float, v: float) -> np.ndarray | None:
    a = time.perf_counter()
    if hasattr(model, "sees"):
      model.sees(scene, pose, near, scene.track.locate(pose.x, pose.y, near)[1], v, t)
      return None
    if dream is not None:
      pictures = dream.look(pose, near, t)
    else:
      pictures = [look(scene, view, pose, near, t) for view in MODEL_VIEWS]
    made_in = np.stack([model_input(p) for p in pictures])
    spent["pictures"] += time.perf_counter() - a
    return made_in

  ended = "time is up"
  try:
    near = scene.track.locate(scene.warm[0][0].x, scene.warm[0][0].y, scene.s0 - scene.v0 * WARM * DT, 80.0)[0]
    for i, (pose, v, curvature) in enumerate(scene.warm):
      t = (i - WARM) * DT
      scene.before(t)
      scene.world.advance(pose, v)
      near = scene.track.locate(pose.x, pose.y, near)[0]
      picture = images(pose, near, t, v)
      a = time.perf_counter()
      senses = Senses(v, 0.0, curvature, scene.set_speed, engaged=False, bank=scene.bank, route=told(pose, near),
                      cold=scenario.cold, wipers=scenario.wipers)
      thought = stack.think(picture, senses, Eyes(scene, pose, near, t))
      spent["software"] += time.perf_counter() - a
    scene.before(0.0)
    differences = Differences.draw(scenario.disturb, scenario.seed)
    untidy = RealRadar(scenario.seed, scene.s0, scenario.seconds * max(scene.v0, scene.set_speed) + RADAR) if scenario.real_radar else None
    ego = Ego(scene.start, scene.v0, scene.curvature, differences, scenario.seed, scenario.grip)
    s, d, stood, frame = scene.s0, scene.d0, 0.0, 0
    steps = round(scenario.seconds / DT)
    hit = False
    passed: dict[str, tuple[float, float, float]] = {}  # what it came too close to: meters, when, how fast
    seen_lines: set[str] = set()  # signs and lights that the version's own sign camera found
    beside: dict[str, tuple[float, float]] = {}  # the least room to everything it drove past, in meters, and how fast
    for i in range(steps):
      t = i * DT
      pose = ego.pose
      scene.world.advance(pose, ego.v)
      s, d = scene.track.locate(pose.x, pose.y, s)
      gap, gap_v, name = scene.nearest(s, d, ego.v)
      picture = images(pose, s, t, ego.v)
      side = next((x for x, a, b, _ in scene.signals if a <= t < b), "")
      nudge = next(((1.0 if x == "left" else -1.0) for x, _, _, n in scene.signals if n >= 0 and n <= t < n + 0.5), 0.0)
      senses = Senses(ego.v, ego.a, ego.curvature, scene.set_speed, True, side, nudge, any(a <= t < b for a, b in scene.presses), scene.bank,
                      cold=scenario.cold, wipers=scenario.wipers)
      senses.steered = scenario.wheel == "recorded"
      senses.map = scene.map_ahead(pose, s) if scenario.map else None
      senses.route = told(pose, s)
      if scenario.radar or scenario.real_radar:
        senses.points = [(k + 1, float(c.s - s - j.FRONT), float(c.d - d), float(c.v - ego.v)) for k, c in enumerate(scene.cast)
                         if c.solid and c.kind != "person" and 0 < c.s - s - j.FRONT < (scenario.radar or RADAR)]
        if untidy is not None:
          senses.points = untidy.points(senses.points, s, ego.v, scenario.radar or RADAR, DT)
      # the picture takes this long to become a plan, so meanwhile the car follows the one before
      a = time.perf_counter()
      previous = Pose(ego.x, ego.y, ego.yaw), ego.v
      row = _row(t, s, d, ego, stack, thought, scene, pose, (gap, gap_v, name), frame)
      for _ in range(SUBSTEPS):
        senses.v, senses.a, senses.curvature = ego.v, ego.a, ego.curvature
        accel, curvature, torque = stack.act(senses)
        if scenario.wheel == "recorded":
          curvature = scene.along_the_recording(ego.pose, ego.v)
        ego.step(accel, curvature, senses.gas)
      row.command, row.wanted_curvature, row.torque = accel, curvature, torque
      out.rows.append(row)
      senses.v, senses.a, senses.curvature = ego.v, ego.a, ego.curvature
      thought = stack.think(picture, senses, Eyes(scene, pose, s, t))
      if stack.signs is not None:
        seen_lines.update(c.name for c in scene.cast if c.is_line and stack.signs.sees(c.kind, c.s - s))
      spent["software"] += time.perf_counter() - a
      for c in scene.cast:
        c.step(DT, t, c.s - s - j.FRONT, scene.width(c.s))
      # did it touch something?
      box = j.corners(ego.pose.x, ego.pose.y, ego.yaw, j.FRONT - j.CAR_LENGTH, j.FRONT, j.CAR_WIDTH)
      for c in scene.cast:
        if c.solid and not hit:
          body = c.body(t)
          x, y = scene.track.at(c.s, c.d)
          heading = scene.track.heading(c.s)
          other = j.corners(float(x), float(y), heading + c.yaw, 0.0, body.length, body.width)
          touches = j.overlap(box, other)
          if touches or abs(c.s - s) < 12:
            speed = math.hypot(previous[1] * math.cos(ego.yaw) - c.v * math.cos(heading) + c.side_v * math.sin(heading),
                               previous[1] * math.sin(ego.yaw) - c.v * math.sin(heading) - c.side_v * math.cos(heading))
          if touches:
            hit = True
            how = {"with": c.name, "mph": round(speed * 2.23694, 1), "side": j.blame(box, other, ego.v, c.v)}
            out.events.append(j.Event(t + DT, "collision", f"hits {c.name}", how))
          elif abs(c.s - s) < 12 and speed > j.CREEPING:
            room = j.clearance(box, other)
            along = ego.pose.to_local(other)[:, 0]
            if along.min() < j.FRONT and along.max() > j.FRONT - j.CAR_LENGTH and room < beside.get(c.name, (math.inf, 0.0))[0]:
              beside[c.name] = room, ego.v
            if room < min(j.TOO_CLOSE.get(c.kind, j.TOO_CLOSE_ELSE), passed[c.name][0] if c.name in passed else math.inf):
              passed[c.name] = room, t + DT, speed
      if film is not None and i % 2 == 0:
        a = time.perf_counter()
        film.add(to_rgb(look(scene, SCREEN, pose, s, t)), row, thought, scene, pose, s, d, dream.last() if dream is not None else None)
        spent["film"] += time.perf_counter() - a
      frame += 1
      stood = stood + DT if ego.v < 0.05 else 0.0
      if hit:
        ended = "collision"
        break
      off = scene.world.off(ego.pose)
      if abs(off[1]) > j.FAR_OFF[1] + 0.3:
        ended = "left the recording"
        break
      if abs(d) > OFF_ROAD and not scene.signals:
        ended = "left the road"
        if scene.recording is not None and route is None and scene.recording.driver_turned_off(s):
          ended = j.TURNED_AWAY
        break
      if scene.world.ended():
        ended = "the recording ended"
        break
      if stood > STANDS_FOR and not _more_to_come(scene, t):
        ended = "it stands"
        break
  finally:
    scene.world.close()
    if dream is not None:
      dream.close()
    if film is not None:
      film.close()
  to_stop_at = [{"name": c.name, "kind": c.kind, "s": c.s, "only_drawn": not c.on_map and c.name not in seen_lines,
                 "looked": stack.signs is not None,
                 "red": _red(c, scenario.seconds + 60) if c.kind == "light" else []} for c in scene.cast if c.is_line]
  if "stops-as-recorded" in scenario.expect and scene.recording is not None:
    to_stop_at += stopped_there(scene.recording, scene.first, scenario.seconds)
  out.events += [j.Event(at, "near miss", f"passes {name} with {room:.1f} m to spare", {"with": name, "m": round(room, 2), "mph": round(speed * 2.23694, 1)})
                 for name, (room, at, speed) in passed.items()]
  out.events += _moments(out.rows)
  verdict = j.judge(scenario, out.rows, sorted(out.events, key=lambda e: e.t), to_stop_at, DT, ended)
  if beside:
    verdict["metrics"]["beside"] = {name: {"m": round(room, 2), "mph": round(speed * 2.23694, 1)} for name, (room, speed) in beside.items()}
    verdict["metrics"]["beside_least_m"] = min(b["m"] for b in verdict["metrics"]["beside"].values())
  if scene.recording is not None and scenario.speed is None and not scene.cast:
    from openpilot.tools.whiskers.worldsim.fidelity import against
    verdict["metrics"]["recording"] = against(scene.recording, scene.first, out.rows)
  if ended == "left the road":
    verdict["verdict"], verdict["why"] = "fail", [f"left the road at {out.rows[-1].t:.1f} s", *verdict["why"]]
  out.result = {"schema": j.SCHEMA, "name": scenario.name, **verdict, "ended": ended, "scenario": described(scenario),
                "world": scene.world.kind if dream is None else "dreamed",
                "software": software(options, scenario), "took_s": {k: round(v, 1) for k, v in spent.items()} | {"all": round(time.perf_counter() - began, 1)}}
  if film is not None:
    out.result["video"] = film.path.name
  if options.out is not None:
    save(out, options.out)
  return out


def stopped_there(rec, first: int, seconds: float) -> list[dict]:
  """The first place where the recorded car stood, or nearly did."""
  v = rec.v[first:first + round(seconds / DT)]
  slow = np.flatnonzero(v < 1.0)
  if not len(slow):
    return []
  at = first + int(slow[0])
  after = min(int(np.searchsorted(rec.s, rec.s[at] + 20.0)), len(rec) - 1)
  turned = float(np.degrees(rec.yaw[after] - rec.yaw[at]))
  return [{"name": j.STOPPED_THERE, "kind": j.STOPPED_THERE, "s": float(rec.s[at]) + j.FRONT, "red": [], "turned": turned}]


def _more_to_come(scene: Scene, t: float) -> bool:
  """Whether something still changes for a car that stands."""
  def changes(c: Cast) -> bool:
    if c.kind == "light":
      return c.states[-1][0] > t - 8 or c.state(t) == "green"
    return c.moves and (abs(c.v) > 0 or (c.started and max(c.speed.last, c.side.last) > c.clock))
  return any(changes(c) for c in scene.cast) or any(b > t - 8 for _, b in scene.presses)


def _red(c: Cast, end: float) -> list[tuple[float, float]]:
  times = [*c.states, (end, "")]
  return [(a, b) for (a, state), (b, _) in pairwise(times) if state == "red"]


def bends(track, every: float = 20.0) -> list[tuple[float, float, float, float]]:
  """(start, end, radius, degrees to the right) of the curves that a map would have: the map's points, and what the car's own code makes of them. One curve
  with the tightest radius of the whole bend had the car creep through 250 m of a gentle ramp, because the ramp got tighter behind that."""
  at = np.append(np.arange(track.s[0], track.s[-1], every), track.s[-1])
  forward, right = track.at(at).T
  middle = 42.0  # degrees of latitude, any will do
  points = np.column_stack([right / (METERS_PER_DEGREE * math.cos(math.radians(middle))), middle + forward / METERS_PER_DEGREE])
  return [(c.start, c.end, c.radius, c.heading) for c in find_curves(points, at)]


def _row(t, s, d, ego: Ego, stack, thought, scene: Scene, pose: Pose, near: tuple[float, float, str], frame: int) -> j.Row:
  model, radar = thought.model, thought.radar
  gap, gap_v, name = near
  left, right = scene.track.lines(s)
  lead = model.leadsV3[0]
  closing = ego.v - gap_v
  speeds = np.array(model.velocity.x)
  one = radar.leadOne
  off = scene.world.off(pose)
  slowed = stack.mail["whiskersSpeedPlan"].slowedBy if stack.mail.seen["whiskersSpeedPlan"] else "nothing"
  return j.Row(t, s, d, ego.v, ego.a, ego.curvature, 0.0, float(np.interp(s, scene.track.s, scene.track.curvature)), thought.accel_target,
               float(model.action.desiredAcceleration), 0.0, 0.0, thought.source, str(slowed), thought.should_stop, thought.warning,
               float(lead.prob), float(lead.x[0]), float(lead.v[0]),
               bool(one.present), float(one.dRel) if one.present else math.inf, gap, gap_v, name, gap / closing if closing > 0.5 and gap > 0 else 99.0,
               d - j.CAR_WIDTH / 2 + left, right - d - j.CAR_WIDTH / 2, scene.track.lines_known(s), float(np.clip(1 - speeds.min() / max(ego.v, 1.0), 0, 1)),
               str(model.meta.laneChangeState), off[1], off[2], scene.world.traffic(), getattr(scene.world, "j", frame),
               _soon(model.meta.disengagePredictions.brakeDisengageProbs), _soon(model.meta.disengagePredictions.steerOverrideProbs),
               *(stack.signs.nearest() if stack.signs is not None else ()), line_p=max([float(p) for p in model.laneLineProbs][1:3], default=0.0))


def _soon(chances) -> float:
  """Of the model's chances for 2, 4, 6, 8 and 10 s, the highest of the next 6 s."""
  return max([float(x) for x in chances][:3], default=0.0)


def _moments(rows: list[j.Row]) -> list[j.Event]:
  """What a person would want to jump to."""
  out = []
  sees = False
  for r in rows:
    if not sees and r.lead_used and math.isfinite(r.gap):
      sees = True
      out.append(j.Event(r.t, "follows", f"follows the car {r.lead_d:.0f} m ahead"))
  a = np.array([r.a for r in rows])
  braking = j._runs(a < -0.6)
  for x, y in braking[:6]:
    if y - x > 6:
      out.append(j.Event(rows[x].t, "brakes", f"brakes for {(y - x) * DT:.1f} s, up to {-a[x:y].min():.1f} m/s²", {"most": round(-float(a[x:y].min()), 2)}))
  for x, _ in j._runs(np.array([r.warning for r in rows])):
    out.append(j.Event(rows[x].t, "warning", "collision warning"))
  for x, _ in j._runs(np.array([r.lane_change == "laneChangeStarting" for r in rows])):
    out.append(j.Event(rows[x].t, "lane change", "starts a lane change"))
  return out


# *** keeping results ***

def described(s: Scenario) -> dict:
  """As in a suite file, so that it can be run again."""
  blank = Scenario("")
  out: dict[str, Any] = {k: v for k, v in asdict(s).items() if k != "things" and v != getattr(blank, k)}
  if s.things:
    out["add"] = [t.text() for t in s.things]
  if s.settings:
    out["settings"] = dict(s.settings)
  if s.expect:
    out["expect"] = list(s.expect)
  return out


def slug(s: Scenario) -> str:
  text = "".join(c if c.isalnum() else "-" for c in s.name.lower()).strip("-")
  while "--" in text:
    text = text.replace("--", "-")
  same = hashlib.sha256(json.dumps(described(s), sort_keys=True).encode()).hexdigest()[:6]
  return f"{text[:60]}-{same}"


_software: dict = {}
_models: dict[str, dict] = {}


def software(options: Options, s: Scenario) -> dict:
  name = model_for(s, options)
  if "commit" not in _software:
    def git(*args):
      done = subprocess.run(["git", *args], capture_output=True, text=True, cwd=Path(__file__).parent)
      return done.stdout.strip() if done.returncode == 0 else ""
    _software.update({"commit": git("rev-parse", "--short=9", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD")})
  if name not in _models:
    from openpilot.tools.whiskers.worldsim.stack import model_path
    path = model_path(name) if name != "perfect" else None
    _models[name] = {"model": path.name if path else "perfect sight", "model_sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:12] if path else ""}
  chosen = sign_network(options)
  return _software | _models[name] | ({} if chosen is None else {"sign_network": Path(chosen).name}) | {"settings": dict(s.settings)}


def save(run_: Run, folder: Path) -> None:
  folder.mkdir(parents=True, exist_ok=True)
  name = slug(run_.scenario)
  values = {c: np.array([getattr(r, c) for r in run_.rows]) for c in j.Row.__dataclass_fields__}
  np.savez_compressed(folder / f"{name}.npz", **{c: v.astype(np.float32) if v.dtype == np.float64 else v for c, v in values.items()})
  run_.result["trace"] = f"{name}.npz"
  partial = folder / f"{name}.json.partial"
  partial.write_text(json.dumps(run_.result, indent=1), encoding="utf-8")
  partial.replace(folder / f"{name}.json")
