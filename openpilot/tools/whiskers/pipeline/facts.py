"""What happened in a drive, from its signals (signals.py): numbers for each minute, and events. No logs needed, and no settings.

Raise DETECTORS after changing anything here: every drive is then looked at again, which takes seconds.
Lines are meters from the car's middle, to the right positive; a positive curvature is a right turn.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import numpy as np

DETECTORS = 6
DT = 0.1
MPH = 2.23694
HALF_WIDTH = 0.93  # m, the Sonata without its mirrors
GAP_SLOTS = 6000  # a longer hole in a drive isn't filled with emptiness, it just ends the drive's timeline there
TEXT = ("alert", "button", "mark", "bookmark", "restarted", "not_running", "network", "model", "panda_faults", "model_error")


def load(folder: Path) -> tuple[dict[str, np.ndarray], list[dict]]:
  """A drive on one timeline of tenths of a second. Minutes that are missing or can't be read are holes in it."""
  abouts, arrays = [], []
  for path in sorted(folder.glob("*.json"), key=lambda p: int(p.stem)):
    try:
      with np.load(path.with_suffix(".npz")) as file:
        data = {name: file[name] for name in file.files}
      about = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError):
      continue
    if len(data.get("slot", ())):
      arrays.append(data)
      abouts.append(about)
  if not arrays:
    return {}, []
  first = min(int(a["slot"][0]) for a in arrays)
  last = first
  for a in sorted(arrays, key=lambda a: a["slot"][0]):
    if a["slot"][0] - last < GAP_SLOTS:
      last = max(last, int(a["slot"][-1]))
  n = last - first + 1
  out: dict[str, np.ndarray] = {}
  for a in arrays:
    at = a["slot"] - first
    ok = at < n
    for name, values in a.items():
      if name != "slot":
        column = out.setdefault(name, np.full(n, np.nan))
        fresh = np.isfinite(values) & ok  # two minutes share a tenth: the one that knows something counts
        column[at[fresh]] = values[fresh]
  out["slot"] = np.arange(first, first + n)
  return out, abouts


class Signals:
  """The arrays, with NaN for what a drive doesn't have."""

  def __init__(self, arrays: dict[str, np.ndarray]):
    self.arrays = arrays
    self.n = len(arrays["slot"])

  def __getattr__(self, name: str) -> np.ndarray:
    if name.startswith("__"):
      raise AttributeError(name)
    return self.arrays.get(name, np.full(self.arrays["slot"].shape, np.nan))

  def on(self, name: str) -> np.ndarray:
    return np.nan_to_num(getattr(self, name)) > 0.5


def runs(mask: np.ndarray, least: float = 0.0, join: float = 0.0) -> list[tuple[int, int]]:
  """[start, end) of each stretch where mask holds, for at least so many seconds, with holes up to join seconds closed."""
  edges = np.flatnonzero(np.diff(np.concatenate(([0], mask.astype(np.int8), [0]))))
  found: list[list[int]] = []
  for a, b in edges.reshape(-1, 2):
    if found and (a - found[-1][1]) * DT <= join:
      found[-1][1] = int(b)
    else:
      found.append([int(a), int(b)])
  return [(a, b) for a, b in found if (b - a) * DT >= least - 1e-9]


def num(value, digits: int = 2):
  return None if value is None or not np.isfinite(value) else round(float(value), digits)


def best(f, x):
  return f(x[np.isfinite(x)]) if np.isfinite(x).any() else np.nan


