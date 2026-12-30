#!/usr/bin/env python3
"""judge.py DIR [--events] RUN.npz...: measures what a virtual car did (rollout.py's files, or looplong.py's) with the audit's own rules.

What was really there comes from truth.json (looked at in pictures) and from the recorded drive: bends by the curvature that was driven, set speeds,
other cars. The version under test has no say in what counts as a reason."""

import json
import os
import sys

import numpy as np

import measure as M

DT, MPH = 0.05, M.MPH
HERE = os.path.dirname(os.path.abspath(__file__))
OLD_REASONS = ["nothing", "even", "curve", "lead", "stop", "map", "light", "bend", "sign", "junction"]
cache = {}


def drive(folder, route):
  if route not in cache:
    D = M.load(folder, route)
    D["kap"] = np.abs(np.convolve(D["curv"], np.ones(11) / 11, "same"))
    places = []
    for r, w, kind in json.load(open(f"{HERE}/truth.json"))["places"]:
      if route.startswith(r):
        a, b = w.split(":")
        f = np.flatnonzero((D["minute"] == int(a)) & (D["second"] >= float(b) - 0.06))
        if len(f) and D["second"][f[0]] < float(b) + 1:
          places.append((D["dist"][f[0]], w, kind))
    D["places"] = places
    cache[route] = D
  return cache[route]


def read(folder, path):
  z = np.load(path, allow_pickle=True)
  if "rows" in z.files:  # looplong.py
    c = {n: z["rows"][:, k].astype(float) for k, n in enumerate(z["cols"])}
    D = drive(folder, str(z["drive"]))
    when = c["t_rec"] + float(z["t0"])
    j = np.clip(np.searchsorted(D["t"], when - 1e-3), 0, len(D["t"]) - 1)
    # their distance starts at 0 with the chunk; ours at the drive's start. The same place: where the recorded car was, and how far the virtual one is past it
    S0 = np.interp(when, D["t"], D["dist"])
    seen = {}
    for k, q in enumerate(j):
      seen.setdefault(int(q), c["S"][k])
    base = np.array([seen[int(q)] for q in j])
    R = {
      "t": c["t"],
      "S": S0 + np.clip(c["S"] - base, 0, 1.5),
      "v": c["v"],
      "a": c["a"],
      "i": j,
      "a_plan": c["a_plan"],
      "a_model": c["a_model"],
      "reason": np.array([OLD_REASONS[int(q)] for q in c["reason"]]),
      "holding": c["holding"] > 0,
      "stopping": c["stopping"] > 0,
      "push": c["push"],
      "set": c["vset"] * 3.6,
      "lat": c["lat"],
      "gas": c["gas_event"] > 0,
      "lead": c["lead"],
      "hint": c["hint"],
      "low": c["low"],
      "lowx": c["lowx"],
    }
    return D, R, str(z["variant"])
  D = drive(folder, str(z["route"]))
  R = {k: z[k] for k in z.files if k not in ("route", "variant")}
  R["i"] = R["i"].astype(int)
  R["gas"] = R["gas"].astype(bool)
  return D, R, str(z["variant"])


def road(D):
  """The speed that the road allows at each place of the recorded drive, apart from other cars"""
  allowed = np.minimum(np.where((D["set"] > 20) & (D["set"] < 200), D["set"] / 3.6, 99.0), np.sqrt(M.LAT_OK / np.maximum(D["kap"], 1e-5)))
  for at, _, kind in D["places"]:
    near = np.abs(D["dist"] - at) < (3 if kind in ("sign", "light", "end") else 15)
    allowed[near] = np.minimum(allowed[near], 0.0 if kind in ("sign", "light", "end") else np.maximum(D["v"][near], 1.0))
  return allowed


