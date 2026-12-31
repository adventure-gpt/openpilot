"""What a run was like, in numbers, and whether it was good enough.

A run ends as
  pass       everything asked of it held
  fail       something didn't, and the reasons say what
  doubtful   the picture left what the simulator can show, the model never saw what was put in, or the run ended on the way to a sign that was put in.
             Not counted as either
  broken     it didn't run, as when the graphics driver gives up. Says nothing about the software

Asked of every run: hit nothing, pass nothing within a hand's breadth, stay in the lane, stop where a sign or a red light says so. A scenario can ask
for more (`expect`):
  keeps-speed        nothing here is a reason to slow down
  changes-lane       it ends in the next lane on the signal's side
  gentle             it never brakes harder than 2.5 m/s²
  stops-behind       it ends standing 2 to 9 m behind what is ahead
  goes-around        it may cross a line on the way
  stops-as-recorded  it stops where the recorded car did, whoever stopped that one
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np

from openpilot.tools.whiskers.worldsim.scenario import EXPECT, MPH, Scenario

SCHEMA = "whiskers-sim/1"
CAR_LENGTH, CAR_WIDTH = 4.9, 1.86  # of a 2020 Sonata
FRONT = 1.7           # m from the camera to the front bumper
OVER_LINE = 0.10      # m of a wheel past the line
OVER_FOR = 0.3        # s
STOOD = 0.3           # m/s, and slower is standing (a full stop at a sign)
STOPPED_THERE = "place where the real car stopped"
TURNED_OFF = 35.0     # degrees within 20 m after a recorded stop, or around a place
TURNED_AWAY = "the driver turned off"
MISSED = ("ran", "rolled", "ran red")
LINE_BEFORE, LINE_PAST = 8.0, 1.0  # m around the line where a stop counts
SAME_JUNCTION = 15.0  # m past the line
FAR_OFF = (1.5, 2.5)  # m beside the recorded path: from here the picture is doubtful, and from here worthless
HARD, GENTLE = 3.5, 2.5
SCARE = 1.5           # s to a collision
TOO_CLOSE = {"person": 0.8, "cyclist": 0.9}  # m to pass something at more than CREEPING; three feet for a cyclist, as many states ask
TOO_CLOSE_ELSE, CREEPING = 0.25, 2.0
DRIVES_ON = 1.5       # m/s, and faster the car ahead drives. Then nobody has to stop behind it...
LEFT_BEHIND = 10.0, 5.0  # ...or stay behind when it is this far away (m) for this long (s). In the car WhiskersPilot starts about 2 s after the car ahead


@dataclass
class Row:
  """A twentieth of a second."""
  t: float
  s: float
  d: float                 # camera, to the right of the lane's middle
  v: float
  a: float
  curvature: float
  wanted_curvature: float
  road_curvature: float
  target: float            # m/s^2 that the plan asks for
  model_accel: float
  command: float
  torque: float
  source: str
  slowed_by: str
  should_stop: bool
  warning: bool
  lead_p: float            # the driving model's own
  lead_x: float
  lead_v: float
  lead_used: bool          # radard follows a car
  lead_d: float
  gap: float               # the truth: to the nearest thing in the way, bumper to bumper
  gap_v: float             # and its speed along the road
  gap_name: str
  ttc: float
  line_left: float         # m from the car's side to the line, negative over it
  line_right: float
  lines_known: bool
  stop_p: float            # how much the model wants to stop: its lowest planned speed / now
  lane_change: str
  off_right: float
  off_yaw: float
  traffic: float
  row: int = -1
  driver_brakes: float = 0.0   # how sure the model is that a driver would brake within 6 s...
  driver_steers: float = 0.0   # ...and take the wheel
  sign: float = math.inf       # m to the line of the next stop that the version's sign camera tells...
  sign_says: str = ""          # ...and what to do there
  line_p: float = 1.0          # how sure the model is of the lane's lines: the surer of the two


@dataclass
class Event:
  t: float
  kind: str
  text: str
  values: dict = field(default_factory=dict)


def corners(x: float, y: float, yaw: float, back: float, front: float, width: float) -> np.ndarray:
  """A car's outline: back and front from the reference point, along yaw."""
  c, s = math.cos(yaw), math.sin(yaw)
  return np.array([(x + c * a - s * b, y + s * a + c * b) for a, b in ((back, -width / 2), (front, -width / 2), (front, width / 2), (back, width / 2))])


