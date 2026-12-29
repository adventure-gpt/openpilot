#!/usr/bin/env python3
"""mapcheck.py MAP.sqlite TREE SIGNALS_OR_NPZ_DIR ROUTE...: what the map file tells along the road that was really driven, against what was really there
(truth.json).

TREE holds map_details.py and road_ahead.py of the version under test. Without a route, as mapinfod does it: the road under the car, followed as far
as that is clear."""

import json
import os
import sys
import types
from pathlib import Path

import numpy as np

import measure as M

HERE = os.path.dirname(os.path.abspath(__file__))


def tree(folder):
  for n in ("openpilot", "openpilot.selfdrive", "openpilot.selfdrive.navigation"):
    m = types.ModuleType(n)
    m.__path__ = [folder]
    sys.modules[n] = m
  from openpilot.selfdrive.navigation import map_details, road_ahead

  return map_details, road_ahead


def main():
  md, ra = tree(sys.argv[2])
  details = md.MapDetails(Path(sys.argv[1]))
  truth = json.load(open(f"{HERE}/truth.json"))["places"]
  all_passed = []
  for route in sys.argv[4:]:
    D = (M.load_signals if "signals" in sys.argv[3] else M.load)(sys.argv[3], route)
    lat, lon = D["gps_lat"], D["gps_lon"]
    # course from the track itself: the logs' own bearing is not in all of them
    s = D["dist"]
    told, matched, looked, previous, heading = {}, 0, 0, None, None
    step = 20
    for i in range(0, len(s), step):
      if D["gap"][max(i - step, 0) : i + 1].any() or lat[i] == 0:
        previous = None
        continue
      k = min(int(np.searchsorted(s, s[i] - 15)), i - 26)  # the position comes once a second
      if k >= 0 and D["v"][i] > 3 and lat[k] != 0 and (lat[k], lon[k]) != (lat[i], lon[i]):
        heading = np.degrees(np.arctan2((lon[i] - lon[k]) * np.cos(np.radians(lat[i])), lat[i] - lat[k])) % 360
      if heading is None:
        continue
      looked += 1
      m = ra.match(details, lon[i], lat[i], heading, 20.0, previous)
      previous = (m.edge, m.direction) if m is not None else None
      if m is None:
        continue
      matched += 1
      for st in ra.stops_on(ra.follow(details, m)):
        where = s[i] + st.distance
        key = next((q for q in told if q[0] == st.kind and abs(q[1] - where) < 25), None)
        if key is None:
          key = (st.kind, where)
          told[key] = {"first": st.distance, "i": i, "faces": st.faces_us, "basis": st.basis, "ends": st.road_ends, "last": st.distance, "where": where, "n": 0}
        told[key].update(last=st.distance, where=where, faces=st.faces_us, basis=st.basis, ends=st.road_ends, li=i)
        told[key]["n"] += 1
    print(f"== {route}: on a mapped road {matched / max(looked, 1) * 100:.0f}% of {looked} looks, {s[-1] / 1609.34:.1f} mi")
    places = [(r, w, kind) for r, w, kind in truth if r == route[:8]]
    at_place = []
    for _, w, kind in places:
      a, b = w.split(":")
      f = np.flatnonzero((D["minute"] == int(a)) & (D["second"] >= float(b) - 0.06))
      at_place.append((s[f[0]] if len(f) else np.nan, w, kind))
    used = set()
    for where, w, kind in at_place:
      near = [(k, t) for k, t in told.items() if abs(t["where"] - where) < 30 and t["last"] < 60]
      used |= {k for k, _ in near}
      say = "; ".join(
        f"{md.KINDS[k[0]]}{' FACES US' if t['faces'] else ''} {md.BASES[t['basis']]}{' road ends' if t['ends'] else ''}, told from "
        + f"{t['first']:.0f} m, {t['where'] - where:+.0f} m"
        for k, t in near
      )
      print(f"   {w:>7} {kind:5} -> {say or 'NOTHING'}")
    # passed without stopping: the map said something and the car went through
    print("   told and driven past:")
    for k, t in sorted(told.items(), key=lambda q: q[1]["where"]):
      if k in used or t["last"] > 40 or k[0] == md.KINDS.index("railroad"):
        continue
      j = (s > t["where"] - 25) & (s < t["where"] + 10)
      if not j.any():
        continue
      slow = D["v"][j].min() * M.MPH
      q = int(np.searchsorted(s, t["where"]))
      turned = np.abs(D["curv"][max(q - 100, 0) : q + 100]).max() > 0.03
      print(
        f"      {M.at(D, min(q, len(s) - 1)):>7} {md.KINDS[k[0]]:9}{' FACES US' if t['faces'] else '         '} "
        + f"{md.BASES[t['basis']]:9}{' ends' if t['ends'] else '     '} slowest {slow:3.0f} mph{' turned' if turned else ''}, told from "
        + f"{t['first']:.0f} m, {t['n']} times"
      )
      all_passed.append(
        [route, int(D["minute"][min(q, len(s) - 1)]), float(D["second"][min(q, len(s) - 1)]), md.KINDS[k[0]], bool(t["faces"]), md.BASES[t["basis"]], slow]
      )
  json.dump(all_passed, open("passed.json", "w"))


if __name__ == "__main__":
  main()
