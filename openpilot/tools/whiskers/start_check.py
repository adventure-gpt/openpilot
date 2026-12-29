#!/usr/bin/env python3
"""When "Where to?" made room for the road, in recorded drives (WhiskersPilot). To see after a drive whether that was too early or too late.

  python openpilot/tools/whiskers/start_check.py /data/media/0/realdata/00000003--54b391e488--*     # on the 3X, or any folder with rlogs

The messages of each drive's first minutes go through the real ui_state and the real DriveStart (selfdrive/ui/whiskers/drive_start.py), at the
screen's 20 frames a second. It says nothing about where the car is.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from pathlib import Path
from unittest import mock

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix

FRAME = 0.05  # s
SEGMENTS = 3  # minutes of each drive that are looked at
ROLLING = 0.3  # m/s


def follow(messages: Iterable) -> dict:
  """What the screen would have done. Times are in seconds since the car was switched on."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.whiskers.drive_start import DriveStart
  ui_state.sm = messaging.SubMaster(ui_state.sm.services)
  ui_state.started, ui_state.ignition, ui_state.navigation_enabled = False, False, True
  ui_state.panda_type = messaging.new_message("pandaStates", 1).pandaStates[0].pandaType
  drive, now, batch = DriveStart(Params()), None, {}
  seen = {"on": None, "shown": 0.0, "rolled": None, "room": None, "meters": 0.0, "back": False}

  def frame() -> None:
    with mock.patch("time.monotonic", lambda: now):
      ui_state.sm.update_msgs(now, list(batch.values()))
      ui_state._update_state()
      drive.update()
    car = ui_state.sm["carState"]
    if not ui_state.started:
      return
    if seen["on"] is None:
      seen["on"] = now
    since = now - seen["on"]
    if drive.parked:
      seen["shown"] += FRAME
      seen["meters"] += car.vEgo * FRAME
      seen["back"] |= seen["room"] is not None
      if seen["rolled"] is None and car.vEgo >= ROLLING:
        seen["rolled"] = since
    elif drive.driving and seen["room"] is None:
      seen["room"] = since
      seen.update(gear=str(car.gearShifter), speed=float(car.vEgo), engaged=bool(ui_state.sm["selfdriveState"].enabled))

  for message in messages:
    at = message.logMonoTime / 1e9
    if now is None:
      now = at + FRAME
    while at > now:
      frame()
      now, batch = now + FRAME, {}
    if (service := message.which()) in ui_state.sm.services:
      batch[service] = message  # the newest of each, as the screen gets them
  if now is not None:
    frame()
  return seen


def describe(seen: dict) -> str:
  if seen["on"] is None:
    return "the car was never on"
  text = f"asked for {seen['shown']:.1f} s"
  if seen["room"] is None:
    return text + ", and the car wasn't driven"
  rolled = f", {seen['room'] - seen['rolled']:.1f} s and {seen['meters']:.0f} m after it first rolled" if seen["rolled"] is not None else ""
  text += f", made room at {seen['speed'] * 2.23694:.1f} mph in {seen['gear']}{' (engaged)' if seen['engaged'] else ''}{rolled}"
  return text + (". IT CAME BACK DURING THE DRIVE" if seen["back"] else "")


def main() -> int:
  from openpilot.tools.lib.logreader import LogReader
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("segments", type=Path, nargs="+", help="folders of segments, each with an rlog")
  parser.add_argument("--minutes", type=int, default=SEGMENTS)
  args = parser.parse_args()
  drives: dict[str, dict[int, Path]] = {}
  for folder in args.segments:
    name, _, number = folder.name.rpartition("--")
    if number.isdigit() and (found := [log for log in (folder / "rlog.zst", folder / "rlog") if log.is_file()]):
      drives.setdefault(name, {})[int(number)] = found[0]
  failed = False
  for name, logs in sorted(drives.items()):
    with OpenpilotPrefix():
      seen = follow(m for number in range(args.minutes) if number in logs for m in LogReader(str(logs[number]), sort_by_time=True))
    print(f"{name}: {describe(seen)}", flush=True)
    failed |= seen["back"]
  if not drives:
    print("no rlogs in there")
  return int(failed or not drives)


if __name__ == "__main__":
  sys.exit(main())
