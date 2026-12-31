#!/usr/bin/env python3
"""tomorrow.py: what would the version that comes next have done on the drive of today?

  run OUT.npz SETTINGS.json FILES FIRST LAST      the tree's own radard and planner over minutes FIRST to LAST of a recorded drive (full logs, folder
                                                  FILES/MINUTE/rlog.zst). The car goes as it went, only the plan is new.
  run ... --from SECOND --for SECONDS             from that second of the drive on a virtual car does what the plan asks, without the driver's feet.
                                                  Others drive as recorded. --off A,B switches settings off, to see which one makes the difference.
                                                  Its set speed is the driver's, or with --follow the one that Set Speed Follows the Limit makes of it.
                                                  --map FOLDER asks the version's own map service. Without it the rules for curves, stops and limits
                                                  get what the map service of that day said, mistakes that have been mended since included.
  limits OUT.npz                                  every time that the set speed would have followed the limit, and what the driver had set and drove after it
  changes OUT.npz                                 where the new plan differs from the one that drove, with the reason that each of them named
  feet OUT.npz [MOMENTS.json]                     every time the driver took a pedal while engaged, and what the two plans asked for just before
  alone OUT.npz MOMENTS.json RUNS                 those moments beside the virtual car, runs in RUNS/NUMBER.npz

SETTINGS.json is {name: value} as in the car. Take them from a record's initData, without tokens and keys: this file only wants the switches.
A drive has 80 minutes in about 6 on one core. "run" needs Linux and a built tree of that version on PYTHONPATH, the others only numpy.
What it can't show: the pictures are those of the drive as it went. A virtual car that is much slower or faster than the recorded one sees a road that is
too far on: trust its first 10 to 15 seconds. Steering is as recorded. Where the model slowed down stays at its place on the road (since 2026-12-31, before
that the virtual car stopped short of it or rolled through); a car that gets there at another speed would still have seen something else.
A plan that hardly differs in 80 minutes is no proof that nothing changed: look at the places where something had to change."""

import argparse
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np

MPH = 2.237
KEPT = ("t v a set on gas brake new new_stop new_src new_by old old_stop old_src old_by ld lv old_ld old_lv model follows limit").split()
NOT_FED = {"can", "sendcan", "radarState", "initData", "carParams", "narrowRoadEncodeIdx"}
MOVED = {"carState", "modelV2", "radarTracks", "selfdriveState", "controlsState", "carControl", "whiskersMapInfo"}
ASKED = {"gpsLocation", "gpsLocationExternal", "navRoute", "whiskersRoadMemory"}  # what the map service listens to
ANSWERS = .4  # s until the car does what is asked, as measured on the Sonata
PASSED = 3.  # m beyond the place where the recorded car slowed down: nothing is known any more of what the model would say there
HARDEST = -3.5  # m/s2, the most that the model asks for
STEP = .25  # m/s2 from one picture to the next, the most that its request changes: in the last meters the place jumps to and fro


class Otherwise(dict):
  def __init__(self, default):
    super().__init__()
    self.default = default

  def __missing__(self, key):
    return self.default


class Feed:
  """A SubMaster out of a log. What wasn't logged yet is an empty message that never came."""
  LISTS = {"pandaStates", "onroadEvents"}

  def __init__(self, new_message):
    self.new_message, self.data, self.frame = new_message, {}, 0
    self.updated, self.valid, self.alive, self.seen, self.freq_ok = (Otherwise(False) for _ in range(5))
    self.logMonoTime, self.recv_frame, self.recv_time = Otherwise(0), Otherwise(-1), Otherwise(0.)

  def __getitem__(self, kind):
    if kind not in self.data:
      self.data[kind] = getattr(self.new_message(kind, 0) if kind in self.LISTS else self.new_message(kind), kind)
    return self.data[kind]

  def put(self, kind, message, ns, valid=True):
    self.data[kind] = message
    self.updated[kind] = self.alive[kind] = self.seen[kind] = self.freq_ok[kind] = True
    self.valid[kind], self.logMonoTime[kind], self.recv_frame[kind], self.recv_time[kind] = valid, ns, self.frame, ns * 1e-9

  def all_checks(self, *_args, **_kwargs):
    return True

  all_alive = all_valid = all_freq_ok = all_checks


