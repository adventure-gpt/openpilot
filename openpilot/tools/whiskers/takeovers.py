#!/usr/bin/env python3
"""Every take-over becomes a test: cases cut from the drives copied to this computer, and a table of how each software version does on them.

  python openpilot/tools/whiskers/takeovers.py make                      cases from ~/whiskers-lab/drives into ~/whiskers-lab/cases
  python openpilot/tools/whiskers/takeovers.py list
  python openpilot/tools/whiskers/takeovers.py run                       the model and planner of this checkout over every case
  python openpilot/tools/whiskers/takeovers.py table                     case by case, version by version

A case is a folder <id>/ with a 20 second rlog.zst, the video whose first frame is the log's first, and case.json: kind (stopped car, turn, lane,
light or unknown), driver (brake, steer or gas), moment (seconds from the log's start), and what WhiskersPilot planned. lab/takeover_suite.py
runs them; this tool only makes them and lays its results side by side.

Cases hold video and places of your own drives: they stay on your computer, and the tool refuses to put them inside the repository.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from openpilot.tools.whiskers import drive_files
from openpilot.whiskers.drive_summary import Summary

REPOSITORY = Path(__file__).resolve().parents[3]
BEFORE, AFTER = 15.0, 5.0   # seconds around the moment
FPS = 20
DID = {"brake": "brake", "steering": "steer", "gas": "gas"}  # what takeover_suite.py calls it; an alert alone is nothing the driver did
STOPPED_LEAD = 3.0          # m/s
CURVE = 1 / 150             # 1/m: a turn, not a lane
ONCE = ("initData", "carParams", "deviceState", "extrinsicsCalibration", "narrowRoadCameraState", "wideRoadCameraState", "vehicleParameters",
        "driverMonitoringState", "lateralTorqueParameters", "liveDelay")  # the last of each before the cut is what was true at its start
ENCODE = {"road": "narrowRoadEncodeIdx", "wide": "wideRoadEncodeIdx", "small": "qNarrowRoadEncodeIdx"}


def classify(latest: dict, kind: str) -> str:
  """What kind of moment it was, from what was last heard before it. Unknown when nothing clearly says."""
  CS, radar, model = latest.get("carState"), latest.get("radarState"), latest.get("modelV2")
  if CS is None:
    return "unknown"
  lead = radar.leadOne if radar is not None else None
  if lead is not None and lead.present and lead.vLead < STOPPED_LEAD and lead.dRel < 80 and CS.vEgo > 3 and kind != "steering":
    return "stopped car"
  curvature = max(abs(model.action.desiredCurvature) if model is not None else 0.0, abs(latest.get("curvature", 0.0)))
  blinker = CS.leftBlinker or CS.rightBlinker
  if curvature > CURVE or (blinker and CS.vEgo < 12):
    return "turn"
  if kind == "steering" or blinker:
    return "lane"
  if kind == "brake" and model is not None and model.action.shouldStop and not (lead is not None and lead.present and lead.dRel < 40):
    return "light"
  return "unknown"


def planned(latest: dict) -> dict:
  found = {}
  if (plan := latest.get("longitudinalPlan")) is not None:
    found["accel"], found["stop"] = round(plan.aTarget, 2), bool(plan.shouldStop)
  if (model := latest.get("modelV2")) is not None:
    found["modelAccel"] = round(model.action.desiredAcceleration, 2)
    found["curvature"] = round(model.action.desiredCurvature, 5)
  return found


def take_overs(messages: list) -> list[dict]:
  """Every take-over in these messages, with what was known just before it."""
  summary, latest, found, seen = Summary(), {}, [], 0
  for msg in messages:
    kind = msg.which()
    before = dict(latest)
    summary.message(msg)
    if kind in ("carState", "radarState", "modelV2", "longitudinalPlan"):
      latest[kind] = getattr(msg, kind)
    elif kind == "controlsState":
      latest["curvature"] = msg.controlsState.curvature
    while len(summary.events) > seen:
      mono, what = summary.events[seen]
      seen += 1
      if what in DID:
        moment = before | {"carState": latest.get("carState")}
        found.append({"mono": mono, "driver": DID[what], "kind": classify(moment, what), "planned": planned(before),
                      "speed": round(float(moment["carState"].vEgo), 1) if moment["carState"] is not None else 0.0})
  return found


def cut(messages: list, start: int, end: int) -> list:
  """The messages from start to end, and before them what stays true: the car, the calibration, the cameras, moved to the start."""
  once: dict = {}
  for msg in messages:
    if msg.logMonoTime >= start:
      break
    if msg.which() in ONCE:
      once[msg.which()] = msg
  moved = []
  for msg in once.values():
    builder = msg.as_builder()
    builder.logMonoTime = start
    moved.append(builder.as_reader())
  return moved + [msg for msg in messages if start <= msg.logMonoTime <= end]


def frame_range(messages: list, kind: str, start: int, end: int) -> list[tuple[int, int]]:
  """(minute, first and last frame) of one camera between start and end."""
  found: dict[int, list[int]] = {}
  for msg in messages:
    if msg.which() == kind and start <= msg.logMonoTime <= end:
      idx = getattr(msg, kind)
      found.setdefault(idx.segmentNum, []).append(idx.segmentId)
  return [(number, (min(ids), max(ids))) for number, ids in sorted(found.items())]


def cut_video(exe: str, source: Path, first: int, last: int, out) -> bool:
  """Frames first to last of a minute's video, appended to the open file."""
  rate = ["-framerate", str(FPS)] if source.suffix == ".hevc" else []
  codec = ["-c:v", "libx265", "-x265-params", "log-level=error", "-f", "hevc"] if source.suffix == ".hevc" else ["-c:v", "libx264", "-f", "mpegts"]
  run = subprocess.run([exe, "-nostdin", "-v", "error", *rate, "-i", str(source), "-vf", f"select=between(n\\,{first}\\,{last}),setpts=N/{FPS}/TB", "-an",
                        "-fps_mode", "passthrough", "-crf", "18", *codec, "-"], stdout=out, stderr=subprocess.PIPE)
  if run.returncode:
    print(f"ffmpeg: {run.stderr.decode(errors='replace').strip()[-300:]}")
  return run.returncode == 0