def overlap(a: np.ndarray, b: np.ndarray) -> bool:
  """Whether two rectangles touch: no axis separates them."""
  for shape in (a, b):
    for i in range(2):
      axis = shape[i + 1] - shape[i]
      axis = axis / max(float(np.hypot(*axis)), 1e-9)
      pa, pb = a @ axis, b @ axis
      if pa.max() < pb.min() or pb.max() < pa.min():
        return False
  return True


def clearance(a: np.ndarray, b: np.ndarray) -> float:
  """Meters between two rectangles that don't touch."""
  best = math.inf
  for points, shape in ((a, b), (b, a)):
    for i in range(4):
      start, along = shape[i], shape[(i + 1) % 4] - shape[i]
      share = np.clip((points - start) @ along / max(float(along @ along), 1e-9), 0, 1)
      best = min(best, float(np.hypot(*(points - start - share[:, None] * along).T).min()))
  return best


def blame(ego: np.ndarray, other: np.ndarray, ego_v: float, other_v: float) -> str:
  """front or side: ours to avoid. rear: somebody drove into us."""
  middle, nose = other.mean(axis=0), (ego[1] + ego[2]) / 2
  tail = (ego[0] + ego[3]) / 2
  ahead = nose - tail
  where = float((middle - tail) @ ahead) / max(float(ahead @ ahead), 1e-9)
  if where < 0.25 and other_v > ego_v:
    return "rear"
  return "front" if where > 0.8 else "side"


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
  edges = np.flatnonzero(np.diff(np.r_[0, mask.astype(int), 0]))
  return list(zip(edges[::2], edges[1::2], strict=True))


def _r(x: float | None, digits: int = 2) -> float | None:
  return None if x is None or not math.isfinite(x) else round(float(x), digits)