class Sent:
  def __init__(self):
    self.last = {}

  def send(self, kind, message):
    self.last[kind] = getattr(message, kind)


class Follows:
  """The set speed of the driver, as Set Speed Follows the Limit would have changed it. One that the driver chooses is taken over."""
  def __init__(self, params):
    from openpilot.whiskers.limit_press import LimitPress
    self.press, self.his, self.speed = LimitPress(params), 0., 0.

  def update(self, feed, v, his, enabled):
    if 20 < his < 200:
      if abs(his - self.his) > .3:
        self.speed = his
      self.his = his
    if self.speed:
      self.speed = self.press.update(feed, v, self.speed, enabled, False) or self.speed
    return self.speed


class Map:
  """The version's own map service over the recorded GPS and route, with a details file of today. Not in it: the stops that the 3X has learned."""
  def __init__(self, new_message, folder, learned):
    from openpilot.selfdrive.navigation import mapinfod
    self.service, self.map, self.learned = mapinfod, mapinfod.MapInfo(Path(folder)), learned
    self.feed = Feed(new_message)

  def message(self):
    ahead = self.service.with_learned(self.map.update(self.feed), self.feed, self.learned)
    self.feed.updated = Otherwise(False)
    return self.service.message(ahead)


class Virtual:
  """The car without the driver's feet: everything that was measured from the recorded one is moved to where this one is."""
  def __init__(self, now, cs, set_speed):
    self.t, self.v, self.a, self.recorded, self.goal, self.set = now, cs.vEgo, cs.aEgo, cs.vEgo, cs.aEgo, set_speed
    self.ahead = 0.  # m before the recorded car
    self.asked = None  # what its model asked for in the picture before

  def moved(self, kind, message, now):
    m = message.as_builder()
    x = getattr(m, kind)
    if kind == "carState":
      h = min(now - self.t, .05)
      self.a += (self.goal - self.a) * h / ANSWERS
      self.v = max(self.v + self.a * h, 0.)
      self.ahead += (self.v - x.vEgo) * h
      self.t, self.recorded = now, x.vEgo
      x.vEgo, x.aEgo, x.gasPressed, x.brakePressed, x.vCruise, x.standstill = self.v, self.a, False, False, self.set, self.v < .05
      x.cruiseState.enabled = True
    elif kind == "selfdriveState":
      x.enabled = x.active = True
      x.state = "enabled"
    elif kind == "controlsState":
      x.longControlState = "pid"
    elif kind == "carControl":
      x.enabled = x.longActive = True
    elif kind == "radarTracks":
      for q in x.points:
        q.dRel, q.vRel = max(q.dRel - self.ahead, .1), q.vRel + self.recorded - self.v
    elif kind == "whiskersMapInfo":
      for q in x.stops:
        q.distance -= self.ahead
      for q in x.curves:
        q.start, q.end = q.start - self.ahead, q.end - self.ahead
      x.nextSpeedLimitDistance = max(x.nextSpeedLimitDistance - self.ahead, 0.)
      x.highwayDistance = max(x.highwayDistance - self.ahead, 0.)
    else:
      for q in x.leadsV3:
        if len(q.x):
          q.x = [d - self.ahead for d in q.x]
      placed = self.same_place(x)
      self.asked = x.action.desiredAcceleration
      if not placed:
        more = self.v - self.recorded
        x.velocity.x = [max(v + more, 0.) for v in x.velocity.x]
        x.position.x = [d + more * t for d, t in zip(x.position.x, x.position.t, strict=True)]
    return m, x.as_reader()

  def same_place(self, x):
    """Where the driving model slows down, for a light, a bend or cars, is a place on the road, not a number of seconds from the car. Its plan is
    stretched to it, and what it asks for becomes what that takes from here (after longfix's tm_fix.py). False if it
    doesn't slow down, or if this car has passed the place."""
    v, d, t = np.maximum(x.velocity.x, 0.), np.maximum.accumulate(x.position.x), np.array(x.position.t)
    i, his, asked = int(v.argmin()), max(self.recorded, .05), float(x.action.desiredAcceleration)
    slow, at = float(v[i]), max(float(d[i]), .1)
    waits = his < 1.5 and slow < 1. and asked < .3  # the recorded car stands or is about to: its plan no longer tells how it got there
    slows = waits or (i > 0 and slow < his - 1. and asked < .1)
    if not slows or at - self.ahead < -PASSED:
      return False
    left = max(at - self.ahead, .1)
    needs, needed = max(self.v ** 2 - slow ** 2, 0.) / (2 * left), max(his ** 2 - slow ** 2, 0.) / (2 * at)
    share = 1. if waits or needed < .1 else min(max(-asked, 0.) / needed, 1.4)  # the model asks for less while there is time, and so it stays
    if self.v > slow:
      ask = float(max(-share * needs, HARDEST))
      x.action.desiredAcceleration = ask if self.asked is None else min(max(ask, self.asked - STEP), self.asked + STEP)
    if waits:
      speeds = np.maximum(self.v - needs * t, 0.)
      places = np.where(speeds > 0, np.minimum(self.v * t - needs * t ** 2 / 2, left), left)
    else:
      drop = np.clip((v - slow) / (his - slow), 0., 1.2)
      along = slow + drop * (self.v - slow) if self.v > slow else np.minimum(v, self.v)
      road = d * left / at
      when = np.concatenate(([0.], np.cumsum(np.diff(road) / np.maximum((along[1:] + along[:-1]) / 2, .2))))
      speeds, places = np.interp(t, when, along), np.interp(t, when, road)
    x.velocity.x, x.position.x = speeds.tolist(), np.maximum.accumulate(places).tolist()
    x.action.shouldStop = bool(slow < .5 and self.v < .5 and left < 3.)
    return True


