"""Tries a fix on the recorded drives: the version that is on the 3X and the candidate drive the same stretches of road, and the difference is measured.

The stretches are where the tickets' problems happened, and others where nothing was wrong, so that a fix can't win by making something else worse.
A verdict is one of
  win         the ticket's problem is gone or clearly less, and nothing else is worse by more than noise
  mixed       better there, and worse somewhere else: a person may still want it, and sees both
  no change   worse
  can't tell  the change is in code that a replay doesn't run, the replay didn't match the car, or it didn't show the problem in the first place
A win is a win in a replay of these drives. The car has the last word.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.pipeline import archive, hosts
from openpilot.tools.whiskers.pipeline.dream import HOME, book, moments, runner, score, tickets
from openpilot.tools.whiskers.pipeline.facts import DT, HALF_WIDTH, MPH, Signals, runs

BEFORE, AFTER = 13.0, 12.0  # s around a moment
WORST = 5  # moments of each ticket, of the worst ones
GUARD = 30.0  # s, a stretch without anything wrong
CHUNK = 1500  # tenths of road in one job
NEAR = 40  # tenths
LEAD_IN = 20  # tenths of the recorded approach that detectors may look back at
FAITHFUL = (0.3, 0.3)  # m/s^2, for the speed and sideways: how far the replayed model may typically be from what the car's own said in the same place
FOLDER = HOME / "trials"


@dataclass
class Recording:
  drive: str
  s: Signals
  crossings: list[list]
  first: int
  minutes: list[tuple[int, int, bool]]  # (first tenth, number, whether it can be replayed: all of the log, and both videos)

  def whole(self) -> list[tuple[int, int]]:
    """Stretches of the drive with full logs, as indexes of tenths."""
    out: list[list[int]] = []
    for i, (at, _, full) in enumerate(self.minutes):
      end = self.minutes[i + 1][0] if i + 1 < len(self.minutes) else self.s.n
      if full and out and abs(out[-1][1] - at) < 5:
        out[-1][1] = end
      elif full:
        out.append([at, min(end, at + 605)])
    return [(a, b) for a, b in out]

  def minutes_of(self, a: int, b: int) -> list[int]:
    return [m for i, (at, m, _) in enumerate(self.minutes) if at < b and (self.minutes[i + 1][0] if i + 1 < len(self.minutes) else at + 700) > a]


def has_video(drive: str, minute: int) -> bool:
  """Video comes from the car long after the logs. Without the archive nobody knows, and the place may have it."""
  try:
    folder = archive.root() / drive / "files" / str(minute)
  except archive.NotReady:
    return True
  return all((folder / name).is_file() for name in runner.VIDEO)


def recording(drive: str) -> Recording | None:
  made = score.prepare(hosts.HOME / "signals" / drive, drive)
  if made is None:
    return None
  s, known, _, abouts = made
  first = int(s.slot[0])
  minutes = sorted((about["first"] // 100_000_000 - first, about["minute"], about["log"] == "full" and has_video(drive, about["minute"])) for about in abouts)
  return Recording(drive, s, known["crossings"], first, minutes)


# *** which stretches ***
def choose(
  db: sqlite3.Connection, keys: list[str], guard: int = 4, worst: int = WORST, drives: list[str] | None = None
) -> tuple[dict[str, Recording], dict, list[dict]]:
  """(the recordings, {drive: [[a, b], ...]} in tenths, the moments that are looked at)."""
  records: dict[str, Recording] = {}
  for row in book.rows(db, "select drive from drives where engaged_km > 0.5 order by drive"):
    if (drives is None or any(row["drive"].startswith(d) for d in drives)) and (r := recording(row["drive"])) is not None and r.whole():
      records[row["drive"]] = r
  picked, windows = [], {d: [] for d in records}
  for key in keys:
    count = 0
    for m in tickets.of(db, key):
      r = records.get(m["drive"])
      if r is None or count >= worst:
        continue
      a, b = round(m["t"] / DT), round((m["t"] + m["length"]) / DT)
      part = next(((x, y) for x, y in r.whole() if x <= a and b <= y), None)
      if part is None:
        continue
      count += 1
      picked.append(
        {
          "ticket": key,
          "drive": m["drive"],
          "a": a,
          "b": b,
          "kind": m["kind"],
          "severity": m["severity"],
          "facts": m["facts"],
          "minute": m["minute"],
          "second": m["second"],
        }
      )
      windows[m["drive"]].append([max(a - round(BEFORE / DT), part[0]), min(b + round(AFTER / DT), part[1])])
  calm = []
  for d, r in records.items():
    bad = np.zeros(r.s.n, bool)
    for m in book.rows(db, "select t, length from moments where drive=?", d):
      bad[max(round((m["t"] - 12) / DT), 0) : round((m["t"] + m["length"] + 8) / DT)] = True
    good = r.s.on("long_on") & r.s.on("lat_on") & ~bad & (np.nan_to_num(r.s.v) > 5)
    for x, y in r.whole():
      for a, b in runs(good[x:y], GUARD, 0.5):
        calm += [(d, x + k) for k in range(a, b - round(GUARD / DT) + 1, round(GUARD / DT))]
  for i in np.linspace(0, len(calm) - 1, min(guard, len(calm))).round().astype(int) if calm else []:
    d, a = calm[i]
    windows[d].append([a, a + round(GUARD / DT)])
  merged = {}
  for d, found in windows.items():
    out: list[list[int]] = []
    for a, b in sorted(found):
      if out and a - out[-1][1] < 60:  # shorter than what the model needs to find its way in again
        out[-1][1] = max(out[-1][1], b)
      else:
        out.append([a, b])
    if out:
      merged[d] = out
  return records, merged, picked


CAR_SETTINGS = hosts.HOME / "hunt" / "car-settings.json"  # read from the parked 3X by `pipeline hunt`


def car_settings() -> dict[str, str]:
  """What is switched on in the car now. Without it an old drive is replayed with the settings of its day, and what came since with a version's defaults."""
  try:
    return {str(k): str(x) for k, x in json.loads(CAR_SETTINGS.read_text(encoding="utf-8")).items() if k.startswith("Whiskers")}
  except (OSError, ValueError, AttributeError):
    return {}


