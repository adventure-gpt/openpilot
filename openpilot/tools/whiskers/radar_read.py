#!/usr/bin/env python3
"""Reads the Sonata's radar settings over diagnostics. It only reads: nothing in the radar or the car is changed.

On the comma, over SSH, parked, ignition on, engine off, WhiskersPilot stopped (tmux kill-session -t comma):

  python openpilot/tools/whiskers/radar_read.py

It says whether the radar reports the objects it sees, and whether upstream's script may switch that on: docs/whiskerspilot/RADAR.md.
Every run writes a new file and never replaces an old one, so the first keeps the original values. Later runs list what changed since.

Another reason: a radar told to leave the factory cruise out and keep the emergency braking would make extra hardware unnecessary. Whether
this radar has such a setting is unknown. Give Claude the file it writes. See docs/whiskerspilot/AEB.md.
"""
import argparse
import importlib.util
import json
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from opendbc.car.structs import CarParams
from opendbc.car.uds import MessageTimeoutError, NegativeResponseError, UdsClient

RADAR = 0x7D0
SESSION = 0x07  # the one upstream's hyundai_enable_radar_points.py reads this radar with
RANGES = (range(0x0300), range(0xF000, 0xF200))
NOT_THERE = 0x31  # "request out of range"
FIRMWARE, POINTS = "0xf100", "0x0142"
SCRIPT = Path(__file__).parents[3] / "tools/scripts/car/hyundai_enable_radar_points.py"


def known_radars() -> dict:
  """Upstream's list of radars: firmware to the setting's factory value and the one that reports objects"""
  spec = importlib.util.spec_from_file_location("hyundai_enable_radar_points", SCRIPT)
  assert spec is not None and spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module.SUPPORTED_FW_VERSIONS


def judge(found: dict[str, str]) -> tuple[bool, str]:
  """Whether upstream's script may be used on this radar, and what to say about it. The script writes before it looks whether the old value was
  the factory one, and --default writes the value from its list, not the one that was there. So both have to be known beforehand."""
  firmware, value = bytes.fromhex(found.get(FIRMWARE, "")), found.get(POINTS)
  if value is None:
    return False, f"Object reports: UNKNOWN, the radar didn't give setting {POINTS}. Don't use upstream's script"
  known = known_radars().get(firmware)
  if known is None:
    return False, f"Object reports: UNKNOWN. {POINTS} is {value}, and upstream's script doesn't know this radar ({firmware!r}). Don't use the script"
  if value == known.tracks_enabled.hex():
    return False, f"Object reports: ON ({POINTS} is {value}). Nothing to change"
  if value != known.default_config.hex():
    return False, f"Object reports: UNKNOWN. {POINTS} is {value}, neither the factory value nor the one for reports. Don't use upstream's script: " + \
                  "it would overwrite this value and couldn't bring it back"
  return True, f"Object reports: OFF ({POINTS} is {value}, the factory value). Upstream's script knows this radar and can switch them on and back"


def free_name(out: Path) -> Path:
  names = (out if n == 1 else out.with_stem(f"{out.stem}-{n}") for n in range(1, 1000))
  return next(name for name in names if not name.exists())


def changes(before: dict[str, str], now: dict[str, str]) -> list[str]:
  return [f"{i}: {before.get(i, 'not there')} -> {now.get(i, 'not there')}" for i in sorted(before.keys() | now.keys()) if before.get(i) != now.get(i)]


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
  parser.add_argument("--out", type=Path, default=Path("/data/radar_settings.json"))
  args = parser.parse_args()

  if subprocess.run(["pidof", "pandad"], capture_output=True).returncode == 0:
    sys.exit("WhiskersPilot is running. Stop it first: tmux kill-session -t comma")

  from panda import Panda
  with Panda() as panda:
    panda.set_safety_mode(CarParams.SafetyModel.elm327)
    uds = UdsClient(panda, RADAR, bus=args.bus, timeout=0.3)
    uds.diagnostic_session_control(SESSION)
    found, refused = read_all(uds, (i for r in RANGES for i in r))
  out = free_name(args.out)
  out.write_text(json.dumps({"found": found, "refused": refused}, indent=1))
  for data_id, data in found.items():
    print(data_id, data, "".join(chr(b) if 32 <= b < 127 else "." for b in bytes.fromhex(data)))
  print(f"{len(found)} values read, {len(refused)} refused, written to {out}. Restart the comma to go back to driving")
  if out != args.out:
    changed = changes(json.loads(args.out.read_text())["found"], found)
    print(f"Since {args.out}: " + ("; ".join(changed) or "nothing changed"))
  print(judge(found)[1])


if __name__ == "__main__":
  main()
