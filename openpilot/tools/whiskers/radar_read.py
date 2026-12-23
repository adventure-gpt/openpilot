#!/usr/bin/env python3
"""Reads the Sonata's radar settings over diagnostics. It only reads: nothing in the radar or the car is changed.

On the comma, over SSH, parked, ignition on, engine off, WhiskersPilot stopped (tmux kill-session -t comma):

  python openpilot/tools/whiskers/radar_read.py

Why: a radar told to leave the factory cruise out and keep the emergency braking would make extra hardware unnecessary. Whether
this radar has such a setting is unknown. Give Claude the file it writes. See docs/whiskerspilot/AEB.md.
"""
import argparse
import json
import subprocess
import sys
from collections.abc import Iterable

from opendbc.car.structs import CarParams
from opendbc.car.uds import MessageTimeoutError, NegativeResponseError, UdsClient

RADAR = 0x7D0
SESSION = 0x07  # the one upstream's hyundai_enable_radar_points.py reads this radar with
RANGES = (range(0x0300), range(0xF000, 0xF200))
NOT_THERE = 0x31  # "request out of range"


def read_all(uds, ids: Iterable[int]) -> tuple[dict[str, str], dict[str, str]]:
  found, refused = {}, {}
  silent = 0
  for data_id in ids:
    try:
      found[f"{data_id:#06x}"] = bytes(uds.read_data_by_identifier(data_id)).hex()
      silent = 0
    except NegativeResponseError as e:
      silent = 0
      if e.error_code != NOT_THERE:
        refused[f"{data_id:#06x}"] = str(e)
    except MessageTimeoutError:
      silent += 1
      if silent == 5:
        raise SystemExit("the radar doesn't answer. Is the ignition on?") from None
  return found, refused


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--bus", type=int, default=0, help="2 when the radar was moved to the camera side of the harness")
  parser.add_argument("--out", default="/data/radar_settings.json")
  args = parser.parse_args()

  if subprocess.run(["pidof", "pandad"], capture_output=True).returncode == 0:
    sys.exit("WhiskersPilot is running. Stop it first: tmux kill-session -t comma")

  from panda import Panda
  with Panda() as panda:
    panda.set_safety_mode(CarParams.SafetyModel.elm327)
    uds = UdsClient(panda, RADAR, bus=args.bus, timeout=0.3)
    uds.diagnostic_session_control(SESSION)
    found, refused = read_all(uds, (i for r in RANGES for i in r))
  with open(args.out, "w") as f:
    json.dump({"found": found, "refused": refused}, f, indent=1)
  for data_id, data in found.items():
    print(data_id, data, "".join(chr(b) if 32 <= b < 127 else "." for b in bytes.fromhex(data)))
  print(f"{len(found)} values read, {len(refused)} refused, written to {args.out}. Restart the comma to go back to driving")


if __name__ == "__main__":
  main()
