"""A digital twin of every road that was driven, from all recorded drives: openpilot/whiskers/road_memory.py on this computer.

  learn    new drives into ~/whiskers-lab/pipeline/roads.npz, and what the free map says beside it. `pipeline update` does this
  routes   the ways that come back, each with everything known along it: stops, curves, speeds, rough spots, where WhiskersPilot was slow or cut a corner
  check    how good it is: leaves each drive out, learns the others, and drives it again on paper
  page     the same as one local page with a chart of each way
  device   one file with what the 3X should know

What was seen and what a map says are two columns everywhere, and a place is only called learned after three drives on two days.

Who drove is only what somebody said (`pipeline label`). The drives of somebody marked private (`pipeline private NAME`) stay in the file on this computer
and nowhere else: not in the lists and the page unless they are asked for by name, and never in the file for the 3X, which is told to forget them.
Nothing here is printed with coordinates, and nothing is sent anywhere. The map is a file on this computer. Mapbox isn't asked: its signs and lights were
OpenStreetMap's, point for point (docs/whiskerspilot/MAP-DETAILS.md), and asking would tell it where the car goes.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.pipeline import facts, habits, hosts
from openpilot.whiskers import road_memory as rm

FILE = hosts.HOME / "roads.npz"
SOURCES = hosts.HOME / "roads.json"  # {drive: how much of it was learned}
MAPS = hosts.LAB / "maps"
CLOSE = 25.0  # m, a stop that was where it was expected
CHART_STEP = 50.0  # m


# *** learning ***


def read(path: Path | None = None) -> rm.Memory:
  try:
    return rm.Memory.load(path or FILE)
  except (OSError, ValueError):  # none yet, or made by another version: it is learned anew from the signals
    return rm.Memory()


def learn(signals: Path, everything: bool = False) -> int:
  """Adds drives that are new or have grown. The ones whose signals are gone stay."""
  memory = read()
  try:
    known = json.loads(SOURCES.read_text(encoding="utf-8")) if memory.passes and not everything else {}
  except (OSError, ValueError):
    known = {}
  if not known:
    memory = rm.Memory()
  new, grown = {}, set()
  for folder in sorted(p for p in signals.iterdir() if p.is_dir()) if signals.is_dir() else []:
    size = sum(p.stat().st_size for p in folder.glob("*.npz"))
    if known.get(folder.name) == size:
      continue
    if folder.name in known:
      grown.add(rm.key_of(folder.name))
    new[folder.name] = size
  if grown & memory.drives():
    memory = memory.without(grown)
  for name in new:
    arrays, _ = facts.load(signals / name)
    memory.add(rm.passes_of(arrays, rm.key_of(name)) if arrays else [])
  asked = ask_maps(memory)
  if new or asked:
    memory.save(FILE)
    SOURCES.write_text(json.dumps(known | new), encoding="utf-8")
  return len(new)


def ask_maps(memory: rm.Memory, folder: Path | None = None) -> int:
  from openpilot.selfdrive.navigation import map_details

  count = 0
  for path in map_details.files_in(folder or MAPS):
    try:
      details = map_details.MapDetails(path)
    except Exception:  # being written, or from another version
      continue
    try:
      count += rm.ask_map(memory, details, f"{path.name} {path.stat().st_size}")
    finally:
      details.close()
  return count


# *** who may see what ***


def drives_of(db) -> dict[str, str]:
  """{hash: driver}. No label is no name: it is never filled in."""
  return {rm.key_of(r["drive"]): r["driver"] or "" for r in db.execute("select d.drive, l.driver from drives d left join labels l on l.drive=d.drive")}


def visible(db, memory: rm.Memory, driver: str | None = None) -> rm.Memory:
  """Without the drives of private drivers. With a driver only theirs."""
  who, hidden = drives_of(db), habits.private(db)
  wanted = driver.strip().lower() if driver else None
  leave = {k for k in memory.drives() if (who.get(k, "") != wanted if wanted else who.get(k, "") in hidden)}
  if not leave:
    return memory
  rest = memory.without(leave)
  ask_maps(rest)
  return rest


def for_device(db, memory: rm.Memory, unlabeled: bool = False) -> tuple[rm.Memory, dict]:
  """What the 3X may know: drives of people who aren't private. One without a label could be anybody's, so it needs a word (unlabeled)."""
  who, hidden = drives_of(db), habits.private(db)
  forget = {k for k, name in who.items() if name in hidden}
  unknown = {k for k in memory.drives() if not who.get(k)} - forget
  rest = memory.without(forget, forget=True)
  if unknown and not unlabeled:
    rest = rest.without(unknown)
  rest.forgotten |= forget
  ask_maps(rest)
  return rest, {"drives": len(rest.drives()), "private": len(forget & memory.drives()), "without_a_label": len(unknown), "unlabeled_included": unlabeled}


# *** a way as a whole ***


def legs_between(p: rm.Pass, a: int, b: int) -> list[tuple[int, float, float, float]]:
  """The roads that a pass took from one of its points to another, as Memory.along() wants them."""
  legs = []
  for road, i, j in p.stretches():
    i, j = max(i, a), min(j, b)
    if j - i >= 2:
      legs.append((road, p.at[i] * rm.STEP, p.at[j - 1] * rm.STEP, (i - a) * rm.STEP))
  return legs


def profile(memory: rm.Memory, legs: list[tuple[int, float, float, float]]) -> dict:
  """Everything known along a way, without a single coordinate. "seen" is evidence, "map" is the map's word."""

  def seen(s: rm.Seen) -> dict:
    return {"times": s.times, "of": s.passes, "days": s.days, "state": s.words}

  def number(x: float, digits: int = 1) -> float | None:
    return round(float(x), digits) if math.isfinite(x) else None

  things = memory.along(legs)
  length = legs[-1][3] + legs[-1][2] - legs[-1][1] if legs else 0.0
  items: list[dict] = []
  for at, s in things.stops:
    kind = "usual stop" if s.always else "sometimes a stop"
    items.append({"m": round(at), "what": kind, "seen": seen(s.seen), "map": s.map, "spread_m": number(s.spread), "stood_s": number(s.stood),
                  "braked_from_m": number(s.braked_from, 0), "drove_on": s.went, "sure": s.sure})
  mapped = {"stopSign": "stop sign", "signal": "traffic light", "yield": "yield sign", "railroad": "railroad crossing"}
  for road, a, b, start in legs:
    known = memory.evidence(road)
    for x, k, sure in known.signs:
      if a <= x <= b and not any(abs(s.at - x) <= rm.SAME_STOP for s in known.stops):
        over = int(known.here[:, min(int(x / rm.STEP), known.length - 1)].sum())
        disputed = any(abs(x - d) < 1 for d, _, _ in known.disputed())
        items.append({"m": round(x + start - a), "what": f"only on the map: {mapped[rm.KINDS[k]]}", "map": rm.KINDS[k], "map_is_sure": sure,
                      "seen": {"times": 0, "of": over, "days": 0, "state": "nobody ever stopped" if disputed else "not stopped yet"}})
  for at, c in things.curves:
    items.append({"m": round(at), "what": "turn" if c.corner else "curve", "seen": seen(c.seen), "map": "", "radius_m": number(c.radius, 0),
                  "degrees": number(c.heading, 0), "usual_mph": number(c.speed * rm.MPH, 0), "by_hand_mph": number(c.hand * rm.MPH, 0),
                  "comfortable_mph": number(c.comfort * rm.MPH, 0), "room_inside_m": number(c.inside, 2), "cut": c.cut, "steered": c.steered, "cuts": c.cuts})
  words = {"rough": "rough road", "slow": "WhiskersPilot is slow", "help": "the driver helps"}
  for at, s in things.spots:
    items.append({"m": round(at), "what": words[s.kind], "seen": seen(s.seen), "map": "", "length_m": round(s.end - s.start),
                  "size": number(s.size * (rm.MPH if s.kind == "slow" else 1))})
  chart: dict[str, list] = {name: [] for name in ("m", "usual", "set", "limit", "drives")}
  for road, a, b, start in legs:
    known = memory.evidence(road)
    for x in np.arange(a, b, CHART_STEP):
      here = known.at(float(x), 2)
      chart["m"].append(round(start + x - a))
      chart["usual"].append(number(here["speed"] * rm.MPH))
      chart["set"].append(number(here["wish"] * rm.MPH, 0))
      chart["limit"].append(number(here["limit"] * rm.MPH, 0))
      chart["drives"].append(here["seen"].passes)
  drives = np.array(chart["drives"] or [0])
  return {"km": round(length / 1000, 2), "known_again_km": round(float((drives > 1).sum() * CHART_STEP / 1000), 2), "most_drives": int(drives.max()),
          "items": sorted(items, key=lambda x: x["m"]), "chart": chart}


