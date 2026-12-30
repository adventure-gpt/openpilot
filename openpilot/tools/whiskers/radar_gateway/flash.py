#!/usr/bin/env python3
"""Builds the radar gateway's firmware and puts it on a red panda. UNTESTED ON HARDWARE, see docs/whiskerspilot/AEB.md.

  python openpilot/tools/whiskers/radar_gateway/flash.py            # build and flash the one red panda on this computer's USB
  python openpilot/tools/whiskers/radar_gateway/flash.py --status   # what the gateway is doing

Run it on a computer, not on the comma: WhiskersPilot puts its own firmware on every panda it finds, so never plug the gateway's
USB into the comma. A panda fresh from the shop takes only comma's firmware until panda/board/recover.py has been run on it once.
"""
import argparse
import struct
import subprocess
import tempfile
from pathlib import Path

from panda import Panda


def read_state(p: Panda) -> dict[str, int]:
  names = ("flags", "held_back", "passed_to_car", "faults", "passed_to_radar", "asleep", "no_room", "radar_faults")  # as in main.c
  return dict(zip(names, struct.unpack("<8I", p._handle.controlRead(Panda.REQUEST_IN, 0xba, 0, 0, 32)), strict=True))


def status(p: Panda) -> str:
  s = read_state(p)
  flags = s["flags"]
  return "\n".join([
    f"firmware               {p.get_version()}",
    f"in the wires           {'yes' if flags & 1 else 'NO: the relay joins the car and the radar'}",
    f"radar                  {'awake' if flags & 8 else 'NOT awake: the car' + chr(39) + 's messages stay here'}",
    f"radar's FCA11          {'heard' if flags & 4 else 'NOT heard'}, {s['radar_faults']} times with a fault",
    f"WhiskersPilot's SCC12  {'heard, holding back the radar' + chr(39) + 's' if flags & 2 else 'not heard, everything passes'}",
    f"held back              {s['held_back']} messages, passed to the car {s['passed_to_car']}",
    f"to the radar           {s['passed_to_radar']} messages, kept from it asleep {s['asleep']}, for want of room {s['no_room']}",
    f"faults                 {s['faults']:#x}",
  ])


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--status", action="store_true")
  args = parser.parse_args()

  with Panda() as p:
    if p.get_type() != Panda.HW_TYPE_RED_PANDA:
      raise SystemExit("this is not a red panda")
    if not args.status:
      with tempfile.TemporaryDirectory() as folder:
        subprocess.run([Path(__file__).with_name("build.sh"), folder], check=True)
        p.flash(f"{folder}/gateway.bin.signed")
    elif not p.get_version().startswith("WhiskersGateway"):
      raise SystemExit(f"this panda runs {p.get_version()}, not the gateway")
    print(status(p))


if __name__ == "__main__":
  main()
