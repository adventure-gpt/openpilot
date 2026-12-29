#!/usr/bin/env python3
"""lead_cases.py FULL EYE RLOG OUT.npz M:SS-M:SS...: cuts pieces out of a drive for leadloop.py. FULL, EYE: what full.py and second_eye.py wrote, RLOG: any
log of the drive, for the car's own parameters."""

import sys

import numpy as np

from openpilot.tools.whiskers.audit import faults
from openpilot.tools.whiskers.audit.cars import second_eye
from openpilot.tools.whiskers.audit.drive import MPH, Drive
from openpilot.tools.whiskers.audit.logs import read


def seconds(text):
  a, b = text.split(":")
  return int(a) * 60 + float(b)


def filled(x):
  ok = np.flatnonzero(np.isfinite(x))
  return np.interp(np.arange(len(x)), ok, x[ok]) if len(ok) else x


def main():
  full, eye, rlog, out = sys.argv[1:5]
  d = Drive(full)
  second_eye(d, eye)
  faults.prepare(d)
  car = next(m.as_builder().to_bytes() for _, m in read(rlog) if m.which() == "carParams")
  switches = {k: v == "1" for k, v in d.info["params"].items() if k.startswith("Whiskers") and v in ("0", "1")}
  cases = []
  for piece in sys.argv[5:]:
    a, b = (d.at(seconds(x)) for x in piece.split("-"))
    s = slice(a, b)
    c = {k: d.c[k][s].copy() for k in "v dist r1_on r1_d r1_v r1_a r1_tau r1_p eye_d eye_v m_a m_stop set auto".split()}
    c.update(
      a=d.smooth_a[s].copy(), cmd=d.cmd_a[s].copy(), mood=d.personality[s].astype(int), plan=d.plan[s].astype(float), params=switches, name=piece.split("-")[0]
    )
    c.update({k: filled(d.c[k][s]) for k in ("true_d", "true_v", "true_a")})
    foot = np.flatnonzero(d.on("brake")[s])
    until = max(s.start + (foot[0] if len(foot) else b - a), a + 41)
    rel = d.v - np.nan_to_num(d.true_v, nan=1e3)
    ttc = np.where(rel > 0.5, d.true_d / np.maximum(rel, 0.01), 99)[a + 40 : until]
    c["recorded"] = {
      "hardest": round(float(-d.smooth_a[a + 40 : until].min()), 2),
      "ttc": round(float(np.nanmin(ttc)), 1),
      "driver_braked_after": round(float(foot[0] * 0.05), 1) if len(foot) else None,
    }
    c["what"] = f"{d.v[a] * MPH:.0f} mph, {d.true_d[a]:.0f} m behind"
    cases.append(c)
  np.savez_compressed(out, cases=np.array(cases, dtype=object), car=np.array(car, dtype=object))
  print(len(cases), "pieces ->", out)


if __name__ == "__main__":
  main()