def routes(db, memory: rm.Memory, driver: str | None = None) -> list[dict]:
  """The ways between places from habits.py, the most often driven first, with a profile of each."""
  known, found = habits.from_store(db, driver), []
  passes: dict[str, list[rm.Pass]] = {}
  for p in memory.passes:
    passes.setdefault(p.key, []).append(p)
  for way in known["ways"]:
    best = None
    for t in reversed(way["trips"]):  # the newest: roads change
      line = json.loads(t["line"]) if isinstance(t["line"], str) else t["line"]
      for p in passes.get(rm.key_of(t["drive"]), []):
        ends = [np.hypot((p.points[:, 0] - x[0]) * rm.M_LAT, (p.points[:, 1] - x[1]) * rm.M_LON * math.cos(math.radians(x[0]))) for x in (line[0], line[-1])]
        a = int(ends[0].argmin())
        b = a + int(ends[1][a:].argmin()) + 1
        if best is None and ends[0][a] < 300 and ends[1][b - 1] < 300 and (b - a) * rm.STEP > 500 * way["km"]:
          best = legs_between(p, a, b)
    if not best:
      continue
    a, b = known["places"][way["from"]]["name"], known["places"][way["to"]]["name"]
    found.append({"from": a, "to": b, "drives": way["count"], "days": way["days"], "state": way["state"], "drivers": way["drivers"], **profile(memory, best)})
  return found


