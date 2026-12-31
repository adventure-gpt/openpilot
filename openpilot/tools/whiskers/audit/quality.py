"""How a drive felt to a passenger, and what would have been better. faults.py asks what went wrong; this asks how good the rest was.

Every measure says what it is, how it came out while openpilot drove, how it came out in the driver's own hands in the same drive, and what is aimed for.
The aims are the auditor's: a careful chauffeur, not WhiskersPilot's own targets. A measure without enough of the drive behind it says so, not "good".

The end of a stop is measured with the 3X's own accelerometer (one() below). The speed of the wheels doesn't show it: on drives 1a, 21 and 23 it said
0.35 m/s^2 where the body made a jump of 1.1 to 1.4."""

import itertools
import json
import os
from typing import NamedTuple

import numpy as np

from openpilot.tools.whiskers.audit.drive import MPH, clock, runs

DT = 0.05
FINE = 0.01
ENOUGH = 3.0  # minutes of driving, for what is counted per time

QUESTIONS = (
  ("Would a passenger have noticed that nobody drives?", "Where first, and what gave it away: a jolt, a late brake, a wait, a wander?"),
  ("The three best and the three worst moments", "With the time. For each bad one: what would a chauffeur have done, and how many seconds earlier?"),
  ("Timing", "Did it brake, let go, pull and change lanes when a good driver would, or early or late?"),
  ("Hesitation", "Where did it wait, crawl or change its mind without a reason that a passenger could see?"),
  ("What he did himself", "Every pedal, nudge and turn of the wheel is something the car should have done. Which could it do now, which not yet?"),
  ("What would make the next drive better", "At most three changes, the most felt first, each with its owner and how to tell that it worked."),
)


class Measure(NamedTuple):
  key: str
  what: str
  unit: str
  aim: float
  near: float  # up to here it is close to the aim, beyond it is not
  better: str  # what to do about it


MEASURES = (
  Measure("stop_jump", "Jolt when the car comes to stand", "m/s²", 0.8, 1.0,
          "come to rest on a light, steady brake; whatever holds the car has to clamp after it stands, not before"),
  Measure("last_5mph", "Seconds from 5 mph to standing", "s", 3.5, 4.5, "carry the speed longer and end the stop in one go instead of rolling up"),
  Measure("brake_again", "Let go of the brake and braked again, per 10 min", "", 1.0, 2.5,
          "one even squeeze for one slowdown: wait with letting go until what is ahead is sure"),
  Measure("firm", "Braking over 2 m/s², per 10 min", "", 0.5, 1.5, "begin earlier and gentler"),
  Measure("abrupt", "Abrupt changes of push or brake, per 10 min", "", 0.5, 2.0, "build braking and pull up more slowly where there is time"),
  Measure("hunting", "From gas to brake within 3 s, per 10 min", "", 2.0, 5.0,
          "coast between the two: don't pull toward something that needs the brake next"),
  Measure("start_foot", "Starts behind a car that the driver had to make, %", "%", 10.0, 30.0,
          "start with the car ahead, and firmly enough that nobody reaches for the gas"),
  Measure("start_wait", "Seconds until it follows the car ahead, where it started itself", "s", 1.2, 2.0,
          "get ready while that car's brake lights go out, and move when it moves"),
  Measure("start_10mph", "Seconds behind it at 10 mph", "s", 1.5, 2.5, "pull a little more in the first two seconds"),
  Measure("side", "Sudden sideways changes, per 10 min", "", 0.5, 2.0, "turn in earlier and slower, and take the bend a little slower"),
  Measure("restless", "Wheel moving on straight road, degrees", "°", 0.25, 0.45, "less correction on straight road"),
  Measure("wander", "Wandering in the lane on straight road, cm", "cm", 10.0, 16.0, "hold the line instead of drifting and correcting"),
  Measure("hands", "Driver stepped in, per 10 miles", "", 3.0, 8.0, "see what it was doing each time: gas, brake and wheel are listed below"),
)


def one(path, dst):
  """The 3X's accelerometer and the state of the brakes, 100 Hz, for the end of each stop"""
  from openpilot.tools.whiskers.audit.logs import only

  acc = [(t * 1e-9, -m.accelerometer.acceleration.v[2]) for t, m in only(path, ("accelerometer",)) if len(m.accelerometer.acceleration.v) == 3]
  tmp = f"{dst}.{os.getpid()}.tmp.npz"
  np.savez_compressed(tmp, A=np.array(acc, np.float64).reshape(-1, 2))
  os.replace(tmp, dst)


def load(folder):
  parts = [np.load(os.path.join(folder, f))["A"] for f in os.listdir(folder) if f.endswith(".npz") and ".tmp" not in f]
  A = np.concatenate([p for p in parts if len(p)]) if any(len(p) for p in parts) else np.zeros((0, 2))
  return A[np.argsort(A[:, 0])]


