#!/usr/bin/env python3
"""How well camera and map find the stop signs and red lights of recorded drives, with the code that the 3X runs (WhiskersPilot).

  python -m openpilot.tools.whiskers.lab.signs.evaluate record condensed/ /path/to/<drive>...   # once for each drive: what is needed of its logs
  python -m openpilot.tools.whiskers.lab.signs.watch road_signs.onnx looks/ /path/to/<drive>/files/*/fcamera.hevc
  python -m openpilot.tools.whiskers.lab.signs.evaluate draft condensed/ looks/ truth.json      # what there probably was, for you to correct
  python -m openpilot.tools.whiskers.lab.signs.evaluate judge condensed/ looks/ --truth truth.json
  python -m openpilot.tools.whiskers.lab.signs.evaluate passes condensed/ looks/                # what it brakes for by chance: after every change
  python -m openpilot.tools.whiskers.lab.signs.evaluate lines condensed/ out/ /path/to/<drive>/files/*/fcamera.hevc   # painted lines, to look at
  python -m openpilot.tools.whiskers.lab.signs.evaluate places condensed/ looks/ places.csv        # what the camera says about the map
  python -m openpilot.tools.whiskers.lab.signs.evaluate pictures $WHISKERS_LAB/signs looks/ --only comma10k    # the network alone, on single pictures

truth.json is yours: every stop sign and light for your direction, by the second at which the car was at the line. It names places you drove to, so it
stays on your computer:  {"<drive>": [{"t": 475, "kind": "stopSign"}, {"t": 1220, "kind": "signal", "lamp": "red"},
                                      {"from": 0, "to": 75, "kind": "ignore"}, ...]}
A light is "red" if the car had to stand, "green", or "changes" when stopping would have been neither needed nor wrong, such as one that turned green
just before the car was there. "ignore" is for parking lots. With "until" the car may stand anywhere from "t" to there: often the sign stands a good
way before the edge of the other road, and people stop where they can see something. "draft" writes what it guesses for drives that aren't in the file
yet, with a "why": look at the video at that second, correct it, and add what is missing. It guesses from this very camera and map and from where you
stood, so without your look the judgment would only agree with itself.

The drives are replayed as they were driven: the car doesn't slow down when the planner would have. So this says when it would have begun to brake, how
hard that is, and for what, but not how the drive goes on. test_seen_stops.py drives in a closed loop, with made-up signs.

One pass proves little: in the car the looks fall on other pictures than here. On 2026-12-30 one pass over 186 minutes had looked clean, and eight with a
tenth of the looks left out braked for three wrong things. So "passes" does that, and lets the camera part pause at shifted times. It needs no truth: it lists
what was braked for although the driver didn't slow down. Look at those seconds in the video.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import pickle
import random
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace as Box
from unittest import mock

import numpy as np

from openpilot.common.realtime import DT_MDL
from openpilot.whiskers import seen_stops, signsd, stop_line
from openpilot.whiskers.road_signs import KINDS, LAMPS, PARTS, Seen, Stop, overlap

NEAR, NEAR_SHARE = 30.0, 0.35  # m between a place of ours and the true one, or this share of how far away it still is: it is the same light then
MILE = 1609.344


# *** the logs ***

class Clock:
  """The map's code asks for the time: it gets the drive's"""
  now = 0.0

  def monotonic(self) -> float:
    return self.now


class Service:
  """What the map's code wants of a SubMaster"""
  def __init__(self, names):
    self.data, self.valid, self.updated = {}, dict.fromkeys(names, False), dict.fromkeys(names, False)
    self.recv_time, self.logMonoTime = dict.fromkeys(names, 0.0), dict.fromkeys(names, 0)

  def __getitem__(self, name):
    return self.data[name]

  def take(self, name, message, body, now):
    self.data[name], self.valid[name], self.updated[name] = body, message.valid, True
    self.recv_time[name], self.logMonoTime[name] = now, message.logMonoTime