def lines(found: list[dict], states: tuple[str, ...] = ("learned", "seen again", "seen once")) -> list[str]:
  """For people."""
  out = []
  for r in found:
    driven = f"{r['drives']}x on {r['days']} days, {r['km']} km, {r['known_again_km']} km of it driven more than once"
    out.append(f"{r['state']}: {r['from']} to {r['to']}, {driven}")
    count = Counter((i["what"], i["seen"]["state"]) for i in r["items"])
    out += [f"  {n:3} {what}, {state}" for (what, state), n in sorted(count.items()) if state in states or state.startswith("n")]
  return out


def summary(memory: rm.Memory) -> list[str]:
  about = rm.size(memory)
  out = [f"{about['km']} km of road known, {about['km_driven_again']} km of it from more than one drive, {about['drives']} drives, {about['roads']} roads"]
  count: Counter[tuple[str, str]] = Counter()
  maps = Counter()
  for i in range(len(memory.roads)):
    known = memory.evidence(i)
    count.update(("places to stop", s.seen.words) for s in known.stops)
    count.update(("curves", c.seen.words) for c in known.curves)
    count.update((f"{s.kind} spots", s.seen.words) for s in known.spots)
    maps.update(rm.KINDS[k] for _, k, sure in known.signs if sure)
    maps["km with a speed limit"] += sum(b - a for a, b, _ in known.limits) / 1000
    maps["stops seen that the map has too"] += sum(bool(s.map) for s in known.stops)
    maps["signs nobody ever stopped at"] += len(known.disputed())
  for what in dict.fromkeys(k for k, _ in sorted(count)):
    out.append(f"  {what}: " + ", ".join(f"{count[what, state]} {state}" for state in ("learned", "seen again", "seen once") if count[what, state]))
  out.append("  the map says: " + (", ".join(f"{round(n, 1)} {k}" for k, n in maps.items() if n) or "nothing here"))
  return out


# *** how good it is ***


def replay(memory: rm.Memory, arrays: dict, horizon: float = rm.Follower.HORIZON):
  """Drives a recorded drive again: (m driven, m/s, what the follower says) at every new position, as on the 3X."""
  s = rm.Samples(arrays)
  v = np.maximum(np.nan_to_num(s.v), 0)
  way = np.cumsum(v) * rm.DT
  known = np.isfinite(s.gps_lat) & np.isfinite(s.gps_lon)
  new = np.flatnonzero(known & np.r_[True, np.diff(np.nan_to_num(s.gps_lat)) != 0])
  follower, last = rm.Follower(memory), None
  for i in new.tolist():
    if last is not None:
      follower.move(float(way[i] - way[last]))
    last = i
    if v[i] < 1.0:  # the bearing says nothing
      continue
    follower.fix(float(s.gps_lat[i]), float(s.gps_lon[i]), float(s.gps_bearing[i]), float(v[i]))
    yield float(way[i]), float(v[i]), follower.look(horizon)