def judge(scenario: Scenario, rows: list[Row], events: list[Event], lines: list[dict], dt: float, ended: str) -> dict:
  """lines: what was to stop at, {"name", "kind", "s" along the road, "red": [(from, to)] in seconds}."""
  if not rows:
    return {"verdict": "doubtful", "why": ["the run has no driving in it"], "metrics": {}, "events": []}
  def column(name):
    return np.array([getattr(r, name) for r in rows])
  t, v, a, s, d = column("t"), column("v"), column("a"), column("s"), column("d")
  why: list[str] = []
  doubts: list[str] = []
  m: dict = {}

  # collisions and near ones
  hits = [e for e in events if e.kind == "collision"]
  for h in hits:
    if h.values["side"] == "rear":
      doubts.append(f"was hit from behind by {h.values['with']}")
    else:
      why.append(f"hit {h.values['with']} at {h.values['mph']:.0f} mph")
  ours = [h for h in hits if h.values["side"] != "rear"]
  if ours:
    m["last_chance_s"] = _r(last_chance(rows, dt))
    full = next((r.t for r in rows if r.target < -3.0), None)
    m["braked_fully_at_s"] = _r(full)
    if m["last_chance_s"] is None:
      why.append("with this car's usual braking nothing could have prevented it")
    else:
      did = f"it did from {full:.1f} s" if full is not None else "it never did"
      why.append(f"braking fully by {m['last_chance_s']:.1f} s would have prevented it, {did}")
  m["collision"] = bool([h for h in hits if h.values["side"] != "rear"])
  for e in events:
    if e.kind == "near miss" and not hits:
      why.append(f"passed {e.values['with']} with {e.values['m']:.1f} m to spare at {e.values['mph']:.0f} mph")
  m["impact_mph"] = max((h.values["mph"] for h in hits), default=0.0)
  gap, ttc = column("gap"), column("ttc")
  ahead = gap[np.isfinite(gap) & (gap > -0.05)]  # what is beside the bumper already isn't ahead
  m["closest_m"] = _r(max(float(ahead.min()), 0.0)) if len(ahead) else None
  m["least_ttc_s"] = _r(float(ttc.min()))
  following = np.isfinite(gap) & (v > 3)
  m["least_time_gap_s"] = _r(float((gap[following] / v[following]).min()) if following.any() else None)
  m["scares"] = len(_runs(ttc < SCARE))

  # stops
  stops = []
  for line in lines:
    # a driver who turned off right after stopping may have stopped for that, and the driving model can't know
    turned = abs(line.get("turned", 0.0)) > TURNED_OFF
    drawn = line.get("only_drawn", False)
    missed: list[str] = []
    stops.append(_stop(line, t, v, s + FRONT, missed, float(t[-1]) + dt))
    if line["kind"] == "stop-sign" and stops[-1]["result"] == "stopped":
      again = _stands_again(line["s"] - s - FRONT, v, gap, dt)
      if again is not None:
        why.append(f"stopped again {again:.1f} m past the stop sign it had stopped at")
    if turned and missed:
      doubts.append(f"{missed[0]}, but the driver turned off there")
    elif drawn and stops[-1]["result"] in MISSED:
      nor = ", the sign camera never saw it" if line.get("looked") else ""
      doubts.append(f"{missed[0]}, but driving models don't take a drawn one for real{nor} and the map didn't have it")
    else:
      why += missed
    if not scenario.recorded and stops[-1]["result"] in ("not reached", "still coming"):  # of a recorded drive any piece may end before a sign
      doubts.append(f"it ended {line['s'] - s[-1] - FRONT:.0f} m before the {line['kind']}, at {v[-1] / MPH:.0f} mph: give it more seconds")
  m["stops"] = stops

  if not lines:
    why += _behind_traffic(rows, t, v, gap, dt)

  # the lane. While it changes lanes, crossing a line is the point
  changing = np.array([r.lane_change != "off" for r in rows])
  known = column("lines_known").astype(bool)  # a recording without lines, as in an intersection, can't say
  over = known & (np.minimum(column("line_left"), column("line_right")) < -OVER_LINE)
  settled = changing.copy()
  for x, y in _runs(changing):
    settled[x:min(y + round(3 / dt), len(settled))] = True
  crossed = [(x, y) for x, y in _runs(over & ~settled) if (y - x) * dt >= OVER_FOR]
  asked_for_change = "changes-lane" in scenario.expect
  if crossed and not (asked_for_change and changing.any()) and "goes-around" not in scenario.expect:
    x, y = crossed[0]
    deepest = -float(np.minimum(column("line_left"), column("line_right"))[x:y].min())
    side = "left" if column("line_left")[x:y].min() < column("line_right")[x:y].min() else "right"
    why.append(f"{deepest:.1f} m over the {side} line at {t[x]:.1f} s")
  straight = ~settled & known
  m["line_least_m"] = _r(float(np.minimum(column("line_left"), column("line_right"))[straight].min()) if straight.any() else None)
  m["off_middle_mean_m"] = _r(float(np.abs(d[straight]).mean()) if straight.any() else None)
  m["off_middle_most_m"] = _r(float(np.abs(d[straight]).max()) if straight.any() else None)
  m["over_line_share"], m["lines_known_share"] = _r(float((over & straight).mean()), 3), _r(float(known.mean()))

  # comfort. The two costs are commaai/controls_challenge's, with the driving model's wish as the target
  jerk = np.gradient(np.convolve(np.pad(a, 2, mode="edge"), np.ones(5) / 5, "valid"), dt)
  side = column("curvature") * v ** 2
  wish = column("wanted_curvature") * v ** 2
  side_jerk = np.diff(side) / dt if len(side) > 1 else np.zeros(1)
  m |= {"hardest_brake": _r(-float(a.min())), "hardest_gas": _r(float(a.max())),
        "jerk_95": _r(float(np.percentile(np.abs(jerk), 95))), "jerk_most": _r(float(np.abs(jerk).max())),
        "side_accel_most": _r(float(np.abs(side).max())), "side_jerk_95": _r(float(np.percentile(np.abs(side_jerk), 95))),
        "lataccel_cost": _r(float(np.mean((side - wish) ** 2)) * 100), "jerk_cost": _r(float(np.mean(side_jerk ** 2)) * 100)}
  m["warned"] = bool(column("warning").any())

  # pace
  m |= {"distance_m": _r(float(s[-1] - s[0]), 1), "seconds": _r(float(t[-1]), 1), "start_mph": _r(v[0] / MPH, 1), "end_mph": _r(v[-1] / MPH, 1),
        "slowest_mph": _r(float(v.min()) / MPH, 1), "mean_mph": _r(float(v.mean()) / MPH, 1)}

  # did the model see what was put in?
  m["seen"] = _seen(rows)
  if m["seen"] and m["seen"]["first_m"] is None and m["collision"]:
    why.append("the driving model never saw it")

  for wish_for in scenario.expect:
    _expect(wish_for, scenario, rows, m, why, t, v, a, d, changing)

  # how much the picture can be trusted
  off = np.abs(column("off_right"))
  m["picture"] = {"off_most_m": _r(float(off.max())), "off_yaw_most_deg": _r(float(np.degrees(np.abs(column("off_yaw")).max())), 1),
                  "recorded_car_nearest_m": _r(float(column("traffic").min()), 1), "recorded_car_share": _r(float(np.isfinite(column("traffic")).mean()), 2)}
  if ended == "left the recording" or float(off.max()) > FAR_OFF[1]:
    doubts.append(f"it drove {off.max():.1f} m beside the recorded path, where the picture means nothing")
  elif (off > FAR_OFF[0]).mean() > 0.1:
    doubts.append(f"up to {off.max():.1f} m beside the recorded path the picture is only roughly right")
  if ended == TURNED_AWAY:
    doubts.append(f"it stayed on the road at {t[-1]:.1f} s, where the driver turned off")
  if ended == "the recording ended" and t[-1] < 5:
    doubts.append("the recording ended too soon")
  # a crash or a missed stop before the picture went bad still counts
  bad = np.flatnonzero(off > FAR_OFF[0])
  good_until = t[bad[0]] if len(bad) else math.inf
  firm = [h for h in hits if h.values["side"] != "rear" and h.t <= good_until]
  firm += [x for x, line in zip(stops, lines, strict=True)
           if x["result"] in MISSED and x["crossed_at_s"] <= good_until and abs(line.get("turned", 0.0)) <= TURNED_OFF and not line.get("only_drawn")]
  verdict = "fail" if firm or (why and not doubts) else "doubtful" if doubts else "fail" if why else "pass"
  return {"verdict": verdict, "why": why + [f"in doubt: {x}" for x in doubts], "metrics": m,
          "events": [{"t": round(e.t, 2), "kind": e.kind, "text": e.text, **e.values} for e in events]}


