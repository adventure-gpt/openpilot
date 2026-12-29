"""Learns the drives that come back: places, the ways between them, and when. From the GPS in the signals of every drive, destination or not.

It gets better with each drive and never has to be told anything. Learning is adding trips and grouping all of them again, so the order in which drives
arrive doesn't matter, reading one twice changes nothing, and what was learned stays when recordings are deleted.

It learns drives, not people. The car can't know who is driving, and this doesn't guess: a drive is somebody's because somebody labeled it. Unlabeled drives
count for everyone together and for nobody by name.

Everything stays in drives.db on this computer. Coordinates are printed only when asked for. for_device() gives the 3X's own usual_routes.py its file.
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import datetime
from pathlib import Path

import json
import numpy as np

from openpilot.tools.whiskers.pipeline import facts

SPACING = 100.0  # m between the points that are kept
MIN_KM = 0.5
STOPOVER = 300.0  # s standing: what comes after is another trip
SAME_PLACE = 250.0  # m
NEAR_WAY = 150.0  # m within which two ways are the same
SIMILAR = 0.85  # of their points
COMMON = 3  # trips, on at least two days, before a drive is called common
HOUR_SPREAD = 1.0  # h: how near in time of day two trips are alike
HALF_LIFE = 60.0  # days after which a trip counts half for what comes next
UNKNOWN = 1.0  # weight of "somewhere else": one trip proves little


def meters(points: np.ndarray, origin) -> np.ndarray:
  """(latitude, longitude) rows as east, north."""
  points = np.asarray(points, dtype=np.float64).reshape(-1, 2)
  return np.stack([(points[:, 1] - origin[1]) * 111_320 * math.cos(math.radians(origin[0])), (points[:, 0] - origin[0]) * 110_950], axis=1)


def apart(a, b) -> float:
  return float(np.hypot(*meters([a], b)[0]))


def off(points: np.ndarray, way: np.ndarray) -> np.ndarray:
  """Meters from each point to a way."""
  spots, line = meters(points, way[0]), meters(way, way[0])
  start, step = line[:-1], np.diff(line, axis=0)
  length = np.maximum((step**2).sum(axis=1), 1e-9)
  t = np.clip(((spots[:, None] - start) * step).sum(axis=2) / length, 0, 1)
  return np.hypot(*np.moveaxis(start + t[..., None] * step - spots[:, None], 2, 0)).min(axis=1)


def same_way(a, b) -> bool:
  a, b = np.asarray(a), np.asarray(b)
  return bool((off(a, b) < NEAR_WAY).mean() >= SIMILAR and (off(b, a) < NEAR_WAY).mean() >= SIMILAR)


# *** trips ***


def thin(track: np.ndarray, spacing: float = SPACING) -> list[list[float]]:
  kept = [track[0]]
  for p in track[1:]:
    if apart(p, kept[-1]) >= spacing:
      kept.append(p)
  if len(kept) > 1 and apart(kept[-1], track[-1]) < spacing / 2:
    kept[-1] = track[-1]
  else:
    kept.append(track[-1])
  return [[round(float(x), 5) for x in p] for p in kept]


def trips_of(drive: str, arrays: dict[str, np.ndarray]) -> list[dict]:
  """The trips in a drive: split where the car stood for five minutes."""
  s = facts.Signals(arrays)
  v = np.nan_to_num(s.v)
  driven = np.cumsum(v) * facts.DT
  clock = s.gps_time - np.arange(s.n) * facts.DT
  if not np.isfinite(clock).any():
    return []
  began = float(np.nanmedian(clock))
  # a recording gap isn't standing: nobody knows what the car did in it
  parked = [(a, b) for a, b in facts.runs(np.isfinite(s.v) & (v < 0.3), STOPOVER, 5)]
  edges = [0, *(x for pair in parked for x in pair), s.n]
  found = []
  for a, b in zip(edges[::2], edges[1::2], strict=True):
    moving = np.flatnonzero(v[a:b] > 1) + a
    if not len(moving) or driven[moving[-1]] - driven[moving[0]] < MIN_KM * 1000:
      continue
    a, b = int(moving[0]), int(moving[-1]) + 1
    fixes = np.flatnonzero(np.isfinite(s.gps_lat[a:b]) & np.isfinite(s.gps_lon[a:b])) + a
    if len(fixes) < 10:
      continue
    fixes = fixes[np.concatenate(([0], np.flatnonzero(np.diff(s.gps_lat[fixes]) != 0) + 1))]  # one for each new position
    track = np.stack([s.gps_lat[fixes], s.gps_lon[fixes]], axis=1)
    # still moving where the recording begins or ends: the rest of the drive is missing, or isn't here yet
    known = np.flatnonzero(np.isfinite(s.v))
    cut = (a <= known[0] + 10 and v[a] > 3) or (b >= known[-1] - 10 and v[b - 1] > 3)
    late, early = driven[fixes[0]] - driven[a], driven[b - 1] - driven[fixes[-1]]
    found.append(
      {
        "id": f"{drive}/{a}",
        "drive": drive,
        "start": began + a * facts.DT,
        "stop": began + b * facts.DT,
        "km": round((driven[b - 1] - driven[a]) / 1000, 2),
        "line": json.dumps(thin(track)),
        "partial": int(late > SAME_PLACE or early > SAME_PLACE or cut),
      }
    )
  return found


def learn(db, signals: Path, everything: bool = False) -> int:
  """Adds the trips of drives that are new or have grown. Those of drives whose signals are gone stay."""
  known = {r["drive"]: r["source"] for r in db.execute("select drive, max(source) source from trips group by drive")}
  count = 0
  for folder in sorted(p for p in signals.iterdir() if p.is_dir()) if signals.is_dir() else []:
    row = db.execute("select source from drives where drive=?", (folder.name,)).fetchone()
    source = row["source"] if row else ""
    if not everything and known.get(folder.name) == source:
      continue
    arrays, _ = facts.load(folder)
    new = trips_of(folder.name, arrays) if arrays else []
    if not new:
      continue
    with db:
      db.execute("delete from trips where drive=?", (folder.name,))
      facts.insert(db, "trips", [t | {"source": source} for t in new])
    count += len(new)
  return count


# *** what comes back ***


def center(points: list) -> list[float]:
  return [float(x) for x in np.median(np.array(points), axis=0)]


def understand(trips: list[dict], names: dict[str, tuple[float, float]] | None = None) -> dict:
  """Places and ways from all trips. Each trip needs start, stop, km, line; driver if it is known."""
  trips = sorted(trips, key=lambda t: t["start"])
  places: list[dict] = []

  def place(point) -> int:
    near = min(range(len(places)), key=lambda i: apart(point, places[i]["at"]), default=None)
    if near is None or apart(point, places[near]["at"]) > SAME_PLACE:
      places.append({"at": list(point), "points": [], "arrived": 0, "left": 0})
      near = len(places) - 1
    places[near]["points"].append(point)
    places[near]["at"] = center(places[near]["points"])
    return near

  ways: list[dict] = []
  for t in trips:
    line = json.loads(t["line"]) if isinstance(t["line"], str) else t["line"]
    if t.get("partial") or len(line) < 3:  # its ends aren't where it began and ended
      continue
    a, b = place(line[0]), place(line[-1])
    places[a]["left"] += 1
    places[b]["arrived"] += 1
    way = next((w for w in ways if (w["from"], w["to"]) == (a, b) and same_way(w["line"], line)), None)
    if way is None:
      way = {"from": a, "to": b, "trips": []}
      ways.append(way)
    way["line"] = line  # the newest: roads change
    way["trips"].append(t)
  for i, p in enumerate(places):
    p["name"] = next((n for n, at in (names or {}).items() if apart(at, p["at"]) <= SAME_PLACE), f"place {i + 1}")
    p["visits"] = p["arrived"]
  for w in ways:
    w |= timing(w["trips"])
  ways.sort(key=lambda w: (-w["count"], w["trips"][0]["start"]))
  return {"places": places, "ways": ways}


def timing(trips: list[dict]) -> dict:
  local = [datetime.fromtimestamp(t["start"]) for t in trips]
  hours = np.array([d.hour + d.minute / 60 for d in local])
  angle = np.angle(np.exp(2j * np.pi * hours / 24).mean())  # half past eleven and half past midnight average to midnight
  usual = float(angle / (2 * np.pi) * 24 % 24)
  spread = float(np.abs((hours - usual + 12) % 24 - 12).mean())
  days = {d.date() for d in local}
  return {
    "count": len(trips),
    "days": len(days),
    "usual_hour": usual,
    "hour_spread": spread,
    "weekdays": dict(Counter(d.strftime("%a") for d in local)),
    "minutes": float(np.median([(t["stop"] - t["start"]) / 60 for t in trips])),
    "km": float(np.median([t["km"] for t in trips])),
    "drivers": dict(Counter(t.get("driver") or "not labeled" for t in trips)),
    "state": "common" if len(trips) >= COMMON and len(days) >= 2 else "seen again" if len(trips) > 1 else "seen once",
  }


def likely_next(known: dict, at: tuple[float, float], when: datetime) -> list[tuple[int, float]]:
  """(place, probability) for a trip that begins here and now. What is missing to 1 is somewhere it hasn't learned."""
  weights: Counter[int] = Counter()
  for w in known["ways"]:
    if apart(at, known["places"][w["from"]]["at"]) > SAME_PLACE:
      continue
    for t in w["trips"]:
      then = datetime.fromtimestamp(t["start"])
      age = (when - then).total_seconds() / 86400
      if age < 0:
        continue
      hours = abs((when.hour + when.minute / 60 - then.hour - then.minute / 60 + 12) % 24 - 12)
      alike = 1.0 if when.weekday() == then.weekday() else 0.6 if (when.weekday() < 5) == (then.weekday() < 5) else 0.25
      weights[w["to"]] += 0.5 ** (age / HALF_LIFE) * alike * (0.1 + 0.9 * math.exp(-0.5 * (hours / HOUR_SPREAD) ** 2))
  total = sum(weights.values()) + UNKNOWN
  return [(place, weight / total) for place, weight in weights.most_common()]