def make_case(drive: drive_files.Drive, minute: int, takeover: dict, messages: list, folder: Path, exe: str) -> bool:
  from openpilot.tools.lib.logreader import save_log
  start, end = takeover["mono"] - int(BEFORE * 1e9), takeover["mono"] + int(AFTER * 1e9)
  log = cut(messages, start, end)
  videos = {}
  for camera, kind in ENCODE.items():
    ranges = frame_range(log, kind, start, end)
    name = drive_files.VIDEOS[camera]
    if ranges and all(number in drive.minutes and camera in drive.minutes[number].videos for number, _ in ranges):
      videos[camera] = (name, ranges)
  if not videos or ("small" not in videos and "road" not in videos):
    print(f"{folder.name}: no video for it")
    return False
  if "road" in videos:  # takeover_suite takes the full one first
    videos.pop("small", None)
  else:
    videos.pop("wide", None)
  partial = folder.with_name(folder.name + ".partial")
  partial.mkdir(parents=True, exist_ok=True)
  for camera, (name, ranges) in videos.items():
    with open(partial / name, "wb") as out:
      for number, (first, last) in ranges:
        if not cut_video(exe, drive.minutes[number].videos[camera], first, last, out):
          return False
  save_log(str(partial / "rlog.zst"), log)
  moment = (takeover["mono"] - log[0].logMonoTime) / 1e9
  case = {"format": 1, "drive": drive.name, "minute": minute, "kind": takeover["kind"], "driver": takeover["driver"], "moment": round(moment, 2),
          "speed": takeover["speed"], "planned": takeover["planned"], "commit": drive.record.get("state", {}).get("commit", ""),
          "forkVersion": drive.record.get("state", {}).get("forkVersion", "")}
  (partial / "case.json").write_text(json.dumps(case, indent=1), encoding="utf-8")
  os.replace(partial, folder)
  return True