def jobs_for(records: dict[str, Recording], windows: dict, commit: str, params: dict, gpu: bool, map_folder: str = "") -> list[dict]:
  out = []
  for drive, found in windows.items():
    r, chunk = records[drive], []
    for i, w in enumerate(found):
      chunk.append(w)
      if i == len(found) - 1 or sum(b - a for a, b in chunk) >= CHUNK:
        job = {
          "drive": drive,
          "commit": commit,
          "params": params,
          "windows": [[r.first + a, r.first + b] for a, b in chunk],
          "minutes": sorted({m for a, b in chunk for m in r.minutes_of(a - 60, b)}),
        }
        if map_folder:
          job["map"] = map_folder
        if car := car_settings():
          job["car"] = car
        out.append(job | {"key": runner.key_of(job, commit, gpu)})
        chunk = []
  return out


# *** what came out ***
def stretches_of(trace: dict) -> list[dict[str, np.ndarray]]:
  names, rows = trace["columns"], trace["rows"]
  number = rows[:, names.index("window")]
  return [{n: rows[number == k][:, i] for i, n in enumerate(names)} for k in np.unique(number)]


def faithful(w: dict[str, np.ndarray]) -> tuple[float, float]:
  """How far the replayed model is from the car's own while both see the same: m/s^2, for the speed and sideways."""
  same = w["warm"] > 0
  same[:40] = False  # until it knows the scene
  if same.sum() < 20:
    return 9.0, 9.0
  off = (w["m_accel"] - w["rec_m_accel"])[same]
  aside = ((w["m_curvature"] - w["rec_m_curvature"]) * w["v"] ** 2)[same]
  return float(np.sqrt((off**2).mean())), float(np.sqrt((aside**2).mean()))


@dataclass
class Arm:
  """Replayed stretches as one drive, which the detectors and the score can look at."""

  s: Signals
  where: np.ndarray
  crossings: list[list]
  drive_of: list[tuple[int, int, str]]  # (from, to, drive)
  found: list[dict]

  def part(self, drive: str, first: float, last: float) -> np.ndarray:
    """The tenths in which the virtual car was where the real one was between two times."""
    out = np.zeros(self.s.n, bool)
    for a, b, d in self.drive_of:
      if d == drive:
        place = self.s.rec_slot[a:b]
        out[a:b] = (place >= first) & (place <= last)
    return out & self.where

  def after(self, drive: str, first: float, last: float) -> np.ndarray:
    """From where the real one was at the first time, to the end of a stretch that has the second one too."""
    for a, b, d in self.drive_of:
      place = self.s.rec_slot[a:b]
      if d == drive and (place <= first).any() and np.nanmax(place) >= min(last, first + 5):
        return a + np.flatnonzero((place >= first) & self.where[a:b])
    return np.zeros(0, int)