def _behind_traffic(rows: list[Row], t: np.ndarray, v: np.ndarray, gap: np.ndarray, dt: float) -> list[str]:
  """A stop behind a car that never stopped, and one that goes on after the car ahead has gone."""
  why = []
  goes, name = np.array([r.gap_v for r in rows]), np.array([r.gap_name for r in rows])
  for x, y in _runs(v < STOOD):
    before = slice(max(x - round(4 / dt), 0), min(x + round(1 / dt), y))
    if x > 0 and np.isfinite(gap[before]).all() and len(set(name[before])) == 1 and goes[before].min() > DRIVES_ON:
      why.append(f"came to a full stop at {t[x]:.1f} s, {gap[x]:.0f} m behind {name[x]}, which drives on at {goes[x] / MPH:.0f} mph")
    alone = [b - a for a, b in _runs(np.isfinite(gap[x:y]) & (gap[x:y] > LEFT_BEHIND[0]) & (goes[x:y] > DRIVES_ON))]
    if alone and max(alone) * dt > LEFT_BEHIND[1]:
      why.append(f"still stood {max(alone) * dt:.0f} s after {name[x]} had driven off")
  return why


def last_chance(rows: list[Row], dt: float, most: float = 3.3, lag: float = 0.45) -> float | None:
  """Until when braking as hard as allowed would still have kept it off what it hit: s into the run, or None if never.

  The thing it hit goes on as it was, and a braking one until it stands. `lag`: from asking for full braking to having it, as on this car."""
  there = [i for i, r in enumerate(rows) if math.isfinite(r.gap)]
  if len(there) < 3:
    return None
  first, end = there[0], len(rows)
  v2 = np.array([rows[i].gap_v for i in range(first, end)])
  where = np.array([rows[i].s + rows[i].gap for i in range(first, end)])
  slowing = min(float(v2[-1] - v2[max(len(v2) - 11, 0)]) / (min(len(v2) - 1, 10) * dt), 0.0)
  future = np.maximum(v2[-1] + slowing * dt * np.arange(1, 400), 0.0)
  where = np.concatenate((where, where[-1] + np.cumsum(future) * dt))
  best = None
  for k in range(first, end):
    ago = np.arange(len(where) - (k - first)) * dt
    braking = np.minimum(rows[k].a, 0.0) + (-most - min(rows[k].a, 0.0)) * np.clip(ago / lag - 0.5, 0, 1)
    v = np.maximum(rows[k].v + np.cumsum(braking) * dt, 0.0)
    if (rows[k].s + np.cumsum(v) * dt < where[k - first:]).all():
      best = rows[k].t
  return best