def make(drives: dict[str, drive_files.Drive], cases: Path, exe: str) -> int:
  made = 0
  for name, drive in drives.items():
    for number, minute in drive.minutes.items():
      if minute.rlog is None:
        continue
      messages = drive_files.messages(minute.rlog)
      # the minute before too: a take-over near the start of one needs the seconds before it
      earlier = drive.minutes.get(number - 1)
      before = drive_files.messages(earlier.rlog) if earlier and earlier.rlog else []
      for takeover in take_overs(messages):
        folder = cases / f"{name}--{number}-{int((takeover['mono'] - messages[0].logMonoTime) / 1e9):02d}-{takeover['driver']}"
        if folder.exists():
          continue
        if make_case(drive, number, takeover, before + messages, folder, exe):
          made += 1
          print(f"{folder.name}: {takeover['kind']}, you {takeover['driver']} at {takeover['speed'] * 2.236936:.0f} mph")
  return made


def all_cases(cases: Path) -> dict[str, dict]:
  found = {path.parent.name: drive_files.read_json(path) for path in sorted(cases.glob("*/case.json"))}
  return {name: case for name, case in found.items() if case}


def version() -> str:
  run = subprocess.run(["git", "-C", str(REPOSITORY), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
  return run.stdout.strip() if run.returncode == 0 else "unknown"


def table(cases: Path) -> str:
  """In time or not, one column for each version that was run."""
  runs = {path.stem: drive_files.read_json(path) for path in sorted(cases.glob("results/*.json"), key=lambda p: p.stat().st_mtime)}
  runs = {name: {r.get("id"): r for r in run.get("results", []) if isinstance(r, dict)} for name, run in runs.items() if run}
  known = all_cases(cases)
  if not known:
    return f"no cases in {cases}"
  if not runs:
    return f"{len(known)} cases, none run yet"
  width = max(len(name) for name in runs)
  width = max(width, 7)
  text = [f"{'case':40s} {'kind':12s} {'you':6s}" + "".join(f" {name:>{width}s}" for name in runs)]
  for name, case in known.items():
    marks = []
    for results in runs.values():
      result = results.get(name)
      marks.append("-" if result is None else "?" if result.get("in_time") is None else "in time" if result["in_time"] else "NO")
    text.append(f"{name[:40]:40s} {case.get('kind', '?'):12s} {case.get('driver', '?'):6s}" + "".join(f" {mark:>{width}s}" for mark in marks))
  totals = []
  for results in runs.values():
    judged = [r["in_time"] for r in results.values() if r.get("in_time") is not None]
    totals.append(f"{sum(judged)}/{len(judged)}")
  text.append(f"{'in time':60s}" + "".join(f" {total:>{width}s}" for total in totals))
  return "\n".join(text)


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("command", choices=("make", "list", "run", "table"))
  p.add_argument("--drives", type=Path, default=drive_files.LAB / "drives")
  p.add_argument("--records", type=Path)
  p.add_argument("--cases", type=Path, default=drive_files.LAB / "cases")
  p.add_argument("--name", help="what to call this version, default: the commit")
  p.add_argument("--model", type=Path, help="another driving model for run")
  args = p.parse_args(argv)
  if REPOSITORY == args.cases.resolve() or REPOSITORY in args.cases.resolve().parents:
    raise SystemExit("cases hold your own drives: keep them outside the repository")

  if args.command == "make":
    exe = drive_files.ffmpeg()
    if exe is None:
      raise SystemExit("no complete ffmpeg here: install it from ffmpeg.org")
    print(f"{make(drive_files.find(args.drives, args.records), args.cases, exe)} new cases in {args.cases}")
  elif args.command == "list":
    for name, case in all_cases(args.cases).items():
      print(f"{name}  {case.get('kind')}  you {case.get('driver')}  planned {case.get('planned')}")
  elif args.command == "run":
    if not (REPOSITORY / "openpilot/tools/whiskers/lab/takeover_suite.py").is_file():
      raise SystemExit("lab/takeover_suite.py isn't in this checkout (branch whiskerspilot-labtools)")
    command = [sys.executable, "-m", "openpilot.tools.whiskers.lab.takeover_suite", str(args.cases), "--name", args.name or version()]
    code = subprocess.run(command + (["--model", str(args.model)] if args.model else []), cwd=REPOSITORY).returncode
    print(table(args.cases))
    return code
  else:
    print(table(args.cases))
  return 0


if __name__ == "__main__":
  sys.exit(main())
