#!/usr/bin/env python3
"""One page per drive, from the drives copied to this computer, and an index of them.

  python openpilot/tools/whiskers/report.py                          what is in ~/whiskers-lab/drives
  python openpilot/tools/whiskers/report.py --drives FOLDER --out FOLDER
  python openpilot/tools/whiskers/report.py --drive 0000002b--1a2b3c4d5e --checks
  python openpilot/tools/whiskers/report.py --transcribe             spoken notes as text, with a speech model that is already here
  python openpilot/tools/whiskers/report.py --places                 also where each moment was

Each page is one file with everything in it: the speed and who drove over time, every take-over, warning and bookmark with a short clip or a picture,
what the model and the plan and the driver did, and the settings in force. There is no map and no place in it unless --places is given. A page about
a blind comparison doesn't say which version was on, unless --unblind is given.

It needs openpilot's Python (WSL or Linux) and, for pictures, ffmpeg.
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from openpilot.tools.whiskers import drive_files
from openpilot.whiskers import blind_test
from openpilot.whiskers.drive_summary import Summary, lines

CLIPS = 12                  # moments with a video in a page; the rest get a picture, so that a page stays small
BEFORE, AFTER = 6.0, 4.0    # seconds of a clip around the moment
SAME = 3.0                  # seconds: two signs of one moment
MPH = 2.236936
KINDS = {"brake": "You braked", "steering": "You steered", "gas": "You pressed the gas", "alert": "WhiskersPilot asked you to take over",
         "bookmark": "Bookmark", "factoryBraking": "The car's emergency braking", "factoryWarning": "The car's collision warning",
         "factoryAebLost": "The car's emergency braking went away", "openpilotWarning": "WhiskersPilot's collision warning", "hardBraking": "Hard braking",
         "modeChanged": "A setting changed", "recordingIncomplete": "Part of the recording is missing", "jolt": "A hard jolt",
         "strongTakeover": "A sudden take-over", "takeControl": "A take-over alert"}
HIDDEN = {test.param for test in blind_test.TESTS.values()}


@dataclass
class Moment:
  t: float                     # seconds into the drive
  kind: str
  detail: str = ""
  state: list[str] = field(default_factory=list)
  place: str = ""


@dataclass
class Data:
  summary: Summary
  speed: list[tuple[float, float, bool]] = field(default_factory=list)  # (t, m/s, engaged)
  moments: list[Moment] = field(default_factory=list)
  minute_start: dict[int, float] = field(default_factory=dict)          # t at which each minute's video starts
  late_frames: int = 0
  lane_changes: int = 0
  end: float = 0.0


def read_drive(drive: drive_files.Drive, places: bool) -> Data:
  """One pass over the logs. State is whatever was last heard at the moment."""
  data = Data(Summary())
  start: int | None = None
  latest: dict = {}
  enabled, lane_changing, last_speed = False, False, -1.0
  marks: list[tuple[float, str, str]] = []
  taken = 0
  snapshots: dict[float, tuple[list[str], str]] = {}
  for number, minute in drive.minutes.items():
    log = minute.log()
    if log is None:
      continue
    for msg in drive_files.messages(log):
      kind = msg.which()
      if start is None:
        if kind != "carState":
          continue
        start = msg.logMonoTime
      t = (msg.logMonoTime - start) / 1e9
      data.summary.message(msg)
      if kind == "carState":
        data.minute_start.setdefault(number, t)
        latest[kind] = msg.carState
        data.end = max(data.end, t)
        if t - last_speed >= 1.0:
          last_speed = t
          data.speed.append((t, max(msg.carState.vEgo, 0.0), enabled))
      elif kind == "selfdriveState":
        enabled, latest[kind] = msg.selfdriveState.enabled, msg.selfdriveState
      elif kind in ("longitudinalPlan", "radarState", "modelV2", "carControl"):
        latest[kind] = getattr(msg, kind)
      elif kind in ("gpsLocationExternal", "gpsLocation") and places:
        latest["gps"] = getattr(msg, kind)
      elif kind == "whiskersMark":
        mark = msg.whiskersMark
        marks.append((t, str(mark.kind), mark.detail))
      if kind == "modelV2":
        if msg.modelV2.frameDropPerc > 5:
          data.late_frames += 1
        changing = str(msg.modelV2.meta.laneChangeState) != "off"
        data.lane_changes += changing and not lane_changing
        lane_changing = changing
      while len(data.summary.events) > taken:
        snapshots[t] = (describe(latest), place(latest))
        marks.append((t, data.summary.events[taken][1], ""))
        taken += 1
      if kind == "whiskersMark":
        snapshots[t] = (describe(latest), place(latest))

  if not any(kind == "whiskersMark" for _, kind, _ in marks):  # an old log, or only the record
    for mark in drive.record.get("marks", []):
      try:
        t = float(mark["seconds"])
        marks.append((t, str(mark["kind"]), str(mark.get("detail", ""))))
      except (KeyError, TypeError, ValueError):
        pass
  else:
    for mark in drive.record.get("marks", []):  # the ones that only the record has
      if mark.get("kind") in ("jolt", "strongTakeover", "takeControl"):
        marks.append((float(mark.get("seconds", 0)), mark["kind"], ""))

  for t, kind, detail in sorted(marks):
    if any(m.kind == kind and abs(m.t - t) < SAME for m in data.moments):
      continue
    near = min(snapshots, key=lambda s: abs(s - t), default=None)
    state, where = snapshots[near] if near is not None and abs(near - t) < SAME else ([], "")
    data.moments.append(Moment(t, kind, detail, state, where))
  return data


def describe(latest: dict) -> list[str]:
  """What the car, the plan, the model and the driver were doing."""
  found = []
  if (CS := latest.get("carState")) is not None:
    pressed = [name for name, on in (("brake", CS.brakePressed), ("gas", CS.gasPressed), ("steering", CS.steeringPressed)) if on]
    found.append(f"{CS.vEgo * MPH:.0f} mph, {CS.aEgo:+.1f} m/s², driver: {', '.join(pressed) or 'hands and feet off'}")
  if (plan := latest.get("longitudinalPlan")) is not None:
    found.append(f"plan: {plan.aTarget:+.1f} m/s²" + (", wants to stop" if plan.shouldStop else ""))
  if (radar := latest.get("radarState")) is not None and radar.leadOne.present:
    found.append(f"car ahead: {radar.leadOne.dRel:.0f} m, {max(radar.leadOne.vLead, 0) * MPH:.0f} mph")
  if (model := latest.get("modelV2")) is not None:
    found.append(f"model: {model.action.desiredAcceleration:+.1f} m/s², curvature {model.action.desiredCurvature:+.4f}"
                 + (", would stop" if model.action.shouldStop else ""))
  if (state := latest.get("selfdriveState")) is not None:
    on = "driving" if state.enabled else "off"
    found.append(f"WhiskersPilot: {on}" + (f", showing \"{state.alertText1} {state.alertText2}\"".rstrip() if state.alertText1 else ""))
  return found


def place(latest: dict) -> str:
  gps = latest.get("gps")
  return f"{gps.latitude:.5f}, {gps.longitude:.5f}" if gps is not None and (gps.latitude or gps.longitude) else ""


def chart(data: Data) -> str:
  """Speed over time; the background is colored where WhiskersPilot drove."""
  width, height, end = 1100, 240, max(data.end, 1.0)
  top = max([v for _, v, _ in data.speed] + [13.4]) * MPH

  def x(t: float) -> float:
    return 40 + (width - 50) * t / end

  def y(v: float) -> float:
    return height - 30 - (height - 50) * v * MPH / top
  parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Speed and engagement over the drive">']
  run: float | None = None
  for t, _, on in [*data.speed, (end, 0.0, False)]:
    if on and run is None:
      run = t
    elif not on and run is not None:
      parts.append(f'<rect class="on" x="{x(run):.0f}" y="20" width="{max(x(t) - x(run), 1):.0f}" height="{height - 50}"/>')
      run = None
  for mph in range(0, int(top) + 1, 20):
    parts.append(f'<line class="grid" x1="40" x2="{width - 10}" y1="{y(mph / MPH):.0f}" y2="{y(mph / MPH):.0f}"/>' +
                 f'<text x="34" y="{y(mph / MPH) + 4:.0f}" text-anchor="end">{mph}</text>')
  parts.append('<polyline class="speed" points="' + " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v, _ in data.speed) + '"/>')
  for i, moment in enumerate(data.moments):
    parts.append(f'<a href="#m{i}"><circle class="moment" cx="{x(min(moment.t, end)):.1f}" cy="{height - 16}" r="6">' +
                 f'<title>{clock(moment.t)} {html.escape(KINDS.get(moment.kind, moment.kind))}</title></circle></a>')
  parts.append(f'<text x="40" y="12">mph</text><text x="{width - 10}" y="12" text-anchor="end">{clock(end)}</text></svg>')
  return "".join(parts)


def clock(seconds: float) -> str:
  seconds = int(max(seconds, 0))
  return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


def where_in_video(drive: drive_files.Drive, data: Data, t: float) -> tuple[Path, float] | None:
  """The small video of the minute that t falls in, and the second in it."""
  started = [(start, number) for number, start in data.minute_start.items() if start <= t + 0.5]
  if not started:
    return None
  start, number = max(started)
  video = drive.minutes[number].videos.get("small") or drive.minutes[number].videos.get("road")
  return (video, max(t - start, 0.0)) if video else None


def media(exe: str, video: Path, at: float, clip: bool) -> str:
  """An <img> or <video> with the picture inside, or nothing. Never with sound."""
  rate = ["-framerate", "20"] if video.suffix == ".hevc" else []
  with tempfile.TemporaryDirectory() as folder:
    out = Path(folder) / ("clip.mp4" if clip else "picture.jpg")
    if clip:
      cut = ["-ss", f"{max(at - BEFORE, 0):.2f}", "-t", f"{BEFORE + AFTER:.0f}", "-an", "-vf", "scale=480:-2", "-c:v", "libx264", "-crf", "30",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    else:
      cut = ["-ss", f"{at:.2f}", "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "5"]
    run = subprocess.run([exe, "-nostdin", "-v", "error", "-y", *rate, "-i", str(video), *cut, str(out)], capture_output=True)
    if run.returncode or not out.is_file() or not out.stat().st_size:
      return ""
    data = base64.b64encode(out.read_bytes()).decode()
  if clip:
    return f'<video controls preload="metadata" src="data:video/mp4;base64,{data}"></video>'
  return f'<img alt="the road at this moment" src="data:image/jpeg;base64,{data}">'


def settings_in_force(record: dict, unblind: bool) -> list[tuple[str, str]]:
  mode, state = record.get("mode", {}), record.get("state", {})
  hide = bool(record.get("blindTest")) and not unblind
  found = [(key, str(state[key])) for key in ("forkVersion", "commit", "car", "activeModel") if state.get(key)]
  found += [(key, str(value)) for key, value in mode.items() if key != "features" and value not in ("", None)]
  features = mode.get("features")
  if isinstance(features, str):
    try:
      features = json.loads(features)
    except ValueError:
      features = {}
  for key, value in sorted((features or {}).items()):
    found.append((key, "hidden (blind comparison)" if hide and key in HIDDEN else str(value)))
  return found


def transcribe(notes: list[Path], model: str, download: bool) -> dict[str, str]:
  """With faster-whisper if it is installed. Nothing is ever downloaded unless that was asked for."""
  try:
    from faster_whisper import WhisperModel  # ty: ignore[unresolved-import]
  except ImportError:
    print("no speech model: pip install faster-whisper, then --transcribe --download-model once")
    return {}
  try:
    whisper = WhisperModel(model, device="cpu", compute_type="int8", local_files_only=not download)
  except Exception as e:  # the model isn't here
    print(f"the speech model {model} can't be loaded: {e}\nIt is only downloaded with --download-model.")
    return {}
  found = {}
  for note in notes:
    try:
      segments, _ = whisper.transcribe(str(note))
      found[note.name] = " ".join(segment.text.strip() for segment in segments).strip()
    except Exception as e:
      print(f"can't transcribe {note.name}: {e}")
  return found


def lab_files(drive: drive_files.Drive) -> list[Path]:
  """What lab/sign_check.py and lab/big_model_check.py found on this drive. They put it next to the drive, or in its first minute's folder."""
  folders = {path.parent for m in drive.minutes.values() for path in (m.qlog, m.rlog, *m.videos.values()) if path}
  return [path for name in ("signs.json", "big_model.json") for folder in sorted(folders) if (path := folder / name).is_file()]