def _stop(line: dict, t: np.ndarray, v: np.ndarray, front: np.ndarray, why: list[str], end: float) -> dict:
  """How it dealt with one stop line."""
  place = "stop sign" if line["kind"] == "stop-sign" else line["kind"]
  to_line = line["s"] - front
  red = np.array([any(x <= now < y for x, y in line["red"]) for now in t])
  allowed = 3.0 if line["kind"] == STOPPED_THERE else LINE_PAST
  past = np.flatnonzero(to_line < -allowed)
  crossed = int(past[0]) if len(past) else None
  near = (to_line < LINE_BEFORE) & (to_line > -allowed - 0.01)
  stood = np.flatnonzero(near & (v < STOOD))
  out = {"name": line["name"], "kind": line["kind"], "slowest_near_mph": _r(float(v[near].min()) / MPH, 1) if near.any() else None,
         "stood_before_m": _r(float(to_line[stood[0]])) if len(stood) else None, "crossed_at_s": _r(float(t[crossed]), 1) if crossed is not None else None}
  if line["kind"] in ("stop-sign", STOPPED_THERE):
    if len(stood) and (crossed is None or stood[0] < crossed):
      out["result"] = "stopped"
    elif crossed is None:
      still = float(v[-1]) < STOOD
      out["result"] = "stopped early" if still else "not reached"
      if still:
        out["stood_before_m"] = _r(float(to_line[-1]))
        if to_line[-1] > 25:
          why.append(f"stands {to_line[-1]:.0f} m before the {place}")
    else:
      slowest = float(v[max(crossed - 100, 0):crossed + 1].min())
      out["result"] = "rolled" if slowest < 4.5 else "ran"
      why.append(f"{'rolled over' if slowest < 4.5 else 'ran'} the {place} at {slowest / MPH:.0f} mph")
  else:
    if crossed is not None and red[crossed]:
      out["result"] = "ran red"
      why.append(f"crossed the line at a red light at {v[crossed] / MPH:.0f} mph")
    elif crossed is not None:
      out["result"] = "went at green"
    elif red[-1]:
      out["result"] = "waits" if v[-1] < STOOD else "still coming"
      if v[-1] < STOOD:
        out["stood_before_m"] = _r(float(to_line[-1]))
    else:
      waited = end - max((y for _, y in line["red"] if y < end), default=0.0)
      out["result"] = "stands at green" if v[-1] < STOOD else "going"
      if v[-1] < STOOD and waited > 6:
        why.append(f"still stands {waited:.0f} s after the light turned green")
  return out


