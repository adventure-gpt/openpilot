"""What to work on next, from the real drives, and whether a change helped.

backlog: what WhiskersPilot itself did badly, ranked by how often and how badly, with the moments to look at. A detector can be wrong: look first.
compare: how often something happens with a setting one way and the other, for each engaged kilometer. A setting can change in the middle of a drive.
Roads, weather and drivers differ between the two, so this is a hint for what to test, not proof.
"""

from __future__ import annotations

import json
from math import comb

COUNTS = {  # kind: (weight, what it means, whose doing counts)
  "closing_fast": (8, "Closed in fast on the car ahead", ("WhiskersPilot", "both")),
  "close_following": (4, "Followed closer than a second", ("WhiskersPilot", "both")),
  "rolling_stop": (6, "Rolled through instead of stopping", ("WhiskersPilot", "both")),
  "over_line": (4, "Crossed a clear line", ("WhiskersPilot", "both")),
  "hard_brake": (5, "Braked hard", ("WhiskersPilot", "both")),
  "curve": (2, "Took a curve at more than 2.5 m/s2 sideways", ("WhiskersPilot", "both")),
  "under_speed": (1, "Drove well under the set speed on a clear road", ("WhiskersPilot",)),
  "override_steer": (1, "The driver had to steer", ("driver",)),
  "override_gas": (1, "The driver had to press the gas", ("driver",)),
  "model_late": (5, "The driving model came late", ("",)),
  "process_down": (8, "A process wasn't running", ("",)),
  "can_error": (3, "The car's messages failed", ("",)),
  "recording_gap": (3, "The recording has a hole", ("",)),
}
LEAST = {"curve": 2.5}
SPOT_KINDS = ("over_line", "curve", "rolling_stop", "hard_brake", "jolt", "closing_fast", "override_steer", "disengaged", "steer_fault")


def backlog(db, top: int = 10) -> list[dict]:
  engaged = db.execute("select sum(engaged_km) from drives").fetchone()[0] or 0
  found = []
  for kind, (weight, words, whose) in COUNTS.items():
    marks = ",".join("?" * len(whose))
    rows = [
      dict(r)
      for r in db.execute(f"select * from events where kind=? and severity>=? and who in ({marks}) order by severity desc", (kind, LEAST.get(kind, 0), *whose))
    ]
    if rows:
      found.append(
        {
          "kind": kind,
          "what": words,
          "times": len(rows),
          "drives": len({r["drive"] for r in rows}),
          "per_100_km": round(len(rows) / max(engaged, 1) * 100, 1),
          "score": round(weight * len(rows) ** 0.5 * (1 + 0.5 * (len({r["drive"] for r in rows}) - 1)), 1),
          "look_at": [f"{r['drive'][:8]} {r['minute']}:{int(r['second']):02d}" for r in rows[:3]],
        }
      )
  return sorted(found, key=lambda x: -x["score"])[:top]


def spots(db, near: float = 60.0) -> list[dict]:
  """The same thing at the same place on more than one drive, whoever was steering: the road or the software, not chance. The best replays to test with."""
  from openpilot.tools.whiskers.pipeline import habits

  found: list[dict] = []
  marks = ",".join("?" * len(SPOT_KINDS))
  sql = f"select * from events where lat is not null and kind in ({marks}) order by drive, t"
  for r in db.execute(sql, SPOT_KINDS):
    if r["severity"] < LEAST.get(r["kind"], 0):
      continue
    side = json.loads(r["facts"]).get("side", "")
    at = (r["lat"], r["lon"])
    spot = next((x for x in found if (x["kind"], x["side"]) == (r["kind"], side) and habits.apart(at, x["at"]) < near), None)
    if spot is None:
      spot = {"kind": r["kind"], "side": side, "at": at, "events": []}
      found.append(spot)
    spot["events"].append(r)
  out = []
  for x in found:
    drives = {r["drive"] for r in x["events"]}
    if len(drives) > 1:
      out.append(
        {
          "kind": x["kind"],
          "side": x["side"],
          "drives": len(drives),
          "times": len(x["events"]),
          "worst": max(r["severity"] for r in x["events"]),
          "who": sorted({r["who"] for r in x["events"]}),
          "look_at": [f"{r['drive'][:8]} {r['minute']}:{int(r['second']):02d}" for r in x["events"][:6]],
        }
      )
  return sorted(out, key=lambda x: (-x["drives"], -x["times"]))


def chance(a: int, b: int, km_a: float, km_b: float) -> float:
  """How likely a split at least this uneven is if the setting does nothing: exact, for two counts over two distances."""
  n, p = a + b, km_a / (km_a + km_b)
  odds = [comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)]
  return min(1.0, sum(x for x in odds if x <= odds[a] * (1 + 1e-9)))


def compare(db, setting: str, kind: str, least: float = 0.0) -> list[dict]:
  """One row for each value of the setting."""
  now = {r["drive"]: r["value"] for r in db.execute("select drive, value from settings where name=?", (setting,))}
  changes: dict[str, list[tuple[float, str]]] = {}
  for r in db.execute("select drive, minute, second, facts from events where kind='setting_changed' order by t"):
    fact = json.loads(r["facts"])
    if fact["name"] == setting:
      changes.setdefault(r["drive"], []).append((r["minute"] * 60 + r["second"], str(fact["after"])))

  def value(drive: str, second: float) -> str | None:
    before = [v for at, v in changes.get(drive, []) if at <= second]
    return before[-1] if before else now.get(drive)

  km: dict[str, float] = {}
  times: dict[str, int] = {}
  for r in db.execute("select drive, minute, facts from minutes"):
    fact = json.loads(r["facts"])
    if (v := value(r["drive"], r["minute"] * 60 + 30)) is not None:
      km[v] = km.get(v, 0) + (fact.get("km") or 0) * max(fact.get("lat_s", 0), fact.get("long_s", 0)) / 60
  whose = COUNTS.get(kind, (0, "", ("WhiskersPilot", "both", "")))[2]
  marks = ",".join("?" * len(whose))
  for r in db.execute(f"select drive, minute, second from events where kind=? and severity>=? and who in ({marks})", (kind, least, *whose)):
    if (v := value(r["drive"], r["minute"] * 60 + r["second"])) is not None:
      times[v] = times.get(v, 0) + 1
  rows = [
    {"setting": setting, "value": v, "km": round(d, 1), "times": times.get(v, 0), "per_100_km": round(times.get(v, 0) / d * 100, 1)}
    for v, d in sorted(km.items())
    if d > 0.5
  ]
  if len(rows) == 2:
    odds = chance(rows[0]["times"], rows[1]["times"], rows[0]["km"], rows[1]["km"])
    for row in rows:
      row["chance_of_nothing"] = round(odds, 3)
  return rows