def put_settings(params, settings):
  refused = []
  for name, value in settings.items():
    try:
      params.put(name, value, block=True)
    except Exception:
      try:
        params.put_bool(name, bool(value), block=True)
      except Exception as e:
        refused.append(f"{name}: {type(e).__name__}")
  return refused


def run(args):
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  from openpilot.common.prefix import OpenpilotPrefix
  from openpilot.selfdrive.controls import radard
  from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
  from openpilot.tools.lib.logreader import LogReader
  from openpilot.whiskers import features

  settings = json.load(open(args.settings))
  settings.update({name: False for name in args.off.split(",") if name})
  with OpenpilotPrefix():
    params = Params()
    print("settings that this version doesn't take:", put_settings(params, settings) or "none", flush=True)
    feed, sent, recorded, failed, rows = Feed(messaging.new_message), Sent(), {}, {}, []
    radar = planner = virtual = follows = None
    roads = Map(messaging.new_message, args.map, features.on(params, "WhiskersLearnedStops")) if args.map else None
    set_speed, clock, now_ns, began = 0., time.monotonic, [None], time.monotonic()
    time.monotonic = lambda: now_ns[0] * 1e-9 if now_ns[0] else clock()  # rules that wait some seconds wait the drive's seconds
    for minute in range(args.first, args.last + 1):
      path = os.path.join(args.files, str(minute), "rlog.zst")
      if not os.path.exists(path):
        print("no full log of minute", minute, flush=True)
        continue
      messages = sorted(LogReader(path, sort_by_time=False), key=lambda m: m.logMonoTime)
      # Not the first message: some at the beginning of a file are minutes old
      began_ns = next((m.logMonoTime for m in messages if m.which() == "modelV2"), 0)
      if planner is None:
        CP = next((m.carParams for m in messages if m.which() == "carParams"), None)
        if CP is None:
          raise SystemExit(f"minute {minute} has no carParams, begin with another one")
        params.put("CarParams", CP.as_builder().to_bytes(), block=True)
        radar = radard.RadarD(CP.radarDelay, second_witness=features.on(params, "WhiskersSecondWitness"),
                              crawl_seen=features.on(params, "WhiskersCrawlSeen"))
        planner, follows = LongitudinalPlanner(CP), Follows(params)
        print("reasons that can slow it:", *planner.slowdowns.sources, flush=True)
      for m in messages:
        kind, now_ns[0] = m.which(), m.logMonoTime
        if kind in ("longitudinalPlan", "whiskersSpeedPlan", "radarState"):
          recorded[kind] = getattr(m, kind)
        if kind in NOT_FED:
          continue
        now = minute * 60 + (m.logMonoTime - began_ns) * 1e-9
        if args.start is not None and now > args.start + args.seconds:
          break
        if kind == "carState":
          his = m.carState.vCruise
        if roads is not None and kind in ASKED:
          roads.feed.put(kind, getattr(m, kind), now_ns[0], m.valid)
        if roads is not None and kind == "whiskersMapInfo":
          m = roads.message().as_reader()
        if virtual is not None and kind in MOVED:
          m, message = virtual.moved(kind, m, now)
        else:
          message = getattr(m, kind)
          if kind == "carState":
            set_speed = message.vCruise if 20 < message.vCruise < 200 else set_speed
            if args.start is not None and now >= args.start:
              virtual = Virtual(now, message, set_speed)
        feed.put(kind, message, now_ns[0], m.valid)
        if kind == "carState":
          speed = follows.update(feed, message.vEgo, message.vCruise if virtual is None else his, feed["selfdriveState"].enabled)
          if virtual is not None and args.follow:
            virtual.set = speed
        if kind != "modelV2":
          continue
        feed.frame += 1
        radar.update(feed, feed["radarTracks"])
        feed.put("radarState", radar.radar_state, now_ns[0])
        if (rule := planner.approach.rule) is not None:
          rule.grip = math.inf  # the recorded car didn't brake as this one asks, which looks like ice: it slowed down for a stop sign from 300 m on
        try:
          planner.update(feed)
          planner.publish(feed, sent)
        except Exception as e:
          what = f"{type(e).__name__}: {str(e)[:150]}"
          failed[what] = failed.get(what, 0) + 1
          if failed[what] == 1:
            traceback.print_exc()
          continue
        new, old = sent.last["longitudinalPlan"], recorded.get("longitudinalPlan")
        if virtual is not None:
          virtual.goal = float(new.aTarget)
        by = [str(getattr(p, "slowedBy", "")) for p in (sent.last.get("whiskersSpeedPlan"), recorded.get("whiskersSpeedPlan"))]
        leads = [r.leadOne if r is not None else None for r in (feed["radarState"], recorded.get("radarState"))]
        leads = [x for l in leads for x in ((l.dRel, l.vLead) if l is not None and l.present else (np.nan, np.nan))]
        cs = feed["carState"]
        rows.append((now, cs.vEgo, cs.aEgo, cs.vCruise, bool(feed["carControl"].longActive), cs.gasPressed, cs.brakePressed,
                     new.aTarget, new.shouldStop, str(new.longitudinalPlanSource), by[0],
                     old.aTarget if old else np.nan, old.shouldStop if old else False, str(old.longitudinalPlanSource) if old else "", by[1],
                     *leads, float(message.action.desiredAcceleration), follows.speed, follows.press.limit))
        feed.updated = Otherwise(False)
      print("minute", minute, len(rows), "pictures", f"{clock() - began:.0f} s", failed or "", flush=True)
    time.monotonic = clock
  np.savez_compressed(args.out, **{c: np.array([r[i] for r in rows]) for i, c in enumerate(KEPT)})
  if failed:
    raise SystemExit(f"the planner failed: {failed}")


