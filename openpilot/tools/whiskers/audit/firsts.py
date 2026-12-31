#!/usr/bin/env python3
"""firsts.py DRIVE: what is new in the build and had never been driven before: did it come up, how did it go, and what did the driver do about it?

A review says what was wrong; this asks after each new function by name, against the number that was written down before the drive. "Never came up" is an
answer: that function is still untried. Run review.py on the drive first, the stops, starts and bends come from there."""

import argparse
import itertools
import json
import multiprocessing
import os
import statistics

from openpilot.tools.whiskers.audit.drive import MPH, clock

KINDS = ("carState", "carControl", "selfdriveState", "whiskersRoadSigns", "whiskersLaneChange", "whiskersSpeedPlan", "navInstruction")
LOOK_LIMIT = 0.2  # s for one look of the sign camera, over which it came too late to be of use
TAP = 1.0  # s, as in approach.py
WHAT = {"stopSign": "stop sign", "signal": "light"}
FULL = 0.9  # of the steering's power


def minute(job):
  """One row per 0.1 s: everything that this file asks for. A message that an older build doesn't have stays None"""
  from openpilot.tools.whiskers.audit import logs

  number, path = job
  known = {f.name for f in logs.schema().Event.schema.node.struct.fields}
  names = "v gas brake hand angle fault lat long on torque says looking look why finish push nav dash set stop"
  s = dict.fromkeys(names.split())
  rows, start, last = [], None, -1.0
  for t, m in logs.only(path, tuple(k for k in KINDS if k in known)):
    k = m.which()
    x = getattr(m, k)
    if k == "carState":
      start = t if start is None else start
      s |= {"v": x.vEgo, "gas": x.gasPressed, "brake": x.brakePressed, "hand": x.steeringPressed, "angle": x.steeringAngleDeg}
      s |= {"dash": x.vEgoCluster * MPH, "set": x.vCruiseCluster / 1.609344 if x.cruiseState.enabled else None}
      s["fault"] = x.steerFaultTemporary or x.steerFaultPermanent
      at = (t - start) * 1e-9
      if at - last >= 0.1:
        rows.append({"t": 60.0 * number + at, **s})
        last = at
    elif k == "carControl":
      s |= {"lat": x.latActive, "long": x.longActive, "torque": abs(x.actuators.torque)}
    elif k == "selfdriveState":
      s |= {"on": x.enabled, "says": x.alertText1}
    elif k == "whiskersRoadSigns":
      s |= {"looking": x.looking, "look": x.executionTime, "why": x.why}
      halts = [y for y in x.stops if str(y.action) == "stop" and 0 < y.distance < 120]
      s["stop"] = (str(halts[0].kind), str(halts[0].lamp), round(halts[0].distance)) if halts else None
    elif k == "whiskersLaneChange":
      s["finish"] = getattr(x, "turnFinish", None)
    elif k == "whiskersSpeedPlan":
      s["push"] = x.approach.push
    elif k == "navInstruction":
      s["nav"] = m.valid and x.distanceRemaining > 0
  return rows


def parts(rows, test, gap=1.0, least=0.0):
  """[rows] of each time that the test held, over gaps this short"""
  out = []
  for r in rows:
    if test(r):
      if out and r["t"] - out[-1][-1]["t"] <= gap:
        out[-1].append(r)
      else:
        out.append([r])
  return [p for p in out if p[-1]["t"] - p[0]["t"] >= least]


def after(rows, t, seconds, key):
  """Seconds until the driver did that, None if not in this time"""
  return next((r["t"] - t for r in rows if t <= r["t"] <= t + seconds and r[key]), None)


def share(some, many):
  return f"{100 * len(some) / len(many):.0f} %" if many else "-"


def stops(score):
  ours = [s["jump"] for s in score.get("quality", {}).get("stops", []) if s["ours"] and s["jump"] is not None]
  if not ours:
    return "never came up: no stop by itself"
  soft = sum(x < 1.0 for x in ours)
  good = statistics.median(ours) < 0.8 and soft >= 0.9 * len(ours)
  few = "" if len(ours) >= 5 else ", too few to be sure"
  middle = f"a jump of {statistics.median(ours):.2f} m/s² in the middle (aim under 0.8)"
  return f"{'GOOD' if good else 'NOT YET'}{few}: {len(ours)} stops, {middle}, {soft} of them under 1.0"