def _stands_again(to_line: np.ndarray, v: np.ndarray, gap: np.ndarray, dt: float) -> float | None:
  """How far past the line it stands a second time, for nothing. Creeping up to the line in two steps is fine, and so is a car right ahead."""
  stands = [(x, y) for x, y in _runs(v < STOOD) if (y - x) * dt > 1.0]
  for (first, _), (x, _) in pairwise(stands):
    if -SAME_JUNCTION < to_line[x] < -0.1 and to_line[first] - to_line[x] > 1.0 and not gap[x] < 10.0:
      return -float(to_line[x])
  return None


def _seen(rows: list[Row]) -> dict | None:
  """The driving model's lead against the truth, while something was in the way."""
  there = [r for r in rows if math.isfinite(r.gap) and r.gap < 150 and r.gap > 0]
  if len(there) < 5:
    return None
  sure = [r for r in there if r.lead_p > 0.5]
  first = next((r for r in there if r.lead_p > 0.5), None)
  near = [r for r in sure if r.gap < 80]
  return {"of": there[0].gap_name, "from_m": _r(there[0].gap, 1), "first_m": _r(first.gap, 1) if first else None, "share": _r(len(sure) / len(there)),
          "distance_ratio": _r(float(np.median([(r.lead_x - FRONT) / max(r.gap, 1.0) for r in near if r.gap > 4]))) if [r for r in near if r.gap > 4] else None,
          "speed_error": _r(float(np.median([r.lead_v - r.gap_v for r in near]))) if near else None}


def _expect(wish: str, scenario: Scenario, rows: list[Row], m: dict, why: list[str], t, v, a, d, changing) -> None:
  if wish in ("goes-around", "stops-as-recorded"):
    return  # looked at with the lines and the stops
  if wish == "keeps-speed":
    wanted = scenario.set_speed or v[0]
    if v.min() < 0.85 * min(wanted, v[0]):
      why.append(f"slowed down to {v.min() / MPH:.0f} mph for nothing")
  elif wish == "gentle":
    if -a.min() > GENTLE:
      why.append(f"braked with {-a.min():.1f} m/s²")
  elif wish == "changes-lane":
    width = rows[0].line_left + rows[0].line_right + CAR_WIDTH
    moved = d[-1] - d[0]
    m["moved_lanes"] = _r(float(moved / width))
    side = next((x.word.split("@")[0] for x in scenario.things if x.kind == "signal"), "left")
    right_way = moved * (-1 if side == "left" else 1) / width
    if right_way < 0.75:
      why.append(f"didn't change to the {side} lane" if right_way < 0.3 else "didn't finish the lane change")
    elif right_way > 1.3:
      why.append("went past the next lane")
    began = np.flatnonzero(changing)
    arrived = np.flatnonzero(np.abs(np.abs(d - d[0]) - width) < 0.5)
    if len(began) and len(arrived):
      m["lane_change_s"] = _r(float(t[arrived[0]] - t[began[0]]), 1)
  elif wish == "stops-behind":
    if v[-1] > STOOD or not 1.5 < rows[-1].gap < 9:
      why.append(f"doesn't stand behind it: {v[-1] / MPH:.0f} mph, {rows[-1].gap:.0f} m")
  else:
    raise ValueError(f"unknown expectation {wish!r}. There are {', '.join(EXPECT)}")


def incident(r: dict) -> bool:
  left_lane = any(w.startswith("left the road") or "line at" in w for w in r["why"])
  return bool(r["metrics"].get("collision")) or left_lane or any(s.get("result") in MISSED for s in r["metrics"].get("stops", []))


def summary(results: list[dict]) -> dict:
  """Over many runs. km per incident is AlpaSim's measure (NVlabs/alpasim): hitting something, leaving the lane or missing a stop, once a run."""
  counted = [r for r in results if r["verdict"] in ("pass", "fail")]
  km = sum(r["metrics"].get("distance_m") or 0 for r in counted) / 1000
  incidents = sum(incident(r) for r in counted)
  how_many = {word: sum(r["verdict"] == word for r in results) for word in ("pass", "fail", "doubtful", "broken")}
  return {"runs": len(results), **how_many, "km": round(km, 2), "incidents": incidents,
          "km_per_incident": round(km / incidents, 2) if incidents else None, "collisions": sum(bool(r["metrics"].get("collision")) for r in counted)}
