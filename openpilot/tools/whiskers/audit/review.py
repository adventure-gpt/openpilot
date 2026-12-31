#!/usr/bin/env python3
"""review.py DRIVE...|--new: everything that went wrong in a drive, without anybody having to say what. One command after every drive:

  python openpilot/tools/whiskers/audit/review.py --new          # every drive on this computer that has no review yet
  python openpilot/tools/whiskers/audit/review.py 0000000d       # this one, again if it has one

It reads the logs that a drive left (AUDIT_DRIVES: folders, separated by ;), writes report.md, faults.json, score.json and picture strips into
AUDIT_HOME/reviews/DRIVE, and compares the drive with the reviews that are there already. Nothing is sent anywhere and nothing on the 3X is touched.
The folder holds pictures and places: it never goes into the repository. How it works and what it can't see: docs/whiskerspilot/audit/EVERY-DRIVE.md."""

import argparse
import datetime
import glob
import json
import math
import multiprocessing
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

HOME = os.environ.get("AUDIT_HOME", os.path.expanduser("~/whiskers-lab/audit"))
DRIVES = os.environ.get("AUDIT_DRIVES", os.path.expanduser("~/whiskers-lab/drives") + ";D:/WhiskersArchive").split(";")
BUSY = "larp.exe"  # the operator plays: leave the computer to it
FPS = 20  # of qcamera.ts
FINISHED = 600.0  # s without a new minute, then a drive is complete
# what a fault is called in Dream Drive's list, see its tickets.py
DREAM = {
  "took over behind a car": "closing_fast",
  "late, hard stop behind a car": "closing_fast",
  "late, hard slowdown behind a car": "closing_fast",
  "too close": "close_following",
  "speeds up, then brakes for the same car": "jerk",
  "jerk": "jerk",
  "brakes for nothing": "false_brake",
  "brakes too hard for the car ahead": "false_brake",
  "slower than set for no reason": "under_speed",
  "did not stop at a stop sign": "missed_stop",
  "was rolling through a stop sign": "missed_stop",
  "over the left line": "over_line",
  "over the right line": "over_line",
}
# (what, better when lower, per hour of engaged driving)
COMPARED = (
  ("engaged_min", None, False),
  ("behind_car_min", None, False),
  ("driver_brakes", True, True),
  ("driver_gas", True, True),
  ("driver_steers", True, True),
  ("driver_shakes", True, False),
  ("engine_against_brake", True, False),
  ("brake_not_off", True, False),
  ("driver_nudges", True, True),
  ("stops_behind_cars", None, False),
  ("stop_hardest_median", True, False),
  ("stop_hardest_worst", True, False),
  ("stop_ttc_least", False, False),
  ("starts_behind_cars", None, False),
  ("starts_by_foot_pct", True, False),
  ("gap_median_s", None, False),
  ("gap_p10_s", False, False),
  ("brakes_for_nothing", True, True),
  ("too_slow_s", True, True),
  ("jerks", True, True),
  ("line_touches", True, True),
  ("signs_missed", True, True),
)


def minutes(drive):
  """{minute: rlog} of the first folder that has the drive. Its name can be cut short"""
  for root in DRIVES:
    found = {}
    for path in glob.glob(f"{root}/{drive}*--*/rlog.zst") + glob.glob(f"{root}/{drive}*/files/*/rlog.zst"):
      path = path.replace("\\", "/")
      last = path.split("/")[-2].rsplit("--", 1)[-1]
      if last.isdigit():
        found[int(last)] = path
    if found:
      return dict(sorted(found.items()))
  return {}


def name_of(path):
  parts = path.replace("\\", "/").split("/")
  return parts[-4] if parts[-3] == "files" else parts[-2].rsplit("--", 1)[0]