def join(pieces: list[tuple[Recording, dict[str, np.ndarray]]]) -> Arm:
  gap = 30
  columns: dict[str, list[np.ndarray]] = {}
  where, drive_of, crossings, at = [], [], [], 0
  names = [n for n in pieces[0][1] if n not in ("slot", "window")] if pieces else []
  for r, w in pieces:
    begin = int(np.argmax(w["warm"] < 0.5)) if (w["warm"] < 0.5).any() else len(w["warm"])
    w = {n: w[n][max(begin - 2 * LEAD_IN, 0) :: 2] for n in names}
    n = len(w["v"])
    index = np.clip(w["rec_slot"].astype(int) - r.first, 0, r.s.n - 1)
    for name in ("limit", "stop_d", "stop_kind", "stop_ours", "seen"):  # by place, so they are the recording's
      w[name] = getattr(r.s, name)[index]
    for name, x in w.items():
      columns.setdefault(name, []).extend([x, np.full(gap, np.nan)])
    where += [w["warm"] < 0.5, np.zeros(gap, bool)]
    for c in r.crossings:
      passed = np.flatnonzero(w["rec_slot"] >= r.first + c[0])
      if len(passed) and passed[0] > 0:
        crossings.append([at + int(passed[0]), c[1], c[2]])
    drive_of.append((at, at + n, r.drive))
    at += n + gap
  arrays = {name: np.concatenate(parts) for name, parts in columns.items()}
  s = Signals(arrays | {"slot": np.arange(at)})
  mask = np.concatenate(where) if where else np.zeros(0, bool)
  return Arm(s, mask, crossings, drive_of, [e for e in moments.find(s, crossings) if mask[min(e["a"], s.n - 1)]] if at else [])


NEVER = 9.9  # it didn't stop
STOOD, STOOD_WITHIN = 0.5, 12.0  # m/s, and m before the place where the real car stood
UNITS = {
  "over_line": ("cm over the line", 2.0),
  "curve_fast": ("m/s² sideways", moments.CURVE),
  "under_speed": ("mph under", 3.5),
  "false_brake": ("mph lost", 2.9),
  "late_brake": ("m/s² of braking needed at the end", 2.3),
  "rolled_stop": ("mph where the car should stand", 1.2),
  "ran_stop": ("mph where the car should stand", 1.2),
  "hard_brake": ("m/s² of braking", moments.HARD),
  "abrupt": ("m/s³", moments.ABRUPT),
  "swerve": ("m/s³ sideways", moments.SWERVE),
}