def detect(s: Signals, changes: list[list]) -> list[dict]:
  found: list[dict] = []
  long_on, lat_on, v = s.on("long_on"), s.on("lat_on"), np.nan_to_num(s.v)

  def add(kind: str, a: int, b: int, severity: float, who: str = "", **facts) -> None:
    found.append(
      {
        "kind": kind,
        "a": a,
        "b": max(b, a + 1),
        "severity": num(severity) or 0.0,
        "who": who,
        "facts": {k: (num(x) if isinstance(x, (float, np.floating)) else x) for k, x in facts.items() if x is not None},
      }
    )

  def driver(a: int, b: int, axis: np.ndarray) -> str:
    return "WhiskersPilot" if axis[a:b].mean() > 0.8 else "driver" if axis[a:b].mean() < 0.2 else "both"

  known = np.isfinite(s.v)

  # *** on and off, and taking over ***
  for a, b in runs(s.on("enabled")):
    add("engaged", a, b, 0, "WhiskersPilot", km=v[a:b].sum() * DT / 1000)
    if b < s.n and known[b]:
      w = slice(max(b - 5, 0), b + 3)
      why = "brake" if s.on("brake")[w].any() else "gas" if s.on("gas")[w].any() else "steering" if s.on("steer_pressed")[w].any() else "other"
      add("disengaged", b, b + 1, v[b], "driver" if why != "other" else "", by=why, mph=v[b] * MPH)
  for a, b in runs(s.on("steer_pressed") & lat_on, 0.3, 2):
    add("override_steer", a, b, best(np.max, s.torque_peak[a:b]) / 100, "driver", mph=v[a] * MPH)
  for a, b in runs(s.on("gas") & s.on("enabled"), 0.3, 2):
    add("override_gas", a, b, (b - a) * DT, "driver", mph=v[a] * MPH, set_mph=s.set_speed[a] * MPH)

  # *** coming to a stop. A slow point is below 2.5 m/s, after having been above 7 ***
  last = 0
  for a, b in runs(known & (v < 2.5), 0.2, 1.5):
    before = v[max(a - 300, last) : a]
    last = b
    if not len(before) or before.max() < 7:
      continue
    start = a - int(np.argmax(before[::-1] > 0.95 * before.max())) - 1
    slowest = v[a:b].min()
    way = np.cumsum(v[start : a + 1][::-1])[::-1] * DT
    pace = s.a[start : a + 1]
    braking = np.flatnonzero(pace < -0.6)
    lead = s.on("lead")[max(a - 20, 0) : a + 20].mean() > 0.5
    brake_at = np.flatnonzero(s.on("brake")[start : a + 1])
    add(
      "stop" if slowest < 0.3 else "rolling_stop",
      start,
      b,
      -best(np.min, s.a_min[start:b]),
      driver(start, a + 1, long_on & ~s.on("gas")),
      from_mph=before.max() * MPH,
      slowest_mph=slowest * MPH,
      hardest=-best(np.min, s.a_min[start:b]),
      braking_from_m=way[braking[0]] if len(braking) else None,
      behind_car=bool(lead),
      gap_m=best(np.min, s.lead_d[a:b]) if lead else None,
      driver_braked=bool(len(brake_at)),
      driver_braked_from_m=way[brake_at[0]] if len(brake_at) else None,
      stood_s=float((v[a:b] < 0.3).sum() * DT),
      planned_stop=bool(s.on("plan_stop")[start:b].any()),
    )

  # *** the car ahead ***
  gap = np.where((s.lead_d > 0) & (v > 5), s.lead_d / np.maximum(v, 1), np.nan)
  for a, b in runs(np.nan_to_num(gap, nan=9) < 1.0, 1.0, 1):
    add(
      "close_following",
      a,
      b,
      1 / max(best(np.min, gap[a:b]), 0.1),
      driver(a, b, long_on),
      gap_s=best(np.min, gap[a:b]),
      gap_m=best(np.min, s.lead_d[a:b]),
      mph=v[a:b].mean() * MPH,
    )
  closing = np.where(s.lead_vrel < -1, s.lead_d / np.maximum(-s.lead_vrel, 0.1), np.nan)
  for a, b in runs((np.nan_to_num(closing, nan=99) < 3.5) & (v > 3), 0.3, 2):
    add(
      "closing_fast",
      a,
      b,
      1 / max(best(np.min, closing[a:b]), 0.1),
      driver(a, b, long_on),
      ttc_s=best(np.min, closing[a:b]),
      closing_mph=-best(np.min, s.lead_vrel[a:b]) * MPH,
    )

  # *** sideways ***
  curvature = s.curvature
  sideways = np.abs(curvature) * v**2
  for a, b in runs((np.nan_to_num(sideways) > 1.5) & (v > 4), 0.8, 1):
    peak = a + int(np.nanargmax(sideways[a:b]))
    right = curvature[peak] > 0
    inner = (s.line_r if right else -s.line_l)[a:b]
    clear = (s.line_r_p if right else s.line_l_p)[a:b] > 0.6
    margin = best(np.min, inner[clear] - HALF_WIDTH) if clear.any() else np.nan
    add(
      "curve",
      a,
      b,
      sideways[peak],
      driver(a, b, lat_on),
      side="right" if right else "left",
      lat_accel=sideways[peak],
      radius_m=1 / max(abs(curvature[peak]), 1e-4),
      entry_mph=v[a] * MPH,
      mph=v[peak] * MPH,
      inside_margin_m=margin,
      turn_deg=float(np.degrees(np.nansum(np.abs(curvature[a:b]) * v[a:b]) * DT)),
      saturated=bool(s.on("saturated")[a:b].any()),
      speed_by=driver(a, b, long_on),
    )
  free = ~(s.on("blinker_l") | s.on("blinker_r") | (np.nan_to_num(s.lane_change) > 0)) & (v > 6)
  for side, line, p in (("left", -s.line_l, s.line_l_p), ("right", s.line_r, s.line_r_p)):
    over = HALF_WIDTH - line
    for a, b in runs(free & (np.nan_to_num(p) > 0.6) & (np.nan_to_num(over, nan=-9) > 0), 0.3, 1):
      add(
        "over_line",
        a,
        b,
        best(np.max, over[a:b]),
        driver(a, b, lat_on),
        side=side,
        over_m=best(np.max, over[a:b]),
        lat_accel=best(np.max, sideways[a:b]),
        mph=v[a:b].mean() * MPH,
      )

  # *** speed ***
  under = np.nan_to_num(s.set_speed - s.v, nan=0)
  clear_road = long_on & (np.nan_to_num(s.lead) < 0.5) & (np.nan_to_num(sideways) < 0.8) & ~s.on("plan_stop") & (v > 8)
  for a, b in runs(clear_road & (under > 1.8), 8, 2):
    add("under_speed", a, b, under[a:b].mean() * MPH, "WhiskersPilot", mph_under=under[a:b].mean() * MPH, set_mph=float(np.nanmedian(s.set_speed[a:b]) * MPH))
  over_limit = np.nan_to_num(s.v - s.limit, nan=0)
  for a, b in runs(over_limit > 4.5, 5, 2):
    add("over_limit", a, b, over_limit[a:b].max() * MPH, driver(a, b, long_on), mph_over=over_limit[a:b].max() * MPH)
  for a, b in runs(np.nan_to_num(s.a_min) < -3, 0.2, 1):
    add(
      "hard_brake",
      a,
      b,
      -best(np.min, s.a_min[a:b]),
      "driver" if s.on("brake")[a:b].any() else driver(a, b, long_on),
      hardest=-best(np.min, s.a_min[a:b]),
      mph=v[a] * MPH,
    )
  for a, b in runs((np.nan_to_num(s.shake) > 6) & (v > 1), 0, 2):
    add("jolt", a, b, best(np.max, s.shake[a:b]), "", accel=best(np.max, s.shake[a:b]))

  # *** warnings and the car's own systems ***
  for name, kind in (
    ("plan_fcw", "warning_collision"),
    ("stock_aeb", "car_aeb"),
    ("stock_fcw", "car_collision_warning"),
    ("esp", "esp_active"),
    ("steer_fault", "steer_fault"),
    ("can_bad", "can_error"),
    ("aeb_braking", "car_aeb"),
  ):
    for a, b in runs(s.on(name), 0, 1):
      if kind in ("can_error", "steer_fault") and v[a] < 0.3:  # the car wakes up and goes to sleep with these
        continue
      add(kind, a, b, 5 if "aeb" in kind else 2, "", mph=v[a] * MPH)
  for a, b in runs((np.nan_to_num(s.lane_change) > 1.5), 0.5, 1):
    add("lane_change", a, b, 0, driver(a, b, lat_on), side="left" if np.nan_to_num(s.lane_change_side[a]) == 1 else "right")

  # *** the device ***
  for a, b in runs(~known, 0.5):
    if a == 0:  # the car's messages start a little after the device's
      continue
    add("recording_gap", a, b, (b - a) * DT, "", seconds=(b - a) * DT)
  for a, b in runs(np.nan_to_num(s.m_drop) > 5, 0, 5):
    add("model_late", a, b, best(np.max, s.m_drop[a:b]), "", dropped_percent=best(np.max, s.m_drop[a:b]))
  for a, b in runs(np.nan_to_num(s.thermal) > 0.5, 1, 10):
    add("hot", a, b, best(np.max, s.temp[a:b]) / 10, "", temp=best(np.max, s.temp[a:b]))
  first, previous = int(s.slot[0]), {}
  for slot, what, value in changes:
    at = min(max(slot - first, 0), s.n - 1)
    if what.startswith("set."):
      if what in previous and previous[what] != value and at > 100:  # until the car is recognized, what is set isn't known
        add("setting_changed", at, at + 1, 0, "driver", name=what[4:], before=previous[what], after=value)
      previous[what] = value
    elif (what in TEXT and value and previous.get(what) != value) or what in ("mark", "bookmark", "restarted", "button"):
      add(
        {"model": "driving_model", "not_running": "process_down", "alert": "alert"}.get(what, what),
        at,
        at + 1,
        3 if what in ("bookmark", "mark") else 1,
        "",
        text=str(value),
      )
    if what in TEXT and (value or what != "alert"):  # an alert that flickers is one alert
      previous[what] = value
  return sorted(found, key=lambda e: e["a"])