def lab_findings(drive: drive_files.Drive) -> str:
  """Nothing for a drive that neither has looked at. What they found is a hint to look at the video, not a verdict on the drive."""
  e, body = html.escape, ""
  for path in lab_files(drive):
    found = drive_files.read_json(path)
    if path.name == "signs.json":
      approaches = [a for a in found.get("approaches", []) if isinstance(a, dict)]
      body += f"<h2>Stop signs and red lights ({len(approaches)})</h2>" + "".join(
        f'<div class="card">{clock(a.get("first", 0))} {e(str(a.get("label", "")))}, first seen at {a.get("first_distance", 0):.0f} m, ' +
        f'{a.get("speed_mph", 0):.0f} mph: {e(str(a.get("verdict", "")))}</div>' for a in approaches)
    else:
      moments = [m for m in found.get("moments", []) if isinstance(m, dict)]
      body += f"<h2>Where a bigger model saw it differently ({len(moments)})</h2>" + "".join(
        f'<div class="card">{e(str(m.get("text", "")))}</div>' for m in moments)
  return body


def checks(drive: drive_files.Drive) -> str:
  """What aeb_check.py and hard_brake_check.py say about the full logs."""
  logs = [str(minute.rlog) for minute in drive.minutes.values() if minute.rlog]
  if not logs:
    return "no full logs copied: pull the drive with lab/pull_drives.py"
  said = []
  for tool in ("aeb_check.py", "hard_brake_check.py"):
    run = subprocess.run([sys.executable, str(Path(__file__).with_name(tool)), *logs], capture_output=True, text=True, timeout=900)
    said.append(f"== {tool}\n{run.stdout.strip() or run.stderr.strip()[-2000:]}")
  return "\n\n".join(said)