def record(drive: Path) -> dict:
  """The few numbers of a drive's logs that signsd, the planner's source and this file need. The map's stops are looked up now, with today's file."""
  from openpilot.selfdrive.navigation import helpers, map_details, mapinfod
  from openpilot.tools.lib.logreader import LogReader
  from openpilot.tools.whiskers.lab import library
  parts = library.drives(drive)
  assert len(parts) == 1, f"{drive} has {sorted(parts)}"
  minutes = next(iter(parts.values()))
  name = drive.name  # also where the minutes are in a folder "files", as WhiskersCloud keeps them
  clock, places = Clock(), mapinfod.MapInfo()
  sm = Service(('gpsLocation', 'gpsLocationExternal', 'navRoute'))
  out: dict = {"drive": name, "model": [], "map": [], "calibration": [], "frames": {}, "standing": []}
  car = lead = None
  asked = -math.inf
  with mock.patch.object(helpers, "time", clock), mock.patch.object(mapinfod, "time", clock):
    for minute in minutes:
      if minute.log is None:
        continue
      for m in LogReader(str(minute.log), sort_by_time=True):
        which, now = m.which(), m.logMonoTime * 1e-9
        clock.now = now
        if which == 'carState':
          car = m.carState
        elif which == 'radarState':
          lead = m.radarState.leadOne
        elif which in sm.data or which in ('gpsLocation', 'gpsLocationExternal', 'navRoute'):
          sm.take(which, m, getattr(m, which), now)
        elif which == 'extrinsicsCalibration':
          out["calibration"].append((now, list(m.extrinsicsCalibration.rpyCalib)))
        elif which == 'narrowRoadEncodeIdx':
          e = m.narrowRoadEncodeIdx
          if str(e.type) == 'fullHEVC':
            out["frames"][(minute.number, e.segmentId)] = (e.frameId, e.timestampSof * 1e-9)
        elif which == 'modelV2' and car is not None:
          x = m.modelV2
          out["model"].append((now, x.frameId, max(car.vEgo, 0.0), car.aEgo, car.gasPressed, car.brakePressed, bool(lead and lead.present),
                               lead.dRel if lead and lead.present else 0.0, x.action.desiredAcceleration, x.action.shouldStop,
                               np.array(x.position.x, np.float32)[::3], np.array(x.position.y, np.float32)[::3],
                               x.orientationRate.z[0] if len(x.orientationRate.z) else 0.0))
          if now - asked >= 1.0:
            asked = now
            ahead = places.update(sm)
            sm.updated = dict.fromkeys(sm.updated, False)
            stops = [] if ahead is None else [(float(s.distance), map_details.KINDS[s.kind], bool(s.faces_us), map_details.BASES[s.basis]
                                               if hasattr(s, "basis") else "mapped", bool(getattr(s, "road_ends", False))) for s in ahead.stops]
            gps = sm.data.get(helpers.latest_gps_source(sm) or "")
            out["map"].append((now, ahead is not None, stops, (gps.latitude, gps.longitude, gps.bearingDeg) if gps is not None else None,
                               ahead is not None and getattr(ahead, "motorway", False)))
  return out


# *** the replay ***

class Drive:
  def __init__(self, condensed: Path, looks: Path | None):
    self.data = pickle.loads(condensed.read_bytes())  # our own file, from record
    self.name = self.data["drive"]
    self.seen: dict[int, tuple[float, list[Seen]]] = {}  # by the camera's number of the picture
    self.start = min((t - n / 20 - 60 * minute for (minute, n), (_, t) in self.data["frames"].items()), default=0.0)
    self.watched: set[int] = set()
    for file in sorted(looks.glob(f"{self.name}--*.npz")) if looks else []:
      minute, saved = int(file.stem.split("--")[-1]), np.load(file)
      self.watched.add(minute)
      things: dict[int, list[Seen]] = {int(i): [] for i in saved["frames"]}
      for row in saved["rows"].tolist():
        bar = row[11] if len(row) > 11 and math.isfinite(row[11]) else None
        things[int(row[0])].append(Seen(KINDS[int(row[1])], row[2], tuple(row[7:11]), tuple(row[3:7]), bar))
      for i, found in things.items():
        if (minute, i) in self.data["frames"]:
          number, when = self.data["frames"][(minute, i)]
          self.seen[number] = (when, found)
    times = np.array([m[0] for m in self.data["model"]])
    speed = np.array([m[2] for m in self.data["model"]])
    self.times, self.odometer = times, np.r_[0.0, np.cumsum(speed[1:] * np.minimum(np.diff(times), 0.5))]

  def second(self, when: float) -> float:
    return when - self.start

  def place(self, second: float) -> float:
    return float(np.interp(second + self.start, self.times, self.odometer))


@dataclass
class Moment:
  second: float
  at: float
  speed: float
  stops: list[Stop]
  seen: list[Seen]
  want: float | None       # m/s^2, from the planner's source
  stop: int | None         # the number of the stop it brakes for
  gas: bool


@dataclass
class Settings:
  use_map: bool = True
  use_camera: bool = True
  level: int = 2
  move_map: float = 0.0    # m, the map's stops are this much farther than they are
  drop_map: tuple[str, ...] = ()  # kinds that the map doesn't have
  low: float = 0.25
  every: int = 1           # of the pictures that the network looked at: 2 is what signsd does when the driving model needs the time
  miss: float = 0.0        # share of the looks that are left out by chance, and...
  seed: int = 0            # ...which ones
  pause_at: float | None = None  # s from the first look until signsd pauses for the first time, then again after each LOOKING s


LOOKING = 30.0  # s between two pauses, with Settings.pause_at


class Pauses:
  """When signsd wouldn't look, as its Pace does it: later while the car stops for something that the camera sees"""
  def __init__(self, first: float | None):
    self.first, self.next, self.until = first, math.inf, -math.inf

  def now(self, when: float, stopping: bool) -> bool:
    if self.first is not None and self.next == math.inf:
      self.next = when + self.first
    if when >= self.next + signsd.PUT_OFF * stopping:
      self.until = when + signsd.PAUSE
      self.next = self.until + LOOKING
    return when < self.until


