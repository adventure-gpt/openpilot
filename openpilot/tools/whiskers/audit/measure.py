#!/usr/bin/env python3
"""measure.py DIR [--events] ROUTE...: the audit's own measure of a drive, from extract.py's files. See docs/whiskerspilot/audit for the limits."""

import glob
import sys

import numpy as np

MPH = 2.23694
HALF = 0.93  # m, half of the Sonata without mirrors
DT = 0.05
LAT_OK = 1.9  # m/s^2 sideways that calls for slowing down
EASY_BRAKE, EASY_GAS = 1.0, 0.8  # m/s^2, how a good driver slows down for something and picks up speed again


def load(folder, route):
  files = sorted(glob.glob(f"{folder}/{route}*.npz"), key=lambda f: int(f.rsplit("--", 1)[1][:-4]))
  out, alerts, events, rows = {}, [], [], []
  for f in files:
    z = np.load(f, allow_pickle=True)
    F, C = z["F"], z["C"]  # each access unpacks it again
    if not len(F):
      continue
    minute = int(f.rsplit("--", 1)[1][:-4])
    d = {n: F[:, i] for i, n in enumerate(z["F_names"])}
    d["minute"] = np.full(len(d["t"]), minute)
    d["second"] = d["t"] - d["t"][0]
    d["lines"], d["edges"], d["plan"] = z["lines"].astype(np.float32), z["edges"].astype(np.float32), z["plan"]
    d["C"] = {n: C[:, i] for i, n in enumerate(z["C_names"])}
    ready = d["set"] > 0  # nothing is known yet in a minute's first row
    d = {k: (x if k == "C" else x[ready]) for k, x in d.items()}
    if not ready.any():
      continue
    d["I"] = z["I"]
    rows.append(d)
    alerts += [(minute, a[0] - d["t"][0], *a[1:]) for a in z["alerts"]]
    events += [(minute, e[0] - d["t"][0], *e[1:]) for e in z["events"]]
  keys = [k for k in rows[0] if k not in ("C", "I")]
  for k in keys:
    out[k] = np.concatenate([d[k] for d in rows])
  out["C"] = {n: np.concatenate([d["C"][n] for d in rows]) for n in rows[0]["C"]}
  out["I"] = np.concatenate([d["I"] for d in rows if len(d["I"])]) if any(len(d["I"]) for d in rows) else np.zeros((0, 4))
  out["alerts"], out["events"] = alerts, events
  out["route"] = route
  t = out["t"]
  out["gap"] = np.concatenate([[False], np.diff(t) > 0.5])  # a minute is missing before this
  out["dist"] = np.concatenate([[0.0], np.cumsum(np.where(np.diff(t) > 0.5, 0, out["v"][:-1] * np.diff(t)))])
  return out


