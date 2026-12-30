#!/usr/bin/env python3
"""trace.py RUN.npz...: one approach meter by meter: what the model, the plan, the rule and the map said. File names as in pair.py."""

import sys
import numpy as np
import measure as M
import json

for f in sys.argv[1:]:
  z = np.load(f, allow_pickle=True)
  v, r, m, s = f.split("/")[-1][:-4].split("-")[:4]
  D = M.load("x", r)
  sec = [
    float(p[1].split(":")[1])
    for p in json.load(open("truth.json"))["places"]
    if p[0] == r and int(p[1].split(":")[0]) == int(m) and int(float(p[1].split(":")[1])) == int(s)
  ][0]
  S0 = float(D["dist"][np.flatnonzero((D["minute"] == int(m)) & (np.abs(D["second"] - sec) < 0.06))[0]])
  S = z["S"]
  print("==", f)
  last = None
  for d in list(range(150, 40, -15)) + [40, 32, 25, 20, 15, 12, 9, 6, 4, 2, 0, -2, -4, -6, -8]:
    i = int(np.searchsorted(S, S0 - d))
    if i >= len(S) or i == last or i == 0:
      continue
    last = i
    print(
      f"   {d:4} m t {z['t'][i] - z['t'][0]:5.1f}: {z['v'][i] * 2.237:4.1f} mph (driver {z['v_rec'][i] * 2.237:4.1f}), a "
      + f"{z['a'][i]:+.2f} plan {z['a_plan'][i]:+.2f} model {z['a_model'][i]:+.2f} src {z['src'][i][:8]} rule "
      + f"{z['reason'][i]:8} stop {int(z['stopping'][i])}@{z['stop_at'][i]:.0f} hold {int(z['holding'][i])} low "
      + f"{z['low'][i] * 2.237:4.1f} mph@{z['lowx'][i]:.0f} m; map {z['map_kind'][i]} {z['map_dist'][i]:.0f} sure "
      + f"{int(z['map_sure'][i])}; car {z['lead'][i]:.0f}"
    )