def replay(drive: Drive, settings: Settings) -> Iterator[Moment]:
  """Camera and map through signsd's code and the planner's source"""
  signs, chance, pauses = signsd.RoadSigns(), random.Random(settings.seed), Pauses(settings.pause_at)
  with mock.patch.object(seen_stops.features, "value", lambda params, param: settings.level):
    source = seen_stops.SeenStops(None, DT_MDL, params=object())  # type: ignore[arg-type]
  sm = Box(updated=dict.fromkeys(signsd.SERVICES, False), valid=dict.fromkeys(signsd.SERVICES, True), data={})
  told = Box(updated={'whiskersRoadSigns': False}, valid={'whiskersRoadSigns': True}, data=None)

  class Master:
    def __init__(self, box):
      self.updated, self.valid, self.box = box.updated, box.valid, box

    def __getitem__(self, name):
      return self.box.data if name == 'whiskersRoadSigns' else self.box.data[name]
  to_signs, to_planner = Master(sm), Master(told)
  maps, calibration = list(drive.data["map"]), list(drive.data["calibration"])
  offset, last, stops, seen = 0.0, None, [], []
  for now, number, v, a, gas, _, has_lead, gap, *_, x, y, turning in drive.data["model"]:
    sm.updated.update(dict.fromkeys(sm.updated, False))
    told.updated['whiskersRoadSigns'] = False
    while calibration and calibration[0][0] <= now:
      sm.data['extrinsicsCalibration'] = Box(rpyCalib=calibration.pop(0)[1])
      sm.updated['extrinsicsCalibration'] = True
    while maps and maps[0][0] <= now:
      _, valid, listed, _, *motorway = maps.pop(0)  # not in what was recorded before 2026-12-31
      sm.updated['whiskersMapInfo'], sm.valid['whiskersMapInfo'] = True, valid and settings.use_map
      sm.data['whiskersMapInfo'] = Box(stops=[Box(distance=d + settings.move_map, kind=kind, facesUs=faces, basis=basis)
                                              for d, kind, faces, basis, _ in listed if kind not in settings.drop_map],
                                        motorway=any(motorway))
    sm.data['carState'] = Box(vEgo=v)
    sm.data['radarState'] = Box(leadOne=Box(present=has_lead, dRel=gap))
    sm.data['modelV2'] = Box(position=Box(x=x, y=y), orientationRate=Box(z=[turning]))
    signs.drive(to_signs, now)
    looked_at = number - (PARTS - 1)  # the last piece of the network is done that many pictures later
    look = drive.seen.get(looked_at) if settings.use_camera and looked_at // signsd.EVERY % settings.every == 0 else None
    if look is not None and settings.miss > 0.0 and chance.random() < settings.miss:
      look = None
    if look is not None and pauses.now(now, any(s.camera and s.action == "stop" and s.place > signs.odometer for s in stops)):
      look = None
    if look is not None:
      seen = [s for s in look[1] if s.score > settings.low]
      signs.look(to_signs, seen, min(look[0], now))
    if last is None or now - last > 0.24 or look is not None:
      last = now
      stops = signs.decide(to_signs, now)
      told.updated['whiskersRoadSigns'] = True
      told.data = Box(stops=[Box(id=s.id, action=s.action, kind=s.kind, lamp=s.lamp, distance=s.place - signs.odometer, onMap=s.on_map,
                                 camera=s.camera, why=s.why)
                             for s in stops])
    want = source.update(to_planner, v, a, 0.5)
    if source.hold:  # the car didn't stop, so there is nothing to hold
      source.reset()
      source.dismissed.clear()
    yield Moment(drive.second(now), signs.odometer - offset, v, stops, seen if look is not None else [], want,
                 source.active.id if source.active is not None else None, gas)


# *** what there was ***

STOOD = 1.5     # m/s, slower than this without a car close ahead: probably for something
BESIDE = 25.0   # m from there to the sign or light


