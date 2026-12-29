#!/usr/bin/env python3
"""tight.py FIRST LAST RLOG...: every sound of the tight turn warning in those files of one drive (in order), which turns were told at that moment, and
how far the wheel really went until the car was past the first of them."""

import sys
from concurrent.futures import ProcessPoolExecutor


def one(p):
  from openpilot.tools.lib.logreader import LogReader

  out = []
  t0 = None
  m = int(p.split("/")[-2])
  turns = []
  v = 0
  hist = []
  heard = False
  for e in LogReader(p, sort_by_time=True):
    t = e.logMonoTime * 1e-9
    t0 = t0 or t
    w = e.which()
    if w == "carState":
      v = e.carState.vEgo
      hist.append((t - t0, e.carState.steeringAngleDeg, v))
    elif w == "whiskersNavState":
      turns = [(x.start, x.end, x.steeringAngle, x.tight) for x in e.whiskersNavState.turns]
    elif w == "selfdriveState":
      s = e.selfdriveState
      h = ("tightTurn" in s.alertType) and str(s.alertSound) != "none"
      if h and not heard:
        out.append((m, t - t0, v, [(round(a), round(d), tg) for a, b, d, tg in turns if tg and b > 0][:3]))
      heard = h
  return m, out, hist


if __name__ == "__main__":
  F = sorted(sys.argv[3:], key=lambda p: int(p.split("/")[-2]))
  a, b = map(int, sys.argv[1:3])
  with ProcessPoolExecutor(3) as ex:
    R = sorted(ex.map(one, F[a:b]))
  allh = {m: h for m, _, h in R}
  for m, o, h in R:
    for mm, t, v, tu in o:
      # the wheel's real extreme from now until the car has driven past the announced turn
      s = 0
      H = [(m,) + x for x in h if x[0] >= t] + [(m + 1,) + x for x in allh.get(m + 1, [])]
      lim = (tu[0][0] + 50) if tu else 250
      mx = 0
      for x in H:
        s += x[3] * 0.01
        mx = max(mx, abs(x[2]))
        if s > lim:
          break
      print(f"{mm}:{t:04.1f} {v * 2.237:.0f} mph, tight turns told (m ahead, wheel): {tu}; wheel really at most {mx:.0f}")