CSS = """:root{color-scheme:light dark;--bg:#fff;--fg:#16192a;--soft:#5a6280;--card:#f2f4fa;--on:#cdeff5;--line:#0e7490;--mark:#c0267e}
@media(prefers-color-scheme:dark){:root{--bg:#050916;--fg:#f0f4fc;--soft:#acb8d2;--card:#0b1124;--on:#123a47;--line:#22d3ee;--mark:#ec3cc4}}
body{background:var(--bg);color:var(--fg);font:16px/1.45 system-ui,sans-serif;max-width:1140px;margin:0 auto;padding:16px}
svg{width:100%;height:auto}svg text{fill:var(--soft);font-size:12px}.on{fill:var(--on)}.grid{stroke:var(--soft);stroke-opacity:.25}
.speed{fill:none;stroke:var(--line);stroke-width:2}.moment{fill:var(--mark)}.card{background:var(--card);border-radius:12px;padding:12px 16px;margin:12px 0}
video,img{max-width:480px;width:100%;border-radius:8px}table{border-collapse:collapse}td{padding:2px 12px 2px 0;vertical-align:top}
a{color:var(--line)}pre{white-space:pre-wrap}.soft{color:var(--soft)}"""


def page(title: str, body: str) -> str:
  return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
          f"<title>{html.escape(title)}</title><style>{CSS}</style><body>{body}</body></html>")