def compare(memory: rm.Memory, arrays: dict, key: str = "new") -> dict[str, list]:
  """What a memory that doesn't know this drive said, against what happened."""
  out: dict[str, list] = {k: [] for k in ("on", "stop_error", "stop_notice", "stop_missed", "stop_not_taken", "radius", "curve_mph", "speed_mph",
                                          "offset", "rough")}
  passes = rm.passes_of(arrays, key)
  s = rm.Samples(arrays)
  if not passes:
    return out
  v = np.maximum(np.nan_to_num(s.v), 0)
  way = np.cumsum(v) * rm.DT
  real = [x for x in rm._stops(s, v, way) if not int(x[4]) & (rm.PARKED | rm.QUEUED)]
  own = rm.Memory()  # this drive's own curves, for the truth
  own.add(passes)
  said: dict[int, list] = {}
  known_at: list[tuple[float, bool]] = []
  last = 0.0
  for d, speed, ahead in replay(memory, arrays):
    out["on"].append((d - last, ahead is not None))
    known_at.append((d, ahead is not None))
    last = d
    if ahead is None:
      continue
    i = min(int(np.searchsorted(way, d)), len(v) - 1)
    lead = s.on("lead")[i] and np.nan_to_num(s.lead_d[i], nan=999.0) < max(3.5 * speed, 20)
    if speed > 5 and not lead and math.isfinite(ahead.here["speed"]):
      out["speed_mph"].append((speed - ahead.here["speed"]) * rm.MPH)
    usual = ahead.here["offset"] if s.on("lat_on")[i] else ahead.here["offset_hand"]
    if np.nan_to_num(s.line_l_p[i]) > 0.6 and np.nan_to_num(s.line_r_p[i]) > 0.6 and math.isfinite(usual) and not (s.on("blinker_l") | s.on("blinker_r"))[i]:
      out["offset"].append(float(-(s.line_l[i] + s.line_r[i]) / 2 - usual))
    for at, stop in ahead.things.stops:
      said.setdefault(id(stop), []).append((d, d + at, stop))
  for x in real:
    before = [r for d, r in known_at if 0 < x[0] - d < 60]
    if not before or not before[-1]:
      continue
    near = [q for q in ([r for r in p if abs(r[1] - x[0]) < 60 and r[0] <= x[0]] for p in said.values()) if q]
    if not near:
      out["stop_missed"].append(1)
      continue
    p = min(near, key=lambda p: abs(p[-1][1] - x[0]))
    out["stop_missed"].append(0)
    out["stop_error"].append(p[-1][1] - x[0])
    out["stop_notice"].append(x[0] - p[0][0])
  for p in said.values():
    where, stop = p[-1][1], p[-1][2]
    if stop.always and any(d > where + 40 for d, _ in known_at):
      out["stop_not_taken"].append(int(not any(abs(x[0] - where) < 60 for x in real)))
  for leg_pass in own.passes:
    legs = _on(memory, leg_pass)
    truth = {round(at): c for at, c in own.along(legs_between(leg_pass, 0, len(leg_pass))).curves}
    for at, c in memory.along(legs).curves:
      match = min(truth, key=lambda t: abs(t - at), default=None)
      if match is None or abs(match - at) > 60 or np.sign(truth[match].heading) != np.sign(c.heading):
        out["radius"].append(None)
        continue
      out["radius"].append(truth[match].radius / c.radius - 1)
      if math.isfinite(truth[match].speed) and math.isfinite(c.speed) and not c.corner:
        out["curve_mph"].append((truth[match].speed - c.speed) * rm.MPH)
    rough = {round(at) for at, spot in own.along(legs_between(leg_pass, 0, len(leg_pass))).spots if spot.kind == "rough"}
    out["rough"] += [int(any(abs(at - r) < 40 for r in rough)) for at, spot in memory.along(legs).spots if spot.kind == "rough"]
  return out


def _on(memory: rm.Memory, p: rm.Pass) -> list[tuple[int, float, float, float]]:
  """The roads of a memory that a pass took, without teaching it the pass."""
  legs: list[list] = []
  course = rm.headings(p.points)
  now = None
  for i in range(len(p)):
    near = memory.near(float(p.points[i, 0]), float(p.points[i, 1]), float(course[i]))
    if not near:
      now = None
      continue
    best = near.get(now) if now is not None and now in near else min(near.values(), key=lambda x: abs(x.side))
    if best is None or best.road != now or not legs or not 0 <= best.at - legs[-1][2] < 60:
      legs.append([best.road, best.at, best.at, i * rm.STEP])
    legs[-1][2] = best.at
    now = best.road
  return [(r, a, b, s) for r, a, b, s in legs if b - a >= rm.SHARED * rm.STEP]


