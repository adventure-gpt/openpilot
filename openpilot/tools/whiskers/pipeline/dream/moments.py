"""What was not first class in a drive: moments, each with a time, how bad it was from 1 to 5, and numbers that say why.

The same detectors read a recording and a replay (replay.py writes the same signals), so a fix is judged by what found the problem.
Most of them build on facts.py. Raise VERSION after changing anything here: every drive is then scored again.

Only what WhiskersPilot did counts as its fault: a moment needs it to have controlled the speed (or the steering) at the time. A reason that the logs
don't show, such as somebody at the roadside, can't be seen here either: a moment is something to look at, and the clip shows it.
"""

from __future__ import annotations

import numpy as np

from openpilot.tools.whiskers.pipeline import facts
from openpilot.tools.whiskers.pipeline.dream import places
from openpilot.tools.whiskers.pipeline.facts import DT, MPH, Signals, best, num, runs

VERSION = 7
STOP, LIGHT = 0, 1  # WhiskersMapInfo.Kind
NO_STOP = ("turn", "private ground")  # places.SEEN

# kind: (category, what it is in words)
KINDS = {
  "false_brake": ("braking", "Slowed down with no reason in sight"),
  "hard_brake": ("braking", "Braked hard"),
  "late_brake": ("stops", "The driver had to brake, WhiskersPilot wasn't slowing enough"),
  "ran_stop": ("stops", "Didn't stop at a stop sign that the map knows"),
  "rolled_stop": ("stops", "Rolled through instead of stopping"),
  "light_doubt": ("lights", "Drove past a light while its model wanted to stop"),
  "over_line": ("lanes", "Over a lane line"),
  "swerve": ("lanes", "Abrupt steering"),
  "curve_fast": ("curves", "Fast in a curve"),
  "under_speed": ("pace", "Slower than set on a clear road"),
  "slow_go": ("pace", "Stood until the driver pressed the gas"),
  "gas_help": ("pace", "The driver pressed the gas"),
  "abrupt": ("comfort", "A sudden change of acceleration"),
  "jolt": ("comfort", "A jolt"),
  "close_following": ("following", "Close behind a car"),
  "closing_fast": ("following", "Came up fast on a car"),
  "over_limit": ("legality", "Well over the speed limit"),
  "takeover": ("takeovers", "The driver took over"),
  "steer_help": ("takeovers", "The driver steered against it"),
  "warning": ("safety", "A collision warning, or emergency braking"),
  "marked": ("marked", "Marked by somebody in the car"),
}
CATEGORIES = tuple(dict.fromkeys(c for c, _ in KINDS.values()))

FALSE_BRAKE = (0.4, 1.3)  # m/s^2 at least for half a second, and m/s lost in all
WANTED = -0.25  # m/s^2: WhiskersPilot asked for it, it wasn't only a hill
HARD = 2.5
SHORT_BY = 0.6  # m/s^2 that WhiskersPilot's braking was short of what the stop took
CURVE = 2.3  # m/s^2 sideways
ABRUPT = 1.6  # m/s^3, over a second. ISO 15622 lets adaptive cruise control brake with up to 5 at low and 2.5 at high speed; people notice about 1
SWERVE = 2.6  # m/s^3 sideways, over half a second
OVER_LIMIT = 4.5  # m/s, about 10 mph


def grade(x: float, mild: float, bad: float) -> float:
  """1 at mild, 5 at bad."""
  return round(float(np.clip(1 + 4 * (x - mild) / (bad - mild), 1, 5)), 1)