def draft(drive: Drive) -> list[dict]:
  """Where the car stood with nobody ahead, and every sign and light on its way that camera or map had"""
  rows = drive.data["model"]
  times, slow = np.array([m[0] for m in rows]), np.array([m[2] < STOOD and not (m[6] and m[7] < 10.0) for m in rows])
  passed: dict[int, tuple[Moment, Stop]] = {}
  for now in replay(drive, Settings()):
    for stop in now.stops:
      if (stop.on_map or stop.action == "stop") and stop.place > now.at - 3.0 and (stop.camera or stop.id not in passed or not passed[stop.id][1].camera):
        passed[stop.id] = now, stop
  places_ = {number: stop for number, (_, stop) in passed.items() if stop.place <= drive.odometer[-1]}
  out, used = [], set()
  edges = np.flatnonzero(np.diff(np.r_[False, slow, False]))
  for first, last in zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True):
    at, begin, end = float(drive.odometer[first]), drive.second(times[first]), drive.second(times[last - 1])
    near = min(places_.items(), key=lambda item, at=at: abs(item[1].place - at), default=None)
    if out and at - out[-1]["place"] < 12.0:  # rolled on a little
      out[-1]["until"] = round(end, 1)
    elif near is not None and abs(near[1].place - at) < BESIDE:
      used.add(near[0])
      kind = near[1].kind
      out.append({"t": round(begin, 1), "until": round(end, 1), "kind": kind, **({"lamp": "red"} if kind == "signal" else {}), "place": at,
                  "why": f"stood here: {'map' if near[1].on_map else ''}{' camera' if near[1].camera else ''}".strip()})
    else:
      out.append({"t": round(begin, 1), "until": round(end, 1), "kind": "?", "place": at, "why": "stood here, camera and map know of nothing"})
  for number, stop in places_.items():
    if number in used or any(abs(stop.place - o["place"]) < BESIDE for o in out):
      continue
    when = drive.second(float(np.interp(stop.place, drive.odometer, times)))
    lamp = {"lamp": "green" if stop.lamp == "green" else "changes"} if stop.kind == "signal" else {}
    out.append({"t": round(when, 1), "kind": stop.kind, **lamp, "place": stop.place, "why": f"drove past, {stop.why}"})
  return [{k: v for k, v in o.items() if k != "place"} for o in sorted(out, key=lambda o: o["t"])]


# *** the judgment ***

EARLY = 220.0   # m ahead of the car, as far as the camera may see a light

@dataclass
class Found:
  """One place of the truth, and what became of it"""
  second: float
  kind: str
  lamp: str
  place: float
  end: float                           # the farthest place that is still right
  on_map: bool = False
  camera_from: float | None = None     # m before the line, from where on the camera had it
  stop_from: float | None = None       # and from where on the car was told to stop
  need: float | None = None            # m/s^2 that stopping at the line took then
  brakes_from: float | None = None     # and where the planner's source began
  error: float | None = None           # m, the place that it had when 30 m away, minus the nearest right one
  lamps: Counter = field(default_factory=Counter)

  def off(self, place: float) -> float:
    return place - min(max(place, self.place), self.end)


@dataclass
class False_:
  second: float
  kind: str
  why: str
  hardest: float
  seconds: float
  ids: set[int]
  early: float | None = None  # the second of a light that wasn't green and lies farther on: it saw that one, but too near. It still counts as false