def judge(results: list[dict[str, list]]) -> dict:
  """The numbers of several drives in one."""
  all_ = {k: [x for r in results for x in r[k]] for k in results[0]} if results else {}
  if not all_:
    return {}

  def half(values, digits=1):
    values = np.abs(np.array([x for x in values if x is not None], dtype=float))
    return None if not len(values) else {"n": len(values), "half_within": round(float(np.median(values)), digits),
                                         "nine_of_ten_within": round(float(np.percentile(values, 90)), digits)}

  km = sum(d for d, _ in all_["on"]) / 1000
  known = sum(d for d, on in all_["on"] if on) / 1000
  matched = [x for x in all_["radius"] if x is not None]
  return {
    "km": round(km, 1),
    "km_on_a_known_road": round(known, 1),
    "stops_there": len(all_["stop_missed"]),
    "stops_expected": all_["stop_missed"].count(0),
    "stop_line_m": half(all_["stop_error"]),
    "known_before_m": round(float(np.median(all_["stop_notice"]))) if all_["stop_notice"] else None,
    "expected_every_time_but_not_taken": f"{sum(all_['stop_not_taken'])} of {len(all_['stop_not_taken'])}",
    "curves_there_again": f"{len(matched)} of {len(all_['radius'])}",
    "curve_radius_percent": half([100 * x for x in matched]),
    "curve_speed_mph": half(all_["curve_mph"]),
    "speed_without_a_car_ahead_mph": half(all_["speed_mph"]),
    "place_in_the_lane_m": half(all_["offset"], 2),
    "rough_spots_there_again": f"{sum(all_['rough'])} of {len(all_['rough'])}",
  }


def check(signals: Path) -> dict:
  """Leaves out one drive at a time. Only what the others know about its roads can be judged."""
  drives = {}
  for folder in sorted(p for p in signals.iterdir() if p.is_dir()) if signals.is_dir() else []:
    arrays, _ = facts.load(folder)
    if arrays and (passes := rm.passes_of(arrays, folder.name)):
      drives[folder.name] = (arrays, passes)
  results = []
  for name, (arrays, _) in drives.items():
    others = rm.Memory()
    others.add(p for other, (_, passes) in drives.items() if other != name for p in passes)
    results.append(compare(others, arrays, name))
  return {"drives": len(drives), **judge(results)}


def made_again(arrays: dict[str, np.ndarray], seed: int, day: int) -> dict[str, np.ndarray]:
  """A recorded drive as it could have been on another day: another day's GPS error, a little faster or slower, begun somewhat later. Made up."""
  rng = np.random.default_rng(seed)
  n, pace = len(arrays["v"]), float(rng.uniform(0.92, 1.08))
  source = np.minimum(np.arange(int(rng.integers(0, 300)), n, pace).round().astype(int), n - 1)
  out = {k: np.asarray(x)[source].astype(float) for k, x in arrays.items() if k != "slot"}
  out["v"] = out["v"] * pace
  drift = np.cumsum(rng.normal(0, 0.05, (2, len(source))), axis=1)
  drift += rng.normal(0, 2.0, (2, 1)) - np.linspace(0, 1, len(source)) * drift[:, -1:]
  fix = np.r_[True, np.diff(np.nan_to_num(out["gps_lat"])) != 0]
  held = np.maximum.accumulate(np.where(fix, np.arange(len(source)), 0))
  out["gps_lon"] = out["gps_lon"] + drift[1][held] / rm.M_LON / np.cos(np.radians(np.nan_to_num(out["gps_lat"])))
  out["gps_lat"] = out["gps_lat"] + drift[0][held] / rm.M_LAT
  out["gps_time"] = np.where(np.isfinite(out.get("gps_time", np.full(len(source), np.nan))), day * 86400.0 + 43200, np.nan)
  return out


def commute(signals: Path, times: int = 6) -> dict:
  """The longest recorded drive, made up again on several days: how a road that comes back is learned, and how well the next drive is known."""
  best: dict[str, np.ndarray] = {}
  for folder in sorted(p for p in signals.iterdir() if p.is_dir()) if signals.is_dir() else []:
    arrays, _ = facts.load(folder)
    if arrays and np.nansum(arrays["v"]) > np.nansum(best.get("v", 0)):
      best = arrays
  if not best:
    return {}
  memory, sizes = rm.Memory(), []
  for i in range(times):
    memory.add(rm.passes_of(made_again(best, i, 20000 + i), f"made up {i}"))
    states = Counter(x.seen.words for r in range(len(memory.roads)) for x in (*memory.evidence(r).stops, *memory.evidence(r).curves))
    sizes.append({"drives": i + 1, "km_of_road": rm.size(memory)["km"], **states})
  return {"made_up": True, "learning": sizes, "the_next_one": judge([compare(memory, made_again(best, 999, 20100))])}
