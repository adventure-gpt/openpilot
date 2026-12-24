#!/usr/bin/env python3
"""The parked check before "Work the Car's Own Cruise Control" is tried on the road. It only reads.

On the 3X, in the car, parked, with the car on and the option on:
  cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/tools/whiskers/set_speed_check.py

It can't press the buttons: panda allows that only while the car's cruise is engaged, so the presses themselves show on the first curve.
"""
import time

from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.whiskers.set_speed import parked_check

WATCH = 10.0  # s


def main() -> int:
  stored = Params().get("CarParams")
  if not stored:
    print("NOT READY: the car isn't on, or wasn't recognized")
    return 1
  CP = messaging.log_from_bytes(stored, car.CarParams)
  sm = messaging.SubMaster(["pandaStates", "carState"])
  before, wrong, end = None, [], time.monotonic() + WATCH
  while time.monotonic() < end:
    sm.update(500)
    if sm.updated["pandaStates"]:
      states = list(sm["pandaStates"])
      if before is None and states:
        before = max(ps.safetyTxBlocked for ps in states)
      wrong += [w for w in parked_check(CP, states, before) if w not in wrong]
  if before is None:
    wrong.append("nothing from panda")
  if not sm.valid["carState"]:
    wrong.append("nothing valid from the car")
  elif not sm["carState"].standstill:
    wrong.append("the car is moving: park it")
  print("\n".join(f"NOT READY: {w}" for w in wrong) or "READY: the option is on in panda, and it blocked nothing for 10 seconds")
  return int(bool(wrong))


if __name__ == "__main__":
  raise SystemExit(main())