def known():
  """Drives that are here in full. One that is still arriving would get its review from a few minutes, and never another"""
  names, now = set(), datetime.datetime.now().timestamp()
  for root in DRIVES:
    paths = glob.glob(f"{root}/*--*--*/rlog.zst") + glob.glob(f"{root}/*--*/files/*/rlog.zst")
    newest = {}
    for path in paths:
      newest[name_of(path)] = max(newest.get(name_of(path), 0.0), os.path.getmtime(path))
    names |= {name for name, at in newest.items() if now - at > FINISHED}
  return sorted(names - short_only().keys())


def short_logs():
  """{drive: its short logs, in the order of the minutes}"""
  short = {}
  for root in DRIVES:
    for path in glob.glob(f"{root}/*--*--*/qlog.zst") + glob.glob(f"{root}/*--*/files/*/qlog.zst"):
      short.setdefault(name_of(path), {}).setdefault(int(os.path.basename(os.path.dirname(path)).rsplit("--", 1)[-1]), path)
  return {name: [path for _, path in sorted(paths.items())] for name, paths in sorted(short.items())}


def short_only():
  """Those without the full logs, or with only a part of them. The last minute may be missing"""
  return {name: paths for name, paths in short_logs().items() if not (full := len(minutes(name))) or full < len(paths) - 1}


def glance(paths):
  """What the short logs alone tell: one line"""
  from openpilot.tools.whiskers.audit import logs, silent

  speeds, engaged = [0.0], [0]
  for path in paths:
    for _, m in logs.only(path, ("carState", "selfdriveState")):
      if m.which() == "carState":
        speeds.append(m.carState.vEgo)
      else:
        engaged.append(m.selfdriveState.enabled)
  what = "parked all the time" if max(speeds) < 1.0 else f"up to {max(speeds) * 2.237:.0f} mph, engaged {100 * sum(engaged) / len(engaged):.0f}%"
  return f"{len(paths)} min, {what}{silent.of_short(paths)}. Not all full logs are here. What the short ones tell: audit/short.py"