def of_minute(s: Signals, a: int, b: int) -> dict:
  v = np.nan_to_num(s.v[a:b])
  long_on, lat_on = s.on("long_on")[a:b], s.on("lat_on")[a:b]
  sideways = np.abs(s.curvature[a:b]) * v**2
  gap = np.where((s.lead_d[a:b] > 0) & (v > 5), s.lead_d[a:b] / np.maximum(v, 1), np.nan)
  clear = (s.line_l_p[a:b] > 0.6) & (s.line_r_p[a:b] > 0.6)
  middle = (s.line_l[a:b] + s.line_r[a:b])[clear] / 2  # where the lane's middle is, seen from the car
  return {
    k: num(x)
    for k, x in {
      "km": v.sum() * DT / 1000,
      "mean_mph": v.mean() * MPH,
      "top_mph": v.max() * MPH if len(v) else np.nan,
      "standing_s": float((v < 0.3).sum() * DT),
      "long_s": float(long_on.sum() * DT),
      "lat_s": float(lat_on.sum() * DT),
      "hardest_brake": -best(np.min, s.a_min[a:b]),
      "lat_accel": best(np.max, sideways),
      "gap_s": best(np.median, gap),
      "gap_min_s": best(np.min, gap),
      "lane_offset_m": -best(np.mean, middle),
      "lane_wander_m": best(np.std, middle),
      "under_mph": best(np.mean, (s.set_speed[a:b] - s.v[a:b])[long_on]) * MPH,
      "volts": best(np.min, s.volts[a:b]),
      "temp": best(np.max, s.temp[a:b]),
      "memory": best(np.max, s.memory[a:b]),
      "model_ms": best(np.median, s.m_ms[a:b]),
      "cabin_db": best(np.median, s.cabin_db[a:b]),
      "outside_c": best(np.median, s.outside_temp[a:b]),
      "net": best(np.max, s.net[a:b]),
    }.items()
    if num(x) is not None
  }


