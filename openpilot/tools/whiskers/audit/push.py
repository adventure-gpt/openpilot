#!/usr/bin/env python3
"""push.py DIR FILE.npz...: every braking that Keep Up Speed pushed towards in the 10 s before it: what the braking was for, how much speed the push had
added, and whether the map had told that very reason while it still pushed (then it knew)."""

import sys

import numpy as np

import judge as J

total = {"push": 0.0, "known": 0.0, "unknown": 0.0}
for path in sys.argv[2:]:
  D, R, _ = J.read(sys.argv[1], path)
  a, v, S, n, push = R["a"], R["v"], R["S"], len(R["v"]), np.asarray(R["push"], float)
  brake = np.concatenate([[False], (a[1:] < -0.5) & (a[:-1] >= -0.5)])
  last = -999
  for e in np.flatnonzero(brake & ~R["gas"]):
    if e - last < 60:
      last = e
      continue
    last = e
    w = np.arange(max(e - 200, 0), e)
    w = w[(push[w] > 0.05) & ~R["gas"][w]]
    if not len(w):
      continue
    end = e + int(np.argmax(np.concatenate([a[e : e + 300] > -0.2, [True]])))
    why = [str(x) for x in R["reason"][e:end]]
    main = max(set(why), key=why.count)
    lead = np.median(R["lead"][e:end]) if (R["lead"][e:end] > 0).mean() > 0.5 else 0.0
    told = R["map_dist"][w] > 0
    at = S[w] + R["map_dist"][w]  # where the line is that the map told while it pushed
    known = told & (at < S[min(end, n - 1)] + 60)
    dt = J.DT
    gain = 2.237 * float(np.sum(np.maximum(a[w], 0)) * dt)
    j = R["i"][e]
    print(
      f"{D['route'] if 'route' in D else path.split('/')[-1][:8]} {int(D['minute'][j])}:{D['second'][j]:04.1f} brakes "
      + f"{a[e:end].min():+.2f} for {main}{f', car ahead {lead:.0f} m' if lead else ''}: "
      + f"pushed {len(w) * dt:.1f} s, at most {push[w].max():.2f}, until {(e - w[-1]) * dt:.1f} s before; "
      + f"{v[w[0]] * 2.237:.0f} -> {v[e] * 2.237:.0f} mph (+{gain:.1f} while pushing, set {R['set'][e] / 1.609:.0f}); "
      + f"map line told {known.sum() * dt:.1f} s of it{f', {np.min(R['map_dist'][w][known]):.0f} m ahead at the nearest' if known.any() else ''}"
    )
    total["known" if known.any() else "unknown"] += len(w) * dt
  total["push"] += float((push > 0.05).sum() * J.DT)
print({k: round(x, 1) for k, x in total.items()})