def private(db) -> set[str]:
  """Drivers whose drives are only shown when somebody asks for them by name, and never leave this computer."""
  return {r[0] for r in db.execute("select driver from private")}


def from_store(db, driver: str | None = None) -> dict:
  """Everybody's ways but those of private drivers, or one driver's."""
  rows = [dict(r) for r in db.execute("select t.*, l.driver from trips t left join labels l on l.drive=t.drive")]
  names = {r["name"]: (r["lat"], r["lon"]) for r in db.execute("select * from names")}
  known = understand(rows, names)
  hidden = private(db)
  if driver is None and not hidden:
    return known
  wanted = driver.strip().lower() if driver is not None else None
  ways = []  # the places keep their numbers
  for w in known["ways"]:
    if trips := [t for t in w["trips"] if (t["driver"] == wanted if wanted is not None else t["driver"] not in hidden)]:
      line = json.loads(trips[-1]["line"]) if isinstance(trips[-1]["line"], str) else trips[-1]["line"]
      ways.append(w | {"trips": trips, "line": line} | timing(trips))
  known["ways"] = sorted(ways, key=lambda w: -w["count"])
  return known


def lines(known: dict, places: bool = False) -> list[str]:
  """For people. No coordinates unless asked for."""
  out = [f"{len(known['places'])} places, {len(known['ways'])} ways"]
  for w in known["ways"]:
    a, b = known["places"][w["from"]], known["places"][w["to"]]
    hour = f"{int(w['usual_hour']):02d}:{int(w['usual_hour'] % 1 * 60):02d}"
    who = ", ".join(f"{k} {n}" for k, n in w["drivers"].items())
    out.append(
      f"{w['state']}: {a['name']} to {b['name']}, {w['count']}x on {w['days']} days, {w['km']:.1f} km, {w['minutes']:.0f} min, around {hour} "
      + f"({' '.join(f'{d} {n}' for d, n in w['weekdays'].items())}; {who})"
      + (f" [{a['at'][0]:.4f},{a['at'][1]:.4f} to {b['at'][0]:.4f},{b['at'][1]:.4f}]" if places else "")
    )
  return out