def clock_time(t):
  return f"{int(t // 60)}:{t % 60:04.1f}"


def load(path):
  z = np.load(path)
  _, keep = np.unique(np.round(z["t"], 2), return_index=True)
  return {c: z[c][keep] for c in z.files}


def stretches(t, mask, least, apart=1.5):
  at = np.flatnonzero(mask)
  if not len(at):
    return []
  cut = np.flatnonzero(np.diff(t[at]) > apart)
  return [(a, b) for a, b in zip(at[np.r_[0, cut + 1]], at[np.r_[cut, len(at) - 1]], strict=True) if t[b] - t[a] >= least]


def reasons(names):
  return "/".join(sorted(set(names.tolist()) - {"nothing", ""})) or "-"


def ahead(D, k):
  return "nobody ahead" if np.isnan(D["ld"][k]) else f"ahead {D['ld'][k]:.0f} m {D['lv'][k] * MPH:.0f} mph"


def changes(args):
  D = load(args.out)
  t, d = D["t"], D["new"].astype(float) - D["old"].astype(float)
  on = D["on"] & ~D["gas"] & ~D["brake"] & np.isfinite(d)
  same = [f"to {x} m/s2 in {(abs(d[on]) < x).mean():.0%}" for x in (.01, .1)]
  print(f"{on.sum() / 1200:.1f} of {len(t) / 1200:.1f} minutes engaged, the same", ", ".join(same))
  for title, mask, least in (("brakes harder or eases off more", on & (d < -args.least) & (D["v"] > .1), .3),
                             ("goes faster or brakes less", on & (d > args.least) & (D["v"] > .1), .3),
                             ("stops, or doesn't any more", on & (D["new_stop"] != D["old_stop"]), .3),
                             ("another reason", on & (D["new_by"] != D["old_by"]), .5)):
    found = stretches(t, mask, least)
    print(f"\n{title}: {len(found)}")
    for a, b in found:
      r, k = slice(a, b + 1), a + int(np.argmax(abs(d[a:b + 1])))
      print(" | ".join((f"  {clock_time(t[a]):>7} to {clock_time(t[b]):>7} {D['v'][k] * MPH:3.0f} mph, set {D['set'][k] / 1.609:3.0f}",
                        f"plan {D['old'][k]:5.2f} -> {D['new'][k]:5.2f}, the model alone {D['model'][k]:5.2f}",
                        *(f"{reasons(D['old' + x][r])} -> {reasons(D['new' + x][r])}" for x in ("_by", "_src")), ahead(D, k))))