def starts(score):
  q = score.get("quality", {}).get("rows", {})
  foot, wait = (q.get(k, {}).get("value") for k in ("start_foot", "start_wait"))
  if foot is None:
    return "too few starts behind a car to say"
  waited = "" if wait is None else f", {wait:.1f} s after the car ahead where it went by itself"
  return f"{'GOOD' if foot <= 10 else 'NOT YET'}: he had to start it in {foot:.0f} % (aim 10){waited}"


def signs(rows):
  route = [r for r in rows if r["nav"] and (r["v"] or 0) > 2]
  if not route or all(r["looking"] is None for r in route):
    return ["never came up: no drive with a route and a sign camera"]
  looks = [r["look"] for r in route if r["looking"] and r["look"]]
  out = [f"looking {share([r for r in route if r['looking']], route)} of {len(route) / 600:.0f} min with a route"]
  if looks:
    out[0] += f"; a look {statistics.median(looks) * 1000:.0f} ms, over {LOOK_LIMIT * 1000:.0f} ms {share([x for x in looks if x > LOOK_LIMIT], looks)}"
  off = parts(route, lambda r: not r["looking"], 2, 2)
  return out + [f"off at {clock(p[0]['t'])} for {p[-1]['t'] - p[0]['t']:.0f} s: {p[0]['why'] or 'no reason given'}" for p in off]


def steering_on(rows):
  """Keep Steering After Braking: the steering alone, with nobody on the brake"""
  out = []
  for p in parts(rows, lambda r: r["lat"] and not r["long"] and not r["brake"] and not r["gas"] and (r["v"] or 0) > 2, 0.5, 1.0):
    braked = [r for r in rows if p[0]["t"] - 3 <= r["t"] < p[0]["t"] and r["brake"]]
    if not braked:
      continue
    hand, fault = after(rows, p[0]["t"], p[-1]["t"] - p[0]["t"], "hand"), any(r["fault"] for r in p)
    line = f"{clock(p[0]['t'])}: steered on for {p[-1]['t'] - p[0]['t']:.0f} s from {p[0]['v'] * MPH:.0f} mph"
    out.append(line + ("" if hand is None else f", his hand after {hand:.1f} s") + (", **A STEERING FAULT**" if fault else ""))
  return out or ["never came up"]


def turns(rows):
  out = []
  for p in parts(rows, lambda r: r["finish"], 1.0):
    end = p[-1]["t"]
    mine = after(rows, p[0]["t"] + 1.0, end - p[0]["t"] + 2.0, "hand")
    brake = after(rows, p[0]["t"], end - p[0]["t"] + 2.0, "brake")
    most = max(p, key=lambda r: abs(r["angle"]))["angle"]
    line = f"{clock(p[0]['t'])}: {end - p[0]['t']:.0f} s at {p[0]['v'] * MPH:.0f} mph, wheel {p[0]['angle']:.0f} to {most:.0f} degrees"
    out.append(line + ("; he left it alone" if mine is None and brake is None else "; **he took the wheel**" if mine is not None else "; **he braked**"))
  return out or ["never came up"]


def pull(rows):
  went = parts(rows, lambda r: (r["push"] or 0) > 0.05 and r["long"] and not r["gas"], 1.0, 2.0)
  out = []
  for p in went:
    seconds, gas = p[-1]["t"] - p[0]["t"], after(rows, p[0]["t"], p[-1]["t"] - p[0]["t"] + 1.0, "gas")
    gained = (p[-1]["v"] - p[0]["v"]) / seconds
    line = f"{clock(p[0]['t'])}: {p[0]['v'] * MPH:.0f} to {p[-1]['v'] * MPH:.0f} mph in {seconds:.0f} s, {gained:.1f} m/s²"
    out.append(line + ("" if gas is None else f"; **he gave gas after {gas:.0f} s**"))
  return out or ["never came up"]