def load_signals(folder, route):
  """The same from the pipeline's 10 Hz files (made from the small logs): for the minutes whose full log was not at hand. No plan and no lines ahead"""
  files = sorted(glob.glob(f"{folder}/{route}*/*.npz"), key=lambda f: int(f.replace("\\", "/").rsplit("/", 1)[1][:-4]))
  names = {
    "v": "v",
    "a": "a",
    "set": "set_speed",
    "lat_on": "lat_on",
    "long_on": "long_on",
    "steer_pressed": "steer_pressed",
    "gas": "gas",
    "brake": "brake",
    "blink_l": "blinker_l",
    "blink_r": "blinker_r",
    "standstill": "standstill",
    "plan_a": "plan_accel",
    "plan_src": "plan_source",
    "plan_stop": "plan_stop",
    "cmd_a": "cmd_accel",
    "curv": "curvature",
    "curv_want": "curvature_wanted",
    "m_a": "m_accel",
    "m_stop": "m_stop",
    "lp1": "line_l_p",
    "lp2": "line_r_p",
    "ls1": "line_l_std",
    "ls2": "line_r_std",
    "lc": "lane_change",
    "lead": "lead",
    "lead_d": "lead_d",
    "lead_v": "lead_v",
    "ml_p": "m_lead_p",
    "ml_d": "m_lead_d",
    "roll": "road_roll",
    "sat": "saturated",
    "angle": "angle",
    "knav": "route_model",
    "gps_lat": "gps_lat",
    "gps_lon": "gps_lon",
    "line_l": "line_l",
    "line_r": "line_r",
  }
  smooth = {"v", "a", "plan_a", "cmd_a", "curv", "curv_want", "m_a", "line_l", "line_r", "lead_d", "lead_v", "angle"}
  rows = []
  for f in files:
    z = np.load(f)
    n = 2 * len(z["v"])
    x, old = np.arange(n) / 2, np.arange(n // 2)
    d = {
      "minute": np.full(n, int(f.replace("\\", "/").rsplit("/", 1)[1][:-4])),
      "second": np.arange(n) * DT,
      "t": np.repeat(z["slot"] / 10, 2) + np.tile([0, 0.05], n // 2),
    }
    for ours, theirs in names.items():
      q = np.nan_to_num(z[theirs].astype(float), nan=0.0) if theirs in z.files else np.zeros(n // 2)
      d[ours] = np.interp(x, old, q) if ours in smooth else np.repeat(q, 2)
    d["set"] = d["set"] * 3.6
    d["lines"] = np.zeros((n, 4, 21), np.float32)
    d["lines"][:, 1, 0], d["lines"][:, 2, 0] = d["line_l"], d["line_r"]
    d["plan"] = np.zeros((n, 5, 33), np.float32)
    rows.append(d)
  D = {k: np.concatenate([d[k] for d in rows]) for k in rows[0]}
  D["C"] = {k: D[k] for k in ("t", "v", "a", "long_on", "gas", "brake")}
  D["alerts"], D["events"], D["route"] = [], [], route
  D["gap"] = np.concatenate([[False], np.diff(D["t"]) > 0.5])
  D["dist"] = np.concatenate([[0.0], np.cumsum(np.where(D["gap"][1:], 0, D["v"][:-1] * DT))])
  return D


def at(D, i):
  return f"{int(D['minute'][i])}:{D['second'][i]:04.1f}"


def runs(mask, join=0):
  """(start, end) of every stretch where mask holds; stretches closer than join frames are one"""
  i = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(int), [0]])))
  r = [(int(a), int(b)) for a, b in zip(i[::2], i[1::2], strict=False)]
  out = []
  for a, b in r:
    if out and a - out[-1][1] <= join:
      out[-1] = (out[-1][0], b)
    else:
      out.append((a, b))
  return out


def reference(D, v=None):
  """The speed a good driver would hold: the set speed, slower for the bends and stops that the car really came to, with easy brakes and gas.
  Knows the future, so it is a judge and not a controller."""
  v = D["v"] if v is None else v
  n = len(v)
  s = D["dist"]
  kappa = np.abs(np.convolve(D["curv"], np.ones(11) / 11, "same"))
  limit = np.minimum(np.where(D["set"] < 200, D["set"] / 3.6, 0), np.sqrt(LAT_OK / np.maximum(kappa, 1e-5)))
  limit = np.where(v < 1.0, 0.0, limit)
  back = limit.copy()
  for i in range(n - 2, -1, -1):
    if D["gap"][i + 1]:
      continue
    back[i] = min(back[i], np.sqrt(back[i + 1] ** 2 + 2 * EASY_BRAKE * max(s[i + 1] - s[i], 0)))
  ref = np.zeros(n)
  on = D["long_on"] > 0
  for i in range(n):
    if i == 0 or not on[i] or D["gap"][i] or not on[i - 1] or D["gas"][i] or D["brake"][i]:
      ref[i] = v[i]
    else:
      ref[i] = min(max(ref[i - 1] + EASY_GAS * DT, 0), back[i])
  return ref


def lead_near(D, seconds=4.0):
  v = np.maximum(D["v"], 1.0)
  a = (D["lead"] > 0) & (D["lead_d"] / v < seconds)
  b = (D["ml_p"] > 0.4) & (D["ml_d"] / v < seconds)
  m = (a | b).astype(float)
  return np.convolve(m, np.ones(41), "same") > 0