def limits(args):
  D = load(args.out)
  t, mine, his = D["t"], D["follows"] / 1.609, D["set"] / 1.609
  at = [i for i in np.flatnonzero((abs(np.diff(mine)) > .3) & (abs(np.diff(his)) < .3)) + 1 if D["limit"][i]]
  print(f"{len(at)} times, limit known in {(D['limit'] > 0).mean():.0%} of the drive")
  for i, end in zip(at, [t[j] for j in at[1:]] + [np.inf][:len(at)], strict=True):
    r = (t > t[i] + 8) & (t < min(t[i] + 45, end)) & D["on"]
    line = f"{clock_time(t[i]):>7} {D['v'][i] * MPH:3.0f} mph, limit {D['limit'][i]:.0f}: set {mine[i - 1]:3.0f} -> {mine[i]:3.0f}"
    if r.sum() < 60:
      print(line)
      continue
    set_then, drove = np.median(his[r]), np.percentile(D["v"][r], 85) * MPH
    odd = "FASTER than the driver" if mine[i] > max(set_then, drove) + 7 else "SLOWER than the driver" if mine[i] < drove - 4 else ""
    print(line, f"after it the driver had set {set_then:3.0f} and drove {drove:3.0f}", odd, sep=" | ")


def pedals(D):
  """(gas or brake, second, for how long) whenever the driver took a pedal while the car drove itself."""
  t, out = D["t"], []
  for pedal in ("brake", "gas"):
    for a, b in stretches(t, D[pedal], 0., apart=.8):
      if a > 0 and t[a] - t[a - 1] < 1 and D["on"][max(a - 20, 0):a].mean() > .7:
        out.append((pedal, float(t[a]), float(t[b] - t[a])))
  return sorted(out, key=lambda e: e[1])