def build(drive: drive_files.Drive, data: Data, args, exe: str | None, texts: dict[str, str]) -> str:
  e = html.escape
  summary = data.summary.as_dict() | {"notes": len(drive.notes), "momentsKept": drive.record.get("summary", {}).get("momentsKept", 0)}
  title = f"Drive {drive.name}"
  body = [f'<p><a href="index.html">All drives</a></p><h1>{e(title)}</h1><p class="soft">{e(str(drive.record.get("started") or "no date"))}</p>',
          '<div class="card">' + "".join(f"<div>{e(line)}</div>" for line in lines(summary, False)) +
          f'<div class="soft">{data.lane_changes} lane changes, {data.late_frames} late model frames</div></div>', chart(data)]
  if drive.notes:
    body.append("<h2>Spoken notes</h2>")
    for note in drive.notes:
      sound = base64.b64encode(note.read_bytes()).decode()
      body.append(f'<div class="card"><b>{e(note.stem.rsplit(".", 1)[-1])}</b> <audio controls src="data:audio/wav;base64,{sound}"></audio>' +
                  f'<div>{e(texts.get(note.name, ""))}</div></div>')
  body.append(f"<h2>Moments ({len(data.moments)})</h2>")
  clips = 0
  for i, moment in enumerate(data.moments):
    shown = ""
    if exe and (video := where_in_video(drive, data, moment.t)):
      clip = clips < CLIPS and moment.kind != "modeChanged"
      shown = media(exe, *video, clip)
      clips += clip and bool(shown)
    where = f'<div class="soft">{e(moment.place)}</div>' if args.places and moment.place else ""
    detail = f": {e(moment.detail)}" if moment.detail else ""
    body.append(f'<div class="card" id="m{i}"><h3>{clock(moment.t)} {e(KINDS.get(moment.kind, moment.kind))}{detail}</h3>'
                + "".join(f"<div>{e(line)}</div>" for line in moment.state) + where + shown + "</div>")
  body.append(lab_findings(drive))
  if args.checks:
    body.append(f"<h2>Checks</h2><pre>{e(checks(drive))}</pre>")
  body.append('<h2>Settings in force</h2><table>' +
              "".join(f"<tr><td>{e(k)}</td><td>{e(v)}</td></tr>" for k, v in settings_in_force(drive.record, args.unblind)) + "</table>")
  return page(title, "".join(body))


