#!/usr/bin/env python3
"""A recorded road driven again at another speed, with what the sign network saw there (WhiskersPilot).

  python -m openpilot.tools.whiskers.lab.signs.again condensed/ looks/ --truth truth.json --mph 35 45 55

evaluate.py replays a drive as it was driven, which says nothing about a faster road. Here a simulated car keeps a speed until the code of the 3X wants
it to brake, and then slows as the real one does. Whatever it sees is what the network made of the real picture nearest to that place. So this answers:
up to what speed does it stop in time for the signs and lights of this road, how does it stop, and for what does it stop wrongly?

What it can't answer: a picture stays the one that was taken there, so a light has the color that it had then, other cars are where they were, and nothing
is blurred by the higher speed. The driving model takes no part, and neither does the driver.

A red light of truth.json where the car that comes at once finds another color, or where only an arrow for the turning lane was red, can't be asked for
here. Look at the video, and give it "again": "either". A light without it has to be red, or yellow after green, all the way to the line.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import os
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace as Box
from unittest import mock

import numpy as np

from openpilot.common.realtime import DT_MDL
from openpilot.tools.whiskers.lab.signs.evaluate import MILE, Drive, Found
from openpilot.tools.whiskers.sonata_model import Brakes, fitted
from openpilot.whiskers import seen_stops, signsd
from openpilot.whiskers.road_signs import KINDS, PARTS

MPH = 0.44704
LOOK = signsd.EVERY * DT_MDL   # s between two looks
APPROACH = 600.0  # m, from here on it is on its way to a place where it has to stand. At 60 mph it brakes from 450 m before a sign of the map's...
FOR_IT = (60.0, 0.6)   # ...and it does so for this place if it wants to stand no more than so many m away from it, or this share of the distance
TOLD_FARTHER = 120.0   # m, the same behind it: it brakes for the right thing, only too late, which shows in how it crosses the line
OVER = 3.0        # m past the last right place to stand that still count as having stopped there
ROLLED = 30.0     # m past it, where a car that stands does so for the place it crossed
SLOWED = -0.3     # m/s^2, less than this is no braking
SETTLED = 8.0     # s after a stop until the simulated car is judged again


@dataclass
class Approach:
  """How it came to one place where the car had to stand"""
  second: float
  kind: str
  on_map: bool
  told_from: float | None = None     # m before the line, from where on the car was told to stop without a break
  brakes_from: float | None = None   # m before the line
  hardest: float = 0.0               # m/s^2
  stands: float | None = None        # m, past the first right place, negative before it
  crosses: float | None = None       # m/s at the last right place, if it didn't stand...
  rolls: float | None = None         # ...and m past it, if it stood soon after


@dataclass
class Slowing:
  """It braked with nothing to stand for"""
  second: float
  kind: str
  why: str
  seconds: float
  hardest: float
  lost: float                        # m/s


class _Told:
  """What signsd and the planner's source want of a SubMaster"""
  def __init__(self, names):
    self.data, self.updated, self.valid = {}, dict.fromkeys(names, False), dict.fromkeys(names, True)

  def __getitem__(self, name):
    return self.data[name]

  def tell(self, name, body, valid=True):
    self.data[name], self.updated[name], self.valid[name] = body, True, valid


class Road:
  """The recorded drive, by place instead of by time"""
  def __init__(self, drive: Drive):
    rows = drive.data["model"]
    self.drive, self.places = drive, drive.odometer
    self.length = float(self.places[-1])
    v, turning = np.array([r[2] for r in rows]), np.array([r[-1] for r in rows])
    moving = v > 2.0
    self.bend = np.interp(self.places, self.places[moving], (turning / np.maximum(v, 2.0))[moving]) if moving.any() else np.zeros(len(v))  # rad/m
    self.lead, self.paths = [(r[6], r[7]) for r in rows], [(r[-3], r[-2]) for r in rows]
    number = {r[1]: i for i, r in enumerate(rows)}
    looks = sorted((float(self.places[number[n]]), n) for n in drive.seen if n in number)
    looks = [next(group) for _, group in itertools.groupby(looks, key=lambda x: round(x[0], 1))]  # the first picture where the car stood
    self.look_places, self.looks = np.array([p for p, _ in looks]), [drive.seen[n][1] for _, n in looks]
    self.maps = [(drive.odometer[min(int(np.searchsorted(drive.times, m[0])), len(rows) - 1)], m) for m in drive.data["map"]]
    self.map_places = np.array([p for p, _ in self.maps])
    self.aims = [(drive.odometer[min(int(np.searchsorted(drive.times, t)), len(rows) - 1)], rpy) for t, rpy in drive.data["calibration"]]

  def row(self, place: float) -> int:
    return min(int(np.searchsorted(self.places, place)), len(self.places) - 1)

  def second(self, place: float) -> float:
    return self.drive.second(float(self.drive.times[self.row(place)]))

  def seen(self, place: float):
    """What the network saw in the picture nearest to this place, None where there is none near"""
    if not len(self.look_places):
      return None
    i = int(np.argmin(np.abs(self.look_places - place)))
    return self.looks[i] if abs(self.look_places[i] - place) < 6.0 else None