def under_speed(D, show):
  on = (D["long_on"] > 0) & (D["gas"] == 0) & (D["brake"] == 0) & (D["set"] < 200) & (D["set"] > 30)
  ref = reference(D)
  clear = on & ~lead_near(D) & (D["v"] > 5) & (D["blink_l"] == 0) & (D["blink_r"] == 0)
  # the first two seconds of a stretch say nothing about the car
  since = np.zeros(len(on))
  for i in range(1, len(on)):
    since[i] = since[i - 1] + DT if on[i] and not D["gap"][i] else 0
  clear &= since > 3
  miss = (ref - D["v"]) * MPH
  m = miss[clear]
  T = clear.sum() * DT
  print(
    f"  under-speed: {T / 60:.1f} min of clear road; below what the road allowed by >2 mph {np.mean(m > 2) * 100:.1f}%, >4 mph "
    + f"{np.mean(m > 4) * 100:.1f}%, >7 mph {np.mean(m > 7) * 100:.1f}%; "
    + f"median {np.median(m):.1f}, p90 {np.percentile(m, 90):.1f} mph"
  )
  if show:
    for a, b in runs(clear & (miss > 4), 60):
      if (b - a) * DT > 4:
        j = slice(a, b)
        print(
          f"    {at(D, a)} for {(b - a) * DT:.0f} s: set {np.median(D['set'][j]) / 1.609:.0f}, drove {np.median(D['v'][j]) * MPH:.0f}, could "
          + f"{np.median(ref[j]) * MPH:.0f} mph; model asked {np.median(D['m_a'][j]):+.2f}, plan {np.median(D['plan_a'][j]):+.2f}"
        )
  return {"minutes": T / 60, "over2": float(np.sum(m > 2)), "over4": float(np.sum(m > 4)), "n": len(m)}


def why(D, a, b, v0):
  """Every reason to slow down that there really was, seen from the end. a, b: frames of the braking"""
  s = D["dist"]
  end = np.searchsorted(s, s[a] + max(60.0, v0**2 / (2 * 0.8)))
  end = min(end, len(s) - 1, a + 400)
  gaps = np.flatnonzero(D["gap"][a:end])
  if len(gaps):
    end = a + gaps[0]
  j = slice(a, max(end, a + 2))
  why = []
  kap = np.abs(np.convolve(D["curv"], np.ones(9) / 9, "same"))[j]
  lat = float(np.max(kap) * v0**2)
  if lat > 1.7:
    why.append(f"bend {lat:.1f}")
  if D["v"][j].min() < 2.0:
    why.append("stop")
  k = slice(max(a - 10, 0), min(b + 20, len(s)))
  L = D["lead"][k] > 0
  if L.any():
    h = np.min(D["lead_d"][k][L] / np.maximum(D["v"][k][L], 1))
    closing = np.max((D["v"][k] - D["lead_v"][k])[L] / np.maximum(D["lead_d"][k][L], 1))
    if h < 2.6 or closing > 1 / 12:
      why.append(f"car {h:.1f}s")
  if D["set"][min(b, len(s) - 1)] < D["set"][max(a - 40, 0)] - 0.5 or v0 > D["set"][a] / 3.6 + 0.7:
    why.append("set speed")
  if D["blink_l"][j].any() or D["blink_r"][j].any():
    why.append("signal")
  if D["brake"][b : min(b + 60, len(s))].any():
    why.append("driver braked too")
  return why


def braking(D, show):
  on = (D["long_on"] > 0) & (D["gas"] == 0)
  a = np.convolve(D["plan_a"], np.ones(5) / 5, "same")
  ev = []
  for i, j in runs(on & (a < -0.5) & (D["v"] > 3), 20):
    if (j - i) * DT < 0.4:
      continue
    v0 = D["v"][i]
    # how much speed it cost, up to 1.5 s after
    e = min(j + 30, len(a) - 1)
    lost = (v0 - D["v"][i:e].min()) * MPH
    reasons = why(D, i, j, v0)
    gas = bool(D["gas"][j : min(j + 60, len(a))].any())
    ev.append((i, j, v0, lost, float(a[i:j].min()), reasons, gas))
  false = [e for e in ev if not e[5]]
  miles = np.sum(D["v"][on]) * DT / 1609.34
  minutes = on.sum() * DT / 60
  print(
    f"  braking: {len(ev)} times in {minutes:.1f} engaged min, {miles:.1f} mi; without a reason that shows afterwards "
    + f"{len(false)} ({len(false) / max(miles, 0.1):.2f} a mile, one per {minutes / max(len(false), 1):.1f} min)"
  )
  if show:
    for i, j, v0, lost, hard, reasons, gas in ev:
      tag = "FALSE" if not reasons else "ok   "
      print(
        f"    {tag} {at(D, i)} {(j - i) * DT:.1f}s from {v0 * MPH:.0f} mph, lost {lost:.1f}, hardest {hard:.2f}, model "
        + f"{D['m_a'][i:j].min():.2f} src {int(np.median(D['plan_src'][i:j]))}{' then GAS' if gas else ''} {'; '.join(reasons)}"
      )
  return {"n": len(ev), "false": len(false), "miles": miles, "minutes": minutes}