def index(rows: list[tuple[str, str, list[str]]]) -> str:
  items = "".join(f'<div class="card"><a href="{html.escape(name)}.html">{html.escape(name)}</a> <span class="soft">{html.escape(started)}</span>'
                  + "".join(f"<div>{html.escape(line)}</div>" for line in summary) + "</div>" for name, started, summary in reversed(rows))
  return page("Drives", "<h1>Drives</h1>" + (items or "<p>No drives yet.</p>"))


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--drives", type=Path, default=drive_files.LAB / "drives")
  p.add_argument("--records", type=Path, help="default: drives_records beside the drives")
  p.add_argument("--out", type=Path, help="default: reports beside the drives")
  p.add_argument("--drive", help="only this one, and the index")
  p.add_argument("--places", action="store_true", help="say where each moment was")
  p.add_argument("--unblind", action="store_true", help="show which version a blind comparison used")
  p.add_argument("--checks", action="store_true", help="also run aeb_check.py and hard_brake_check.py on the full logs")
  p.add_argument("--transcribe", action="store_true", help="spoken notes as text (needs faster-whisper and its model on this computer)")
  p.add_argument("--whisper-model", default="small.en")
  p.add_argument("--download-model", action="store_true", help="allow faster-whisper to download the model, once")
  p.add_argument("--new", action="store_true", help="only drives that don't have a page yet or have changed")
  args = p.parse_args(argv)
  out = args.out or args.drives.parent / "reports"
  out.mkdir(parents=True, exist_ok=True)
  drives = drive_files.find(args.drives, args.records)
  if args.drive and args.drive not in drives:
    raise SystemExit(f"there is no drive {args.drive} in {args.drives}")
  exe = drive_files.ffmpeg()
  if exe is None:
    print("no ffmpeg: the pages have no pictures")

  rows = []
  cache = drive_files.read_json(out / "index.json")
  for name, drive in drives.items():
    target = out / f"{name}.html"
    size = sum(path.stat().st_size for m in drive.minutes.values() for path in (m.qlog, m.rlog) if path) + len(drive.notes)
    size += sum(path.stat().st_size for path in lab_files(drive))
    if not any(m.qlog or m.rlog for m in drive.minutes.values()):  # only video: nothing to say about it
      continue
    skip = (args.drive and name != args.drive) or (args.new and target.is_file() and cache.get(name, {}).get("size") == size)
    if not skip:
      data = read_drive(drive, args.places)
      texts = transcribe(drive.notes, args.whisper_model, args.download_model) if args.transcribe and drive.notes else {}
      partial = target.with_suffix(".partial")
      partial.write_text(build(drive, data, args, exe, texts), encoding="utf-8")
      partial.replace(target)
      cache[name] = {"size": size, "started": str(drive.record.get("started") or ""), "lines": lines(data.summary.as_dict(), False)}
      print(target)
    if name in cache:
      rows.append((name, cache[name]["started"], cache[name]["lines"]))
  (out / "index.json").write_text(json.dumps(cache), encoding="utf-8")
  (out / "index.html").write_text(index(rows), encoding="utf-8")
  print(out / "index.html")
  return 0


if __name__ == "__main__":
  sys.exit(main())
