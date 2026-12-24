#!/usr/bin/env python3
"""Every take-over as a test: would this model and planner have slowed, stopped or steered in time?

  python -m openpilot.tools.whiskers.lab.takeover_suite $WHISKERS_LAB/cases
  python -m openpilot.tools.whiskers.lab.takeover_suite cases --model tuned.onnx --name tuned --compare cases/results/stock.json

A case is a folder cases/<id>/ with a 20 second rlog, the road video (qcamera.ts, or fcamera.hevc and ecamera.hevc) whose first frame is the
log's first, and case.json: {"kind": ..., "moment": seconds from the log's start at which the driver stepped in, "driver": what they did}.
The model sees the video, radard and the planner run on its output with openpilot in charge, and only what happens up to the moment counts:
after it the pictures show what the driver did. It shows what the model and planner intended, not how it would have ended.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from openpilot.selfdrive.modeld.helpers import MODELS_DIR
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.modelrun import Replay, Step, load_model

LOOK_BACK = 5.0  # seconds before the moment in which slowing counts
STEER_BACK = 2.0
SLOWING = -1.0  # m/s^2 the planner has to ask for
NOT_SLOWING = -0.5
STEER_ENOUGH = 0.3  # m/s^2 of lateral acceleration: a smaller change by the driver is no test of steering


@dataclass
class Result:
  id: str
  kind: str
  driver: str
  moment: float
  speed_mph: float
  verdict: str
  in_time: bool | None  # None if this case can't say
  lead_time: float | None = None  # seconds before the moment that the planner first asked to slow
  strongest: float = 0.0  # m/s^2
  planned_stop: bool = False
  steering: str = ""


def what_the_driver_did(case: dict, messages: list, moment: float) -> str:
  """What case.json says, else what the log shows in the second after the moment."""
  text = " ".join(str(case.get(k, "")) for k in ("driver", "did", "kind", "action")).lower()
  for word, does in (("brak", "brake"), ("steer", "steer"), ("gas", "gas"), ("accel", "gas")):
    if word in text:
      return does
  start = library.start_time(messages)
  near = [m.carState for m in messages if m.which() == "carState" and moment - 0.5 <= (m.logMonoTime - start) * 1e-9 <= moment + 1.0]
  for does, pressed in (("brake", "brakePressed"), ("steer", "steeringPressed"), ("gas", "gasPressed")):
    if any(getattr(c, pressed) for c in near):
      return does
  return "unknown"


def judge(case_id: str, kind: str, did: str, moment: float, steps: list[Step], after: list[tuple[float, float]]) -> Result:
  """after is (t, the car's curvature), for what the driver went on to do."""
  near = [s for s in steps if moment - LOOK_BACK <= s.t <= moment]
  if len(near) < 20:
    return Result(case_id, kind, did, moment, 0.0, "the moment is outside the recording", None)
  v = near[-1].v_ego
  result = Result(case_id, kind, did, moment, round(v * 2.23694, 1), "", None, strongest=round(min(s.a_target for s in near), 2),
                  planned_stop=any(s.should_stop or (s.plan_speeds is not None and s.v_ego > 1 and float(np.min(s.plan_speeds)) < 0.3) for s in near))
  first = next((s.t for s in near if s.a_target <= SLOWING), None)
  result.lead_time = None if first is None else round(moment - first, 1)
  if did == "brake":
    if v < 1.0:
      result.verdict = "already stopped"
    elif first is not None:
      result.in_time, result.verdict = True, f"would have {'stopped' if result.planned_stop else 'slowed'}, from {result.lead_time:.1f} s before you"
    else:
      result.in_time, result.verdict = False, "would not have slowed in time"
  elif did == "gas":
    result.in_time = result.strongest > NOT_SLOWING
    result.verdict = "would not have slowed" if result.in_time else "would have slowed where you pushed on"
  elif did == "steer":
    t, curvature = np.array([a[0] for a in after]), np.array([a[1] for a in after])
    before = float(np.interp(moment - STEER_BACK, t, curvature))
    change = (float(np.interp(moment + 1.0, t, curvature)) - before) * v ** 2
    asked = [(s.curvature - before) * v ** 2 for s in near if s.t >= moment - STEER_BACK]
    if abs(change) < STEER_ENOUGH or not asked:
      result.steering = result.verdict = "too small a correction to judge"
    else:
      share = max(a * np.sign(change) for a in asked) / abs(change)
      result.in_time = bool(share >= 0.5)
      result.steering = f"{max(share, 0.0) * 100:.0f}% of your correction"
      result.verdict = "would have steered" if result.in_time else "would not have steered enough"
  else:
    result.verdict = "what you did isn't known"
  return result


def cases(folder: Path) -> list[Path]:
  return sorted(p.parent for p in folder.glob("*/case.json"))


def run_case(folder: Path, model) -> Result:
  case = json.loads((folder / "case.json").read_text())
  found = library.minutes(folder)
  if not found or found[0].log is None:
    raise ValueError("no rlog")
  messages = list(LogReader(str(found[0].log), sort_by_time=True))
  start = library.start_time(messages)  # the replay counts from the first camera frame
  moment = float(case["moment"])
  # tools/whiskers/takeovers.py counts from the log's first message; a huge number is a logMonoTime
  moment = ((moment if moment > 1e6 else messages[0].logMonoTime + moment * 1e9) - start) * 1e-9
  after = [((m.logMonoTime - start) * 1e-9, m.controlsState.curvature) for m in messages if m.which() == "controlsState"]
  model.reset()
  steps = []
  for step in Replay(model, plan=True).run(found[0], messages):
    if step.t > moment:
      break
    step.outputs = {}  # a case is 400 frames, keep what is judged
    steps.append(step)
  return judge(folder.name, str(case.get("kind", "")), what_the_driver_did(case, messages, moment), round(moment, 2), steps, after or [(0.0, 0.0)])


def table(results: list[dict], before: dict | None = None) -> str:
  old = {r["id"]: r for r in (before or {}).get("results", [])}
  lines = [f"{'case':28s} {'you':6s} {'mph':>4s} {'lead':>6s} {'hardest':>8s}  verdict"]
  for r in results:
    lead = "-" if r["lead_time"] is None else f"{r['lead_time']:.1f}s"
    changed = ""
    if r["id"] in old and old[r["id"]]["in_time"] != r["in_time"]:
      changed = "  [better]" if r["in_time"] else "  [worse]"
    lines.append(f"{r['id'][:28]:28s} {r['driver']:6s} {r['speed_mph']:4.0f} {lead:>6s} {r['strongest']:8.1f}  {r['verdict']}{changed}")
  judged = [r for r in results if r["in_time"] is not None]
  unsure = len(results) - len(judged)
  lines.append(f"{sum(r['in_time'] for r in judged)} of {len(judged)} in time" + (f", {unsure} can't say" if unsure else ""))
  if before:
    was = [r for r in before["results"] if r["in_time"] is not None]
    lines.append(f"{before['name']}: {sum(r['in_time'] for r in was)} of {len(was)}")
  return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("cases", type=Path, nargs="?", default=library.LAB / "cases")
  p.add_argument("--model", type=Path, default=MODELS_DIR / "driving_supercombo.onnx")
  p.add_argument("--name", help="what to call this version, default: the model file's name")
  p.add_argument("--compare", type=Path, help="results of another version")
  args = p.parse_args(argv)
  folders = cases(args.cases)
  if not folders:
    print(f"no cases (<id>/case.json) in {args.cases}")
    return 1
  before = json.loads(args.compare.read_text()) if args.compare else None
  model = load_model(args.model)
  results, failed = [], []
  for folder in folders:
    try:
      results.append(asdict(run_case(folder, model)))
      print(f"{folder.name}: {results[-1]['verdict']}", flush=True)
    except (OSError, ValueError, KeyError) as e:
      failed.append(folder.name)
      print(f"{folder.name}: can't run it: {e}")
  name = args.name or args.model.stem
  with open(args.model, "rb") as f:
    digest = hashlib.file_digest(f, "sha256").hexdigest()[:16]
  out = args.cases / "results" / f"{name}.json"
  library.write_json(out, {"version": 1, "name": name, "model": digest, "results": results, "failed": failed})
  print("\n" + table(results, before) + f"\n{out}")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
