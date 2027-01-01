#!/usr/bin/env python3
"""Goes red when WhiskersSim's suite got worse than what is known.

  python openpilot/tools/whiskers/worldsim/guard.py FOLDER [...]          compare the results.json files in them with baseline.json
  python openpilot/tools/whiskers/worldsim/guard.py FOLDER [...] --write  make them the new baseline: only after reading every change

A known failure that stays as it is doesn't count. These do:
  - a scene that passed no longer passes (a fail or a doubt), or a new scene doesn't pass
  - a known failure fails in a new way, hits harder, comes closer or stands longer
  - a scene didn't run, or a scene of the baseline is missing
A known failure that passes now is only said: take it out of the baseline so that it can't come back unseen.
Stdlib only, so that it runs without openpilot's environment.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BASELINE = Path(__file__).with_name("baseline.json")
# the judge's explanations of a failure: they are not another failure, and their wording varies with it
EXPLAINS = ("in doubt", "with this car's", "braking fully", "the driving model never")
# how much worse a number of a known failure may get: the simulator repeats itself, so this is only against rounding on another machine
HARDER_MPH, CLOSER_M, LONGER_S = 2.0, 0.1, 2.0


def kinds(why: list[str]) -> list[str]:
  """What failed, without the names and numbers: "hit suv 170 at 18 mph" and "hit suv 90 at 12 mph" are the same kind."""
  return sorted({re.sub(r"\d+(\.\d+)?", "#", w) for w in why if not w.startswith(EXPLAINS)})


def numbers(run: dict) -> dict[str, float]:
  out = {}
  if hits := [e["mph"] for e in run.get("events", []) if e.get("kind") == "collision" and "mph" in e]:
    out["hit_mph"] = max(hits)
  if (room := run.get("metrics", {}).get("beside_least_m")) is not None:
    out["beside_m"] = room
  if stands := [float(s) for w in run.get("why", []) for s in re.findall(r"still stands (\d+)", w)]:
    out["stands_s"] = max(stands)
  return out


def read(folders: list[Path]) -> dict[str, dict]:
  runs = {}
  for folder in folders:
    for file in sorted(folder.rglob("results.json")):
      runs |= {r["name"]: r for r in json.loads(file.read_text(encoding="utf-8"))["runs"]}
  return runs


def compare(baseline: dict, runs: dict[str, dict]) -> tuple[list[str], list[str]]:
  """(what makes it red, what is only worth saying)."""
  bad, said = [], []
  bad += [f"{name}: is in the baseline and didn't run at all" for name in baseline["scenes"] if name not in runs]
  for name, run in sorted(runs.items()):
    known, verdict, why = baseline["known"].get(name), run["verdict"], "; ".join(run.get("why", []))
    if name not in baseline["scenes"]:
      said.append(f"{name}: a scene that the baseline doesn't have ({verdict})")
    if verdict == "broken":
      bad.append(f"{name}: didn't run: {why}")
    elif known is None:
      if verdict != "pass":
        bad.append(f"{name}: new {verdict}: {why}")
    elif verdict == "pass":
      said.append(f"{name}: a known failure that passes now. Take it out of the baseline")
    else:
      if new := [k for k in kinds(run.get("why", [])) if k not in known["fails"]]:
        bad.append(f"{name}: fails in a new way: {why} (new: {'; '.join(new)})")
      now, was = numbers(run), known.get("numbers", {})
      for key, worse in (("hit_mph", HARDER_MPH), ("beside_m", -CLOSER_M), ("stands_s", LONGER_S)):
        if key in now and key in was and (now[key] - was[key]) / worse > 1 + 1e-6:
          bad.append(f"{name}: worse than known, {key} {was[key]} -> {now[key]}")
  return bad, said


def baseline_of(runs: dict[str, dict], made_from: str) -> dict:
  return {
    "_comment": "WhiskersSim's suite as it is known to do, for guard.py. 'known' are failures that are accepted for now, not ones that are fine. " +
                "Make it anew with guard.py --write, only after reading what changed and why.",
    "made_from": made_from,
    "scenes": sorted(runs),
    "known": {name: {"why": "; ".join(r.get("why", [])), "fails": kinds(r.get("why", [])), "numbers": numbers(r)}
              for name, r in sorted(runs.items()) if r["verdict"] != "pass"},
  }


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("folders", nargs="+", type=Path)
  parser.add_argument("--baseline", type=Path, default=BASELINE)
  parser.add_argument("--write", metavar="MADE_FROM", help="write the baseline from these results; say which version and run they are")
  args = parser.parse_args(argv)
  runs = read(args.folders)
  if not runs:
    print("no results.json in " + ", ".join(map(str, args.folders)))
    return 1
  if args.write:
    if broken := [n for n, r in runs.items() if r["verdict"] == "broken"]:
      print(f"not writing a baseline with scenes that didn't run: {', '.join(broken)}")
      return 1
    args.baseline.write_text(json.dumps(baseline_of(runs, args.write), indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{args.baseline}: {len(runs)} scenes")
    return 0
  baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
  bad, said = compare(baseline, runs)
  for line in said:
    print(f"note: {line}")
  for line in bad:
    print(f"::error::{line}")
  print(f"{len(runs)} scenes, {len(baseline['known'])} known failures, {len(bad)} new problems")
  return 1 if bad else 0


if __name__ == "__main__":
  sys.exit(main())