def stops(D, show):
  """Every place where the car came to 4.5 m/s or less from more than 7, and what it did there"""
  v = D["v"]
  out = []
  for a, b in runs(v < 4.5, 40):
    if a < 60 or v[max(a - 160, 0) : a].max() < 7:
      continue
    k = a + int(np.argmin(v[a:b]))
    j = slice(max(a - 200, 0), k + 1)
    lead = (D["lead"][max(k - 40, 0) : k + 1] > 0).mean() > 0.5 and np.median(D["lead_d"][max(k - 40, 0) : k + 1]) < 15
    brk = np.flatnonzero(D["brake"][j] > 0)
    s = D["dist"]
    first = np.flatnonzero(D["a"][j] < -0.5)
    turn = np.max(np.abs(D["curv"][max(k - 60, 0) : min(k + 160, len(v))])) > 0.02
    on = D["long_on"][j].mean()
    engaged_stop = D["long_on"][k] > 0
    out.append((k, v[k]))
    if show:
      dd = f"driver's foot {s[k] - s[j][brk[0]]:.0f} m before at {v[j][brk[0]] * MPH:.0f} mph" if len(brk) else "no foot"
      print(
        f"    {at(D, k)} lowest {v[k] * MPH:.1f} mph; {'behind a car' if lead else 'alone       '}{', turn' if turn else ''}; engaged "
        + f"{'to the end' if engaged_stop else f'{on * 100:.0f}% of the approach'}; {dd}; hardest {D['a'][j].min():.1f}; "
        + f"slowing from {(s[k] - s[j][first[0]]) if len(first) else 0:.0f} m"
      )
  print(f"  stops: {len(out)} places")
  return out


def steady(D):
  ok = (D["lat_on"] > 0) & (D["steer_pressed"] == 0) & (D["blink_l"] == 0) & (D["blink_r"] == 0) & (D["lc"] == 0) & (D["v"] > 5)
  c = np.cumsum(np.concatenate([[0], ~ok]))
  n = np.arange(len(ok))
  return ok & (c[n + 1] - c[np.maximum(n - 30, 0)] == 0)


def lanes(D, show):
  st = steady(D)
  if not D["lines"].any():
    print("  lanes: no lane lines in this log")
    return {}
  left = -D["lines"][:, 1, 0] - HALF
  right = D["lines"][:, 2, 0] - HALF
  sure_l, sure_r = (D["lp1"] > 0.6) & (D["ls1"] < 0.3), (D["lp2"] > 0.6) & (D["ls2"] < 0.3)
  k = np.convolve(D["curv"], np.ones(9) / 9, "same")  # right is positive? checked below
  T = st.sum() * DT / 60
  both = st & sure_l & sure_r & (left + right > 0.3)
  off = (left - right) / 2  # right of the middle is positive
  print(
    f"  lanes: {T:.1f} min hands off, no signal; both lines clear {both.sum() * DT / 60:.1f} min, lane {np.median((left + right)[both]) + 2 * HALF:.2f} m; "
    + f"off the middle median {np.median(off[both]) * 100:+.0f} cm (right +), |p95| {np.percentile(np.abs(off[both]), 95) * 100:.0f} cm"
  )
  res = {}
  for name, gap, sure in (("left/yellow", left, sure_l), ("right/white", right, sure_r)):
    m = st & sure
    over = m & (gap < 0)
    close = m & (gap < 0.2)
    R = [r for r in runs(over, 20) if (r[1] - r[0]) * DT >= 0.2]
    H = [r for r in runs(close, 20) if (r[1] - r[0]) * DT >= 2]
    print(
      f"    {name}: over the line {over.sum() * DT:.1f} s = {over.sum() / max(m.sum(), 1) * 100:.2f}% in "
      + f"{len(R)} crossings; within 20 cm {close.sum() / max(m.sum(), 1) * 100:.1f}%, {len(H)} times for 2 s or more; p1 "
      + f"{np.percentile(gap[m], 1) * 100:.0f} cm"
    )
    res[name] = (float(over.sum() * DT), len(R), float(m.sum() * DT))
    if show:
      for a, b in R:
        q = a + int(np.argmin(gap[a:b]))
        print(
          f"      over {at(D, a)} for {(b - a) * DT:.1f} s, {-gap[q] * 100:.0f} cm, {D['v'][q] * MPH:.0f} mph, curvature "
          + f"{k[q] * 1000:+.1f}/km, lane {(left + right)[q] + 2 * HALF:.1f} m, route model {int(D['knav'][q])}"
        )
  return res