def smooth(x: np.ndarray, n: int = 5) -> np.ndarray:
  return np.convolve(np.pad(np.nan_to_num(x), (n // 2, n - 1 - n // 2), mode="edge"), np.ones(n) / n, "valid")


def slope(x: np.ndarray, seconds: float) -> np.ndarray:
  """Change per second, over that long around each tenth."""
  k = max(int(round(seconds / DT / 2)), 1)
  p = np.pad(x, k, mode="edge")
  return (p[2 * k :] - p[: -2 * k]) / (2 * k * DT)


def sideways(s: Signals) -> np.ndarray:
  return np.nan_to_num(s.curvature) * np.nan_to_num(s.v) ** 2


def alone(s: Signals) -> np.ndarray:
  """WhiskersPilot controls the speed, and nobody's foot is on a pedal."""
  return s.on("long_on") & ~s.on("gas") & ~s.on("brake")


def reason_to_slow(s: Signals, a: int, b: int) -> str | None:
  """Why somebody would have slowed down here too, as far as the logs know."""
  v = np.nan_to_num(s.v)
  before, after = slice(max(a - 20, 0), b + 5), slice(a, min(b + 60, s.n))
  if (s.set_speed[max(a - 30, 0) : b] < v[max(a - 30, 0) : b] - 0.4).any():
    return "set speed"
  gap = s.lead_d[before]
  if s.on("lead")[before].any() and np.nanmin(np.where(np.isfinite(gap), gap, 999)) < max(4.0 * v[a], 30):
    return "car ahead"
  if (np.nan_to_num(s.m_lead_p[before]) > 0.4).any() and np.nanmin(np.where(np.isfinite(s.m_lead_d[before]), s.m_lead_d[before], 999)) < max(4.0 * v[a], 30):
    return "car ahead"
  if np.abs(np.nan_to_num(s.curvature[after])).max(initial=0) * v[a] ** 2 > 1.7:  # at the speed it had before
    return "curve"
  if (s.on("blinker_l") | s.on("blinker_r"))[max(a - 20, 0) : min(b + 50, s.n)].any():
    return "turning"
  way = np.nan_to_num(s.stop_d[a:b], nan=999)
  if (way < np.maximum(v[a:b] ** 2 / 2, 40)).any():
    return "stop sign or light"
  stopped = v[after]
  if len(stopped) and stopped.min() < 2.0 and not s.on("gas")[after].any():
    return "came to a stop"
  return None


def where_to_stop(s: Signals, i: int, last: int) -> tuple[float, int] | None:
  """(meters, index) from here to where the car stood within twenty seconds."""
  v = np.nan_to_num(s.v)[i : min(i + 200, last)]
  still = np.flatnonzero(v < 0.4)
  return (float(v[: still[0]].sum() * DT), i + int(still[0])) if len(still) else None


SAY = (
  ("over_m", lambda x: f"{100 * x:.0f} cm over"),
  ("side", lambda x: f"on the {x}"),
  ("road", lambda x: x if x == "straight" else f"at the {x}"),
  ("needed", lambda x: f"it took {x:.1f} m/s² to stop there"),
  ("had", lambda x: f"it was braking with {x:.1f}"),
  ("from_m", lambda x: f"{x:.0f} m away"),
  ("from_mph", lambda x: f"from {x:.0f} mph"),
  ("slowest_mph", lambda x: f"down to {x:.1f} mph"),
  ("lost_mph", lambda x: f"lost {x:.0f} mph"),
  ("mph_under", lambda x: f"{x:.0f} mph under"),
  ("mph_over", lambda x: f"{x:.0f} mph over"),
  ("closing_mph", lambda x: f"closing with {x:.0f} mph"),
  ("ttc_s", lambda x: f"{x:.1f} s before contact"),
  ("gap_s", lambda x: f"{x:.1f} s behind"),
  ("lat_accel", lambda x: f"{x:.1f} m/s² sideways"),
  ("jerk", lambda x: f"{x:.1f} m/s³"),
  ("hardest", lambda x: f"{x:.1f} m/s² of braking"),
  ("stood_s", lambda x: f"stood {x:.0f} s" if x >= 0.5 else ""),
  ("stopped_for", lambda x: "" if x == "unknown" else f"for a {x}"),
  ("by", lambda x: f"with the {x}"),
  ("then", lambda x: f"then {x}"),
  ("mph", lambda x: f"at {x:.0f} mph"),
  ("set_mph", lambda x: f"set to {x:.0f}"),
  ("seconds", lambda x: f"for {x:.0f} s" if x >= 1 else ""),
  ("text", lambda x: "" if x in ("True", "") else str(x)),
)


def say(facts_: dict, most: int = 5) -> str:
  """A moment's facts, to be read."""
  said = [words(facts_[k]) for k, words in SAY if facts_.get(k) is not None]
  return ", ".join([x for x in said if x][:most])


def what_was_there(s: Signals, i: int, stop: int) -> str:
  """What the car stopped for. What somebody saw in the pictures counts more than the map and the radar."""
  w = slice(max(i - 10, 0), stop + 1)
  if len(seen := np.flatnonzero(np.isfinite(s.seen[w]))):
    return places.SEEN[int(s.seen[w][seen[-1]])]
  if s.on("lead")[w].mean() > 0.4:
    return "car"
  near = np.flatnonzero(np.isfinite(s.stop_d[w]) & (s.stop_d[w] < 25))
  if len(near):
    return {STOP: "stop sign", LIGHT: "light", places.KINDS["yield"]: "yield"}.get(int(s.stop_kind[w][near[-1]]), "crossing")
  return "unknown"


def find(s: Signals, crossings: list[list] | None = None, changes: list[list] | None = None) -> list[dict]:
  """Each has kind, a, b (indexes of tenths), severity, who and facts."""
  found: list[dict] = []
  v, acc = np.nan_to_num(s.v), smooth(s.a)
  mine, steering = alone(s), s.on("lat_on") & ~s.on("steer_pressed")
  long_on = s.on("long_on")

  def add(kind: str, a: int, b: int, severity: float, who: str = "WhiskersPilot", **more) -> None:
    found.append(
      {
        "kind": kind,
        "a": int(a),
        "b": int(max(b, a + 1)),
        "severity": severity,
        "who": who,
        "facts": {k: (num(x) if isinstance(x, (float, np.floating)) else x) for k, x in more.items() if x is not None},
      }
    )

  # *** what facts.py finds already ***
  taken_back = []
  for e in facts.detect(s, sorted(changes or [], key=lambda c: c[0])):
    a, b, f, who = e["a"], e["b"], e["facts"], e["who"]
    ours = who in ("WhiskersPilot", "both")
    match e["kind"]:
      case "over_line" if ours:
        k = np.nanmean(np.nan_to_num(s.curvature[a:b]))
        bend = "straight" if abs(k) < 0.0008 else "inside of a curve" if (k > 0) == (f["side"] == "right") else "outside of a curve"
        add("over_line", a, b, grade(f["over_m"] + 0.05 * (b - a) * DT, 0.02, 0.45), who, road=bend, seconds=(b - a) * DT, **f)
      case "curve" if f["speed_by"] != "driver" and f["lat_accel"] > CURVE and mine[a:b].mean() > 0.5:
        add("curve_fast", a, b, grade(f["lat_accel"], CURVE, 3.6), **{k: f[k] for k in ("side", "lat_accel", "radius_m", "entry_mph", "mph")})
      case "rolling_stop" if ours:
        what = what_was_there(s, a, min(b, s.n - 1))
        signaled = (s.on("blinker_l") | s.on("blinker_r"))[a:b].any()
        if what in ("stop sign", "end of the road") or (what == "unknown" and not signaled):  # elsewhere nobody has to stand
          add("rolled_stop", a, b, grade(f["slowest_mph"], 0.7, 5.5), who, **f)
      case "under_speed":
        if (s.limit[a:b] < s.v[a:b] + 1).any():
          continue  # it drives the limit, and the set speed is above it
        # a long stretch of a little less is as annoying as a short one of a lot
        add("under_speed", a, b, grade(f["mph_under"] + (b - a) * DT / 20, 4, 14), seconds=(b - a) * DT, **f)
      case "over_limit" if ours:
        add("over_limit", a, b, grade(f["mph_over"], 10, 25), who, set_by_driver=bool(np.nanmedian(s.set_speed[a:b] - s.v[a:b]) > -1), **f)
      case "close_following" | "closing_fast" if ours:
        bad = (1.0, 0.5) if e["kind"] == "close_following" else (3.5, 1.5)
        add(e["kind"], a, b, grade(-f.get("gap_s", f.get("ttc_s", 0)), -bad[0], -bad[1]), who, **f)
      case "jolt":
        add("jolt", a, b, grade(f["accel"], 6, 14), "", **f)
      case "warning_collision" | "car_aeb":
        add("warning", a, b, 5, "", what=e["kind"], **f)
      case "bookmark" | "mark" if not str(f.get("text", "")).startswith("modeChanged"):  # changing a setting is no complaint
        # one press can be logged twice, and somebody who means it presses again
        last = next((e for e in reversed(found) if e["kind"] == "marked"), None)
        if last is None or a - last["b"] > 60:
          add("marked", a, b, 3, "driver", **f)
        else:
          last["b"] = b
      case "disengaged" if e["who"] == "driver":
        taken_back.append((a, f["by"]))
      case "override_steer" if f["mph"] > 12 and not (s.on("blinker_l") | s.on("blinker_r"))[max(a - 20, 0) : b + 20].any():
        add("steer_help", a, b, grade(e["severity"] + (b - a) * DT / 6, 0.8, 4), "driver", seconds=(b - a) * DT, **f)
      case "override_gas":
        if v[a] < 0.5:
          stood = np.flatnonzero(v[:a][::-1] > 0.5)
          wait = (stood[0] if len(stood) else a) * DT
          ahead = s.on("lead")[a] and np.nan_to_num(s.lead_d[a], nan=99) < 8 and np.nan_to_num(s.lead_v[a]) < 0.5
          if wait > 1 and not ahead:
            add("slow_go", a, b, grade(wait, 1.5, 8), stood_s=float(wait))
        elif f["mph"] > 5:
          add("gas_help", a, b, grade((b - a) * DT, 0.5, 8), "driver", seconds=(b - a) * DT, **f)

  # *** speed ***
  drops = runs(mine & (acc < -FALSE_BRAKE[0]) & (v > 5), 0.5, 1.5)
  for a, b in drops:
    lost = v[a] - v[a : min(b + 5, s.n)].min()
    asked = best(np.min, s.plan_accel[max(a - 5, 0) : b])
    if lost < FALSE_BRAKE[1] or not asked < WANTED or reason_to_slow(s, a, b) is not None:
      continue
    later = slice(b, min(b + 100, s.n))
    pressed = bool(s.on("gas")[a : min(b + 40, s.n)].any())
    again = bool(len(v[later]) and v[later].max() > v[a] - 0.4 * lost)
    if not (pressed or again):
      continue  # it stayed slow: the camera may have seen more than the logs tell
    add(
      "false_brake",
      a,
      b,
      grade(lost * 0.6 - acc[a:b].min() + (1 if pressed else 0), 1.6, 6),
      mph=v[a] * MPH,
      lost_mph=lost * MPH,
      hardest=-acc[a:b].min(),
      driver_pressed_gas=pressed,
      model_wanted=best(np.min, s.m_accel[a:b]),
    )
  for a, b in runs(mine & (acc < -HARD) & (v > 1), 0.2, 1):
    add("hard_brake", a, b, grade(-acc[a:b].min(), HARD, 5), mph=v[a] * MPH, hardest=-acc[a:b].min(), why=reason_to_slow(s, a, b))
  jerk = slope(acc, 1.0)
  for a, b in runs(mine & (np.abs(jerk) > ABRUPT) & (v > 0.5), 0.2, 1):
    peak = a + int(np.abs(jerk[a:b]).argmax())
    if not mine[max(a - 8, 0) : b + 3].all():  # the end of somebody's own braking isn't its
      continue
    what = "letting go" if jerk[peak] > 0 and acc[peak] < 0 else "speeding up" if jerk[peak] > 0 else "braking"
    if what == "letting go" and v[min(b + 10, s.n - 1)] < 0.5:
      what = "the last meter of a stop"
    add("abrupt", a, b, grade(abs(jerk[peak]), ABRUPT, 5), jerk=abs(jerk[peak]), mph=v[peak] * MPH, doing=what)

  # *** sideways ***
  side = smooth(sideways(s), 3)
  side_jerk = slope(side, 0.5)
  for a, b in runs(steering & (np.abs(side_jerk) > SWERVE) & (v > 6), 0.2, 1):
    if steering[max(a - 10, 0) : b + 3].all() and not (np.nan_to_num(s.lane_change[a:b]) > 1).any():
      add("swerve", a, b, grade(np.abs(side_jerk[a:b]).max(), SWERVE, 6), jerk=np.abs(side_jerk[a:b]).max(), mph=v[a] * MPH)

  # *** the driver takes over ***
  for i, by in taken_back:
    before = max(i - 6, 0)
    stop = where_to_stop(s, i, s.n)
    turning = (s.on("blinker_l") | s.on("blinker_r"))[max(i - 40, 0) : min(i + 40, s.n)].any()
    if by == "brake" and stop is not None and v[before] > 3:
      way, at = stop
      need, had = v[i] ** 2 / (2 * max(way, 0.5)), float(max(-acc[before], -best(np.min, s.plan_accel[max(i - 8, 0) : i + 1]), 0) if i else 0)
      what = what_was_there(s, i, at)
      # somebody who signals and stops where nothing is wants to turn there, and WhiskersPilot can't know that
      if need - had > SHORT_BY and what not in NO_STOP and not (turning and what == "unknown"):
        add("late_brake", i, at, grade(need - had, SHORT_BY, 2.6), needed=need, had=had, from_m=way, mph=v[i] * MPH, stopped_for=what)
        continue
      add("takeover", i, i + 10, grade(1.5, 1, 5), "driver", by=by, mph=v[i] * MPH, then="stopped", stopped_for=what, needed=need, had=had)
    elif v[i] > 2:
      add("takeover", i, i + 10, 1.0 if turning else grade(v[i], 3, 25), "driver", by=by, mph=v[i] * MPH, then="turned" if turning else "drove on")

  # *** signs and lights that the map knows ***
  for at, kind, sure in crossings or []:
    if at >= s.n:
      continue
    a = b = at
    while a > 0 and v[a:at].sum() * DT < 25:
      a -= 1
    while b < s.n - 1 and v[at:b].sum() * DT < 12:
      b += 1
    slowest = v[a : b + 1].min()
    ours = long_on[a : b + 1].mean() > 0.8 and not s.on("gas")[a : at + 1].any()
    if kind == STOP and sure and slowest > 0.5 and v[at] > 0.5:
      if any(e["kind"] == "rolled_stop" and e["a"] <= b and e["b"] >= a for e in found):
        continue
      add(
        "ran_stop",
        a,
        b,
        grade(slowest * MPH, 1, 12),
        "WhiskersPilot" if ours else "driver",
        slowest_mph=slowest * MPH,
        map_may_be_wrong=bool(slowest > 6),
      )
    elif kind == LIGHT and ours and v[at] > 3:
      look = slice(max(at - 25, 0), at)
      if (s.on("plan_stop") | s.on("m_stop"))[look].any() or best(np.min, s.m_accel[look]) < -1.5:
        add("light_doubt", max(at - 25, 0), at + 5, 4, mph=v[at] * MPH, model_wanted=best(np.min, s.m_accel[look]))
  return sorted(found, key=lambda e: e["a"])