def smooth(x, n):
  return np.convolve(np.pad(x, n // 2, mode="edge"), np.ones(n) / n, "valid")


def jump(A, t):
  """(the jump in m/s^2, from the last braking to the swing back, when) at the stop that the wheels report at t, or None. The steepest let-go within 0.8 s
  of it counts: the wheels report nothing below about 0.2 mph, and the body is what is felt. The slope of the road is what is left while standing."""
  g = t + np.arange(-2.0, 2.0, FINE)
  if not len(A) or A[0, 0] > g[0] or A[-1, 0] < g[-1] or np.diff(A[(A[:, 0] >= g[0]) & (A[:, 0] <= g[-1]), 0], prepend=g[0]).max() > 0.1:
    return None
  x = np.interp(g, A[:, 0], A[:, 1])
  b = smooth(x, 9)
  steep = b[10:] - b[:-10]
  a = int(1.2 / FINE)
  k = a + int(np.argmax(steep[a : a + int(1.5 / FINE)])) + 5
  return float(b[k : k + 50].max() - b[max(k - 45, 0) : k].min()), float(g[k])


def stops(d, A):
  """Every time it came to stand from over 5 mph: who finished it, the jump, and the seconds from 5 mph"""
  out, still, t = [], d.C["standstill"] > 0.5, d.C["t"]
  for a, _ in runs(still, 60, gap=30):
    before = slice(max(a - 1000, 0), a)
    fast = np.flatnonzero(d.C["v"][before] * MPH > 5)
    if not len(fast) or a < 200:
      continue
    since = before.start + int(fast[-1]) + 1
    end = slice(max(a - 170, 0), a)
    foot = d.C["brake"][end] > 0.5
    # a foot that came for a moment belongs to neither
    ours = (d.C["long_on"][end] > 0.5).all() and not foot.any() and not (d.C["gas"][end] > 0.5).any()
    j = jump(A, t[a])
    out.append({"at": clock(d.C["T"][a]), "ours": bool(ours), "own": bool(foot.mean() > 0.95), "jump": j and j[0], "last": float(t[a] - t[since])})
  return out


def often(marks, minutes):
  return round(10 * len(marks) / minutes, 1) if minutes >= ENOUGH else None


def middle(values, least=1):
  values = [v for v in values if v is not None and np.isfinite(v)]
  return round(float(np.median(values)), 2) if len(values) >= least else None


def ride(d, on):
  """What is counted or measured over the parts of the drive where `on`: {key: (value, the moments)}"""
  minutes = float((on & (d.v > 1.0)).sum()) * DT / 60
  a, change = d.smooth_a, d.jerk
  moving = on & (d.v > 1.0)
  T = lambda pairs: [clock(d.T[i]) for i, _ in pairs]  # noqa: E731
  brakes = runs(moving & (a < -0.5), 8, gap=4)
  again = [(q[0], q[1]) for p, q in itertools.pairwise(brakes) if q[0] - p[1] < 80 and a[p[1] : q[0]].max() > -0.2 and on[p[0] : q[0]].all()]
  firm = runs(moving & (a < -2.0), 4, gap=40)
  abrupt = runs(moving & (np.abs(change) > 2.0), 3, gap=40)
  # what was asked, and not what a hill made of it
  pull, brake = np.flatnonzero(moving & (d.cmd_a > 0.3)), runs(moving & (d.cmd_a < -0.4), 6, gap=60)
  hunting = [(i, j) for i, j in brake if len(p := pull[pull < i]) and i - p[-1] < 60]
  side = np.gradient(smooth(d.curv * d.v**2, 9), DT)
  sudden = runs(moving & (d.v > 4) & (np.abs(side) > 1.2) & (d.lc < 0.5), 4, gap=40)
  straight = moving & (d.v > 13) & (np.abs(smooth(d.curv, 41)) < 1 / 1500) & (d.lc < 0.5) & ~d.on("blink_l") & ~d.on("blink_r")
  calm = [(i, j) for i, j in runs(straight, 200)]
  wheel, place = [], []
  for i, j in calm:
    x = d.angle[i:j]
    wheel.append((j - i, float(np.std(x - smooth(x, 61)[: j - i]))))
    where = (d.room_l[i:j] - d.room_r[i:j]) / 2
    if np.isfinite(where).mean() > 0.9 and (np.abs(d.room_l[i:j] + d.room_r[i:j] - np.nanmedian(d.room_l[i:j] + d.room_r[i:j])) < 0.3).mean() > 0.9:
      place.append((j - i, 100 * float(np.nanstd(where))))
  weigh = lambda rows: round(sum(n * x for n, x in rows) / sum(n for n, _ in rows), 2) if sum(n for n, _ in rows) * DT > 60 else None  # noqa: E731
  return {
    "brake_again": (often(again, minutes), T(again)),
    "firm": (often(firm, minutes), T(firm)),
    "abrupt": (often(abrupt, minutes), T(abrupt)),
    "hunting": (often(hunting, minutes), T(hunting)),
    "side": (often(sudden, minutes), T(sudden)),
    "restless": (weigh(wheel), []),
    "wander": (weigh(place), []),
  }, round(minutes, 1)


def look(d, A, found):
  """The quality of one drive: {key: {value, own, moments}} and how much of it there was"""
  engaged = d.on("long_on") & d.on("lat_on") & ~d.on("gas") & ~d.on("brake") & ~d.on("steer_pressed")
  hand = ~d.on("enabled")
  ours, minutes = ride(d, engaged)
  own, own_minutes = ride(d, hand)
  own["hunting"] = (None, [])  # nothing is asked while he drives
  s = stops(d, A)
  for key, field in (("stop_jump", "jump"), ("last_5mph", "last")):
    mine = [r for r in s if r["ours"] and r[field] is not None]
    ours[key] = middle([r[field] for r in mine]), [f"{r['at']} ({r[field]:.1f})" for r in sorted(mine, key=lambda r: -r[field])]
    own[key] = middle([r[field] for r in s if r["own"]]), []
  all_ = [r for r in d.stand_table if "wait" in r]
  starts = [r for r in all_ if not np.isfinite(r["foot"])]
  ours["start_foot"] = round(100 * (1 - len(starts) / len(all_)), 1) if len(all_) >= 3 else None, [r["at"] for r in all_ if np.isfinite(r["foot"])]
  ours["start_wait"] = middle([r["wait"] for r in starts]), [f"{r['at']} ({r['wait']:.1f})" for r in sorted(starts, key=lambda r: -r["wait"])]
  ours["start_10mph"] = middle([r["lag10"] for r in starts]), []
  miles = float((d.v * d.on("enabled")).sum()) * DT / 1609.34
  steps = [f for f in found if f["kind"].startswith(("the driver", "took over")) and f["kind"] != "the driver changed the mode"]
  ours["hands"] = round(10 * len(steps) / miles, 1) if miles > 2 else None, [f["at"] for f in steps]
  rows = {}
  for m in MEASURES:
    value, moments = ours.get(m.key, (None, []))
    rows[m.key] = {"value": value, "own": own.get(m.key, (None, []))[0], "moments": moments}
  return {"engaged_min": minutes, "own_min": own_minutes, "miles": round(miles, 1), "stops": s, "rows": rows}


def verdict(m, value):
  return "not enough to say" if value is None else "good" if value <= m.aim else "close" if value <= m.near else "NOT YET"


def improvements(q, most=3):
  """The measures farthest from their aim, first the farthest"""
  far = [(q["rows"][m.key]["value"] / m.aim, m) for m in MEASURES if q["rows"][m.key]["value"] is not None and q["rows"][m.key]["value"] > m.aim]
  return [m for _, m in sorted(far, key=lambda x: -x[0])[:most]]


def report(q, others, judgement=None):
  """others: this section of earlier drives' scores. judgement: what the reviewer wrote for this drive, or None"""
  say = lambda v: "" if v is None else f"{v:g}"  # noqa: E731
  out = ["## How it drove", ""]
  out += [f"{q['engaged_min']} min moving with openpilot alone, {q['own_min']} min in the driver's hands. Aims: a careful chauffeur.", ""]
  out += ["| What a passenger feels | This drive | Aim | Earlier drives | The driver, this drive | |", "|---|---|---|---|---|---|"]
  for m in MEASURES:
    row = q["rows"][m.key]
    before = middle([o["rows"][m.key]["value"] for o in others if m.key in o.get("rows", {})], 3)
    out.append(f"| {m.what} | {say(row['value'])} | {m.aim:g} | {say(before)} | {say(row['own'])} | {verdict(m, row['value'])} |")
  out += ["", "### What would have been better", ""]
  best = improvements(q)
  for k, m in enumerate(best):
    row = q["rows"][m.key]
    where = ". At " + ", ".join(row["moments"][:8]) if row["moments"] else ""
    out.append(f"{k + 1}. **{m.what}: {row['value']:g}{' ' + m.unit if m.unit else ''}, aim {m.aim:g}.** {m.better[0].upper()}{m.better[1:]}{where}")
  if not best:
    out.append("Nothing measured was over its aim. That isn't the same as perfect: answer the questions below.")
  out += ["", "### The reviewer's judgement", ""]
  if judgement:
    out += [judgement.strip(), ""]
  else:
    out += ["**NOT WRITTEN YET: this review isn't finished.** Look at the moments above, answer in judgement.md in this folder, and run the review again.", ""]
    out += [f"- **{title}** {ask}" for title, ask in QUESTIONS] + [""]
  return out


def written(folder):
  """judgement.md, if somebody wrote in it"""
  try:
    with open(os.path.join(folder, "judgement.md"), encoding="utf8") as f:
      return f.read().strip() or None
  except FileNotFoundError:
    return None


if __name__ == "__main__":
  import sys

  with open(sys.argv[1], encoding="utf8") as f:
    print("\n".join(report(json.load(f)["quality"], [])))
