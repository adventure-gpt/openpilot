"""How good a drive was, in numbers with units, and from them a score from 0 to 100 for each part.

The numbers are what counts. The score only makes them comparable: 100 is what a very good human driver or better does, 0 is where nobody would leave
it on, and both ends are in MEASURES, for everybody to see and argue with. A part without enough data has no score, and is never counted as fine.
A score is about WhiskersPilot only, so only the time in which it steered, or controlled the speed, is looked at.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np

from openpilot.tools.whiskers.pipeline import facts
from openpilot.tools.whiskers.pipeline.dream import moments, places
from openpilot.tools.whiskers.pipeline.facts import DT, HALF_WIDTH, MPH, Signals, num

VERSION = 4


@dataclass(frozen=True)
class Measure:
  part: str
  words: str
  unit: str
  good: float
  bad: float
  base: str  # what it is counted over: km, lat_km, stops, curves, following, free, lights, limits
  least: float  # of that, or it isn't known
  noise: float  # a difference smaller than this says nothing
  closed: bool = True  # can be compared in a replay of the recording. The other cars drive as they did, so following can't
  digits: int = 2


MEASURES = {
  "jerk": Measure("comfort", "change of acceleration that 95% of the time stays under", "m/s³", 0.5, 1.8, "km", 1, 0.08),
  "abrupt": Measure("comfort", "sudden changes of acceleration", "per 10 km", 0, 8, "km", 5, 0.8, digits=1),
  "side_jerk": Measure("comfort", "sideways change that 95% of the time stays under", "m/s³", 0.7, 2.4, "lat_km", 1, 0.08),
  "false_brake": Measure("braking", "slowdowns with no reason in sight", "per 10 km", 0, 4, "km", 5, 0.4, digits=1),
  "hard_brake": Measure("braking", "hard braking by itself", "per 10 km", 0, 3, "km", 5, 0.4, digits=1),
  "stops_alone": Measure("stops", "stops that it made without the driver's brake", "%", 100, 50, "stops", 4, 5, digits=0),
  "late_brake": Measure("stops", "stops where it wasn't braking enough", "%", 0, 40, "stops", 4, 5, digits=0),
  "stop_effort": Measure("stops", "hardest braking of its own stops, the middle one", "m/s²", 1.3, 2.8, "own_stops", 3, 0.1),
  "rolled": Measure("stops", "stop signs and stops that it rolled through", "%", 0, 30, "stops", 4, 5, digits=0),
  "light_doubt": Measure("lights", "lights that it passed against its own model", "%", 0, 20, "lights", 4, 5, digits=0),
  "over_line": Measure("lanes", "time with a side over a line", "%", 0, 1.5, "lat_km", 2, 0.1),
  "near_line": Measure("lanes", "time closer than 15 cm to a line", "%", 0.5, 6, "lat_km", 2, 0.4),
  "off_middle": Measure("lanes", "distance from the lane's middle, on average", "m", 0.1, 0.4, "lat_km", 2, 0.02),
  "swerve": Measure("lanes", "abrupt steering", "per 10 km", 0, 6, "lat_km", 5, 0.8, digits=1),
  "curve_side": Measure("curves", "sideways acceleration in its curves, 9 of 10 stay under", "m/s²", 1.9, 3.2, "curves", 5, 0.08),
  "curve_fast": Measure("curves", "curves taken fast", "%", 0, 40, "curves", 5, 4, digits=0),
  "under": Measure("pace", "slower than it could be on a clear road", "mph", 0.7, 5, "free", 60, 0.3, digits=1),
  "gas_help": Measure("pace", "times the driver pressed the gas", "per 10 km", 0, 12, "km", 5, 1, digits=1),
  "slow_go": Measure("pace", "times it stood until the driver pressed the gas", "per 10 km", 0, 3, "km", 5, 0.4, digits=1),
  "gap": Measure("following", "seconds behind a car, 9 of 10 are over", "s", 1.3, 0.7, "following", 60, 0.05, closed=False),
  "closing": Measure("following", "times it came up fast on a car", "per 10 km", 0, 3, "km", 5, 0.4, closed=False, digits=1),
  "takeovers": Measure("takeovers", "times the driver took over, without turns", "per 10 km", 0, 6, "km", 5, 0.5, closed=False, digits=1),
  "steer_help": Measure("takeovers", "times the driver steered against it", "per 10 km", 0, 10, "lat_km", 5, 1, closed=False, digits=1),
  "speeding": Measure("legality", "time more than 5 mph over the limit", "%", 0, 25, "limits", 120, 2, digits=1),
  "signs_run": Measure("legality", "stop signs of the map that it didn't stop at", "%", 0, 40, "signs", 3, 5, digits=0),
}  # fmt: skip
WEIGHTS = {"braking": 2, "stops": 2, "lanes": 2, "legality": 2, "comfort": 1.5, "curves": 1, "pace": 1, "following": 1.5, "takeovers": 2, "lights": 1.5}
PARTS = tuple(WEIGHTS)
EDGE = 0.15  # m


def points(m: Measure, value: float) -> float:
  return float(np.clip((m.bad - value) / (m.bad - m.good), 0, 1) * 100)


def prepare(folder, drive: str) -> tuple[Signals, dict, list[list], list[dict]] | None:
  """A recorded drive with the map laid on it: (signals, {"source", "crossings"}, what changed, what is known of its minutes)."""
  arrays, abouts = facts.load(folder)
  if not arrays:
    return None
  s = Signals(arrays)
  known = places.add_to(s, drive)
  if seen := places.truth().get(drive[:8]):
    first = int(s.slot[0])
    known = places.lay_truth(s, known, seen, {about["minute"]: about["first"] // 100_000_000 - first for about in abouts})
  changes = [c for about in abouts for c in about["context"]]
  return s, known, changes, abouts


def measure(s: Signals, found: list[dict], crossings: list[list], where: np.ndarray | None = None) -> tuple[dict[str, float], dict[str, float]]:
  """(numbers, what each was counted over). where: only these tenths count."""
  where = np.ones(s.n, bool) if where is None else where
  v, acc = np.nan_to_num(s.v), moments.smooth(s.a)
  long_on, lat_on = s.on("long_on") & where, s.on("lat_on") & ~s.on("steer_pressed") & where
  mine = moments.alone(s) & where
  signal = s.on("blinker_l") | s.on("blinker_r") | (np.nan_to_num(s.lane_change) > 0)
  counted = [e for e in found if where[min(e["a"], s.n - 1)] and e["who"] != "driver"]
  by_driver = [e for e in found if where[min(e["a"], s.n - 1)] and e["who"] == "driver"]
  many = Counter(e["kind"] for e in counted)
  helped = Counter(e["kind"] for e in by_driver)
  km, lat_km = float((v * long_on).sum() * DT / 1000), float((v * lat_on).sum() * DT / 1000)

  stops = [e for e in facts.detect(s, []) if e["kind"] == "stop" and where[e["a"]] and long_on[max(e["a"], 0) : e["b"]].mean() > 0.3]
  own = [e for e in stops if not e["facts"]["driver_braked"] and long_on[e["a"] : e["b"]].mean() > 0.9]
  approaches = len(stops) + many["rolled_stop"]
  curves = [e for e in facts.detect(s, []) if e["kind"] == "curve" and where[e["a"]] and mine[e["a"] : e["b"]].mean() > 0.5]

  gap_l, gap_r = -s.line_l - HALF_WIDTH, s.line_r - HALF_WIDTH
  sure_l, sure_r = np.nan_to_num(s.line_l_p) > 0.6, np.nan_to_num(s.line_r_p) > 0.6
  lane = lat_on & ~signal & (v > 6) & (sure_l | sure_r)
  nearest = np.minimum(np.where(sure_l, np.nan_to_num(gap_l, nan=9), 9), np.where(sure_r, np.nan_to_num(gap_r, nan=9), 9))
  both = lane & sure_l & sure_r & (np.nan_to_num(s.line_r - s.line_l) < 4.6)

  still_turning = np.abs(moments.sideways(s)) > 0.8
  target = np.fmin(s.set_speed, np.where(np.isfinite(s.limit), np.maximum(s.limit, s.v), np.inf))
  free = mine & (np.nan_to_num(s.lead) < 0.5) & ~still_turning & ~s.on("plan_stop") & ~signal & (v > 8) & np.isfinite(target)
  following = long_on & s.on("lead") & (v > 8) & (np.nan_to_num(s.lead_d) > 0) & (s.lead_d < 4 * v)
  limited = long_on & np.isfinite(s.limit) & (v > 3)
  jerk = np.abs(moments.slope(acc, 1.0))[mine & (v > 0.5)]
  side_jerk = np.abs(moments.slope(moments.smooth(moments.sideways(s), 3), 0.5))[lat_on & ~signal & (v > 6)]
  signs = [c for c in crossings if c[1] == moments.STOP and c[2] and c[0] < s.n and long_on[max(c[0] - 30, 0) : c[0] + 1].mean() > 0.8]
  lights = [c for c in crossings if c[1] == moments.LIGHT and c[0] < s.n and long_on[max(c[0] - 30, 0) : c[0] + 1].mean() > 0.8]

  base = {
    "km": km,
    "lat_km": lat_km,
    "stops": approaches,
    "own_stops": len(own),
    "curves": len(curves),
    "lights": len(lights),
    "signs": len(signs),
    "free": float(free.sum() * DT),
    "following": float(following.sum() * DT),
    "limits": float(limited.sum() * DT),
  }

  def share(x, of) -> float:
    return 100.0 * x / of if of else np.nan

  def per10(x, of: float) -> float:
    return 10.0 * x / of if of else np.nan

  def part(x: np.ndarray, q: float) -> float:
    x = x[np.isfinite(x)]
    return float(np.percentile(x, q)) if len(x) else np.nan

  taken = [e for e in by_driver if e["kind"] == "takeover" and e["facts"].get("then") != "turned"]
  numbers = {
    "jerk": part(jerk, 95),
    "abrupt": per10(many["abrupt"], km),
    "side_jerk": part(side_jerk, 95),
    "false_brake": per10(many["false_brake"], km),
    "hard_brake": per10(many["hard_brake"], km),
    "stops_alone": share(len(own), approaches),
    "late_brake": share(min(many["late_brake"], approaches), approaches),
    "stop_effort": part(np.array([e["facts"]["hardest"] for e in own if "hardest" in e["facts"]], float), 50),
    "rolled": share(many["rolled_stop"], approaches),
    "light_doubt": share(many["light_doubt"], len(lights)),
    "over_line": share((nearest[lane] < 0).sum(), lane.sum()),
    "near_line": share((nearest[lane] < EDGE).sum(), lane.sum()),
    "off_middle": float(np.abs((s.line_l + s.line_r)[both] / 2).mean()) if both.any() else np.nan,
    "swerve": per10(many["swerve"], lat_km),
    "curve_side": part(np.array([e["facts"]["lat_accel"] for e in curves], float), 90),
    "curve_fast": share(many["curve_fast"], len(curves)),
    "under": float(np.maximum(target - s.v, 0)[free].mean() * MPH) if free.any() else np.nan,
    "gas_help": per10(helped["gas_help"], km),
    "slow_go": per10(many["slow_go"], km),
    "gap": part((s.lead_d / np.maximum(v, 1))[following], 10),
    "closing": per10(many["closing_fast"], km),
    "takeovers": per10(len(taken) + many["late_brake"], km),
    "steer_help": per10(helped["steer_help"], lat_km),
    "speeding": share((np.nan_to_num(s.v - s.limit)[limited] > 2.24).sum(), limited.sum()),
    "signs_run": share(many["ran_stop"], len(signs)),
  }
  return {k: x for k, x in ((k, num(x, 3)) for k, x in numbers.items()) if x is not None}, {k: num(x, 2) for k, x in base.items()}


def card(numbers: dict[str, float], base: dict[str, float]) -> dict:
  """{"total", "parts": {part: score or None}, "measures": {name: {value, score, over}}}, with the unknown said to be unknown."""
  measures: dict[str, dict] = {}
  for name, m in MEASURES.items():
    enough = (base.get(m.base) or 0) >= m.least and numbers.get(name) is not None
    measures[name] = {"value": numbers.get(name), "over": base.get(m.base), "score": round(points(m, numbers[name])) if enough else None}
  parts: dict[str, int | None] = {}
  for part in PARTS:
    known = [measures[n]["score"] for n, m in MEASURES.items() if m.part == part and measures[n]["score"] is not None]
    # the worst of a part counts as much as the rest together: people remember that one
    parts[part] = round(0.5 * float(np.mean(known)) + 0.5 * min(known)) if known else None
  total = [(x, WEIGHTS[p]) for p, x in parts.items() if x is not None]
  return {
    "total": round(sum(x * w for x, w in total) / sum(w for _, w in total)) if len(total) >= 3 else None,
    "parts": parts,
    "measures": measures,
    "version": [VERSION, moments.VERSION, places.VERSION],
  }


def pooled(rows: list[tuple[dict[str, float], dict[str, float]]]) -> dict:
  """One card for several drives, each number weighted with what it was counted over."""
  base: dict[str, float] = {}
  for _, b in rows:
    for k, x in b.items():
      base[k] = base.get(k, 0) + (x or 0)
  numbers = {}
  for name, m in MEASURES.items():
    known = [(n[name], b[m.base] or 0) for n, b in rows if n.get(name) is not None]
    if weight := sum(w for _, w in known):
      numbers[name] = num(sum(x * w for x, w in known) / weight, 3)
  return card(numbers, base)


def better(name: str, before: float, after: float) -> int:
  """1 for better, -1 for worse, 0 when the difference says nothing."""
  m = MEASURES[name]
  if abs(after - before) < m.noise:
    return 0
  return 1 if (after < before) == (m.good < m.bad) else -1


def lines(c: dict) -> list[str]:
  out = [f"Dream score {c['total'] if c['total'] is not None else 'unknown'}"]
  for part in PARTS:
    score = c["parts"][part]
    out.append(f"  {part:10} {'?' if score is None else score}")
    for name, m in MEASURES.items():
      x = c["measures"][name]
      if m.part == part and x["value"] is not None:
        few = "" if x["score"] is not None else f"   (too little to judge: {x['over'] or 0:g} {m.base})"
        out.append(f"     {x['value']:8.{m.digits}f} {m.unit:9} {m.words}{few}")
  return out