def workers():
  try:
    busy = BUSY in subprocess.run(["tasklist"], capture_output=True, text=True, timeout=20).stdout if os.name == "nt" else False
  except (OSError, subprocess.SubprocessError):
    busy = True
  return 2 if busy else min(6, max((os.cpu_count() or 2) // 2, 1))


def quietly():
  """Whatever else runs on this computer goes first"""
  if os.name == "nt":
    import ctypes

    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
  else:
    os.nice(10)


def extract(job):
  which, path, dst = job
  from openpilot.tools.whiskers.audit import foot, full, hands, quality, second_eye

  if not os.path.exists(dst):
    try:
      {"full": full, "eye": second_eye, "hands": hands, "body": quality, "foot": foot}[which].one(path, dst)
    except Exception as e:
      if not (isinstance(e, PermissionError) and os.path.exists(dst)):  # Windows, when another review has just made the same file and reads it
        return f"{os.path.basename(dst)}: {type(e).__name__} {str(e)[:100]}"
  return None


def pictures(logs, t, dst, before=4, after=4):
  """One picture a second around t, from the small video of the road"""
  start = max(t - before, 0.0)
  minute = int(start // 60)
  parts = [os.path.join(os.path.dirname(logs[m]), "qcamera.ts") for m in (minute, minute + 1) if m in logs]
  parts = [p for p in parts if os.path.exists(p)]
  if not parts:
    return False
  rows, first = math.ceil((before + after) / 4), round((start - 60 * minute) * FPS)
  # by the number of the picture: seeking in these files (-ss) lands seconds away from where it should
  command = ["ffmpeg", "-v", "error", "-threads", "2", "-i", "concat:" + "|".join(parts), "-vsync", "0", "-frames:v", "1", "-vf"]
  command += [f"select=gte(n\\,{first})*not(mod(n-{first}\\,{FPS})),scale=480:-1,tile=4x{rows}:padding=3", "-y", dst]
  try:
    return subprocess.run(command, capture_output=True, timeout=60).returncode == 0 and os.path.exists(dst)
  except (OSError, subprocess.SubprocessError):
    return False


def grouped(found, by):
  """[(kind, its faults, how bad altogether)], the worst first. Something that happens again and again counts for more than its worst time"""
  kinds = {}
  for f in found:
    kinds.setdefault(f["kind"], []).append(f)
  out = []
  for kind, all_ in kinds.items():
    all_ = sorted(all_, key=lambda f: -f[by])
    out.append((kind, all_, all_[0][by] + 1.5 * math.log(sum(f[by] for f in all_) / max(all_[0][by], 0.1) + 1e-9) if all_[0][by] > 0 else 0.0))
  return sorted(out, key=lambda x: -x[2])


def rate(score, key, hourly):
  value = score.get(key)
  if value is None or not hourly:
    return value
  return round(value * 60 / score["engaged_min"], 1) if score.get("engaged_min", 0) >= 3 else None


def compared(name, score, others):
  """A table with the drives that went before, and what is worse now than the median of theirs"""
  names = [*[o for o in others if o < name and others[o].get("engaged_min", 0) >= 3][-5:], name]
  scores = {**others, name: score}
  lines = ["| | " + " | ".join(n[:8].lstrip("0") or "0" for n in names) + " |", "|---|" + "---|" * len(names)]
  lines.append("| version | " + " | ".join(scores[n]["commit"] for n in names) + " |")
  worse = []
  for key, lower, hourly in COMPARED:
    row = [rate(scores[n], key, hourly) for n in names]
    lines.append(f"| {key.replace('_', ' ')}{' per hour' if hourly else ''} | " + " | ".join("–" if x is None else str(x) for x in row) + " |")
    before = sorted(x for x in row[:-1] if x is not None)
    if lower is None or row[-1] is None or not before:
      continue
    usual = before[len(before) // 2]
    if (row[-1] > 1.25 * usual + 0.1) if lower else (row[-1] < 0.8 * usual - 0.05):
      worse.append(f"{key.replace('_', ' ')}{' per hour' if hourly else ''}: {row[-1]}, before {usual}")
  return lines, worse


def table(rows, columns):
  lines = ["| " + " | ".join(title for title, _ in columns) + " |", "|" + "---|" * len(columns)]
  for r in rows:
    lines.append("| " + " | ".join("–" if (x := get(r)) is None or x != x else (f"{x:.1f}" if isinstance(x, float) else str(x)) for _, get in columns) + " |")
  return lines


def report(name, d, found, score, others, strips, lacked=(), judgement=None):
  from openpilot.tools.whiskers.audit import did

  yes = lambda key: lambda r: "yes" if r.get(key) else ""  # noqa: E731
  get = lambda key: lambda r: r.get(key)  # noqa: E731
  out = [f"# Drive {name}", ""]
  out += [
    f"Version {score['commit']}, {score['minutes']} min, engaged {score['engaged_min']} min, {score['behind_car_min']} min behind a car. Times: the video's."
  ]
  out += [f"{len(found)} things found. Private: pictures and times of a real drive.", ""]
  if lacked:
    out += ["## What was missing", "", "Read this first: what is missing explains much of the rest.", "", *(f"- **{x}**" for x in lacked), ""]
  if "quality" in score:
    from openpilot.tools.whiskers.audit import quality

    out += quality.report(score["quality"], [o["quality"] for o in others.values() if "quality" in o], judgement)
  for by, title in (("felt", "What was most likely felt"), ("danger", "What was most dangerous")):
    out += [f"## {title}", ""]
    for k, (kind, all_, total) in enumerate(g for g in grouped(found, by) if g[2] >= 3):
      if k >= 10:
        break
      worst = all_[0]
      out.append(f"{k + 1}. **{kind}**, {len(all_)} time{'s' * (len(all_) > 1)} ({total:.1f}): " + ", ".join(f["at"] for f in all_[:10]))
      out.append(f"   - {worst['at']}: {worst['text']}" + (f". {worst['cause'][0].upper()}{worst['cause'][1:]}" if worst["cause"] else ""))
    out.append("")
  out += did.report(d)
  lines, worse = compared(name, score, others)
  out += ["## Against earlier drives", "", *lines, ""]
  if any(gas := score.get("gas_by_cause", {}).values()):
    out += [f"When the driver pressed the gas ({sum(gas)} times): " + ", ".join(f"{n} {cause}" for cause, n in score["gas_by_cause"].items() if n) + ".", ""]
  out += ["Worse than usual: " + "; ".join(worse) + ".", ""] if worse else []
  if d.slow_table:
    out += ["## Every slowdown behind a car", "", "Even: the braking that a driver needs who begins one second after the car ahead.", ""]
    out += table(
      d.slow_table,
      [
        ("at", get("at")),
        ("mph", lambda r: f"{r['from']:.0f} to {r['to']:.0f}"),
        ("gap s", get("gap_s")),
        ("hardest", get("hardest")),
        ("even", get("fair")),
        ("s to contact", get("ttc")),
        ("end gap m", get("end_gap")),
        ("driver", yes("took_over")),
        ("3X said less", get("unseen")),
        ("not asked", get("unasked")),
        ("not done", get("undone")),
        ("mood", get("mood")),
      ],
    ) + [""]
  if d.stand_table:
    out += ["## Every time it stood", ""]
    out += table(
      d.stand_table,
      [
        ("at", get("at")),
        ("s", lambda r: round(r["for"])),
        ("by itself", yes("ours")),
        ("end jolt", get("nod")),
        ("gap m", get("gap")),
        ("start after the car ahead s", get("wait")),
        ("foot s", get("foot")),
        ("10 mph after it s", get("lag10")),
      ],
    ) + [""]
  if d.sign_table:
    out += ["## Stop signs that the map knew", ""]
    out += table(
      d.sign_table,
      [
        ("at", get("at")),
        ("slowest mph", get("mph")),
        ("m from the map's place", get("m")),
        ("engaged", get("engaged")),
        ("brake", yes("foot")),
        ("gas", yes("gas")),
      ],
    ) + [""]
  out += ["## Everything, in order", ""]
  out += [
    f"- **{f['at']} {f['kind']}** (felt {f['felt']}, danger {f['danger']}): {f['text']}"
    + (f". {f['cause']}" if f["cause"] else "")
    + (f" [pictures]({strips[id(f)]})" if id(f) in strips else "")
    for f in found
  ]
  out += ["", "## Errors in the device's own log", ""] + [f"- {n} times: {what}" for what, n in list(d.log_errors.items())[:15]]
  return "\n".join(out) + "\n"


def to_dream(name, found, score, path):
  """Adds this drive's worst to Dream Drive's list. What others put there stays, and so do its states"""
  try:
    with open(path, encoding="utf8") as f:
      there = json.load(f)
  except FileNotFoundError:
    there = []
  kept = [x for x in there if not str(x.get("id", "")).startswith(f"review-{name[:8]}-")]
  for f in sorted(found, key=lambda f: -max(f["felt"], f["danger"])):
    if f["kind"] in DREAM and max(f["felt"], f["danger"]) >= 5:
      ident = f"review-{name[:8]}-{round(f['t'])}"
      kept.append(
        {
          "id": ident,
          "kind": DREAM[f["kind"]],
          "drive": name,
          "at": f["at"],
          "severity": min(round(max(f["felt"], f["danger"]) / 2), 5),
          "what": f"{f['kind']}: {f['text']}",
          "verdict": "fail",
          "commit": score["commit"],
        }
      )
  with open(path + ".new", "w", encoding="utf8") as f:
    json.dump(kept, f, indent=1)
  os.replace(path + ".new", path)
  return len(kept) - len(there)


def review(drive, strips=12, dream=None):
  from openpilot.tools.whiskers.audit import faults, foot, hands, quality, silent
  from openpilot.tools.whiskers.audit.cars import second_eye
  from openpilot.tools.whiskers.audit.drive import Drive

  logs = minutes(drive)
  if not logs:
    print("no logs of", drive, "in", DRIVES)
    return None
  t0, name = time.monotonic(), name_of(next(iter(logs.values())))
  out = f"{HOME}/reviews/{name}"
  for sub in ("full", "eye", "hands", "body", "foot", "pictures"):
    os.makedirs(f"{out}/{sub}", exist_ok=True)
  jobs = [(which, path, f"{out}/{which}/{name}--{minute}.npz") for which in ("full", "eye", "hands", "body", "foot") for minute, path in logs.items()]
  todo = [job for job in jobs if not os.path.exists(job[2])]
  problems = []
  with multiprocessing.Pool(workers(), initializer=quietly) as pool:
    if todo:
      problems = [p for p in pool.imap_unordered(extract, todo) if p]
    try:
      lacked = silent.of(name, logs, f"{HOME}/reviews", {n: minutes(n) for n in known()}, pool.map)
    except Exception as e:  # the review goes on without
      lacked = [f"what was missing could not be found out: {type(e).__name__} {str(e)[:100]}"]
  for line in lacked:
    print(f"{name}: MISSING: {line}", flush=True)
  for p in problems:
    print("not read:", p, flush=True)
  try:
    d = Drive(f"{out}/full")
    short = len(d.T) < 1200
  except AssertionError:  # it ended before the first picture
    short = True
  if short:
    with open(f"{out}/score.json", "w", encoding="utf8") as f:
      json.dump({"drive": name, "engaged_min": 0, "not_read": len(problems), "lacked": lacked}, f)
    print(f"{name}: under a minute with pictures, nothing {'else ' if lacked else ''}to look at", flush=True)
    return out
  second_eye(d, f"{out}/eye")
  if any(f.endswith(".npz") for f in os.listdir(f"{out}/hands")):
    d.hands = hands.find(hands.load(f"{out}/hands"))
  if any(f.endswith(".npz") for f in os.listdir(f"{out}/foot")):
    d.feet = foot.find(foot.load(f"{out}/foot"))
  found = faults.find(d)
  for f in found:
    if f["kind"] == faults.PUSHED:
      print(f"{name}: {f['at']} {f['kind']} {f['text']}", flush=True)
  score = faults.score(d, found) | {"drive": name, "not_read": len(problems), "lacked": lacked}
  score["quality"] = quality.look(d, quality.load(f"{out}/body"), found)
  others = {}
  for path in glob.glob(f"{HOME}/reviews/*/score.json"):
    with open(path, encoding="utf8") as f:
      s = json.load(f)
    if s["drive"] != name:
      others[s["drive"]] = s
  worst = sorted(found, key=lambda f: -max(f["felt"], f["danger"]))[:strips]
  links = {}
  for f in worst:
    file = f"pictures/{re.sub(':', '_', f['at'])}.jpg"
    if os.path.exists(f"{out}/{file}") or pictures(logs, f["t"], f"{out}/{file}"):
      links[id(f)] = file
  text = report(name, d, found, score, dict(sorted(others.items())), links, lacked, quality.written(out))
  for file, content in (("report.md", text), ("faults.json", json.dumps(found, indent=1)), ("score.json", json.dumps(score, indent=1))):
    with open(f"{out}/{file}", "w", encoding="utf8") as f:
      f.write(content)
  if dream:
    print("Dream Drive's list:", to_dream(name, found, score, dream), "more")
  print(f"{name}: {len(found)} things in {time.monotonic() - t0:.0f} s -> {out}/report.md", flush=True)
  return out


def formats():
  """The folders with the logs' formats, the newest build last: a folder has the time of its commit"""
  return sorted(glob.glob(f"{HOME}/src_*"), key=os.path.getmtime)


def format_of_the_build(drive):
  """The formats of the build that drove, from its commit, unless they are here. A review with older ones breaks off at the first name they don't know: from
  home13 on "mergeRoom" is one."""
  read = "import sys; from openpilot.tools.whiskers.audit import logs; print(logs.only(sys.argv[1], ('initData',))[0][1].initData.gitCommit)"
  here = formats()
  env = {**os.environ, "AUDIT_SCHEMA": here[-1]}  # in a process of its own: one can load only one set of formats
  said = subprocess.run([sys.executable, "-c", read, next(iter(minutes(drive).values()))], env=env, capture_output=True, text=True).stdout.split()
  commit = said[0] if said else ""
  if not re.fullmatch("[0-9a-f]{40}", commit) or os.path.isdir(f"{HOME}/src_{commit[:9]}"):
    return

  def git(*args, **kwargs):
    return subprocess.run(["git", "-C", os.path.dirname(os.path.abspath(__file__)), *args], check=True, stdout=subprocess.PIPE, **kwargs)

  if subprocess.run(["git", "-C", os.path.dirname(os.path.abspath(__file__)), "cat-file", "-e", commit], stderr=subprocess.DEVNULL).returncode != 0:
    git("fetch", "-q", "origin", commit)
  at = int(git("show", "-s", "--format=%ct", commit).stdout)
  if here and at <= os.path.getmtime(here[-1]):  # formats only grow, the newest reads all before it
    return
  making = f"{HOME}/making_{commit[:9]}"
  shutil.rmtree(making, ignore_errors=True)
  os.makedirs(f"{making}/car")
  with subprocess.Popen(["git", "-C", git("rev-parse", "--show-toplevel", text=True).stdout.strip(), "archive", commit, "openpilot/cereal"],
                        stdout=subprocess.PIPE) as p, tarfile.open(fileobj=p.stdout, mode="r|") as t:
    t.extractall(making, filter="data")
  opendbc = git("rev-parse", f"{commit}:opendbc_repo", text=True).stdout.strip()
  with urllib.request.urlopen(f"https://raw.githubusercontent.com/adventure-gpt/opendbc/{opendbc}/opendbc/car/car.capnp", timeout=30) as r:
    car = r.read()
  with open(f"{making}/car/car.capnp", "wb") as f:
    f.write(car)
  os.rename(making, f"{HOME}/src_{commit[:9]}")
  os.utime(f"{HOME}/src_{commit[:9]}", (at, at))
  print(f"formats of {commit[:9]} fetched, the build of {drive}", flush=True)


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("drives", nargs="*")
  p.add_argument("--new", action="store_true", help="every drive without a review")
  p.add_argument("--pictures", type=int, default=12, help="strips of the road for this many of the worst")
  p.add_argument("--dream", metavar="FILE", help="also add the worst to Dream Drive's seeds/audit.json")
  p.add_argument("--print", action="store_true", help="show the two rankings here too")
  args = p.parse_args()
  drives = args.drives + ([n for n in known() if not os.path.exists(f"{HOME}/reviews/{n}/score.json")] if args.new else [])
  if "AUDIT_SCHEMA" not in os.environ and formats():
    if drives:
      try:
        format_of_the_build(max(drives))
      except Exception as e:  # without a network the newest formats that are here have to do
        print(f"no formats of the build of {max(drives)}: {type(e).__name__}: {e}", flush=True)
    os.environ["AUDIT_SCHEMA"] = formats()[-1]
  if args.new:
    for name, paths in short_only().items():
      print(f"{name}: {glance(paths)}", flush=True)
  if not drives:
    print("nothing new" if args.new else p.format_usage())
  failed = 0
  for drive in drives:
    try:
      out = review(drive, args.pictures, args.dream)
      failed += out is None
      if out and args.print and os.path.exists(f"{out}/report.md"):
        with open(f"{out}/report.md", encoding="utf8") as f:
          print(f.read().split("## Against")[0])
    except Exception as e:  # the next drive still gets its review
      failed += 1
      print(f"{drive}: {type(e).__name__}: {e}", flush=True)
      if len(drives) == 1:
        raise
  return min(failed, 1)


if __name__ == "__main__":
  sys.exit(main())