def judge(D, R, show):
  S, v, i, n = R["S"], R["v"], R["i"], len(R["S"])
  allowed = road(D)[i]
  allowed = np.minimum(allowed, np.where(R["set"] > 0, R["set"] / 3.6, 99.0))
  jump = np.concatenate([[True], np.abs(np.diff(S)) > 3])
  # the best speed at each moment, knowing the road: easy brakes before, easy gas after
  A = road(D)
  best = np.zeros(n)
  ds = D["dist"]
  back = A.copy()
  for k in range(len(A) - 2, -1, -1):
    if not D["gap"][k + 1]:
      back[k] = min(back[k], np.sqrt(back[k + 1] ** 2 + 2 * M.EASY_BRAKE * max(ds[k + 1] - ds[k], 0)))
  B = np.minimum(back[i], allowed)
  since = np.zeros(n)
  for k in range(n):
    if k == 0 or jump[k] or R["gas"][k] or v[k] < 0.5:
      best[k], since[k] = v[k], 0
    else:
      best[k] = min(best[k - 1] + M.EASY_GAS * DT, B[k])
      since[k] = since[k - 1] + DT
  lead_near = (R["lead"] > 0) & (R["lead"] < 4 * np.maximum(v, 1)) | (R["hint"] > 0.4)
  lead_near = np.convolve(lead_near, np.ones(41), "same") > 0
  blink = (D["blink_l"][i] > 0) | (D["blink_r"][i] > 0)
  own = since > 0
  clear = own & (since > 3) & ~lead_near & ~blink & (v > 3)
  miss = (best - v) * MPH
  res = {
    "clear": int(clear.sum()),
    "over2": int((miss[clear] > 2).sum()),
    "over4": int((miss[clear] > 4).sum()),
    "over7": int((miss[clear] > 7).sum()),
    "miss": miss[clear],
  }
  if show:
    for a, b in M.runs(clear & (miss > 4), 40):
      if (b - a) * DT > 3:
        j = slice(a, b)
        rs = sorted(set(R["reason"][j]), key=lambda q: -np.sum(R["reason"][j] == q))[:2]
        print(
          f"    SLOW  {M.at(D, i[a])} {(b - a) * DT:.0f} s: drove {np.median(v[j]) * MPH:.0f}, could {np.median(best[j]) * MPH:.0f} mph; model "
          + f"{np.median(R['a_model'][j]):+.2f}, plan {np.median(R['a_plan'][j]):+.2f}, {'+'.join(rs)}"
        )

  # braking, and whether there was anything
  p = np.convolve(R["a_plan"], np.ones(5) / 5, "same")
  events = []
  for a, b in M.runs((p < -0.5) & own & (v > 3), 20):
    if (b - a) * DT < 0.4:
      continue
    v0 = v[a]
    reach = S[a] + max(60.0, v0**2 / (2 * 0.6) + 20)
    k = (ds >= S[a] - 5) & (ds <= reach) & (np.abs(np.arange(len(ds)) - i[a]) < 1500)
    why = []
    bend = float((D["kap"][k] * min(v0, 99) ** 2).max()) if k.any() else 0
    if bend > 1.7:
      why.append(f"bend {bend:.1f}")
    here = [(kind, at - S[a]) for at, _, kind in D["places"] if S[a] - 10 < at < reach + 25]
    why += [f"{kind} in {x:.0f} m" for kind, x in here]
    q = slice(max(a - 10, 0), min(b + 20, n))
    L = R["lead"][q] > 0
    if L.any() and np.min(R["lead"][q][L] / np.maximum(v[q][L], 1)) < 4:
      why.append(f"car {np.min(R['lead'][q][L] / np.maximum(v[q][L], 1)):.1f} s")
    if (v0 > allowed[a] + 0.7 and v0 > R["set"][a] / 3.6 + 0.5) or R["set"][min(b, n - 1)] < R["set"][max(a - 40, 0)] - 0.5:
      why.append("set speed")
    if blink[a : min(b + 40, n)].any():
      why.append("signal")
    e = min(b + 30, n - 1)
    lost = (v0 - v[a:e].min()) * MPH
    # what the recorded driver did there. Not a reason, but worth knowing
    drv = "driver braked there" if D["brake"][k].any() else ""
    rs = sorted(set(R["reason"][a:b]), key=lambda q: -np.sum(R["reason"][a:b] == q))[:3]
    events.append((a, b, v0, lost, float(R["a_plan"][a:b].min()), why, rs, drv))
    if show:
      print(
        f"    {'FALSE' if not why else 'ok   '} {M.at(D, i[a])} {(b - a) * DT:.1f} s from {v0 * MPH:.0f} mph, lost "
        + f"{lost:.1f}, hardest {R['a_plan'][a:b].min():.2f}, by {'+'.join(rs)}; {'; '.join(why)} {drv}"
      )
  false = [e for e in events if not e[5]]
  miles, minutes = float(np.sum(v[own]) * DT / 1609.34), own.sum() * DT / 60
  res.update(
    events=len(events),
    false=len(false),
    false_hard=min([e[4] for e in false], default=0.0),
    false_lost=max([e[3] for e in false], default=0.0),
    miles=miles,
    minutes=minutes,
  )

  # the places where it has to stop
  stops = []
  for at, w, kind in D["places"]:
    k = np.flatnonzero((S > at - 30) & (S < at + 10))
    if len(k) < 5 or S.min() > at - 60 or kind not in ("sign", "light", "end"):
      continue
    before = np.flatnonzero((S > at - 160) & (S < at + 3))
    behind = (R["lead"][k] > 0).mean() > 0.5
    z = k[int(np.argmin(v[k]))]
    begin = before[np.flatnonzero(R["a_plan"][before] < -0.4)]
    lowest, where = v[z] * MPH, S[z] - at
    held = bool(R["holding"][k].any())
    last = R["a"][max(z - 20, 0) : z + 1]
    stops.append(
      {
        "w": w,
        "kind": kind,
        "lowest": lowest,
        "where": where,
        "hardest": float(R["a"][before].min()),
        "begin": float(at - S[begin[0]]) if len(begin) else 0.0,
        "behind": behind,
        "held": held,
        "bump": float(-last.min()) if lowest < 0.7 else np.nan,
      }
    )
    if show:
      ok = lowest < 0.7
      print(
        f"    STOP {w:>7} {kind:5} {'stopped' if ok else 'ROLLED '} lowest {lowest:4.1f} mph, {where:+.0f} m from where the car stood; "
        + f"{'held' if held else 'no hold'}{', behind a car' if behind else ''}; hardest {R['a'][before].min():.1f}, braking from "
        + f"{at - S[begin[0]] if len(begin) else 0:.0f} m"
      )
  res["stops"] = stops
  sm = np.convolve(R["a"], np.ones(10) / 10, "same")
  jerk = np.zeros(n)
  jerk[10:-10] = (sm[20:] - sm[:-20]) / 1.0
  near_jump = np.convolve(jump | R["gas"], np.ones(61), "same") > 0
  res["jerk"] = np.abs(jerk[own & ~near_jump])
  res["hardest"] = float(R["a"][own].min())
  # not where the recorded driver turned off by hand: the virtual car can't know that
  by_hand = blink | (D["kap"][i] > 0.03)
  for at, _, _ in D["places"]:
    by_hand |= np.abs(S - at) < 40
  lat = np.abs(R["lat"][own & ~by_hand])
  res["lat_over"], res["lat_most"] = float((lat > 2.4).sum() * DT), float(lat.max())
  # Keep Up Speed into a slowdown: how long it pushed within 10 s of a braking
  push = np.asarray(R["push"], float) > 0.05
  soon = np.zeros(n, bool)
  for e in events:
    soon[max(e[0] - 200, 0) : e[0]] = True
  res["push"], res["push_soon"] = float(push.sum() * DT), float((push & soon).sum() * DT)
  sg = np.sign(np.where(np.abs(p) > 0.25, p, 0))[own & ~lead_near & (v > 8)]
  sg = sg[sg != 0]
  res["surge"] = int(np.sum(np.diff(sg) != 0))
  res["surge_min"] = float((own & ~lead_near & (v > 8)).sum() * DT / 60)
  # following
  f = own & (R["lead"] > 0) & (v > 5)
  res["gap"] = R["lead"][f] / v[f]
  return res