def value(arm: Arm, r: Recording, m: dict) -> float | None:
  """One number for how bad a moment of the recording is in a replay. None if it can't be said."""
  s, first = arm.s, r.first
  kind, v = m["kind"], np.nan_to_num(s.v)
  if kind in ("late_brake", "rolled_stop", "ran_stop"):
    rv = np.nan_to_num(r.s.v)
    slow = m["a"] + int(rv[m["a"] : min(m["b"] + 30, r.s.n)].argmin())  # where the real car stood, or was slowest
    comes = arm.after(m["drive"], first + m["a"], first + slow)
    if len(comes) < 5:
      return None
    way = np.concatenate(([0.0], np.cumsum(rv) * DT))
    index = np.clip(s.rec_slot[comes].astype(int) - first, 0, r.s.n - 1)
    left = way[slow] - way[index]  # meters to that place
    if not (left < -1.0).any() and v[comes].min() > 1.0:
      return None  # the stretch ended before it got there
    # only what it does by itself: from where the driver took over, a replay goes as the recording did, and driving on after a stop isn't rolling through
    mine = moments.alone(s)[comes]
    ends = np.flatnonzero(~mine | (left < -1.0))
    own = comes[: ends[0]] if len(ends) else comes
    if len(own) < 5:
      return None
    stood = np.flatnonzero((v[own] < STOOD) & (left[: len(own)] < STOOD_WITHIN))
    through = len(ends) > 0 and mine[ends[0]] and not len(stood)  # nobody took over, and it never stood
    if kind != "late_brake":
      if through:
        return float(v[comes[ends[0]]]) * MPH
      return 0.0 if len(stood) else None  # the driver took over: nobody knows
    if through and v[comes[ends[0]]] > 1.3:
      return NEVER
    if len(stood):
      own = own[: stood[0] + 1]
    fast = v[own] > 2.0
    return float((v[own][fast] ** 2 / (2 * np.maximum(left[: len(own)][fast], 2.0))).max()) if fast.any() else 0.0
  part = arm.part(m["drive"], first + m["a"] - (NEAR if kind != "under_speed" else 0), first + m["b"] + (NEAR // 2 if kind != "under_speed" else 0))
  if part.sum() < 5:
    return None
  if kind == "over_line":
    sure_l, sure_r = np.nan_to_num(s.line_l_p) > 0.5, np.nan_to_num(s.line_r_p) > 0.5
    left, right = HALF_WIDTH + s.line_l, HALF_WIDTH - s.line_r
    over = np.where(sure_l, left, -np.inf) if m["facts"].get("side") == "left" else np.where(sure_r, right, -np.inf)
    worst = np.nanmax(over[part])
    return float(100 * worst) if np.isfinite(worst) else None
  if kind == "curve_fast":
    return float(np.abs(moments.sideways(s))[part].max())
  if kind == "under_speed":
    return float(np.nanmean((s.set_speed - s.v)[part]) * MPH)
  if kind == "false_brake":
    i = np.flatnonzero(part)
    return float((v[i[: NEAR // 2]].max() - v[i].min()) * MPH)
  if kind == "hard_brake":
    return float(-moments.smooth(s.a)[part].min())
  if kind == "abrupt":
    return float(np.abs(moments.slope(moments.smooth(s.a), 1.0))[part].max())
  if kind == "swerve":
    return float(np.abs(moments.slope(moments.smooth(moments.sideways(s), 3), 0.5))[part].max())
  return None


def judge(kind: str, before: float | None, after: float | None) -> str:
  if before is None or after is None or kind not in UNITS:
    return "unknown"
  least = UNITS[kind][1]
  if before <= least:
    return "broke" if after > least * 1.3 + 0.5 else "not shown"
  if after <= least:
    return "fixed"
  if after < 0.75 * before:
    return "less"
  return "worse" if after > 1.25 * before else "same"


def compare(before: Arm, after: Arm, records: dict[str, Recording], picked: list[dict]) -> dict:
  """{"tickets": {key: counts and moments}, "measures": {name: ...}, "new": [...]}"""
  out: dict[str, dict] = {"tickets": {}, "measures": {}}
  for m in picked:
    r = records[m["drive"]]
    old, new = value(before, r, m), value(after, r, m)
    verdict = judge(m["kind"], old, new)
    t = out["tickets"].setdefault(m["ticket"], {"counts": {}, "moments": []})
    t["counts"][verdict] = t["counts"].get(verdict, 0) + 1
    t["moments"].append(
      {k: m[k] for k in ("drive", "minute", "second", "kind", "severity")}
      | {
        "before": None if old is None else round(old, 2),
        "after": None if new is None else round(new, 2),
        "unit": UNITS.get(m["kind"], ("",))[0],
        "is": verdict,
      }
    )
  (n0, b0), (n1, b1) = (score.measure(x.s, x.found, x.crossings, x.where) for x in (before, after))
  for name, m in score.MEASURES.items():
    if m.closed and n0.get(name) is not None and n1.get(name) is not None:
      change = score.better(name, n0[name], n1[name])
      # over a few kilometers one moment more or less is nothing, however large the rate looks
      if m.unit == "per 10 km" and abs(n1[name] * (b1[m.base] or 0) - n0[name] * (b0[m.base] or 0)) < 15:
        change = 0
      if m.unit == "%" and m.base in ("stops", "curves", "signs", "lights") and abs(n1[name] - n0[name]) * min(b0[m.base], b1[m.base]) < 150:
        change = 0
      out["measures"][name] = {"before": n0[name], "after": n1[name], "is": change, "over": [b0[m.base], b1[m.base]]}
  out["found"] = [_count(before.found), _count(after.found)]
  out["km"] = [b0["km"], b1["km"]]
  return out


def _count(found: list[dict]) -> dict[str, int]:
  out: dict[str, int] = {}
  for e in found:
    if e["who"] != "driver":
      out[e["kind"]] = out.get(e["kind"], 0) + 1
  return out


def decide(result: dict, runs_change: bool = True) -> dict:
  """Adds a verdict to each ticket and one to the whole."""
  about_tickets = {n for key in result["tickets"] for n in tickets.SPLIT.get(key, ("", "", None, (), False))[3]}
  harm = [n for n, m in result["measures"].items() if m["is"] < 0]
  result["harm"] = harm
  for key, t in result["tickets"].items():
    c = t["counts"]
    shown = sum(c.get(k, 0) for k in ("fixed", "less", "same", "worse"))
    gain = c.get("fixed", 0) + 0.5 * c.get("less", 0) - c.get("worse", 0) - c.get("broke", 0)
    if not runs_change:
      t["verdict"], t["why"] = "can't tell", "a replay doesn't run the code that this changes"
    elif not shown:
      t["verdict"], t["why"] = "can't tell", "the replay with the old version doesn't show the problem"
    elif gain >= max(1, 0.34 * shown):
      others = [n for n in harm if n not in tickets.SPLIT.get(key, ("", "", None, (), False))[3]]
      t["verdict"] = "mixed" if others else "win"
      t["why"] = f"{c.get('fixed', 0)} of {shown} gone, {c.get('less', 0)} less" + (
        f", but worse: {', '.join(score.MEASURES[n].words for n in others)}" if others else ""
      )
    elif gain <= -1:
      t["verdict"], t["why"] = "worse", f"{c.get('worse', 0)} worse, {c.get('broke', 0)} new, {c.get('fixed', 0)} gone of {shown}"
    else:
      t["verdict"], t["why"] = "no change", f"{c.get('fixed', 0)} of {shown} gone, {c.get('less', 0)} less, {c.get('worse', 0) + c.get('broke', 0)} worse"
  verdicts = [t["verdict"] for t in result["tickets"].values()]
  outside = [n for n in harm if n not in about_tickets]
  if not runs_change or not verdicts or all(v == "can't tell" for v in verdicts):
    result["verdict"] = "can't tell"
  elif "win" in verdicts or "mixed" in verdicts:
    result["verdict"] = "mixed" if outside or "worse" in verdicts or "mixed" in verdicts else "win"
  else:
    result["verdict"] = "worse" if "worse" in verdicts or outside else "no change"
  return result


# *** one trial from the beginning to the end ***
def installed(db: sqlite3.Connection) -> str:
  """What the last drive ran."""
  row = db.execute("select version from drives where version != '' order by drive desc limit 1").fetchone()
  if row is None:
    raise ValueError("no drive says which version it ran")
  return row["version"]


def run(
  db: sqlite3.Connection,
  ref: str,
  keys: list[str] | None = None,
  params: dict | None = None,
  against: str | None = None,
  where: str | None = None,
  guard: int = 4,
  worst: int = WORST,
  drives: list[str] | None = None,
  minutes: float | None = None,
  name: str = "",
  say=print,
) -> dict:
  start = book.now()
  after = runner.commit_of(ref)
  before = runner.commit_of(against or installed(db))
  if after == before and not params:
    raise ValueError("that is the version that the drives ran. Try another version, or another setting with --set")
  keys = keys or [t["key"] for t in tickets.listing(db) if t["key"] in tickets.SPLIT and tickets.SPLIT[t["key"]][4]]
  if unknown := [k for k in keys if k not in tickets.SPLIT]:
    raise ValueError(f"a replay can't look at {', '.join(unknown)}")
  records, windows, picked = choose(db, keys, guard, worst, drives)
  if not picked:
    raise ValueError("none of those moments has a full log with video")
  place, problem = None, "no place for replays is known"
  for p in runner.places(where):
    try:
      runner.ready(p)
      place = p
      break
    except (hosts.Unreachable, RuntimeError) as e:
      problem = str(e)
      say(problem)
  if place is None:
    raise hosts.Unreachable(problem)
  seconds = sum(b - a for w in windows.values() for a, b in w) / 10
  say(f"{len(picked)} moments of {len(keys)} tickets, {seconds / 60:.1f} minutes of road, on the {place.name}")
  arms = {
    "before": jobs_for(records, windows, before, {}, place.gpu, place.map_for(before)),
    "after": jobs_for(records, windows, after, params or {}, place.gpu, place.map_for(after)),
  }
  # both versions of a stretch one after the other, so that a run that ends early has pairs
  order = [j for pair in zip(arms["before"], arms["after"], strict=True) for j in pair]
  results = runner.replay(place, order, say, minutes)
  errors = sorted({results[j["key"]]["error"] for j in order if "error" in results[j["key"]]})
  pairs = [(b, a) for b, a in zip(arms["before"], arms["after"], strict=True) if "error" not in results[b["key"]] and "error" not in results[a["key"]]]
  if not pairs:
    raise RuntimeError("no stretch could be replayed: " + "; ".join(errors)[:600])
  old, new, off, used, dropped = [], [], [], 0, 0
  for b, a in pairs:
    for w0, w1 in zip(stretches_of(results[b["key"]]), stretches_of(results[a["key"]]), strict=True):
      far = faithful(w0)
      off.append(far)
      if far[0] > FAITHFUL[0] or far[1] > FAITHFUL[1]:
        dropped += 1
        continue
      used += 1
      old.append((records[b["drive"]], w0))
      new.append((records[a["drive"]], w1))
  changed = set(runner.differs(before, after)[0]) if before != after else set()
  loaded = {f for b, a in pairs for f in results[a["key"]]["about"]["files"]}
  runs_change = bool(changed & loaded) or bool(params)
  if not used:
    result = {"tickets": {}, "measures": {}, "harm": [], "verdict": "can't tell", "why": "the replay doesn't match what the car's own model said"}
  else:
    result = decide(compare(join(old), join(new), records, picked), runs_change)
  result |= {
    "off": [round(float(np.median([x[k] for x in off])), 3) for k in (0, 1)],
    "stretches": used,
    "dropped": dropped,
    "errors": errors,
    "road_minutes": round(seconds / 60, 1),
    "not_replayed": sorted(n for n in changed - loaded if n.endswith(".py"))[:40],
    "replayed": sorted(changed & loaded),
    "settings": results[pairs[0][1]["key"]]["about"]["settings"],
    "on": place.name,
    "newest": db.execute("select max(drive) from drives where engaged_km > 0.5").fetchone()[0],
    # a stretch where the recording has no GPS says nothing about the map, and must not make every night try the same again
    "map": [any(bool(results[pair[k]["key"]]["about"].get("map")) for pair in pairs) for k in (0, 1)],
    "without_map": sorted({b["drive"][:8] for b, a in pairs if a.get("map") and not results[a["key"]]["about"].get("map")}),
    "provider": results[pairs[0][1]["key"]]["about"]["provider"],
    "signs": [all(bool(results[pair[k]["key"]]["about"].get("sign_camera")) for pair in pairs) for k in (0, 1)],
    "car_settings": all(bool(results[j["key"]]["about"].get("car")) for pair in pairs for j in pair),
  }
  title = name or ref
  with db:
    trial = db.execute(
      "insert into trials(at,name,state,before,after,windows,result,verdict,tickets,folder) values(?,?,'done',?,?,?,?,?,?,'')",
      (
        start,
        title,
        json.dumps({"commit": before}),
        json.dumps({"commit": after, "ref": ref, "params": params or {}}),
        json.dumps(windows),
        json.dumps(result),
        result["verdict"],
        json.dumps(keys),
      ),
    ).lastrowid
    folder = FOLDER / str(trial)
    db.execute("update trials set folder=? where id=?", (str(folder), trial))
  folder.mkdir(parents=True, exist_ok=True)
  (folder / "replays.json").write_text(
    json.dumps([{"drive": b["drive"], "windows": b["windows"], "before": b["key"], "after": a["key"]} for b, a in pairs], indent=1), encoding="utf-8"
  )
  for key, t in result["tickets"].items():
    row = db.execute("select id, state from tickets where key=?", (key,)).fetchone()
    if row and row["state"] in ("open", "trying", "won"):
      won = t["verdict"] == "win" and result["verdict"] in ("win", "mixed")
      if won or row["state"] != "won":
        tickets.set_state(db, row["id"], "won" if won else "trying", trial=trial)
  (folder / "report.md").write_text("\n".join(report(db, trial)), encoding="utf-8")
  return {"id": trial, **result}


def report(db: sqlite3.Connection, trial: int) -> list[str]:
  t = book.rows(db, "select * from trials where id=?", trial)[0]
  r = t["result"]
  params = "".join(f", {k}={v}" for k, v in t["after"]["params"].items())
  out = [
    f"# Trial {trial}: {t['name']}",
    "",
    f"**{r['verdict'].upper()}** in a replay of recorded drives. Nobody has driven this version yet." if r["verdict"] != "can't tell" else "**CAN'T TELL**",
    "",
    f"- before: `{t['before']['commit'][:12]}`, after: `{t['after']['commit'][:12]}` ({t['after']['ref']}{params})",
    f"- {r['road_minutes']} minutes of road in {r['stretches']} stretches, on the {r['on']} ({r['provider']}); "
    + f"{r['dropped']} left out because the replay didn't match the car",
    f"- while it saw the same as the car, the replayed model was typically {r['off'][0]} m/s² (speed) and {r['off'][1]} m/s² (sideways) from the car's own",
  ]
  if "map" in r:
    says = ("what the car's map said on that day, if anything", "the map file that the car has now")
    out.append(f"- the road's map: before {says[r['map'][0]]}, after {says[r['map'][1]]}")
    if r.get("without_map"):
      out.append(f"- no map in stretches of {', '.join(r['without_map'])}: the recording doesn't say where the car was")
  if "signs" in r:
    out.append(f"- the sign camera's network: before {('not there or off', 'looked')[r['signs'][0]]}, after {('not there or off', 'looked')[r['signs'][1]]}")
    out.append(f"- both with {'the settings that are on in the car now' if r['car_settings'] else 'the settings of each drive'}")
  out += [f"- problem: {e.splitlines()[-1]}" for e in r["errors"] if e]
  if r.get("why"):
    out.append(f"- {r['why']}")
  out += ["", "## Tickets", ""]
  for key, x in r["tickets"].items():
    out.append(f"- **{tickets.SPLIT[key][1]}**: {x['verdict']}. {x['why']}")
    out += [
      f"  - {m['drive'][:8]} {m['minute']}:{m['second']:04.1f}: {m['before'] if m['before'] is not None else '?'} -> "
      + f"{m['after'] if m['after'] is not None else '?'} {m['unit']} ({m['is']})"
      for m in x["moments"]
    ]
  out += ["", "## Everything that was measured", "", "| | before | after | |", "|---|---:|---:|---|"]
  for name, m in r["measures"].items():
    what = score.MEASURES[name]
    out.append(f"| {what.words} ({what.unit}) | {m['before']:.{what.digits}f} | {m['after']:.{what.digits}f} | {('worse', '', 'better')[m['is'] + 1]} |")
  if r["not_replayed"]:
    out += [
      "",
      "Changed too, and not run by a replay: " + ", ".join(f"`{n}`" for n in r["not_replayed"][:12]) + (" ..." if len(r["not_replayed"]) > 12 else ""),
    ]
  return out


def trace_around(folder: Path, drive: str, slot: int, before: float = 9.0, after: float = 9.0) -> dict | None:
  """Both cars' speed and place in the lane around a moment of the recording, for the page: by place, so that they can be drawn over each other."""
  try:
    known = json.loads((folder / "replays.json").read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return None
  for x in known:
    if x["drive"] != drive or not any(a <= slot <= b for a, b in x["windows"]):
      continue
    out = {}
    for arm in ("before", "after"):
      trace = runner.kept(x[arm])
      if trace is None:
        return None
      for w in stretches_of(trace):
        here = (w["rec_slot"] >= slot - before / DT) & (w["rec_slot"] <= slot + after / DT)
        if here.sum() > 10 and w["rec_slot"][0] <= slot <= w["rec_slot"][-1]:
          names = ("v", "a", "plan_accel", "line_l", "line_r", "rec_v", "set_speed")
          out[arm] = {n: [round(float(q), 2) for q in w[n][here][::2]] for n in names} | {
            "at": [round((float(q) - slot) * DT, 1) for q in w["rec_slot"][here][::2]]
          }
    return out if len(out) == 2 else None
  return None
