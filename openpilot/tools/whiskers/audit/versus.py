#!/usr/bin/env python3
"""versus.py DIR OLD NEW: the same road twice. Where the new one is worse: brakings that the old one didn't have, places passed slower, and sooner or
harder braking"""

import glob
import sys
import numpy as np
import judge as J

folder, old, new = sys.argv[1:4]


def grid(files):
  out = {}
  for f in files:
    D, R, _ = J.read(folder, f)
    r = str(np.load(f, allow_pickle=True)["route"])
    out.setdefault(r, []).append((D, R))
  return out


A, B = grid(sorted(glob.glob(f"ro/{old}/*.npz"))), grid(sorted(glob.glob(f"ro/{new}/*.npz")))
tot = [0, 0]
for r in A:
  D = A[r][0][0]
  s = D["dist"]
  q = np.arange(0, s[-1], 2.0)

  def by_place(parts, key, q=q):
    y = np.full(len(q), np.nan)
    for _, R in parts:
      S = np.maximum.accumulate(R["S"])
      w = (q >= S[0] + 80) & (q <= S[-1])
      y[w] = np.interp(q[w], S + np.arange(len(S)) * 1e-7, R[key].astype(float))
    return y

  va, vb, aa, ab = (by_place(A[r], "v"), by_place(B[r], "v"), by_place(A[r], "a"), by_place(B[r], "a"))
  ok = np.isfinite(va) & np.isfinite(vb)
  j = np.clip(np.searchsorted(s, q), 0, len(s) - 1)
  d = (vb - va) * 2.237
  fast = va > 8
  print(
    f"{r}: new slower by >3 mph on {np.mean(d[ok & fast] < -3) * 100:.1f}% of the road above 18 mph, faster by >3 on "
    + f"{np.mean(d[ok & fast] > 3) * 100:.1f}%; time {np.nansum(2 / np.maximum(va[ok], 1)):.0f} s -> "
    + f"{np.nansum(2 / np.maximum(vb[ok], 1)):.0f} s (standing left out)"
  )
  slow = ok & (d < -5)
  k = np.flatnonzero(np.diff(np.concatenate([[0], slow.astype(int), [0]])))
  for a, b in zip(k[::2], k[1::2], strict=False):
    if (b - a) * 2 < 40:
      continue
    m = a + int(np.nanargmin(d[a:b]))
    i = j[m]
    lead = D["lead"][j[a] : j[b - 1] + 1].mean() > 0.3
    near = D["brake"][max(j[a] - 100, 0) : min(j[b - 1] + 200, len(s) - 1)].any()
    why = {}
    for _, R in B[r]:
      w = (R["S"] >= q[a] - 60) & (R["S"] <= q[b - 1])
      for x in R["reason"][w].astype(str):
        why[x] = why.get(x, 0) + 1
    top = [x for x, _ in sorted(why.items(), key=lambda t: -t[1])][:3]
    print(
      f"   {int(D['minute'][i])}:{D['second'][i]:04.1f} slower over {(b - a) * 2} m, most {-d[m]:.0f} mph: "
      + f"{va[m] * 2.237:.0f} -> {vb[m] * 2.237:.0f} (driver {D['v'][i] * 2.237:.0f}, set {D['set'][i] / 1.609:.0f}); bend "
      + f"{np.abs(D['curv'][j[a] : j[b - 1] + 60]).max() * 1000:.0f}/km{'; car ahead' if lead else ''}{'; driver braked near' if near else ''}; by "
      + f"{'+'.join(top)}"
    )
