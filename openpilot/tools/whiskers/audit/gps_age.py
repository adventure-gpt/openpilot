#!/usr/bin/env python3
"""gps_age.py DIR ROUTE...: how old a GPS position is when it arrives. Where the car's speed changes, the way between two positions differs from the way
driven by the wheels in the same time by (age) x (change of speed): fitted over all pairs 5 to 12 s apart on roads that are nearly straight."""

import sys

import numpy as np

import measure as M

for route in sys.argv[2:]:
  D = M.load(sys.argv[1], route)
  lat, lon, s, v, part = D["gps_lat"], D["gps_lon"], D["dist"], D["v"], np.cumsum(D["gap"])
  new = np.flatnonzero(np.concatenate([[False], (np.diff(lat) != 0) | (np.diff(lon) != 0)]) & (lat != 0))
  x, y = lon * 111320 * np.cos(np.radians(np.median(lat[new]))), lat * 110950
  turned = np.concatenate([[0], np.cumsum(np.abs(D["curv"][:-1]) * v[:-1] * 0.05)])
  A, B = [], []
  for n in range(5, 13):
    a, b = new[:-n], new[n:]
    ok = (part[a] == part[b]) & (turned[b] - turned[a] < 0.12) & (v[a] > 3) & (v[b] > 3) & (b - a < 20 * (n + 2))
    a, b = a[ok], b[ok]
    A.append(np.column_stack([s[b] - s[a], v[b] - v[a]]))
    B.append(np.hypot(x[b] - x[a], y[b] - y[a]))
  A, B = np.concatenate(A), np.concatenate(B)
  for _ in range(4):
    c = np.linalg.lstsq(A, B, rcond=None)[0]
    left = B - A @ c
    keep = np.abs(left) < 3 * np.median(np.abs(left)) + 0.5
    A, B = A[keep], B[keep]
  strong = np.abs(A[:, 1]) > 4
  each = -(B[strong] - A[strong, 0] * c[0]) / A[strong, 1]
  print(
    f"{route}: {len(B)} pairs; wheels x {c[0]:.4f}; a position is {-c[1]:.2f} s old when it arrives (middle half of the pairs with strong speed change: "
    + f"{np.percentile(each, 25):.2f} to {np.percentile(each, 75):.2f} s); positions every {np.median(np.diff(new)) * 0.05:.2f} s"
  )
