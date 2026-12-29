"""What somebody finds comfortable: how hard to brake for a stop, how fast into a curve, how much room behind a car, how quickly to start.

It learns from three things: how they drive when they control the speed themselves, where they took over, and what they rated. It starts from ordinary
values and moves away from them as fast as the evidence allows, so three stops don't make a profile, and it always says how much it knows.

It is one person's. Who drove is what somebody said with `pipeline label`, never a guess: drives without a label make a profile of their own, "not labeled".
It stays on this computer. Nothing is set by it: it proposes, and says which setting or number a proposal is about.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.pipeline import facts, hosts
from openpilot.tools.whiskers.pipeline.dream import HOME, book, moments
from openpilot.tools.whiskers.pipeline.facts import DT, MPH, Signals, runs

NOBODY = "not labeled"


@dataclass(frozen=True)
class Taste:
  words: str
  unit: str
  usual: float  # before anything is known
  counts: float  # how many observations that is worth
  few: float  # the spread to assume when there are few
  ratings: dict[str, float]  # what somebody can say about a moment, and what that means for the value it had


TASTES = {
  "stopping": Taste("even braking for a stop, from the first touch of the brake", "m/s²", 1.6, 5, 0.5,
                    {"too late": 0.75, "too hard": 0.75, "too early": 1.25, "good": 1.0}),
  "patience": Taste("braking still needed when they stepped in", "m/s²", 1.8, 4, 0.6, {}),
  "curves": Taste("sideways in curves", "m/s²", 2.0, 6, 0.4, {"too fast": 0.8, "too slow": 1.2, "good": 1.0}),
  "gap": Taste("seconds behind a moving car", "s", 1.6, 5, 0.4, {"too close": 1.25, "too far": 0.8, "good": 1.0}),
  "starting": Taste("acceleration in the first seconds after a stop", "m/s²", 1.3, 5, 0.4, {"too slow": 1.2, "too hard": 0.8, "good": 1.0}),
}  # fmt: skip
SAID = tuple(dict.fromkeys(w for t in TASTES.values() for w in t.ratings)) + ("jerky", "over the line", "wrong", "not a problem")
ENOUGH, DRIVES = 8, 3  # observations and drives before a proposal
# get_T_FOLLOW in long_mpc.py: Relaxed is 1.75 with Relaxed Follows Farther, on by default
PERSONALITIES = {"Aggressive": 1.25, "Standard": 1.45, "Relaxed": 1.75}


def own_driving(s: Signals) -> dict[str, list[float]]:
  """Only where they controlled the speed themselves."""
  out: dict[str, list[float]] = {k: [] for k in TASTES}
  v, acc = np.nan_to_num(s.v), moments.smooth(s.a)
  theirs = np.isfinite(s.v) & ~s.on("long_on")
  for a, b in runs(s.on("brake"), 1.0, 0.5):
    if v[a] < 6 or not theirs[max(a - 20, 0) : a + 1].all():
      continue  # slow, or WhiskersPilot had been driving: then it is about patience
    stop = moments.where_to_stop(s, a, s.n)
    if stop is not None and stop[1] - b < 20 and stop[0] > 3:
      out["stopping"].append(float(v[a] ** 2 / (2 * stop[0])))
  side = np.abs(moments.sideways(s))
  for a, b in runs((side > 1.2) & theirs & (v > 7), 1.0, 1.0):
    turned = np.nansum(np.abs(np.nan_to_num(s.curvature[a:b])) * v[a:b]) * DT
    if turned > 0.25 and not (s.on("blinker_l") | s.on("blinker_r"))[a:b].any():  # a curve of the road, not a turn into another one
      out["curves"].append(float(np.percentile(side[a:b], 90)))
  steady = theirs & s.on("lead") & (v > 8) & (np.abs(np.nan_to_num(s.lead_vrel, nan=9)) < 1.2) & (np.nan_to_num(s.lead_d) > 3) & (s.lead_d < 3.5 * v)
  for a, b in runs(steady, 4.0, 1.0):
    out["gap"].append(float(np.nanmedian(s.lead_d[a:b] / v[a:b])))
  for _, b in runs(v < 0.3, 1.0, 0.5):
    go = slice(b, min(b + 50, s.n))
    if b < s.n - 50 and theirs[go].all() and v[go].max() > 5 and s.on("gas")[go].any():
      out["starting"].append(float(np.percentile(acc[go], 80)))
  return out


def value_at(s: Signals, name: str, t: float) -> float | None:
  """What a rated moment had."""
  i = min(int(t / DT), s.n - 1)
  w = slice(max(i - 30, 0), min(i + 60, s.n))
  v = np.nan_to_num(s.v)
  match name:
    case "stopping":
      return float(-moments.smooth(s.a)[w].min())
    case "curves":
      return float(np.abs(moments.sideways(s))[w].max())
    case "gap":
      gap = (s.lead_d / np.maximum(v, 1))[w]
      return float(np.nanmin(gap)) if np.isfinite(gap).any() else None
    case "starting":
      return float(moments.smooth(s.a)[w].max())
  return None


def estimate(taste: Taste, values: list[float]) -> dict:
  """The usual value and the observations, weighed. low and high hold the average of their taste nine times out of ten."""
  n = len(values)
  x = np.array(values, float)
  middle = float((taste.usual * taste.counts + x.sum()) / (taste.counts + n))
  spread = max(float(x.std()), 0.4 * taste.few) if n >= 4 else taste.few
  off = 1.64 * spread / float(np.sqrt(n + taste.counts))
  return {
    "value": round(middle, 2),
    "low": round(middle - off, 2),
    "high": round(middle + off, 2),
    "seen": round(float(np.median(x)), 2) if n else None,
    "count": n,
  }


def learn(db: sqlite3.Connection, signals: Path | None = None) -> dict[str, dict]:
  """{driver: profile}. Also kept in profile.json, with places left out."""
  signals = signals or hosts.HOME / "signals"
  seen: dict[str, dict] = {}

  def of(name: str | None) -> dict:
    return seen.setdefault(name or NOBODY, {"drives": set(), "values": {k: [] for k in TASTES}, "from": {k: set() for k in TASTES}, "ratings": 0})

  def saw(who: dict, name: str, value: float, drive: str) -> None:
    who["values"][name].append(value)
    who["from"][name].add(drive)

  for row in book.rows(db, "select drive, driver from drives where km > 0.5 order by drive"):
    drive = row["drive"]
    arrays, _ = facts.load(signals / drive)
    if not arrays:
      continue
    s, driver = Signals(arrays), of(row["driver"])
    driver["drives"].add(drive)
    for name, values in own_driving(s).items():
      for x in values:
        saw(driver, name, x, drive)
    for m in book.rows(db, "select facts from moments where drive=? and kind in ('late_brake','takeover')", drive):
      if m["facts"].get("needed") is not None and 0.2 < m["facts"]["needed"] < 5:
        saw(driver, "patience", float(m["facts"]["needed"]), drive)
    for r in book.rows(db, "select t, about, said, by from ratings where drive=?", drive):
      taste = TASTES.get(r["about"])
      if taste is None or r["said"] not in taste.ratings:
        continue
      value, rater = value_at(s, r["about"], r["t"]), of(r["by"] or row["driver"])  # it is the taste of who says it, who may have been a passenger
      if value is not None and np.isfinite(value):
        for _ in range(2):  # said is worth more than done
          saw(rater, r["about"], value * taste.ratings[r["said"]], drive)
        rater["ratings"] += 1
  out = {}
  for name, who in seen.items():
    tastes = {k: estimate(TASTES[k], v) | {"drives": len(who["from"][k])} for k, v in who["values"].items()}
    for t in tastes.values():
      t["known"] = t["count"] >= ENOUGH and t["drives"] >= DRIVES
    out[name] = {"drives": len(who["drives"]), "ratings": who["ratings"], "tastes": tastes, "proposals": proposals(tastes), "at": book.now()}
  HOME.mkdir(parents=True, exist_ok=True)
  (HOME / "profile.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
  return out


def proposals(tastes: dict[str, dict]) -> list[dict]:
  """What the numbers would mean for WhiskersPilot. Nothing is changed by this."""
  out = []
  gap = tastes["gap"]
  name, seconds = min(PERSONALITIES.items(), key=lambda p: abs(p[1] - gap["value"]))
  out.append(
    {
      "about": "gap",
      "ready": gap["known"],
      "say": f"Driving Personality: {name} ({seconds} s) is closest to {gap['value']} s",
      "setting": f"LongitudinalPersonality = {name}",
    }
  )
  stop = min(tastes["stopping"]["value"], tastes["patience"]["value"])
  begins = (40 / MPH) ** 2 / (2 * stop)
  out.append(
    {
      "about": "stopping",
      "ready": tastes["stopping"]["known"],
      "say": f"Begin to brake about {begins:.0f} m before a stop from 40 mph (an even {stop:.1f} m/s²)",
      "setting": None,
    }
  )
  out.append(
    {
      "about": "curves",
      "ready": tastes["curves"]["known"],
      "say": f"Take a curve of 100 m radius at {np.sqrt(tastes['curves']['value'] * 100) * MPH:.0f} mph ({tastes['curves']['value']:.1f} m/s² sideways)",
      "setting": None,
    }
  )
  out.append({"about": "starting", "ready": tastes["starting"]["known"], "say": f"Start with about {tastes['starting']['value']:.1f} m/s²", "setting": None})
  return out


def lines(profiles: dict[str, dict]) -> list[str]:
  out = []
  for name, p in profiles.items():
    out.append(f"{name}: {p['drives']} drives, {p['ratings']} ratings")
    for k, t in p["tastes"].items():
      seen = f"seen {t['seen']} in {t['count']} on {t['drives']} drives" if t["count"] else "nothing seen"
      out.append(f"  {TASTES[k].words}: {t['value']} {TASTES[k].unit} ({t['low']} to {t['high']}; {seen}){'' if t['known'] else '  still learning'}")
    out += [f"  -> {x['say']}{'' if x['ready'] else '  (too early to act on)'}" for x in p["proposals"]]
  if NOBODY in profiles:
    out.append("Say who drove with: pipeline label DRIVE NAME")
  return out