def total(name, parts):
  c = sum(r["clear"] for r in parts)
  j = np.concatenate([r["jerk"] for r in parts])
  g = np.concatenate([r["gap"] for r in parts])
  m = np.concatenate([r["miss"] for r in parts])
  stops = [s for r in parts for s in r["stops"]]
  alone = [s for s in stops if not s["behind"]]
  f, minutes, miles = sum(r["false"] for r in parts), sum(r["minutes"] for r in parts), sum(r["miles"] for r in parts)
  done = [s for s in alone if s["lowest"] < 0.7]
  print(
    f"{name}: {minutes:.0f} min, {miles:.1f} mi | slow >2/>4/>7 mph {100 * sum(r['over2'] for r in parts) / c:.1f}/"
    + f"{100 * sum(r['over4'] for r in parts) / c:.1f}/{100 * sum(r['over7'] for r in parts) / c:.1f}% median "
    + f"{np.median(m):.1f} | "
    + f"braking {sum(r['events'] for r in parts)}, for nothing {f} (one per {minutes / max(f, 1):.0f} min, "
    + f"{f / miles:.2f}/mi; hardest {min(r['false_hard'] for r in parts):.1f}, most lost {max(r['false_lost'] for r in parts):.0f} mph) | "
    + f"stops alone {len(done)}/{len(alone)} complete, hardest {min([s['hardest'] for s in stops], default=0):.1f} | jerk p99 "
    + f"{np.percentile(j, 99):.2f} p99.9 {np.percentile(j, 99.9):.2f}, hardest {min(r['hardest'] for r in parts):.1f} | "
    + f"sideways most {max(r['lat_most'] for r in parts):.1f}, >2.4 {sum(r['lat_over'] for r in parts):.0f} s | push "
    + f"{sum(r['push'] for r in parts):.0f} s, {sum(r['push_soon'] for r in parts):.0f} s within 10 s of braking | "
    + f"surging {sum(r['surge'] for r in parts) / max(sum(r['surge_min'] for r in parts), 0.1):.1f}/min | gap p5 {np.percentile(g, 5) if len(g) else 0:.1f} s"
  )


def main():
  folder, show = sys.argv[1], "--events" in sys.argv
  parts = []
  for path in [a for a in sys.argv[2:] if not a.startswith("--")]:
    try:
      D, R, _ = read(folder, path)
    except Exception as e:
      print("skipped", path, repr(e)[:80])
      continue
    if show:
      print(f"--- {path}")
    parts.append(judge(D, R, show))
    if "--each" in sys.argv:
      total(os.path.basename(path)[:-4], parts[-1:])
  total(os.path.basename(os.path.dirname(os.path.abspath([a for a in sys.argv[2:] if not a.startswith('--')][0]))), parts)


if __name__ == "__main__":
  main()
