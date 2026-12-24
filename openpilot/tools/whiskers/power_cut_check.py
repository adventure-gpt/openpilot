#!/usr/bin/env python3
"""What is left after the 3X loses power (WhiskersPilot, idea 31). For the operator or the architect, at the desk, with the 3X's plug in hand.

  python openpilot/tools/whiskers/power_cut_check.py          only says what it would do
  python openpilot/tools/whiskers/power_cut_check.py --run    do it: it asks for the plug to be pulled, waits, and looks

It never cuts power itself, changes nothing on the 3X and writes nothing there. Recording needs the device to be on the road (the car's ignition,
or a setup that imitates it); without that, the video part says that nothing was being recorded and the rest is still checked.
"""
import argparse
import json
import sys
import time

try:
  from openpilot.tools.whiskers.device import Unreachable, connect
except ImportError:  # run as a file
  from device import Unreachable, connect  # ty: ignore[import-not-found]

PYTHON = "cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python -"
STEPS = """What `--run` does, ten rounds of which answer idea 31:

1. Reads the state of the 3X: the newest recording and whether one is being written.
2. Asks you to pull the plug, and notes the device's clock until it stops answering.
3. Waits for you to plug it in again and for it to answer (up to five minutes).
4. Looks, only reading: every setting can be read, drive records and the settings backup parse, how many seconds of the last minute of video and
   log are missing, the software's git checkout is whole, and no half-installed update is waiting.
"""

PROBE = r'''
import json, os, subprocess, time
from pathlib import Path
import zstandard
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.whiskers import drive_records, drives

def size(path):
  return path.stat().st_size if path.is_file() else None

found = {"time": time.time(), "unreadable": [], "bad_records": [], "video": None}
params = Params()
for key in params.all_keys():
  try:
    params.get(key)
  except Exception as e:
    found["unreadable"].append("%s: %s" % (key, type(e).__name__))
for path in drive_records.folder().glob("*--*.json"):
  if not drive_records.read(path.stem):
    found["bad_records"].append(path.name)
backup = Path("/data/whiskers_settings_backup.json")
try:
  found["backup"] = "ok" if json.loads(backup.read_bytes())["settings"] is not None else "bad"
except FileNotFoundError:
  found["backup"] = "none"
except (ValueError, KeyError):
  found["backup"] = "spoiled"

segments = sorted((p for p in Path(Paths.log_root()).glob("*--*--*") if p.is_dir()), key=lambda p: p.stat().st_mtime)
if segments:
  last = segments[-1]
  lock = last / "rlog.lock"
  video = last / "qcamera.ts"
  log, unpacked = next((p for p in (last / "rlog.zst", last / "rlog") if p.is_file()), None), None
  if log is not None and log.suffix == ".zst":
    unpacked = 0
    try:
      with open(log, "rb") as f:
        reader = zstandard.ZstdDecompressor().stream_reader(f)
        while chunk := reader.read(1 << 20):
          unpacked += len(chunk)
    except zstandard.ZstdError:
      pass
  found["video"] = {"segment": last.name, "recording": lock.is_file(), "began": lock.stat().st_mtime if lock.is_file() else None,
                    "seconds": drives.video_duration(str(video)) if video.is_file() else 0.0, "qcamera": size(video),
                    "fcamera": size(last / "fcamera.hevc"), "log": size(log) if log else None, "unpacked": unpacked}

git = subprocess.run(["git", "-C", "/data/openpilot", "fsck", "--connectivity-only", "--no-dangling"], capture_output=True, text=True)
found["git"] = "ok" if git.returncode == 0 else git.stderr.strip()[-500:]
found["update"] = {"waiting": os.path.exists("/data/safe_staging/finalized/.overlay_consistent"),
                   "old_left": os.path.isdir("/data/safe_staging/old_openpilot")}
print(json.dumps(found))
'''


def seconds_lost(video: dict | None, cut: float) -> float | None:
  """How much of the last minute that was being written isn't in the file. None if nothing was being recorded."""
  if not video or not video["recording"] or video["began"] is None:
    return None
  return max(0.0, cut - video["began"] - video["seconds"])


def report(after: dict, cut: float) -> tuple[bool, str]:
  problems = []
  if after["unreadable"]:
    problems.append(f"settings that can't be read: {', '.join(after['unreadable'])}")
  if after["bad_records"]:
    problems.append(f"drive records that can't be read: {', '.join(after['bad_records'])}")
  if after["backup"] == "spoiled":
    problems.append("the settings backup is spoiled")
  if after["git"] != "ok":
    problems.append(f"the software's checkout is damaged: {after['git']}")
  lines = [f"settings and records: {'fine' if not problems else 'see below'}", f"settings backup: {after['backup']}",
           f"update waiting: {after['update']['waiting']}, old version left over: {after['update']['old_left']}"]
  lost = seconds_lost(after["video"], cut)
  if lost is None:
    lines.append("video: nothing was being recorded")
  else:
    video = after["video"]
    lines.append(f"video: {video['seconds']:.1f} s of the last minute are there, {lost:.1f} s are missing ({video['segment']})")
    lines.append(f"log: {video['log']} bytes, {video['unpacked']} readable after unpacking")
    if lost > 5:
      problems.append(f"{lost:.0f} seconds of video were lost")
  return not problems, "\n".join(lines + [f"PROBLEM: {p}" for p in problems])


def look(device) -> dict:
  return json.loads(device.run("bash", "-c", PYTHON, stdin=PROBE.encode()))


def wait_until_gone(device, now=time.monotonic, sleep=time.sleep) -> float:
  """The device's clock at its last answer."""
  last, deadline = None, now() + 300
  while now() < deadline:
    try:
      last = float(device.run("date", "+%s.%N"))
    except Unreachable:
      if last is not None:
        return last
    sleep(0.5)
  raise SystemExit("the plug wasn't pulled")


def wait_until_back(device, now=time.monotonic, sleep=time.sleep) -> None:
  deadline = now() + 300
  while now() < deadline:
    try:
      device.run("true")
      return
    except Unreachable:
      sleep(3)
  raise SystemExit("it isn't back after five minutes")


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--host", help="address of the 3X. It is remembered, and shared with device.py")
  parser.add_argument("--port", type=int, default=22)
  parser.add_argument("--key", help="private SSH key, normally ~/.ssh/whiskerspilot_3x")
  parser.add_argument("--run", action="store_true", help="really do it. Without this, only says what it would do")
  args = parser.parse_args(argv)
  if not args.run:
    print(STEPS)
    return 0
  device = connect(args)
  before = look(device)
  print("recording" if before["video"] and before["video"]["recording"] else "nothing is being recorded")
  print("Pull the plug now.")
  cut = wait_until_gone(device)
  print("It is off. Plug it in again.")
  wait_until_back(device)
  time.sleep(30)  # WhiskersPilot starts and puts its house in order
  ok, text = report(look(device), cut)
  print(text)
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())