# *** the 3X ***


def for_device(known: dict) -> list[dict]:
  """routes.json as openpilot/selfdrive/navigation/usual_routes.py reads it. That needs three drives of a way before it uses it, as always."""
  pairs: dict[tuple[int, int], dict] = {}
  for w in known["ways"]:
    if w["km"] < 1.5:
      continue
    a, b = known["places"][w["from"]], known["places"][w["to"]]
    pair = pairs.setdefault((w["from"], w["to"]), {"from": [round(x, 3) for x in a["at"]], "to": [round(x, 3) for x in b["at"]], "ways": [], "last": 0.0})
    if not b["name"].startswith("place "):
      pair |= {"name": b["name"], "spot": [round(x, 5) for x in b["at"]]}
    last = max(t["start"] for t in w["trips"])
    pair["last"] = max(pair["last"], last)
    pair["ways"].append({"points": [[round(x, 4) for x in p] for p in thin(np.array(w["line"]), 200)], "count": w["count"], "last": last})
  for pair in pairs.values():
    pair["ways"] = sorted(pair["ways"], key=lambda x: (x["count"], x["last"]), reverse=True)[:3]
  return sorted(pairs.values(), key=lambda p: p["last"], reverse=True)[:30]


# *** how somebody drives ***


def style(db, driver: str) -> dict:
  """From drives labeled as theirs, and only where they controlled the speed. Nothing until there is enough to say."""
  drives = [r[0] for r in db.execute("select drive from labels where driver=?", (driver,))]
  marks = ",".join("?" * len(drives))
  out: dict = {"driver": driver, "drives": len(drives)}
  for name, kind, fact in (("braking at stops, m/s2", "stop", "hardest"), ("sideways in curves, m/s2", "curve", "lat_accel")):
    column = "json_extract(facts,'$.speed_by')" if kind == "curve" else "who"
    values = [
      r[0] for r in db.execute(f"select json_extract(facts,'$.{fact}') from events where kind=? and {column}='driver' and drive in ({marks})", (kind, *drives))
    ]
    values = [x for x in values if x is not None]
    out[name] = (
      round(float(np.median(values)), 2) if len(values) >= 8 and len(drives) >= 3 else f"not enough yet ({len(values)} of 8, {len(drives)} drives of 3)"
    )
  return out