def again(drive: Drive, truth: list[dict], speed: float, use_map: bool = True, level: int = 2) -> tuple[list[Approach], list[Slowing], float]:
  """Also the m that were driven and judged"""
  road = Road(drive)
  must = [Found(t["t"], t["kind"], t.get("lamp", ""), drive.place(t["t"]), drive.place(t.get("until", t["t"]))) for t in truth
          if t["kind"] in KINDS and (t["kind"] == "stopSign" or t.get("lamp") == "red") and t.get("again") != "either"]
  either = [drive.place(t["t"]) for t in truth if t.get("lamp") == "changes" or t.get("again") == "either"]  # to stop there was as right as not to
  ignored = [(drive.place(t["from"]), drive.place(t["to"])) for t in truth if t["kind"] == "ignore"]
  out = {id(t): Approach(t.second, t.kind, False) for t in must}
  wrong: list[Slowing] = []
  signs = signsd.RoadSigns()
  with mock.patch.object(seen_stops.features, "value", lambda params, param: level):
    source = seen_stops.SeenStops(None, DT_MDL, params=object())  # type: ignore[arg-type]
  sm, told = _Told(signsd.SERVICES), _Told(['whiskersRoadSigns'])
  brakes = Brakes(fitted()[0], DT_MDL)
  coming: deque = deque()  # looks on their way through the network
  place, v, a, now, looked, mapped, aimed, sent = 0.0, speed, 0.0, 0.0, -1.0, -1, 0, -1.0
  judged, quiet_until, slowing = 0.0, 0.0, None
  while place < road.length - 1.0:
    now += DT_MDL
    sm.updated.update(dict.fromkeys(sm.updated, False))
    told.updated['whiskersRoadSigns'] = False
    row = road.row(place)
    x, y = road.paths[row]
    sm.data['carState'] = Box(vEgo=v)
    sm.data['radarState'] = Box(leadOne=Box(present=road.lead[row][0], dRel=road.lead[row][1]))
    sm.data['modelV2'] = Box(position=Box(x=x, y=y), orientationRate=Box(z=[float(road.bend[row]) * v]))
    while aimed < len(road.aims) and road.aims[aimed][0] <= place:
      sm.tell('extrinsicsCalibration', Box(rpyCalib=road.aims[aimed][1]))
      aimed += 1
    newest = int(np.searchsorted(road.map_places, place, side="right")) - 1
    if newest >= 0 and (newest != mapped or now % 1.0 < DT_MDL):  # once a second also where the recorded car was faster than this one
      mapped = newest
      at, (_, valid, listed, _, *motorway) = road.maps[newest]
      stops = [Box(distance=d + at - place, kind=kind, facesUs=faces, basis=basis) for d, kind, faces, basis, _ in listed if d + at - place > 0.0]
      sm.tell('whiskersMapInfo', Box(stops=stops, motorway=any(motorway)), valid and use_map)
    signs.drive(sm, now)
    if now - looked >= LOOK - 1e-6:
      looked = now
      if (seen := road.seen(place)) is not None:
        coming.append((now + (PARTS - 1) * DT_MDL, now, seen))
    fresh = False
    while coming and coming[0][0] <= now + 1e-6:
      _, taken, seen = coming.popleft()
      signs.look(sm, seen, taken)
      fresh = True
    if fresh or now - sent > 0.24:
      sent = now
      stops = signs.decide(sm, now)
      told.tell('whiskersRoadSigns', Box(stops=[Box(id=s.id, action=s.action, kind=s.kind, lamp=s.lamp, distance=s.place - signs.odometer, onMap=s.on_map,
                                                    camera=s.camera, why=s.why) for s in stops]))
    planned = min((speed - v) * 0.5, 1.0)
    want = source.update(told, v, a, planned)

    asked = planned if want is None else min(want, planned)
    target, lag = brakes.step(asked, v)
    a += (target - a) * DT_MDL / (lag + DT_MDL)
    before, v = place, max(v + a * DT_MDL, 0.0)
    place += v * DT_MDL
    skip = any(p <= place < q for p, q in ignored)
    judged += 0.0 if skip else place - before

    thing = min((t for t in must if -APPROACH < place - t.place and before < t.end + OVER), key=lambda t: t.place, default=None)
    braking = want is not None and want < SLOWED and source.active is not None
    aim = place + source.active.place - source.odometer if source.active is not None else math.inf  # where it wants to stand
    for_it = thing is not None and -max(FOR_IT[0], FOR_IT[1] * (thing.place - place)) < thing.off(aim) < TOLD_FARTHER
    if thing is not None:
      mine = out[id(thing)]
      here = [s for s in signs.stops.stops if s.kind == thing.kind and abs(thing.off(s.place)) < max(30.0, 0.35 * (thing.place - place))]
      mine.on_map = mine.on_map or any(s.on_map for s in here)
      if any(s.action == "stop" for s in here):
        mine.told_from = thing.place - place if mine.told_from is None else mine.told_from
      elif place < thing.place - 5.0:
        mine.told_from = None
      if braking and for_it:
        mine.brakes_from = thing.place - place if mine.brakes_from is None else mine.brakes_from
      if mine.brakes_from is not None:
        mine.hardest = min(mine.hardest, a)
      if before < thing.end + OVER <= place:
        mine.crosses = v
    if braking and not for_it and not skip and now > quiet_until and not any(-60.0 < p - place < APPROACH for p in either) and \
         not any(0.0 < place - t.end < 60.0 for t in must):  # behind a red light that it didn't stop for, nothing is as it was
      if slowing is None:
        stop = source.active
        kind, why = next(((s.kind, s.why) for s in signs.stops.stops if s.id == stop.id), ("?", "?"))
        slowing = Slowing(road.second(place), kind, why, 0.0, 0.0, v)
        wrong.append(slowing)
      slowing.seconds, slowing.hardest = slowing.seconds + DT_MDL, min(slowing.hardest, a)
    if slowing is not None and (not braking or for_it):
      slowing.lost, slowing = max(slowing.lost - v, 0.0), None

    if source.hold or (v < 0.05 and a <= 0.0 and want is not None):  # it stands: write down where, and drive on as if the driver had pressed the gas
      slowing = None  # lost: all of its speed
      source.reset()
      v, a, quiet_until = speed, 0.0, now
      for t in must:
        if out[id(t)].crosses is not None and out[id(t)].rolls is None and 0.0 < place - t.end < ROLLED:
          out[id(t)].rolls = place - t.end
      if thing is not None and thing.off(place) > -FOR_IT[0]:
        out[id(thing)].stands = place - thing.place
        quiet_until, place = now + SETTLED, max(place, thing.end + OVER + 1.5)
        signs.odometer += max(place - before, 0.0)
        signs.pose = signs.pose.moved(max(place - before, 0.0), 0.0)
    assert abs(signs.odometer - place) < 5.0, "the simulated car and signsd have to agree on where it is"
  return list(out.values()), wrong, judged