def feet(args):
  D = load(args.out)
  found = pedals(D)
  for number, (pedal, at, long) in enumerate(found):
    i, j = np.searchsorted(D["t"], [at, at + long])
    after = D["v"][min(j, len(D["v"]) - 1)] * MPH
    print(f"{number:3d} {pedal:5s} {clock_time(at):>7} for {long:4.1f} s, {D['v'][i] * MPH:3.0f} -> {after:3.0f} mph, set {D['set'][i] / 1.609:3.0f}",
          f"asked before {D['old'][i - 1]:5.2f}, new {D['new'][i - 1]:5.2f}", ahead(D, i), sep=" | ")
  if args.moments:
    json.dump(found, open(args.moments, "w"))


def speed(D, at):
  return D["v"][int(np.argmin(abs(D["t"] - at)))] * MPH


def alone(args):
  D = load(args.out)
  for number, (pedal, at, long) in enumerate(json.load(open(args.moments))):
    path = os.path.join(args.runs, f"{number}.npz")
    if not os.path.exists(path):
      print(f"{pedal:5s} {clock_time(at):>7} no run")
      continue
    N = load(path)
    r, q = (D["t"] >= at - 1) & (D["t"] < at + 13), N["t"] >= at - 1
    gap = np.where(np.isnan(N["ld"][q]), np.inf, N["ld"][q]) / np.maximum(N["v"][q], 1)
    gap = gap[N["v"][q] > 3]
    print(f"{pedal:5s} {clock_time(at):>7} {long:4.1f} s",
          f"driver {speed(D, at):3.0f}, 5 s on {speed(D, at + 5):3.0f}, 12 s on {speed(D, at + 12):3.0f} mph, hardest {-D['a'][r].min():.2f}",
          f"alone {speed(N, at + 5):3.0f}, {speed(N, at + 12):3.0f} mph, hardest {-N['a'][q].min():.2f}, nearest {gap.min() if len(gap) else np.inf:.1f} s",
          reasons(N["new_by"][q]), sep=" | ")


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  what = parser.add_subparsers(dest="what", required=True)
  p = what.add_parser("run")
  for name in ("out", "settings", "files"):
    p.add_argument(name)
  p.add_argument("first", type=int)
  p.add_argument("last", type=int)
  p.add_argument("--from", dest="start", type=float)
  p.add_argument("--for", dest="seconds", type=float, default=15.)
  p.add_argument("--off", default="")
  p.add_argument("--follow", action="store_true")
  p.add_argument("--map", help="folder with the map's details file: ask the version's own map service instead of believing what was recorded")
  p.set_defaults(do=run)
  p = what.add_parser("changes")
  p.add_argument("out")
  p.add_argument("--least", type=float, default=.25)
  p.set_defaults(do=changes)
  p = what.add_parser("limits")
  p.add_argument("out")
  p.set_defaults(do=limits)
  p = what.add_parser("feet")
  p.add_argument("out")
  p.add_argument("moments", nargs="?")
  p.set_defaults(do=feet)
  p = what.add_parser("alone")
  for name in ("out", "moments", "runs"):
    p.add_argument(name)
  p.set_defaults(do=alone)
  args = parser.parse_args()
  args.do(args)


if __name__ == "__main__":
  sys.exit(main())
