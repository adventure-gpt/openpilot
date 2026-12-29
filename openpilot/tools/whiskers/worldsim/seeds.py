"""Scenarios from what happened on the real drives, so that a bad moment becomes a test that later versions have to pass.

The pipeline's list of events (drives.db) says when. Two kinds come out:
  replay   the same place and moment again, driven by today's software. Other cars in the video do what they did. For lanes, curves, stops at signs
  rebuilt  the car ahead with the distance and speeds it had, on a generated road. It is a thing of its own there, so braking earlier or later counts. For
           everything about following and closing in

Neither writes a place or a picture into the file, but it names your drives: it stays on your computer.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.worldsim.judge import FRONT
from openpilot.tools.whiskers.worldsim.recorded import FPS, Recording, drives_in
from openpilot.tools.whiskers.worldsim.scenario import MPH, Scenario, make

REPLAYED = {"over_line": 0.0, "override_steer": 1.5, "lane_change": 0.0, "rolling_stop": 0.0, "stop": 0.0, "hard_brake": 0.0, "curve": 2.0}  # least severity
REBUILT = ("closing_fast", "hard_brake", "stop", "rolling_stop")
EXPECTED = {"lane_change": ["changes-lane"], "stop": ["stops-as-recorded"], "rolling_stop": ["stops-as-recorded"]}
BEFORE, AFTER = 6.0, 8.0
EARLIEST = 7.0  # s into a drive


def events(db: Path, kinds: list[str]) -> list[dict]:
  known = sorted(set(REPLAYED) | set(REBUILT))
  wanted = [k.strip().replace(" ", "_") for k in kinds] or known
  if unknown := set(wanted) - set(known):
    raise ValueError(f"no kind of event called {', '.join(sorted(unknown))}. There are {', '.join(known)}")
  # read only: the pipeline may be writing
  connection = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
  try:
    rows = connection.execute(f"SELECT drive, minute, second, length, kind, severity, facts FROM events WHERE kind IN ({','.join('?' * len(wanted))}) "
                              + "ORDER BY severity DESC", wanted).fetchall()
  finally:
    connection.close()
  return [dict(zip(("drive", "minute", "second", "length", "kind", "severity", "facts"), r, strict=True)) for r in rows]


def driver_steered(rec: Recording, first: int, last: int) -> bool:
  r = rec.rows
  return bool(((r["steer_pressed"][first:last] > 0) | (r["lat_on"][first:last] == 0)).mean() > 0.05)


def replay(e: dict, available: dict[str, list[int]], rec: Recording | None = None) -> Scenario | None:
  at = e["minute"] * 60 + e["second"] - BEFORE
  if e["kind"] not in REPLAYED or (e["severity"] or 0) < REPLAYED[e["kind"]] or at < EARLIEST or int(at // 60) not in available.get(e["drive"], []):
    return None
  things = []
  if e["kind"] == "lane_change":  # the driver's part of it
    side = json.loads(e["facts"] or "{}").get("side", "left")
    things = [f"signal {side}@{BEFORE - 1:g} nudge={BEFORE:g} for=6"]
  length, wheel = min(e["length"] or 0, 20), "model"
  if e["kind"] in ("stop", "rolling_stop") and rec is not None:
    # whoever steered: how it stops is the question, and a driver who turned off there must not end the run
    start = rec.index_at(int(at // 60), at % 60)
    wheel = "recorded" if driver_steered(rec, start, start + round((BEFORE + length + AFTER) * FPS)) else "model"
  return make(name=f"{e['kind'].replace('_', ' ')} {e['drive'][:8]} {e['minute']}:{e['second']:04.1f}", drive=e["drive"][:8], at=at, wheel=wheel,
              seconds=round(BEFORE + length + AFTER), things=things, expect=EXPECTED.get(e["kind"], []))


def rebuilt(e: dict, rec: Recording) -> Scenario | None:
  """The car ahead as the driving model saw it, every second."""
  if e["kind"] not in REBUILT:
    return None
  start = rec.index_at(e["minute"], e["second"]) - round(BEFORE * FPS)
  if start < 0:
    return None
  r = rec.rows
  end = min(start + round((BEFORE + min(e["length"] or 0, 15) + 4) * FPS), len(rec))
  sure = r["lead_p"][start:end] > 0.5
  if len(sure) < 60 or not sure[:20].any() or sure.mean() < 0.6:
    return None  # nothing to follow, or it came from elsewhere
  first = start + int(np.flatnonzero(sure)[0])
  index = np.arange(start, end)
  speed = np.maximum(np.interp(index, index[sure], r["lead_v"][start:end][sure]), 0.0)
  speed = np.convolve(np.pad(speed, 10, mode="edge"), np.ones(21) / 21, "valid")
  gap = float(r["lead_x"][first]) - FRONT + float(rec.s[first] - rec.s[start]) - float(speed[:first - start].sum()) / FPS
  v = float(rec.v[start])
  if gap < 3 or v < 3:
    return None
  points = [(k / FPS, 0.0 if speed[k] < 0.4 else float(speed[k])) for k in range(0, end - start, FPS)]
  profile = ",".join(f"{value:.1f}@{t:g}" for t, value in points)
  wanted = r["set_kph"][start] / 3.6
  return make(name=f"{e['kind'].replace('_', ' ')} rebuilt {e['drive'][:8]} {e['minute']}:{e['second']:04.1f}", speed=v, seconds=round((end - start) / FPS + 4),
              set_speed=float(wanted) if 5 < wanted < 45 else v, things=[f"car ahead={gap:.1f} speed={profile}"])


def text(s: Scenario) -> str:
  from openpilot.tools.whiskers.worldsim.runner import described
  out = ["[[scenario]]"]
  for key, value in described(s).items():
    if isinstance(value, float):
      value = round(value, 2)
    out.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
  return "\n".join(out)


def main(db: Path, data: Path, kinds: list[str], write: Path | None, cache: Path | None = None) -> int:
  if not Path(db).is_file():
    raise SystemExit(f"no list of events at {db}. The pipeline makes it")
  available, out, recordings = drives_in(data), [], {}
  if not available:
    raise SystemExit(f"no recordings with video in {data}. Say where they are with --data")
  known, missing = events(db, kinds), 0
  for e in known:
    if e["minute"] not in available.get(e["drive"], []):
      missing += 1
      continue
    minutes = [m for m in (e["minute"] - 1, e["minute"], e["minute"] + 1) if m in available[e["drive"]]]
    key = (e["drive"], *minutes)
    try:
      rec = recordings.get(key) or recordings.setdefault(key, Recording(data, e["drive"], minutes, cache))
      out += [s for s in (replay(e, available, rec), rebuilt(e, rec)) if s is not None]
    except (ValueError, OSError) as problem:
      print(f"skipped {e['kind']} {e['drive'][:8]} {e['minute']}:{e['second']:04.1f}: {problem}")
  for s in out:
    speed = f"{s.speed / MPH:.0f} mph" if s.speed else ""
    print(f"{s.name:52} {speed} {'; '.join(t.text() for t in s.things)[:90]}")
  if missing:
    print(f"{missing} of {len(known)} events left out: their minutes have no video in {data}")
  if not out:
    raise SystemExit("no scenarios. An empty suite would pass anything, so none is written")
  if write is not None:
    write.write_text("# Made by `worldsim events`. It names your drives: keep it private.\n\n" + "\n\n".join(text(s) for s in out) + "\n", encoding="utf-8")
    print(f"{len(out)} scenarios in {write}")
  return 0