def _one(job) -> tuple[list[Approach], list[Slowing], float]:
  file, looks, truth, mph, use_map = job
  drive = Drive(file, looks)
  return again(drive, truth, mph * MPH, use_map) if drive.seen else ([], [], 0.0)  # a network that didn't look at this drive hasn't missed anything


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("condensed", type=Path)
  p.add_argument("looks", type=Path)
  p.add_argument("--truth", type=Path, required=True)
  p.add_argument("--mph", type=float, nargs="+", default=[35.0, 45.0, 55.0])
  p.add_argument("--no-map", action="store_true", help="as if the map had no stop signs and lights")
  p.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 1))
  args = p.parse_args()
  truth = json.loads(args.truth.read_text())
  files = [f for f in sorted(args.condensed.glob("*.pkl")) if f.stem in truth]
  jobs = [(f, args.looks, truth[f.stem], mph, not args.no_map) for mph in args.mph for f in files]
  with ProcessPoolExecutor(args.workers) as pool:
    done = list(pool.map(_one, jobs))
  for mph in args.mph:
    stood = total = 0
    meters = 0.0
    print(f"\n== {mph:.0f} mph, {'without any map' if args.no_map else 'with the map'}")
    for (file, _, _, at, _), (things, wrong, driven) in zip(jobs, done, strict=True):
      if at != mph:
        continue
      meters += driven
      for t in things:
        total += 1
        stood += t.stands is not None
        end = f"stands {t.stands:+5.1f} m from the first right place" if t.stands is not None else \
              f"crosses at {t.crosses / MPH:.0f} mph" + (f", stands {t.rolls:.0f} m past it" if t.rolls is not None else "") if t.crosses is not None else "?"
        begins = f"brakes from {t.brakes_from:3.0f} m, up to {-t.hardest:.1f} m/s^2" if t.brakes_from is not None else "doesn't brake"
        told = f"told from {t.told_from:3.0f} m to the end" if t.told_from is not None else "not told to the end"
        print(f"  {file.stem[:8]} {t.second:6.0f} s {t.kind:8} {'on the map ' if t.on_map else 'camera only'}: {told}, {begins}, {end}")
      for w in wrong:
        print(f"  {file.stem[:8]} {w.second:6.0f} s WRONG for {w.seconds:.1f} s, up to {-w.hardest:.1f} m/s^2, {w.lost / MPH:.0f} mph lost: {w.kind}, {w.why}")
    print(f"  stopped for {stood} of {total}, braked wrongly {sum(len(d[1]) for j, d in zip(jobs, done, strict=True) if j[3] == mph)} times " +
          f"in {meters / MILE:.1f} miles")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