def of_drive(folder: Path) -> tuple[dict, list[dict], list[dict], dict[str, str]] | None:
  """(the drive, its minutes, its events, its settings), as rows for the store."""
  arrays, abouts = load(folder)
  if not arrays:
    return None
  s = Signals(arrays)
  changes = []
  for about in abouts:
    changes += [[about["first"] // 100_000_000, f"set.{k}", v] for k, v in about["modes"].items()] + about["context"]
  events = detect(s, sorted(changes, key=lambda c: c[0]))
  first = int(s.slot[0])
  starts = [(about["first"] // 100_000_000 - first, about["minute"]) for about in abouts]
  clock = s.gps_time - np.arange(s.n) * DT
  started = float(np.nanmedian(clock)) if np.isfinite(clock).any() else None
  rows = []
  fixes = np.flatnonzero(np.isfinite(s.gps_lat) & np.isfinite(s.gps_lon))
  for event in events:
    at, minute = max((x for x in starts if x[0] <= event["a"]), default=starts[0])
    near = fixes[np.abs(fixes - event["a"]).argmin()] if len(fixes) else None
    here = near is not None and abs(near - event["a"]) < 20
    rows.append(
      {
        "minute": minute,
        "second": round((event["a"] - at) * DT, 1),
        "t": round(event["a"] * DT, 1),
        "length": round((event["b"] - event["a"]) * DT, 1),
        "kind": event["kind"],
        "severity": event["severity"],
        "who": event["who"],
        "facts": json.dumps(event["facts"]),
        "lat": float(s.gps_lat[near]) if here else None,
        "lon": float(s.gps_lon[near]) if here else None,
      }
    )
  minutes = []
  for i, (about, (at, minute)) in enumerate(zip(abouts, starts, strict=True)):
    end = starts[i + 1][0] if i + 1 < len(starts) else s.n
    minutes.append({"minute": minute, "log": about["log"], "whole": about["whole"], "facts": json.dumps(of_minute(s, at, min(end, at + 620)))})
  v = np.nan_to_num(s.v)
  logged = Counter()
  for about in abouts:
    logged.update(about["logged"])
  info = {k: x for about in abouts for k, x in about["info"].items()}
  settings = {k: str(x) for about in abouts[:1] for k, x in (about["settings"] | about["modes"]).items()}
  numbers = sorted(x[1] for x in starts)
  drive = {
    "started": started,
    "minutes": len(abouts),
    "km": num(v.sum() * DT / 1000),
    "engaged_km": num((v * s.on("enabled")).sum() * DT / 1000),
    "log": "full" if all(a["log"] == "full" for a in abouts) else "short" if all(a["log"] == "short" for a in abouts) else "mixed",
    "version": info.get("commit", "")[:9],
    "branch": info.get("branch", ""),
    "op_long": info.get("op_long"),
    "detectors": DETECTORS,
    "facts": json.dumps(
      {
        "events": Counter(e["kind"] for e in events),
        "logged": dict(logged.most_common(20)),
        "missing_minutes": sorted(set(range(numbers[-1] + 1)) - set(numbers)),
        "car": info.get("car"),
      }
    ),
  }
  return drive, minutes, rows, settings


def update(db, signals: Path, everything: bool = False) -> int:
  """Drives whose signals or detectors changed."""
  count = 0
  for folder in sorted(p for p in signals.iterdir() if p.is_dir()) if signals.is_dir() else []:
    source = f"{sum(1 for _ in folder.glob('*.npz'))} {max((p.stat().st_mtime_ns for p in folder.glob('*.npz')), default=0)}"
    old = db.execute("select detectors, source from drives where drive=?", (folder.name,)).fetchone()
    if old and not everything and (old["detectors"], old["source"]) == (DETECTORS, source):
      continue
    if (made := of_drive(folder)) is None:
      continue
    drive, minutes, events, settings = made
    with db:
      for table in ("drives", "minutes", "events", "settings"):
        db.execute(f"delete from {table} where drive=?", (folder.name,))
      insert(db, "drives", [drive | {"drive": folder.name, "source": source}])
      insert(db, "minutes", [row | {"drive": folder.name} for row in minutes])
      insert(db, "events", [row | {"drive": folder.name} for row in events])
      insert(db, "settings", [{"drive": folder.name, "name": k, "value": x} for k, x in settings.items()])
    count += 1
  return count


def insert(db, table: str, rows: list[dict]) -> None:
  if rows:
    names = list(rows[0])
    db.executemany(f"insert into {table}({','.join(names)}) values({','.join('?' * len(names))})", [tuple(r[n] for n in names) for r in rows])