def taps(rows):
  """A short press of the gas on the way to a stop: up to home15 it also ended the stop for a red light"""
  out = []
  for p in parts(rows, lambda r: r["gas"], 0.3):
    before = [r for r in rows if p[0]["t"] - 1 <= r["t"] < p[0]["t"]]
    if p[-1]["t"] - p[0]["t"] > TAP or (p[0]["v"] or 0) < 1 or not before or not before[-1]["long"] or not (before[-1]["stop"] or p[0]["stop"]):
      continue
    kind, lamp, far = before[-1]["stop"] or p[0]["stop"]
    then = [r for r in rows if p[-1]["t"] < r["t"] <= p[-1]["t"] + 15]
    stood = next((r["t"] for r in then if r["v"] < 0.3), None)
    foot = next((r["t"] for r in then if r["brake"] and r["t"] <= (stood or r["t"])), None)
    end = "**it did not stop**" if stood is None else "**he had to brake**" if foot is not None else "it still stopped by itself"
    out.append(f"{clock(p[0]['t'])}: gas for {p[-1]['t'] - p[0]['t'] + 0.1:.1f} s at {p[0]['v'] * MPH:.0f} mph, {far} m before a {WHAT.get(kind, kind)}"
               + (f" ({lamp})" if kind == "signal" else "") + f"; {end}")
  return out or ["never came up"]


def dash(rows):
  """The speedometer against the set speed, where nothing but the set speed holds the car"""
  held = [r for p in parts(rows, lambda r: r["long"] and not r["gas"] and r["set"] and r["set"] > 64 and -1.5 < r["dash"] - r["set"] < 3, 0.5, 5) for r in p]
  if len(held) < 300:
    return ["too little driving at a set speed of 65 or more to say"]
  more = [round(r["dash"]) - round(r["set"]) for r in held]
  high = [x for x in more if x > 0]
  good = len(high) <= 0.25 * len(more)
  return [f"{'GOOD' if good else 'NOT YET'}: in {len(more) / 600:.0f} min near the set speed the dash showed more than it in {share(high, more)} (aim 25), "
          + f"2 more in {share([x for x in more if x > 1], more)}"]


def lines_hidden(rows):
  said = parts(rows, lambda r: r["says"] and r["says"].startswith("Lane Lines Hard to See"), 2)
  return [f"{clock(p[0]['t'])}: said at {p[0]['v'] * MPH:.0f} mph. Look at the pictures: was there snow?" for p in said] or ["never came up"]


def bends(rows):
  """Ramps and bends at speed: does the steering keep a reserve? The mended rule needs a wide, flat one to show itself"""
  fast = [r for r in rows if r["lat"] and not r["hand"] and (r["v"] or 0) > 13]
  if not fast:
    return ["never came up"]
  tight = parts(fast, lambda r: (r["torque"] or 0) > FULL, 0.5, 0.2)
  if not tight:
    return ["GOOD: never over 0.9 of the steering's power above 29 mph with his hands off"]
  return [f"{clock(p[0]['t'])}: over 0.9 of the steering's power for {p[-1]['t'] - p[0]['t']:.1f} s at {p[0]['v'] * MPH:.0f} mph" for p in tight]


def report(rows, score):
  out = ["## What had never been driven", ""]
  for name, said in (
    ("Limo Stop", [stops(score)]),
    ("Starts behind a car", [starts(score)]),
    ("Keep Up Speed's stronger pull", pull(rows)),
    ("Sign camera with a route", signs(rows)),
    ("Keep Steering After Braking", steering_on(rows)),
    ("Finish the Turn You Start", turns(rows)),
    ("A tap of the gas before a stop", taps(rows)),
    ("Set Speed as on the Dash", dash(rows)),
    ("Lane Lines Hard to See", lines_hidden(rows)),
    ("The steering's reserve on ramps", bends(rows)),
  ):
    out += [f"**{name}**", "", *(f"- {line}" for line in said), ""]
  return out + ["The set speed that follows the limit, the ramps' merging cars and every slowdown: see What each function did in report.md.", ""]


def main():
  from openpilot.tools.whiskers.audit import review

  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("drive")
  args = p.parse_args()
  logs = review.minutes(args.drive)
  if not logs:
    raise SystemExit(f"no logs of {args.drive}")
  if "AUDIT_SCHEMA" not in os.environ and review.formats():
    os.environ["AUDIT_SCHEMA"] = review.formats()[-1]
  with multiprocessing.Pool(review.workers(), initializer=review.quietly) as pool:
    rows = list(itertools.chain.from_iterable(pool.map(minute, logs.items())))
  folder = f"{review.HOME}/reviews/{review.name_of(next(iter(logs.values())))}"
  score = {}
  if os.path.exists(f"{folder}/score.json"):
    with open(f"{folder}/score.json", encoding="utf8") as f:
      score = json.load(f)
  text = "\n".join(report(rows, score))
  print(text)
  if os.path.isdir(folder):
    with open(f"{folder}/firsts.md", "w", encoding="utf8") as f:
      f.write(text)


if __name__ == "__main__":
  main()
