#!/usr/bin/env python3
"""stops.py DIR NAME...: what the virtual car did at every stop sign and red light of truth.json, one column per folder of runs (ro/NAME/*.npz of rollout.py, or
looplong.py's). Meters are from where the real car's camera stood: + is past it, and drivers stand 0 to 4 m before the line."""
import glob
import json
import os
import sys

import numpy as np

import measure as M
from measure import MPH


def runs(folder):
  out = []
  for f in sorted(glob.glob(f"{folder}/*.npz")):
    z = np.load(f, allow_pickle=True)
    if "rows" in z.files:      # looplong.py: its places count from its first minute
      cols = list(z["cols"])
      out.append((str(z["drive"])[:8], int(str(z["first"])), {k: z["rows"][:, cols.index(k)].astype(float) for k in ("S", "v", "a")}))
    else:
      out.append((str(z["route"])[:8], None, {k: z[k].astype(float) for k in ("S", "v", "a")}))
  return out


def main():
  folder, names = sys.argv[1], sys.argv[2:]
  truth = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "truth.json")))["places"]
  drives, all_runs, sums = {}, {n: runs(n if os.path.isdir(n) else f"ro/{n}") for n in names}, {n: [0, 0] for n in names}
  print(" " * 20 + " | ".join(f"{n[-28:]:28}" for n in names))
  for route, at, kind in truth:
    if kind not in ("sign", "light"):
      continue
    if route not in drives:
      drives[route] = M.load(folder, route)
    D = drives[route]
    minute, second = int(at.split(":")[0]), float(at.split(":")[1])
    here = np.flatnonzero((D["minute"] == minute) & (np.abs(D["second"] - second) < .1))
    if not len(here):
      continue
    place, line = float(D["dist"][here[0]]), []
    for n in names:
      text = "--"
      for r, first, c in all_runs[n]:
        if r != route:
          continue
        zero = 0.0 if first is None else float(D["dist"][np.flatnonzero(D["minute"] >= first)[0]])
        S = c["S"] + zero
        w = np.flatnonzero((S > place - 40) & (S < place + 12))
        if not len(w) or (S.max() < place + 5 and c["v"][w].min() > .5):    # it ended before the place
          continue
        q = w[int(np.argmin(c["v"][w]))]
        stopped = c["v"][q] < .3
        text = f"{'stops' if stopped else 'ROLLS'} {c['v'][q] * MPH:4.1f} mph {S[q] - place:+5.1f} m {c['a'][(S > place - 150) & (S < place + 5)].min():+.1f}"
        sums[n][0] += stopped
        sums[n][1] += 1
        break
      line.append(f"{text:28}")
    print(f"{route[-1]} {at:>8} {kind:6}  " + " | ".join(line))
  print(" " * 20 + " | ".join(f"{f'{a} of {b} complete':28}" for a, b in sums.values()))


if __name__ == "__main__":
  main()
