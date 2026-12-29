#!/usr/bin/env python3
"""second_eye.py OUT RLOG...: what the Sonata's own front camera says about the cars ahead, from the raw CAN in the logs. A second witness: nothing in
WhiskersPilot uses it (WhiskersFactoryCameraLead is off), so it can be compared with the 3X's camera.

One .npz per minute: t of each list (33 a second) and the ten objects in it: number, kind, m ahead, m to the left, m/s over ground.
The layout is the one that sunnypilot/opendbc#541 published and docs/whiskerspilot/RADAR.md checked. Also the brakes' own pressure, from ESP12."""

import os
import sys
import time

import numpy as np

from openpilot.tools.whiskers.audit.logs import read

FIRST, PLACES = 0x238, 10


def thing(d):
  number = d[7] >> 1 & 0x3F
  return (number, d[1] & 7, (d[0] << 4 | d[1] >> 4) * 0.1, (d[2] << 4 | d[3] >> 4) * -0.05 + 102.4, (d[4] << 4 | d[5] >> 4) * 0.05 - 100.0)


def one(path, dst):
  t, lists, pressure = [], [], []
  now = np.zeros((PLACES, 5))
  last = FIRST + 3 * (PLACES - 1)
  for at, m in read(path):
    if m.which() != "can":
      continue
    for c in m.can:
      a = c.address
      if c.src == 1 and FIRST <= a <= last and (a - FIRST) % 3 == 0:
        now[(a - FIRST) // 3] = thing(c.dat)
        if a == last:
          t.append(at * 1e-9)
          lists.append(now.copy())
      elif c.src == 0 and a == 0x220:
        d = c.dat
        pressure.append((at * 1e-9, int.from_bytes(d, "little") >> 26 & 0xFFF))
  tmp = dst + ".tmp.npz"
  np.savez_compressed(tmp, t=np.array(t), things=np.array(lists, np.float32), pressure=np.array(pressure))
  os.replace(tmp, dst)
  return len(t)


def main():
  out = sys.argv[1]
  os.makedirs(out, exist_ok=True)
  for path in sys.argv[2:]:
    parts = path.replace("\\", "/").split("/")
    name = f"{parts[-4]}--{parts[-2]}" if parts[-3] == "files" else parts[-2]
    dst = f"{out}/{name}.npz"
    if not os.path.exists(dst):
      t0 = time.monotonic()
      print(name, one(path, dst), f"{time.monotonic() - t0:.0f} s", flush=True)


if __name__ == "__main__":
  main()