def comfort(D, show):
  on = D["long_on"] > 0
  C = D["C"]
  t, a = C["t"], C["a"]
  k = 50  # aEgo over half a second, its change over one second
  sm = np.convolve(a, np.ones(k) / k, "same")
  jerk = np.zeros(len(a))
  if len(a) / max(t[-1] - t[0], 1) > 60:
    jerk[50:-50] = (sm[100:] - sm[:-100]) / np.maximum(t[100:] - t[:-100], 0.5)
  else:
    sm = np.convolve(a, np.ones(10) / 10, "same")
    jerk[10:-10] = (sm[20:] - sm[:-20]) / np.maximum(t[20:] - t[:-20], 0.5)
  con = (C["long_on"] > 0) & (C["gas"] == 0) & (C["brake"] == 0)
  j = np.abs(jerk[con])
  lat = D["curv"] * D["v"] ** 2
  st = steady(D)
  print(
    f"  comfort, car in charge: jerk p99 {np.percentile(j, 99):.2f}, p99.9 {np.percentile(j, 99.9):.2f} m/s^3; braking hardest "
    + f"{a[con].min():.1f}, harder than 2.0: {np.sum((a < -2.0) & con) / 100:.1f} s; "
    + f"sideways p99 {np.percentile(np.abs(lat[st]), 99):.2f}, most {np.abs(lat[st]).max():.2f}, over 2.4: {np.sum(np.abs(lat[st]) > 2.4) * DT:.0f} s"
  )
  # surging: changes between gas and brake of the plan on a clear road
  p = np.convolve(D["plan_a"], np.ones(10) / 10, "same")
  s = np.sign(np.where(np.abs(p) > 0.25, p, 0))
  m = on & ~lead_near(D) & (D["v"] > 8)
  q = s[m]
  q = q[q != 0]
  print(f"  surging: {np.sum(np.diff(q) != 0) / max(m.sum() * DT / 60, 0.1):.1f} changes between gas and brake a minute on clear road")


def driver(D, show):
  on = D["long_on"] > 0
  miles = np.sum(D["v"][on]) * DT / 1609.34
  br = [r for r in runs(D["brake"] > 0) if on[max(r[0] - 20, 0) : r[0]].any()]
  gas = [r for r in runs((D["gas"] > 0), 20) if on[max(r[0] - 20, 0) : r[0]].any() and D["v"][r[0]] > 1]
  st = [r for r in runs((D["steer_pressed"] > 0), 20) if D["lat_on"][max(r[0] - 20, 0) : r[0]].any() and (r[1] - r[0]) * DT > 0.3 and D["v"][r[0]] > 3]
  sig = [r for r in st if not (D["blink_l"][r[0] : r[1]].any() or D["blink_r"][r[0] : r[1]].any())]
  print(f"  driver, {miles:.1f} engaged mi: brake took over {len(br)}, gas while moving {len(gas)}, steering {len(st)} (without signal {len(sig)})")
  if show:
    for i, _ in br:
      ld = f"car {D['lead_d'][i]:.0f} m" if D["lead"][i] else "no car"
      print(
        f"    foot {at(D, i)} at {D['v'][i] * MPH:.0f} mph, plan {D['plan_a'][max(i - 2, 0)]:+.2f}, model's plan slowest "
        + f"{D['plan'][i, 2].min() * MPH:.0f} mph, {ld}"
      )
  a = {}
  for x in D["alerts"]:
    a[x[2]] = a.get(x[2], 0) + 1
  print("  alerts:", ", ".join(f"{k} {n}" for k, n in sorted(a.items(), key=lambda q: -q[1])[:16]))


def main():
  folder = sys.argv[1]
  show = "--events" in sys.argv
  only = next((x[7:].split(",") for x in sys.argv if x.startswith("--only=")), None)
  for route in [r for r in sys.argv[2:] if not r.startswith("--")]:
    D = (load_signals if "signals" in folder else load)(folder, route)
    print(f"=== {route}: {len(D['t']) * DT / 60:.1f} min, {D['dist'][-1] / 1609.34:.1f} mi, route model {np.mean(D['knav']) * 100:.0f}% of the time")
    for f in (under_speed, braking, stops, lanes, comfort, driver):
      if only is None or f.__name__ in only:
        f(D, show)


if __name__ == "__main__":
  main()