def judge(drive: Drive, truth: list[dict], settings: Settings) -> tuple[list[Found], list[False_], dict]:
  spans = drive.watched if settings.use_camera else None
  things = [Found(t["t"], t["kind"], t.get("lamp", ""), drive.place(t["t"]), drive.place(t.get("until", t["t"]))) for t in truth
            if t["kind"] in KINDS and (spans is None or int(t["t"] // 60) in spans)]
  ignored = [(t["from"], t["to"]) for t in truth if t["kind"] == "ignore"]
  wrong: list[False_] = []
  seconds = meters = 0.0
  before: Moment | None = None
  owners: dict[int, tuple[Found, float]] = {}  # a stop's place of the truth, and when it was last near it
  for now in replay(drive, settings):
    if (spans is not None and int(now.second // 60) not in spans) or any(a <= now.second < b for a, b in ignored):
      before = None
      continue
    if before is not None:
      seconds += min(now.second - before.second, 0.5)
      meters += now.at - before.at
    before = now
    owner = {}
    for stop in now.stops:
      thing = min((t for t in things if t.kind == stop.kind and abs(t.off(stop.place)) < max(NEAR, NEAR_SHARE * (t.place - now.at)) and t.end > now.at - 8.0),
                  key=lambda t, place=stop.place: abs(t.off(place)), default=None)
      if thing is None:
        continue
      owner[stop.id] = thing
      owners[stop.id] = thing, now.second
      left = thing.place - now.at
      thing.on_map = thing.on_map or stop.on_map
      if stop.camera and thing.camera_from is None:
        thing.camera_from = left
      if stop.kind == "signal" and stop.camera and 5.0 < left < 80.0:
        thing.lamps[stop.lamp] += 1
      if stop.action == "stop" and thing.stop_from is None:
        thing.stop_from, thing.need = left, now.speed ** 2 / (2 * max(left, 0.5))
      if stop.action != "nothing" and left < 32.0 and thing.error is None:
        thing.error = thing.off(stop.place)
    if now.want is not None and now.stop is not None and now.want < -0.3:
      thing = owner.get(now.stop)
      if thing is None and now.stop in owners and now.second - owners[now.stop][1] < 1.5:  # the lights just came apart, or together
        thing = owners[now.stop][0]
      if thing is not None and thing.lamp != "green":
        thing.brakes_from = thing.place - now.at if thing.brakes_from is None else thing.brakes_from
      else:
        stop = next((s for s in now.stops if s.id == now.stop), None)
        if wrong and (now.stop in wrong[-1].ids or now.second - wrong[-1].second - wrong[-1].seconds < 2.0):
          wrong[-1].ids.add(now.stop)
          wrong[-1].hardest, wrong[-1].seconds = min(wrong[-1].hardest, now.want), now.second - wrong[-1].second
        else:
          early = next((t.second for t in things if stop is not None and t.kind == "signal" == stop.kind and t.lamp in ("red", "changes") and
                        stop.place < t.place < now.at + EARLY), None)
          wrong.append(False_(now.second, stop.kind if stop else "?", stop.why if stop else "?", now.want, 0.0, {now.stop}, early))
  return things, wrong, {"seconds": seconds, "meters": meters}


# *** by chance ***

SAME = 6.0       # s, two brakings for the same kind of thing this close together are for one place
DROVE_ON = 0.6   # of its speed: a driver who never went slower in the next AFTER seconds didn't stop for anything
AFTER = 14.0     # s


@dataclass
class Braking:
  second: float
  until: float
  kind: str
  speed: float          # m/s
  hardest: float        # m/s^2
  on_map: bool
  why: str
  slowest: float = 0.0  # m/s that the driver then had, up to AFTER seconds later


def brakings(drive: Drive, settings: Settings) -> list[Braking]:
  out: list[Braking] = []
  seconds, speeds = [], []
  for now in replay(drive, settings):
    seconds.append(now.second)
    speeds.append(now.speed)
    if int(now.second // 60) not in drive.watched or now.stop is None or now.want is None or now.want > -0.3:
      continue
    stop = next((s for s in now.stops if s.id == now.stop), None)
    if not out or now.second - out[-1].until > 2.0 or (stop is not None and stop.kind != out[-1].kind):
      out.append(Braking(now.second, now.second, stop.kind if stop else "?", now.speed, now.want, False, stop.why if stop else "it is gone"))
    out[-1].until, out[-1].hardest = now.second, min(out[-1].hardest, now.want)
    out[-1].on_map = out[-1].on_map or (stop is not None and stop.on_map)
  for one in out:
    first, last = np.searchsorted(seconds, (one.second, one.second + AFTER))
    one.slowest = min(speeds[first:last], default=0.0)
  return out


def chances(count: int, level: int) -> dict[str, Settings]:
  """As recorded, then with a tenth of the looks left out, then with pauses that begin at shifted times"""
  missing = {f"missing looks {n + 1}": Settings(level=level, miss=0.1, seed=n + 1) for n in range(count)}
  return {"as recorded": Settings(level=level), **missing,
          **{f"pauses {n + 1}": Settings(level=level, pause_at=(LOOKING + signsd.PAUSE) * n / count) for n in range(count)}}


def passes(files: list[Path], looks: Path, count: int, level: int, workers: int) -> int:
  """The number of places that it braked for although the driver drove on, in any pass"""
  ways = chances(count, level)
  with ProcessPoolExecutor(workers) as pool:
    jobs = {(f.stem, title): pool.submit(brakings_one, f, looks, way) for f in files for title, way in ways.items()}
    done = {key: job.result() for key, job in jobs.items()}
  places_: list[tuple[str, list[tuple[str, Braking]]]] = []
  for (name, title), found in done.items():
    for one in found:
      same = next((p for n, p in places_ if n == name and p[0][1].kind == one.kind and abs(p[0][1].second - one.second) < SAME), None)
      if same is None:
        places_.append((name, [(title, one)]))
      else:
        same.append((title, one))
  drove_on = [(name, p) for name, p in places_ if max(b.slowest / max(b.speed, 1.0) for _, b in p) > DROVE_ON]
  always = sum(len({title for title, _ in p}) == len(ways) for _, p in places_)
  print(f"{len(files)} drives, {len(ways)} passes: braked for {len(places_)} places, for {always} of them in every pass.")
  print(f"The driver did not slow down much at {len(drove_on)}. Slow ones are mostly stops that were rolled through; look at each in the video:")
  for name, p in sorted(drove_on, key=lambda x: -max(b.speed for _, b in x[1])):
    worst = min((b for _, b in p), key=lambda b: b.hardest)
    print(f"  {name[:8]} {int(worst.second // 60)}:{worst.second % 60:04.1f} {worst.kind:8} in {len({t for t, _ in p}):2} of {len(ways)}, " +
          f"{worst.speed * 2.237:2.0f} mph, up to {-worst.hardest:.1f} m/s^2, {'on the map' if any(b.on_map for _, b in p) else 'CAMERA ALONE'}: {worst.why}")
  return len(drove_on)


def brakings_one(file: Path, looks: Path, settings: Settings) -> list[Braking]:
  return brakings(Drive(file, looks), settings)


# *** painted lines ***

def lines(drive: Drive, videos: list[Path], out: Path) -> None:
  """Every painted line that signsd would see if it looked all the time, slower than 16 m/s, with a picture of the road from above for each: the ticks
  at its sides are where the line should be. signsd itself only looks when a stop is close."""
  import av
  import cv2
  from openpilot.whiskers.road_signs import Eye, Pose
  signs, looks, found = signsd.RoadSigns(), 0, 0
  matrix = Eye.of_camera(1928, 1208, 2648.0)[1]
  calibration, model = drive.data["calibration"], drive.data["model"]
  for video in sorted(videos, key=lambda v: int(v.parent.name.split("--")[-1])):
    minute = int(video.parent.name.split("--")[-1])
    with av.open(str(video), format="hevc" if video.suffix == ".hevc" else None) as container:
      stream = container.streams.video[0]
      stream.codec_context.thread_type, stream.codec_context.thread_count = "AUTO", 2
      for i, frame in enumerate(container.decode(stream)):
        if i % signsd.EVERY or (minute, i) not in drive.data["frames"]:
          continue
        when = drive.data["frames"][(minute, i)][1]
        k = min(int(np.searchsorted(drive.times, when)), len(model) - 1)
        if not 1.0 < model[k][2] < 16.0:
          continue
        looks += 1
        for rpy in [c for t, c in calibration if t <= when][-1:]:
          signs.stops.eye.aim(rpy)
        at = float(np.interp(when, drive.times, drive.odometer))
        signs.history = [(when, at, Pose(), signsd.Path())]
        picture = frame.to_ndarray(format="gray")
        known = {id(n) for n in signs.line.lines if n.looks >= stop_line.LOOKS}
        signs.look_for_line({'modelV2': Box(position=Box(x=model[k][10], y=model[k][11]))}, picture[604:], 604, matrix, when)
        for line in signs.line.lines:
          if line.looks >= stop_line.LOOKS and id(line) not in known:
            found += 1
            ahead = line.place - at
            print(f"  {drive.name[:8]} {drive.second(when):6.1f} s, {ahead:4.1f} m ahead at {model[k][2]:4.1f} m/s", flush=True)
            x, y = np.meshgrid(np.arange(22, 6, -0.05), np.arange(-4, 4, 0.05), indexing="ij")
            eye = signs.stops.eye.on_camera(matrix)
            p = np.stack([x, y, np.full_like(x, eye.height)], -1) @ eye.road_from_view
            u, v = eye.cx + eye.focal * p[..., 0] / p[..., 2], eye.cy + eye.focal * p[..., 1] / p[..., 2]
            above = cv2.remap(picture, u.astype(np.float32), v.astype(np.float32), cv2.INTER_LINEAR)
            row = int((22 - ahead) / 0.05)
            above[row, :12] = above[row, -12:] = 255
            cv2.imwrite(str(out / f"{drive.name[:8]}_{drive.second(when):05.0f}.png"), above)
  print(f"{drive.name[:8]}: {found} lines in {looks} looks, {drive.odometer[-1] / MILE:.1f} miles")


# *** for the map ***

def places(drive: Drive) -> list[tuple[float, float, float, str, bool, int]]:
  """What the camera says about each place the car passed: latitude, longitude, the direction of travel, the kind, whether the camera saw it, and for
  a stop sign that only the map has, how many clear looks at its place showed none. The drive's own positions, so good to some 5 m."""
  known = [(drive.place(drive.second(now)), *where) for now, _, _, where, *_ in drive.data["map"] if where is not None]
  if len(known) < 2:
    return []
  at, latitude, longitude, heading = np.array(known).T
  last: dict[int, tuple[Moment, Stop]] = {}
  for now in replay(drive, Settings()):
    for stop in now.stops:
      # from nearby, where it is known best, but not once it is behind the car and out of the picture
      if stop.place - now.at < 40.0 and (stop.camera or stop.id not in last or not last[stop.id][1].camera):
        last[stop.id] = now, stop
  out = []
  for now, stop in last.values():
    if int(now.second // 60) not in drive.watched or stop.place > drive.odometer[-1]:
      continue
    right = stop.on_map or (stop.strong and stop.why not in SHAPES)
    if right if stop.camera else stop.on_map and stop.clear_looks:
      i = int(np.argmin(np.abs(at - stop.place)))
      out.append((round(float(np.interp(stop.place, at, latitude)), 6), round(float(np.interp(stop.place, at, longitude)), 6),
                  round(float(heading[i]) % 360), stop.kind, stop.camera, 0 if stop.camera else stop.clear_looks))
  return out


# Stops._plausible_sign's reasons against it
SHAPES = ("not clear enough", "turned away", "wrong size", "size not clear yet", "wrong height", "beside another road")


# *** the network alone ***

SIZES = (12, 20, 32, 1000)  # pixels of height; smaller ones aren't counted


def pictures(folder: Path, looks: Path, only: list[str], thresholds: tuple[float, ...] = (0.3, 0.45, 0.6)) -> None:
  """Precision and recall in single pictures against the labels: the big detector's boxes and what a person said about them. What isn't sure there
  counts neither way. For comma10k only its test share, which no training sees; a drive counts only for a network that was trained without it."""
  from openpilot.tools.whiskers.lab.signs import data
  review = json.loads((folder / "review.json").read_text()) if (folder / "review.json").is_file() else None
  hits: Counter = Counter()
  lamps: Counter = Counter()
  count = 0
  for path, things in data.drive_items(folder / "frames", review, include_held_out=True):
    minute = path.parent.name
    if not minute.startswith(tuple(only)) or (minute.startswith("comma10k") and not data.held_out(minute)):
      continue
    if not (looks / f"{minute}.npz").exists():
      continue
    if hits["minute " + minute] == 0:
      hits["minute " + minute] = 1
      found_rows = np.load(looks / f"{minute}.npz")
      rows, watched = found_rows["rows"], set(found_rows["frames"].tolist())
    if int(path.stem) not in watched:
      continue
    count += 1
    here = rows[rows[:, 0] == int(path.stem)]
    for kind, name in enumerate(KINDS):
      true = [t for t in things if t.kind == kind and not t.ignore and t.box[3] - t.box[1] >= SIZES[0]]
      unsure = [t.box for t in things if t.kind == kind and (t.ignore or t.box[3] - t.box[1] < SIZES[0])]
      found = here[here[:, 1] == kind]
      for low in thresholds:
        sure = found[found[:, 2] >= low]
        for t in true:
          size = next(s for s in SIZES[1:] if t.box[3] - t.box[1] < s)
          match = [r for r in sure if overlap(r[7:11], t.box) > 0.4]
          hits[name, low, size, "found" if match else "missed"] += 1
          if match and kind == 1 and low == thresholds[1] and t.lamp != data.UNKNOWN:
            lamps[LAMPS[t.lamp], LAMPS[int(np.argmax(max(match, key=lambda r: r[2])[3:7]))]] += 1
        for r in sure:
          if r[10] - r[8] >= SIZES[0] and all(overlap(r[7:11], t.box) <= 0.4 for t in true) and all(overlap(r[7:11], b) <= 0.4 for b in unsure):
            hits[name, low, "false"] += 1
          elif any(overlap(r[7:11], t.box) > 0.4 for t in true):
            hits[name, low, "right"] += 1
  print(f"{count} pictures")
  for name in KINDS:
    for low in thresholds:
      right, false = hits[name, low, "right"], hits[name, low, "false"]
      seen = [hits[name, low, s, "found"] for s in SIZES[1:]]
      there = [n + hits[name, low, s, "missed"] for n, s in zip(seen, SIZES[1:], strict=True)]
      heights = ", ".join(f"{a}-{b} px {n}/{of}" for a, b, n, of in zip(SIZES, SIZES[1:], seen, there, strict=False))
      print(f"  {name:8} from {low:.2f}: precision {right / max(right + false, 1):.3f} ({false} false), recall {sum(seen) / max(sum(there), 1):.3f}:", heights)
  print("  lamps, the label's and the network's: " + ", ".join(f"{a}-{b} {n}" for (a, b), n in sorted(lamps.items())))


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = p.add_subparsers(dest="what", required=True)
  a = sub.add_parser("record")
  a.add_argument("out", type=Path)
  a.add_argument("drives", nargs="+", type=Path)
  a = sub.add_parser("judge")
  a.add_argument("condensed", type=Path)
  a.add_argument("looks", type=Path)
  a.add_argument("--truth", type=Path, required=True)
  a.add_argument("--only", nargs="*", default=[], help="drives, by the start of their name")
  a.add_argument("--json", type=Path)
  a.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 1))
  a = sub.add_parser("passes")
  a.add_argument("condensed", type=Path)
  a.add_argument("looks", type=Path)
  a.add_argument("--only", nargs="*", default=[], help="drives, by the start of their name")
  a.add_argument("--count", type=int, default=8, help="of passes with missing looks, and of passes with pauses")
  a.add_argument("--level", type=int, default=2, choices=(1, 2), help="1: only for what the map has")
  a.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
  a = sub.add_parser("draft")
  a.add_argument("condensed", type=Path)
  a.add_argument("looks", type=Path)
  a.add_argument("truth", type=Path)
  a = sub.add_parser("lines")
  a.add_argument("condensed", type=Path)
  a.add_argument("out", type=Path)
  a.add_argument("videos", nargs="+", type=Path)
  a = sub.add_parser("places")
  a.add_argument("condensed", type=Path)
  a.add_argument("looks", type=Path)
  a.add_argument("csv", type=Path, help="it names places you drove to, so it stays on your computer")
  a = sub.add_parser("pictures")
  a.add_argument("folder", type=Path)
  a.add_argument("looks", type=Path)
  a.add_argument("--only", nargs="+", default=["comma10k"], help="minutes, by the start of their name")
  args = p.parse_args()
  if args.what == "pictures":
    pictures(args.folder, args.looks, args.only)
    return 0
  if args.what == "lines":
    args.out.mkdir(parents=True, exist_ok=True)
    for file in sorted(args.condensed.glob("*.pkl")):
      if videos := [v for v in args.videos if file.stem in str(v)]:
        lines(Drive(file, None), videos, args.out)
    return 0
  if args.what == "places":
    with args.csv.open("w", newline="") as f:
      writer = csv.writer(f)
      writer.writerow(("latitude", "longitude", "heading", "kind", "seen", "clear_views"))
      for file in sorted(args.condensed.glob("*.pkl")):
        rows = places(Drive(file, args.looks))
        writer.writerows((*row[:3], "signal" if row[3] == "signal" else "stop", int(row[4]), row[5]) for row in rows)
        print(f"{file.stem}: {len(rows)} places")
    return 0
  if args.what == "passes":
    files = [f for f in sorted(args.condensed.glob("*.pkl")) if not args.only or f.name.startswith(tuple(args.only))]
    passes(files, args.looks, args.count, args.level, args.workers)
    return 0
  if args.what == "draft":
    truth = json.loads(args.truth.read_text()) if args.truth.is_file() else {}
    for file in sorted(args.condensed.glob("*.pkl")):
      if file.stem in truth:
        print(f"{file.stem}: is there already, and stays as it is")
        continue
      truth[file.stem] = draft(Drive(file, args.looks))
      print(f"{file.stem}: {len(truth[file.stem])} to look at")
    args.truth.write_text(json.dumps(truth, indent=1))
    return 0
  if args.what == "record":
    args.out.mkdir(parents=True, exist_ok=True)
    for drive in args.drives:
      data = record(drive)
      (args.out / f"{data['drive']}.pkl").write_bytes(pickle.dumps(data))
      print(f"{data['drive']}: {len(data['model']) / 1200:.1f} minutes, {sum(v for _, v, *_ in data['map'])} s on the map", flush=True)
    return 0

  truth = json.loads(args.truth.read_text())
  files = [f for f in sorted(args.condensed.glob("*.pkl")) if not args.only or f.name.startswith(tuple(args.only))]
  report = {}
  with ProcessPoolExecutor(args.workers) as pool:
    jobs = {(title, f): pool.submit(judge_one, f, args.looks, truth.get(f.stem, []), title) for f in files for title in SETTINGS}
    judged = {key: job.result() for key, job in jobs.items()}
  for title in SETTINGS:
    print(f"\n== {title}")
    totals: Counter = Counter()
    report[title] = []
    for file in files:
      things, wrong, driven = judged[title, file]
      totals.update(driven)
      for t in things:
        must = t.kind == "stopSign" or t.lamp == "red"
        if must:
          totals[t.kind] += 1
          # one that this setting brakes for, and known early enough for how hard it may brake there
          hardest = seen_stops.HARDEST if t.camera_from is not None else seen_stops.ALONE
          good = t.stop_from is not None and t.need is not None and t.need <= hardest and (SETTINGS[title].level > 1 or t.on_map)
          totals[t.kind + " in time"] += good
          totals[t.kind + " seen"] += t.camera_from is not None
        numbers = f"seen from {_m(t.camera_from)} stop from {_m(t.stop_from)} needs {_m(t.need, 1)} brakes from {_m(t.brakes_from)}"
        print(f"  {file.name[:8]} {t.second:6.0f} s {t.kind:8} {t.lamp:6} map {'yes' if t.on_map else 'no ':3} {numbers} off by {_m(t.error, 1)}",
              dict(t.lamps) or "")
      for w in wrong:
        totals["false"] += 1
        totals["early"] += w.early is not None
        there = "" if w.early is None else f", too near: the light is at {w.early:.0f} s"
        print(f"  {file.name[:8]} {w.second:6.0f} s FALSE for {w.seconds:.1f} s, up to {w.hardest:.1f} m/s^2: {w.kind}, {w.why}{there}")
      report[title].append({"drive": file.stem, **driven, "things": [{**vars(t), "lamps": dict(t.lamps)} for t in things],
                            "false": [{**vars(w), "ids": sorted(w.ids)} for w in wrong]})
    hours, miles = totals["seconds"] / 3600, totals["meters"] / MILE
    signs, lights = (f"{totals[kind + ' in time']} of {totals[kind]}" for kind in KINDS)
    false = f"false stops {totals['false']}" + (f", {totals['early']} of them for a light that is there but farther on" if totals["early"] else "")
    print(f"  {hours:.2f} hours, {miles:.1f} miles. Stop signs in time {signs}, red lights {lights}, {false}")
  if args.json:
    args.json.write_text(json.dumps(report, indent=1, default=float))
  return 0


SETTINGS = {
  "map and camera, only for what the map has": Settings(level=1),
  "map and camera, camera alone too": Settings(level=2),
  "camera alone, without any map": Settings(use_map=False),
  "map alone, without the camera": Settings(use_camera=False),
  "the map's places 15 m too far": Settings(move_map=15.0),
  "the map's places 15 m too near": Settings(move_map=-15.0),
  "half as many pictures, without any map": Settings(use_map=False, every=2),
}


def judge_one(file: Path, looks: Path, truth: list[dict], title: str) -> tuple[list[Found], list[False_], dict]:
  return judge(Drive(file, looks), truth, SETTINGS[title])


def _m(value: float | None, digits: int = 0) -> str:
  return "  -" if value is None else f"{value:{3 + 2 * bool(digits)}.{digits}f}"


if __name__ == "__main__":
  raise SystemExit(main())
