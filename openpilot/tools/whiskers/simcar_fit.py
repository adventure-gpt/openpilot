#!/usr/bin/env python3
"""Fit the simulated Sonata and compare steering models, from what simcar_data.py kept. Runs in GitHub Actions; needs numpy and scipy.

  simcar_fit.py DATA OUT      DATA: segments_*.npz and steering_*.npz. OUT: results.json, report.md, sonata_fit.json, learned_steering.json

Only aggregates come out. Cars are never named; drives and places aren't in the data at all.

Longitudinal: a(t) = gain * lag(tau, request(t - delay)) + bias, delay and tau separately for braking and accelerating, gain by speed.
Steering: lat accel = factor * lag(tau, play(friction, torque(t - delay))), play being the backlash that friction makes.
Everything that is compared is compared on cars (or blocks of files) the model wasn't fitted on.
"""
import datetime
import itertools
import json
import sys
import urllib.request
from pathlib import Path

import numpy as np
from scipy.signal import lfilter, savgol_filter

DT = 0.02
G = 9.81
STEER_MAX = 384.0       # CarControllerParams for this car
FOLDS = 5
SPEEDS = (0.5, 5.0, 10.0, 20.0, 60.0)
DELAYS = np.arange(0, 31, 2)                  # samples of DT: 0 to 0.6 s
TAUS = (0.02, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6, 0.75, 0.9, 1.2)
SIMPLE = {"delay": 0.1, "tau": 0.4, "gain": 1.0, "bias": 0.0}  # sonata_car.py and lead_scenarios.py before this fit
PERCENTILES = (10, 50, 90)
# sunnypilot's learned model for this car, MIT, pinned
SUNNY_URL = ("https://raw.githubusercontent.com/sunnypilot/neural-network-data/master/neural_network_lateral_control/HYUNDAI_SONATA.json")
SOURCES = ("commaai/commaCarSegments (MIT)", "commaai/commaSteeringControl (MIT)")
OP_FACTOR, OP_FRICTION = 2.9638737459977467, 0.07813665616927593  # opendbc's torque_data for HYUNDAI_SONATA
FRICTION_THRESHOLD, JERK_GAIN = 0.2, 0.3                          # latcontrol_torque.py


def r3(x) -> float:
  return round(float(x), 3)


def spread(values) -> list[float] | None:
  return [r3(v) for v in np.percentile(values, PERCENTILES)] if len(values) else None


def recent(mask: np.ndarray, seconds: float) -> np.ndarray:
  """True where mask has been true for this long"""
  n = int(seconds / DT) + 1
  if len(mask) < n:
    return np.zeros(len(mask), dtype=bool)
  count = np.convolve(mask.astype(float), np.ones(n))[:len(mask)]
  return count >= n - 0.5


def lag(x: np.ndarray, tau: float) -> np.ndarray:
  a = min(DT / tau, 1.0)
  return lfilter([a], [1, a - 1], x, zi=[(1 - a) * x[0]])[0]


def delayed(x: np.ndarray, n: int) -> np.ndarray:
  return x if n == 0 else np.concatenate((np.full(n, x[0]), x[:-n]))


class Segment:
  def __init__(self, key: str, a: np.ndarray, names: list[str]):
    self.car, self.drive, self.minute = (int(p) for p in key.split("_"))
    c = {n: a[:, i].astype(float) for i, n in enumerate(names)}
    wheels = np.stack([c[f"wheel_{w}"] for w in ("fl", "fr", "rl", "rr")])
    v = wheels.mean(axis=0) / 3.6
    self.ok = np.isfinite(v)
    self.v = np.nan_to_num(v)
    n = len(v)
    self.a = savgol_filter(self.v, 25, 2, deriv=1, delta=DT) if n > 60 else np.zeros(n)
    self.jerk = savgol_filter(self.v, 51, 3, deriv=2, delta=DT) if n > 60 else np.zeros(n)
    op = np.nan_to_num(c["acc_mode_op"]) == 1
    car = (np.nan_to_num(c["acc_mode_car"]) == 1) & ~np.isfinite(c["acc_mode_op"])
    self.source = "openpilot" if np.isfinite(c["acc_mode_op"]).mean() > 0.5 else "factory"
    self.request = np.nan_to_num(np.where(op, c["areq_op"], c["areq_car"]))
    self.raw_request = np.nan_to_num(np.where(op, c["areq_raw_op"], c["areq_raw_car"]))
    self.gas = np.nan_to_num(c["gas"]) > 0
    self.brake = np.nan_to_num(c["driver_braking"]) > 0
    self.brake_light = np.nan_to_num(c["brake_light"]) > 0
    self.cruise = op | car
    self.active = (op | car) & ~self.gas & ~self.brake & self.ok
    # what is ahead: the factory cruise says it in SCC11; openpilot's SCC11 carries a placeholder, so only radar tracks count there
    factory_gap = np.where(np.nan_to_num(c["obj_valid_car"]) > 0, c["obj_dist_car"], np.nan) if self.source == "factory" else np.full(n, np.nan)
    self.factory_gap, self.radar_gap = factory_gap, c["radar_dist"]
    # steering: openpilot's torque when it sends some, else the camera's
    op_on = np.nan_to_num(c["lkas_active_op"]) > 0
    by_op = np.isfinite(c["lkas_torque_op"])
    torque = np.where(by_op, c["lkas_torque_op"], c["lkas_torque_cam"])
    self.lka = np.where(by_op, op_on, np.nan_to_num(c["lkas_active_cam"]) > 0)
    self.torque = np.where(self.lka, np.nan_to_num(torque), 0.0) / STEER_MAX
    self.by_op = by_op
    self.driver_torque = np.nan_to_num(c["driver_torque"])
    self.angle = np.nan_to_num(c["angle"])
    self.lat = self.v * np.radians(np.nan_to_num(c["yaw_rate"]))
    self.roll_term = np.nan_to_num(c["lat_accel"]) - self.lat  # the accelerometer minus the turning: the road's side slope
    self.lat_ok = self.ok & np.isfinite(c["yaw_rate"]) & np.isfinite(c["lat_accel"]) & np.isfinite(c["angle"])
    self.fault = (np.nan_to_num(c["toi_fault"]) > 0) | (np.nan_to_num(c["toi_unavail"]) > 0) | (np.nan_to_num(c["fail_stat"]) > 0)


def load_segments(data: Path) -> list[Segment]:
  out = []
  for f in sorted(data.glob("segments_*.npz")):
    z = np.load(f)
    names = [str(n) for n in z["names"]]
    out += [Segment(k, z[k], names) for k in z.files if k != "names" and len(z[k]) > 200]
  return out


class Stats:
  """Sums for a least squares fit, kept per car so that any set of cars can be left out"""

  def __init__(self, cars: int, shape: tuple, k: int):
    self.xx = np.zeros((cars, *shape, k, k))
    self.xy = np.zeros((cars, *shape, k))
    self.yy = np.zeros((cars, *shape))
    self.n = np.zeros((cars, *shape))

  def add(self, car: int, at: tuple, x: np.ndarray, y: np.ndarray) -> None:
    if len(y):
      self.xx[(car, *at)] += x.T @ x
      self.xy[(car, *at)] += x.T @ y
      self.yy[(car, *at)] += y @ y
      self.n[(car, *at)] += len(y)

  def solve(self, cars) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """coefficients, mean squared error and count, over these cars"""
    xx, xy, yy, n = self.xx[cars].sum(0), self.xy[cars].sum(0), self.yy[cars].sum(0), self.n[cars].sum(0)
    k = xy.shape[-1]
    beta = np.linalg.solve(xx + 1e-6 * np.eye(k), xy[..., None])[..., 0]
    sse = yy - 2 * np.sum(beta * xy, -1) + np.sum(beta * np.einsum("...ij,...j->...i", xx, beta), -1)
    return beta, np.where(n > 0, sse / np.maximum(n, 1), np.inf), n


# longitudinal

REGIMES = ("brake", "accel")


def long_stats(segments: list[Segment], cars: int) -> Stats:
  """Over (regime, speed bin, delay, tau), features [filtered request, 1]"""
  stats = Stats(cars, (2, len(SPEEDS) - 1, len(DELAYS), len(TAUS)), 2)
  for s in segments:
    if len(s.v) < 200:
      continue
    usable = recent(s.active, 1.5) & (s.v > SPEEDS[0])
    if not usable.any():
      continue
    bins = np.digitize(s.v, SPEEDS) - 1
    # which regime a sample belongs to is fixed by the request 0.3 s before, so every delay and tau is judged on the same samples
    near = lag(delayed(s.request, 15), 0.1)
    masks = [usable & (near < -0.3), usable & (near > 0.2)]
    smooth_a = s.a
    for ti, tau in enumerate(TAUS):
      filtered = lag(s.request, tau)
      for di, d in enumerate(DELAYS):
        f = savgol_filter(delayed(filtered, int(d)), 25, 2)  # smoothed as the measured acceleration is
        for ri in range(2):
          for bi in range(len(SPEEDS) - 1):
            m = masks[ri] & (bins == bi)
            if m.any():
              stats.add(s.car, (ri, bi, di, ti), np.stack((f[m], np.ones(m.sum())), 1), smooth_a[m])
  return stats


def long_fit(stats: Stats, cars) -> dict:
  beta, mse, n = stats.solve(cars)
  out = {}
  for ri, regime in enumerate(REGIMES):
    total = np.sum(np.where(n[ri] > 0, mse[ri], 0) * n[ri], axis=0)  # over speed bins
    di, ti = np.unravel_index(np.argmin(total), total.shape)
    out[regime] = {"delay": r3(DELAYS[di] * DT), "tau": r3(TAUS[ti]), "rmse": r3(np.sqrt(total[di, ti] / max(n[ri, :, di, ti].sum(), 1))),
                   "gain": [r3(beta[ri, b, di, ti, 0]) if n[ri, b, di, ti] > 500 else 1.0 for b in range(len(SPEEDS) - 1)],
                   "bias": [r3(beta[ri, b, di, ti, 1]) if n[ri, b, di, ti] > 500 else 0.0 for b in range(len(SPEEDS) - 1)],
                   "seconds": [round(float(n[ri, b, di, ti]) * DT) for b in range(len(SPEEDS) - 1)]}
  return out


def long_spread(stats: Stats, cars: list[int], fit: dict) -> dict:
  """Each car on its own, with at least 30 s of braking or accelerating"""
  out = {}
  for ri, regime in enumerate(REGIMES):
    per = {"delay": [], "tau": [], "gain": []}
    for c in cars:
      beta, mse, n = stats.solve([c])
      count = n[ri].sum(axis=0)
      if count.min() * DT < 30:
        continue
      total = np.sum(np.where(n[ri] > 0, mse[ri], 0) * n[ri], axis=0)
      di, ti = np.unravel_index(np.argmin(total), total.shape)
      per["delay"].append(DELAYS[di] * DT)
      per["tau"].append(TAUS[ti])
      common = (int(np.argmin(np.abs(DELAYS * DT - fit[regime]["delay"]))), TAUS.index(fit[regime]["tau"]))
      weights = n[ri, :, common[0], common[1]]
      per["gain"].append(np.sum(beta[ri, :, common[0], common[1], 0] * np.where(weights > 500, weights, 0)) / max(weights[weights > 500].sum(), 1))
    out[regime] = {k: spread(v) for k, v in per.items()} | {"cars": len(per["gain"])}
  return out


def predict(s: Segment, fit: dict, start: int, end: int, jerk_limit: float | None = None) -> np.ndarray:
  """Open loop from the logged requests: the car's speed from start to end, starting at its real speed and acceleration"""
  v, a = s.v[start], s.a[start]
  out = np.empty(end - start)
  steps = {r: int(round(fit[r]["delay"] / DT)) for r in REGIMES}
  for k in range(start, end):
    out[k - start] = v
    r = "brake" if s.request[max(k - steps["brake"], 0)] < 0 else "accel"
    request = s.request[max(k - steps[r], 0)]
    b = int(np.clip(np.digitize(v, SPEEDS) - 1, 0, len(SPEEDS) - 2))
    target = fit[r]["gain"][b] * request + fit[r]["bias"][b]
    a += (target - a) * min(DT / fit[r]["tau"], 1.0)
    v = max(0.0, v + a * DT)
    if v == 0.0:
      a = max(a, 0.0)
  return out


SIMPLE_FIT = {r: {"delay": SIMPLE["delay"], "tau": SIMPLE["tau"], "gain": [SIMPLE["gain"]] * 4, "bias": [SIMPLE["bias"]] * 4} for r in REGIMES}


def standstills(s: Segment) -> list[int]:
  """The first sample of each standstill that was arrived at from at least 4 m/s"""
  still = s.ok & (s.v < 0.1)
  out = []
  for i in np.flatnonzero(still[1:] & ~still[:-1]) + 1:
    before = s.v[max(i - int(15 / DT), 0):i]
    if len(before) and before.max() > 4.0 and still[i:i + int(0.5 / DT)].all():
      out.append(int(i))
  return out


def logged_stops(segments: list[Segment]) -> list[tuple[Segment, int, int]]:
  """(segment, start, end): stops the cruise made by itself, from up to 10 s before standstill"""
  out = []
  for s in segments:
    for i in standstills(s):
      start = i
      held = recent(s.active, 1.0)
      while start > 0 and i - start < int(10 / DT) and held[start - 1]:
        start -= 1
      if i - start >= int(3 / DT) and s.v[start] >= 3.0 and s.active[start:i].all():
        out.append((s, start, min(i + int(1 / DT), len(s.v))))
  return out


def validate_stops(stops: list, fits_without: dict[int, dict]) -> dict:
  rows = []
  for s, start, end in stops:
    real = s.v[start:end]
    row = {"car": s.car, "source": s.source, "v0": real[0], "seconds": (end - start) * DT}
    for name, fit in (("simple", SIMPLE_FIT), ("fitted", fits_without[s.car % FOLDS])):
      got = predict(s, fit, start, end)
      row[name] = {"speed_rmse": float(np.sqrt(np.mean((got - real) ** 2))), "distance": float((got - real).sum() * DT)}
    rows.append(row)
  if not rows:
    return {"stops": 0}
  out = {"stops": len(rows), "cars": len({r["car"] for r in rows}), "openpilot_stops": sum(r["source"] == "openpilot" for r in rows),
         "start_speed": spread([r["v0"] for r in rows])}
  for name in ("simple", "fitted"):
    out[name] = {"speed_rmse_mean": r3(np.mean([r[name]["speed_rmse"] for r in rows])),
                 "speed_rmse_median": r3(np.median([r[name]["speed_rmse"] for r in rows])),
                 "distance_error_mean_abs": r3(np.mean([abs(r[name]["distance"]) for r in rows])),
                 "distance_error_median_abs": r3(np.median([abs(r[name]["distance"]) for r in rows])),
                 "distance_error_signed": r3(np.mean([r[name]["distance"] for r in rows]))}
  out["fitted_closer_share"] = r3(np.mean([r["fitted"]["speed_rmse"] < r["simple"]["speed_rmse"] for r in rows]))
  # whether it would hold with other cars: resample whole cars
  by_car: dict[int, list] = {}
  for r in rows:
    by_car.setdefault(r["car"], []).append((r["simple"]["speed_rmse"] - r["fitted"]["speed_rmse"],
                                            abs(r["simple"]["distance"]) - abs(r["fitted"]["distance"])))
  rng = np.random.default_rng(0)
  keys = list(by_car)
  boots = np.array([np.mean(np.concatenate([by_car[keys[i]] for i in rng.integers(0, len(keys), len(keys))]), axis=0) for _ in range(2000)])
  out["improvement_95"] = {"speed_rmse": [r3(v) for v in np.percentile(boots[:, 0], (2.5, 97.5))],
                           "distance_abs": [r3(v) for v in np.percentile(boots[:, 1], (2.5, 97.5))]}
  return out


def hard_braking(segments: list[Segment], fit: dict) -> list[dict]:
  """How much there is to fit from, and what was reached, at harder requests"""
  d = int(round(fit["brake"]["delay"] / DT))
  req, got = [], []
  for s in segments:
    m = recent(s.active, 1.5) & (s.v > 2.0)
    if m.any():
      f = lag(delayed(s.request, d), fit["brake"]["tau"])
      req.append(f[m])
      got.append(s.a[m])
  req, got = np.concatenate(req), np.concatenate(got)
  out = []
  for low, high in ((0.3, 1), (1, 2), (2, 3), (3, 4), (4, 11)):
    m = (req <= -low) & (req > -high)
    out.append({"request_from": low, "request_to": high, "seconds": r3(m.sum() * DT),
                "reached_share": spread(got[m] / req[m]) if m.sum() > 25 else None})
  return out


def creep(segments: list[Segment]) -> dict:
  """Acceleration with nobody and nothing on a pedal, by speed. Road slope and gear are in the spread"""
  edges = (0.05, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 7.0, 12.0, 20.0, 40.0)
  got = [[] for _ in edges[1:]]
  for s in segments:
    free = recent(s.ok & ~s.gas & ~s.brake & ~s.brake_light & ~s.cruise, 1.0)
    bins = np.digitize(s.v, edges) - 1
    for i in range(len(edges) - 1):
      got[i].extend(s.a[free & (bins == i)][::5])
  return {"speed_edges": edges, "accel": [spread(g) if len(g) > 50 else None for g in got], "seconds": [r3(len(g) * DT * 5) for g in got]}


# stops and starts, for the stop-and-go shaping (idea 13)

def stop_shapes(segments: list[Segment]) -> dict:
  speeds = (0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 8.0)
  kinds: dict[str, list] = {"factory": [], "openpilot": [], "driver": []}
  starts: dict[str, list] = {"factory": [], "openpilot": [], "driver": []}
  for s in segments:
    for i in standstills(s):
      a0 = max(i - int(10 / DT), 0)
      last = slice(max(i - int(4 / DT), 0), i)
      if s.active[last].all():
        kind = s.source
      elif not s.cruise[last].any() and s.brake[last].mean() > 0.6 and not s.gas[last].any():
        kind = "driver"
      else:
        continue
      moving = np.flatnonzero(s.v[a0:i] >= 5.0)
      row = {"car": s.car, "final_decel": -float(np.mean(s.a[max(i - int(0.5 / DT), 0):i - 5] if i > 30 else s.a[:i])),
             "peak_decel": -float(s.a[a0:i].min()), "peak_jerk_last_3s": float(np.abs(s.jerk[max(i - int(3 / DT), 0):i - 10]).max(initial=0.0)),
             "jerk_of_last_second": float(np.percentile(np.abs(s.jerk[max(i - int(1 / DT), 0):i + 10]), 90)),
             "seconds_from_5": float((i - (a0 + moving[-1])) * DT) if len(moving) else None}
      for v in speeds:
        above = np.flatnonzero(s.v[a0:i] >= v)
        row[f"decel_at_{v}"] = -float(s.a[a0 + above[-1]]) if len(above) else None
      for name, gap in (("gap_factory", s.factory_gap), ("gap_radar", s.radar_gap)):
        here = gap[i:i + int(0.5 / DT)]
        row[name] = float(np.nanmedian(here)) if np.isfinite(here).any() else None
        if len(moving):
          g = gap[a0 + moving[-1]]
          row[f"{name}_at_5"] = float(g) if np.isfinite(g) else None
      kinds[kind].append(row)
    # starting again
    still = s.ok & (s.v < 0.1)
    for i in np.flatnonzero(still[:-1] & ~still[1:]) + 1:
      w = slice(i, i + int(4 / DT))
      if i + int(4 / DT) >= len(s.v) or s.v[w].max() < 2.0 or not still[max(i - 50, 0):i].all():
        continue
      if s.active[w].all():
        kind = s.source
      elif not s.cruise[w].any() and s.gas[w].mean() > 0.6:
        kind = "driver"
      else:
        continue
      starts[kind].append({"peak_accel": float(s.a[w].max()), "peak_jerk": float(np.abs(s.jerk[i:i + int(2 / DT)]).max()),
                           "speed_after_4s": float(s.v[i + int(4 / DT)])})
  out = {}
  for kind, rows in kinds.items():
    metrics = sorted({k for r in rows for k in r if k != "car"})
    out[kind] = {"stops": len(rows), "cars": len({r["car"] for r in rows})}
    for k in metrics:
      values = [r[k] for r in rows if r.get(k) is not None]
      out[kind][k] = {"p": spread(values), "n": len(values)}
    out[kind]["starts"] = {"n": len(starts[kind])} | {k: spread([r[k] for r in starts[kind]]) for k in ("peak_accel", "peak_jerk", "speed_after_4s")}
  return out


# steering response

STEER_DELAYS = np.arange(0, 26, 2)
STEER_TAUS = (0.02, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.7, 0.9, 1.2)
FRICTIONS = (0.0, 0.02, 0.04, 0.06, 0.08, 0.11, 0.15)  # half the backlash, in torque
STEER_SPEEDS = (2.0, 5.0, 10.0, 20.0, 30.0, 60.0)


def play(x: np.ndarray, width: float) -> np.ndarray:
  """Friction as backlash: the output only moves once the input is this far from it"""
  if width == 0.0:
    return x
  y, out = x[0], np.empty(len(x))
  for i, u in enumerate(x.tolist()):
    y = u - width if y < u - width else u + width if y > u + width else y
    out[i] = y
  return out


def steer_mask(s: Segment) -> np.ndarray:
  return recent(s.lka & s.lat_ok & (np.abs(s.driver_torque) < 150) & (np.abs(s.angle) < 80), 1.0) & (s.v > STEER_SPEEDS[0])


def steer_stats(segments: list[Segment], cars: int) -> Stats:
  """Over (speed bin, friction, delay, tau), features [steering torque as the car feels it, road slope, 1]"""
  stats = Stats(cars, (len(STEER_SPEEDS) - 1, len(FRICTIONS), len(STEER_DELAYS), len(STEER_TAUS)), 3)
  for s in segments:
    mask = steer_mask(s) if len(s.v) > 200 else np.zeros(1, dtype=bool)
    if mask.sum() < 100:
      continue
    bins = np.digitize(s.v, STEER_SPEEDS) - 1
    masks = [(b, m, np.flatnonzero(m)[::2]) for b in range(len(STEER_SPEEDS) - 1) if (m := mask & (bins == b)).any()]
    for fi, width in enumerate(FRICTIONS):
      p = play(s.torque, width)
      for ti, tau in enumerate(STEER_TAUS):
        f = lag(p, tau)
        for di, d in enumerate(STEER_DELAYS):
          x = delayed(f, int(d))
          for b, _, at in masks:
            stats.add(s.car, (b, fi, di, ti), np.stack((x[at], s.roll_term[at], np.ones(len(at))), 1), s.lat[at])
  return stats


def steer_fit(stats: Stats, cars) -> dict:
  beta, mse, n = stats.solve(cars)
  total = np.sum(np.where(n > 0, mse, 0) * n, axis=0)
  fi, di, ti = np.unravel_index(np.argmin(total), total.shape)
  at = (fi, di, ti)
  return {"delay": r3(STEER_DELAYS[di] * DT), "tau": r3(STEER_TAUS[ti]), "friction": r3(FRICTIONS[fi]),
          "rmse": r3(np.sqrt(total[at] / max(n[(slice(None), *at)].sum(), 1))),
          "factor": [r3(beta[(b, *at, 0)]) if n[(b, *at)] > 500 else None for b in range(len(STEER_SPEEDS) - 1)],
          "seconds": [round(float(n[(b, *at)]) * DT * 2) for b in range(len(STEER_SPEEDS) - 1)]}


def steer_spread(stats: Stats, cars: list[int], fit: dict) -> dict:
  at = (FRICTIONS.index(fit["friction"]), int(np.argmin(np.abs(STEER_DELAYS * DT - fit["delay"]))), STEER_TAUS.index(fit["tau"]))
  per = {"factor": [], "delay": [], "tau": [], "friction": []}
  for c in cars:
    beta, mse, n = stats.solve([c])
    weights = n[(slice(None), *at)]
    if weights.sum() * DT * 2 < 60:
      continue
    per["factor"].append(np.sum(beta[(slice(None), *at, 0)] * np.where(weights > 500, weights, 0)) / max(weights[weights > 500].sum(), 1))
    total = np.sum(np.where(n > 0, mse, 0) * n, axis=0)
    fi, di, ti = np.unravel_index(np.argmin(total), total.shape)
    per["friction"].append(FRICTIONS[fi])
    per["delay"].append(STEER_DELAYS[di] * DT)
    per["tau"].append(STEER_TAUS[ti])
  return {k: spread(v) for k, v in per.items()} | {"cars": len(per["factor"])}


SIMPLE_STEER = {"delay": 0.0, "tau": 0.12, "friction": 0.0, "factor": [2.96] * 5}  # sonata_car.py and simple_world.py before this fit


def steer_predict(s: Segment, fit: dict) -> np.ndarray:
  """Lat accel from the torque alone, as the simulator would turn: no road slope"""
  felt = delayed(lag(play(s.torque, fit["friction"]), fit["tau"]), int(round(fit["delay"] / DT)))
  factor = np.array([f if f is not None else 2.96 for f in fit["factor"]])
  return felt * factor[np.clip(np.digitize(s.v, STEER_SPEEDS) - 1, 0, len(factor) - 1)]


def validate_steer(segments: list[Segment], fits_without: dict[int, dict]) -> dict:
  errors: dict = {name: [[] for _ in STEER_SPEEDS[1:]] for name in ("simple", "fitted")}
  by_car: dict[int, list] = {}
  for s in segments:
    mask = steer_mask(s) if len(s.v) > 200 else np.zeros(1, dtype=bool)
    if mask.sum() < 100:
      continue
    bins = np.digitize(s.v, STEER_SPEEDS) - 1
    squared = {}
    for name, fit in (("simple", SIMPLE_STEER), ("fitted", fits_without[s.car % FOLDS])):
      error = (steer_predict(s, fit) - s.lat)[mask]
      squared[name] = float(np.mean(error ** 2))
      for b in range(len(STEER_SPEEDS) - 1):
        errors[name][b].extend(error[bins[mask] == b][::5] ** 2)
    by_car.setdefault(s.car, []).append(np.sqrt(squared["simple"]) - np.sqrt(squared["fitted"]))
  rng = np.random.default_rng(0)
  keys = list(by_car)
  boots = [np.mean(np.concatenate([by_car[keys[i]] for i in rng.integers(0, len(keys), len(keys))])) for _ in range(2000)]
  return {"cars": len(keys), "rmse_by_speed": {name: [r3(np.sqrt(np.mean(e))) if len(e) > 100 else None for e in v] for name, v in errors.items()},
          "rmse": {name: r3(np.sqrt(np.mean(np.concatenate([np.array(e) for e in v if e])))) for name, v in errors.items()},
          "improvement_95": [r3(v) for v in np.percentile(boots, (2.5, 97.5))]}


def large_angles(segments: list[Segment]) -> dict:
  """What happens above 85 degrees, where the car's steering faults if asked for torque too long"""
  above, pauses, stretches, faults_above, faults_below, on_below = 0.0, [], [], 0, 0, 0.0
  angle_rate = []
  for s in segments:
    big = np.abs(s.angle) >= 85
    rising = s.fault[1:] & ~s.fault[:-1]
    faults_above += int((rising & big[1:] & s.lka[:-1]).sum())
    faults_below += int((rising & ~big[1:] & s.lka[:-1]).sum())
    on_below += float((s.lka & ~big).sum()) * DT
    above += float((big & s.lka).sum()) * DT
    mask = s.lka & (np.abs(s.driver_torque) < 150) & s.lat_ok
    if mask.sum() > 20:
      angle_rate.extend(np.abs(np.gradient(s.angle, DT))[mask][::10])
    # openpilot's own pauses: the request bit off for a moment while the wheel is that far round
    on = s.lka & s.by_op
    off_at = None
    run = 0
    for i in range(1, len(on)):
      if big[i] and on[i - 1] and not on[i]:
        off_at = i
        stretches.append(run * DT)
      elif off_at is not None and on[i]:
        if (i - off_at) * DT < 0.3:
          pauses.append((i - off_at) * DT)
        off_at = None
      run = run + 1 if big[i] and on[i] else 0
  return {"seconds_steering_above_85": r3(above), "pauses_seen": len(pauses), "pause_seconds": spread(pauses),
          "steering_before_a_pause_seconds": spread([x for x in stretches if x > 0.1]),
          "faults_while_steering_above_85": faults_above, "faults_while_steering_below_85": faults_below,
          "seconds_steering_below_85": round(on_below), "angle_rate_deg_s": [r3(v) for v in np.percentile(angle_rate, (50, 99, 99.9))]}


# steering torque from lateral acceleration (idea 16)

BINS = ((1, 5), (5, 10), (10, 20), (20, 30), (30, 60))
OFFSETS = (-3, -2, -1, 3, 6, 10, 15)  # samples of 0.1 s: sunnypilot's past and future times


class Steering:
  """Rows of 10 Hz data: v, torque, lat accel, jerk, roll, and the past and future of lat accel and roll"""

  def __init__(self, v, torque, lat, jerk, roll, lats, rolls):
    self.v, self.torque, self.lat, self.jerk, self.roll, self.lats, self.rolls = v, torque, lat, jerk, roll, lats, rolls

  def take(self, m) -> "Steering":
    return Steering(self.v[m], self.torque[m], self.lat[m], self.jerk[m], self.roll[m], self.lats[m], self.rolls[m])

  def __len__(self) -> int:
    return len(self.v)


def make_rows(v, torque, lat, roll, good, group, lag_samples: int) -> tuple[Steering, np.ndarray]:
  """Torque is taken lag_samples before the lat accel it causes"""
  n = len(v)
  i = np.arange(max(3, lag_samples), n - 15)
  i = i[good[i] & (group[i - max(3, lag_samples)] == group[i + 15])]
  jerk = (lat[i + 1] - lat[i - 1]) / 0.2
  lats = np.stack([lat[i + o] for o in OFFSETS], 1)
  rolls = np.stack([roll[i + o] for o in OFFSETS], 1)
  return Steering(v[i], torque[i - lag_samples], lat[i], jerk, roll[i], lats, rolls), group[i]


def load_steering(data: Path):
  parts = [np.load(f) for f in sorted(data.glob("steering_*.npz"))]
  d = np.concatenate([p["data"] for p in parts])
  file = np.concatenate([p["ids"] for p in parts])
  order = np.argsort(file, kind="stable")
  d, file = d[order], file[order]
  v, torque, lat, roll = (d[:, i].astype(np.float32) for i in (0, 1, 2, 4))
  good = (d[:, 6] > 0.5) & (d[:, 7] < 0.5) & (v > 1) & np.isfinite(d[:, [0, 1, 2, 4]]).all(axis=1)  # the localizer's column is often empty
  print(f"steering rows {len(d)}, engaged {np.mean(d[:, 6] > 0.5):.0%}, hands off {np.mean(d[:, 7] < 0.5):.0%}, usable {good.mean():.0%}")
  lat, roll = np.nan_to_num(lat), np.nan_to_num(roll)
  return v, np.nan_to_num(torque), lat, roll, good, file, int(parts[0]["files"])


def proportional(r: Steering, p: dict) -> np.ndarray:
  """latcontrol_torque's feedforward with no error: lat accel, minus the road's roll, plus friction by the jerk, over the factor"""
  friction = np.clip(JERK_GAIN * r.jerk / FRICTION_THRESHOLD, -1, 1) * p["friction_lat"]
  return (r.lat - p["roll"] * G * r.roll + friction - p["offset"]) / p["factor"]


def fit_linear(r: Steering) -> dict:
  """The same form, fitted: what torqued would learn, with data from many cars"""
  x = np.stack((r.lat, np.clip(JERK_GAIN * r.jerk / FRICTION_THRESHOLD, -1, 1), -G * r.roll, np.ones(len(r))), 1).astype(float)
  keep = np.ones(len(r), dtype=bool)
  for _ in range(4):  # leave the worst out, so a few odd moments don't set the slope
    beta = np.linalg.lstsq(x[keep], r.torque[keep].astype(float), rcond=None)[0]
    keep = np.abs(x @ beta - r.torque) < 0.3
  factor = 1 / beta[0]
  return {"factor": float(factor), "friction_lat": float(beta[1] * factor), "roll": float(beta[2] * factor), "offset": float(-beta[3] * factor)}


def fit_total(r: Steering, roll_sign: float) -> dict:
  """As torqued learns it from a drive: the slope by total least squares, which doesn't flatten when both sides are noisy"""
  y = r.lat - roll_sign * G * r.roll
  keep = np.abs(r.torque) > 0.02
  points = np.stack((r.torque[keep], y[keep]), 1).astype(float)
  for _ in range(3):
    mean = points.mean(0)
    _, _, vt = np.linalg.svd(points - mean, full_matrices=False)
    factor = vt[0, 1] / vt[0, 0]
    far = np.abs((points - mean) @ vt[1]) > 0.6
    if not far.any():
      break
    points = points[~far]
  return {"factor": float(factor), "friction_lat": OP_FRICTION * float(factor), "roll": roll_sign, "offset": float(mean[1] - factor * mean[0])}


class Sunny:
  """sunnypilot's model file: a small fully connected net from 18 inputs to torque. Read here from its json"""

  def __init__(self, params: dict):
    self.mean, self.std = np.array(params["input_mean"], np.float32).T, np.array(params["input_std"], np.float32).T
    self.layers = []
    for layer in params["layers"]:
      w = np.array(layer[next(k for k in layer if k.endswith("_W"))], np.float32).T
      b = np.array(layer[next(k for k in layer if k.endswith("_b"))], np.float32).T
      self.layers.append((w, b, layer["activation"]))

  def __call__(self, r: Steering, jerk_share: float) -> np.ndarray:
    x = np.column_stack((r.v, r.lat, jerk_share * r.jerk, r.roll, r.lats, r.rolls)).astype(np.float32)
    x = (x - self.mean) / self.std
    for w, b, activation in self.layers:
      x = x @ w + b
      if activation != "identity":
        x = 1 / (1 + np.exp(-np.clip(x, -50, 50)))
    return x[:, 0]


class Residual:
  """What the proportional model misses, in lat accel, from (speed, lat accel, jerk, roll): two layers of tanh"""
  SCALE = np.array([20.0, 1.0, 1.0, 0.04], np.float32)
  SHIFT = np.array([20.0, 0.0, 0.0, 0.0], np.float32)

  def __init__(self, hidden: int = 16, seed: int = 0):
    rng = np.random.default_rng(seed)
    sizes = (4, hidden, hidden, 1)
    self.w = [(rng.standard_normal((i, o)) / np.sqrt(i)).astype(np.float32) for i, o in itertools.pairwise(sizes)]
    self.w[-1] *= 0.1
    self.b = [np.zeros(o, np.float32) for o in sizes[1:]]

  def __call__(self, v, lat, jerk, roll) -> np.ndarray:
    x = (np.column_stack((v, lat, jerk, roll)).astype(np.float32) - self.SHIFT) / self.SCALE
    for w, b in zip(self.w[:-1], self.b[:-1], strict=True):
      x = np.tanh(x @ w + b)
    return (x @ self.w[-1] + self.b[-1])[:, 0]

  def odd(self, v, lat, jerk, roll) -> np.ndarray:
    """A left turn mirrors a right turn: nothing on a straight road, and no matter which way round the data counts"""
    return (self(v, lat, jerk, roll) - self(v, -lat, -jerk, -roll)) / 2

  def train(self, x: np.ndarray, y: np.ndarray, epochs: int = 12, batch: int = 1024) -> None:
    x = np.concatenate((x, x * np.array([1, -1, -1, -1])))  # and every turn mirrored
    y = np.concatenate((y, -y))
    x = (x.astype(np.float32) - self.SHIFT) / self.SCALE
    y = y.astype(np.float32)
    params = self.w + self.b
    m, s = [np.zeros_like(p) for p in params], [np.zeros_like(p) for p in params]
    rng = np.random.default_rng(1)
    step, steps = 0, epochs * (len(x) // batch)
    for _ in range(epochs):
      order = rng.permutation(len(x))
      for k in range(len(x) // batch):
        at = order[k * batch:(k + 1) * batch]
        h = [x[at]]
        for w, b in zip(self.w[:-1], self.b[:-1], strict=True):
          h.append(np.tanh(h[-1] @ w + b))
        error = (h[-1] @ self.w[-1] + self.b[-1])[:, 0] - y[at]
        grad = (np.clip(error, -0.3, 0.3) / batch)[:, None]  # Huber: outliers pull only so hard
        gw, gb = [None] * 3, [None] * 3
        for i in (2, 1, 0):
          gw[i], gb[i] = h[i].T @ grad + 1e-5 * self.w[i], grad.sum(0)
          if i:
            grad = (grad @ self.w[i].T) * (1 - h[i] ** 2)
        step += 1
        rate = 0.005 * (1 + np.cos(np.pi * step / steps)) / 2 + 1e-4
        for p, g, mi, si in zip(params, gw + gb, m, s, strict=True):
          mi += 0.1 * (g - mi)
          si += 0.001 * (g * g - si)
          p -= rate * (mi / (1 - 0.9 ** step)) / (np.sqrt(si / (1 - 0.999 ** step)) + 1e-8)


def invert(model, r: Steering) -> np.ndarray:
  """The lat accel at which a model says this torque is what it takes. The past and future move with it, keeping their shape"""
  low, high = np.full(len(r), -6.0, np.float32), np.full(len(r), 6.0, np.float32)
  probe = model(Steering(r.v, r.torque, r.lat + 0.5, r.jerk, r.roll, r.lats + 0.5, r.rolls)) - model(r)
  sign = 1.0 if np.mean(probe) > 0 else -1.0
  for _ in range(24):
    mid = (low + high) / 2
    more = sign * (model(Steering(r.v, r.torque, mid, r.jerk, r.roll, r.lats + (mid - r.lat)[:, None], r.rolls)) - r.torque) < 0
    low, high = np.where(more, mid, low), np.where(more, high, mid)
  return (low + high) / 2


def score(models: dict, test: Steering) -> dict:
  out: dict = {}
  for name, model in models.items():
    torque_error = model(test) - test.torque
    lat_error = invert(model, test) - test.lat
    rows = []
    for low, high in (*BINS, (1, 60)):
      m = (test.v >= low) & (test.v < high)
      rows.append(None if m.sum() < 200 else {
        "n": int(m.sum()), "lat_rmse": r3(np.sqrt(np.mean(lat_error[m] ** 2))), "lat_mae": r3(np.mean(np.abs(lat_error[m]))),
        "torque_rmse": round(float(np.sqrt(np.mean(torque_error[m] ** 2))), 4)})
    out[name] = rows
  return out


def steering_models(data: Path, segments: list[Segment]) -> dict:
  v, torque, lat, roll, good, file, files = load_steering(data)
  rng = np.random.default_rng(2)
  test_file = (file // 200) % 5 == 4  # whole blocks of files, so that neighbours of one drive stay together
  # which way round the torque is, and how long it takes to act
  lags = {}
  for samples in range(6):
    rows, _ = make_rows(v, torque, lat, roll, good & ~test_file, file, samples)
    rows = rows.take(rng.choice(len(rows), min(len(rows), 400_000), replace=False))
    linear = fit_linear(rows)
    lags[samples] = (float(np.mean(np.minimum(np.abs(proportional(rows, linear) - rows.torque), 0.3))), linear)
  best = min(lags, key=lambda k: lags[k][0])
  linear = lags[best][1]
  sign = 1.0 if linear["factor"] > 0 else -1.0
  torque = torque * sign
  linear = linear | {"factor": linear["factor"] * sign}
  train, _ = make_rows(v, torque, lat, roll, good & ~test_file, file, best)
  train = train.take(rng.choice(len(train), min(len(train), 1_500_000), replace=False))
  test, _ = make_rows(v, torque, lat, roll, good & test_file, file, best)
  test = test.take(rng.choice(len(test), min(len(test), 200_000), replace=False))
  linear = fit_linear(train)

  # the proportional model as this tree starts with it, its roll the way the controller applies it
  roll_sign = 1.0 if linear["roll"] > 0 else -1.0  # which way round this data counts roll, next to lat accel
  stock = {"factor": OP_FACTOR, "friction_lat": OP_FRICTION * OP_FACTOR, "roll": roll_sign, "offset": 0.0}
  with urllib.request.urlopen(SUNNY_URL, timeout=60) as response:
    sunny = Sunny(json.load(response))
  sample = train.take(slice(0, 100_000))
  choices = []
  for jerk_share in (1.0, JERK_GAIN, 0.0):
    got = sunny(sample, jerk_share)
    way = 1.0 if np.dot(got, sample.torque) > 0 else -1.0
    choices.append((float(np.mean(np.abs(way * got - sample.torque))), jerk_share, way))
  _, jerk_share, way = min(choices)
  got = way * sunny(sample, jerk_share)
  scale, shift = np.linalg.lstsq(np.stack((got, np.ones(len(got))), 1), sample.torque, rcond=None)[0]

  learned_live = fit_total(train, roll_sign)
  # ours: the fitted proportional model plus what a small net finds on top of it
  net = Residual()
  base = train.lat - linear["roll"] * G * train.roll + np.clip(JERK_GAIN * train.jerk / FRICTION_THRESHOLD, -1, 1) * linear["friction_lat"] - linear["offset"]
  net.train(np.column_stack((train.v, train.lat, train.jerk, roll_sign * train.roll)), linear["factor"] * train.torque - base)

  def ours(r: Steering, bound: float = 10.0, params: dict = linear) -> np.ndarray:
    extra = np.clip(net.odd(r.v, r.lat, r.jerk, roll_sign * r.roll), -bound, bound)
    return proportional(r, params) + extra / params["factor"]

  # how far from the proportional model it ever needs to go: the bound is the largest correction nearly all driving calls for
  extra = np.abs(net.odd(test.v, test.lat, test.jerk, roll_sign * test.roll))
  bound = float(min(np.ceil(np.percentile(extra, 98) * 20) / 20, 0.6))
  def hooked(r: Steering, params: dict, limit: float) -> np.ndarray:
    """sunnypilot's model as openpilot/whiskers/learned_steering.py can feed it: no past or future, made odd, bounded"""
    def sunny_now(way_round: float) -> np.ndarray:
      lat, roll = way_round * r.lat, way_round * r.roll
      flat = Steering(r.v, r.torque, lat, way_round * r.jerk, roll, np.repeat(lat[:, None], 7, 1), np.repeat(roll[:, None], 7, 1))
      return way * sunny(flat, jerk_share)
    odd = (sunny_now(1.0) - sunny_now(-1.0)) / 2
    straight = proportional(r, params | {"offset": 0.0})
    extra = np.clip((odd - straight) * params["factor"], -limit, limit)
    return proportional(r, params) + extra / params["factor"]

  models = {
    **{f"sunnypilot as hooked, {name}, bound {limit}": lambda r, p=params, b=limit: hooked(r, p, b)
       for name, params in (("opendbc", stock), ("torqued", learned_live)) for limit in (0.25, 0.5)},
    "openpilot, opendbc's values": lambda r: proportional(r, stock),
    "openpilot, factor and offset learned as torqued does": lambda r: proportional(r, learned_live),
    "proportional, least squares on torque": lambda r: proportional(r, linear),
    "sunnypilot, as shipped": lambda r: way * sunny(r, jerk_share),
    "sunnypilot, rescaled": lambda r: scale * way * sunny(r, jerk_share) + shift,
    "WhiskersPilot net, bounded": lambda r: ours(r, bound),
    "WhiskersPilot net on opendbc's values, bounded": lambda r: ours(r, bound, stock),
  }
  result = {"jerk_share": jerk_share, "torque_way": way, "roll_sign": roll_sign,
            "files": files, "test_rows": len(test), "train_rows": len(train), "torque_lead_seconds": best / 10, "bins": BINS,
            "fitted_linear": {k: r3(val) for k, val in linear.items()}, "learned_as_torqued": {k: r3(val) for k, val in learned_live.items()},
            "bound_lat_accel": bound,
            "correction_percentiles": [r3(x) for x in np.percentile(extra, (50, 90, 98, 99.9))],
            "commaSteeringControl": score(models, test)}
  # a second look, at other logs: commaCarSegments, where openpilot was steering. No roll there, only what the accelerometer says
  other = segment_rows(segments, best)
  if other is not None:
    result["commaCarSegments"] = score(models, other)
    result["commaCarSegments_rows"] = len(other)
  return result


def segment_rows(segments: list[Segment], lag_samples: int) -> Steering | None:
  """The same rows from the CAN logs, at 10 Hz. Roll is estimated, with its sign taken from which way explains the torque"""
  parts = [[], [], [], [], [], []]
  for k, s in enumerate(segments):
    good = recent(s.lka & s.by_op & s.lat_ok & (np.abs(s.driver_torque) < 150) & (np.abs(s.angle) < 80), 1.0) & (s.v > 1)
    if good.sum() < 100:
      continue
    lat = savgol_filter(s.lat, 15, 2)
    roll = savgol_filter(s.roll_term, 51, 2) / G
    for part, x in zip(parts, (s.v, s.torque, lat, roll, good, np.full(len(s.v), k)), strict=True):
      part.append(x[::5])
  if not parts[0]:
    return None
  v, torque, lat, roll, good, group = (np.concatenate(p) for p in parts)
  best = None
  for lat_sign, roll_sign in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
    rows, _ = make_rows(v.astype(np.float32), torque.astype(np.float32), (lat_sign * lat).astype(np.float32),
                        (roll_sign * roll).astype(np.float32), good.astype(bool), group, lag_samples)
    linear = fit_linear(rows)
    error = float(np.mean(np.abs(proportional(rows, linear) - rows.torque)))
    if linear["factor"] > 0 and linear["roll"] > -0.2 and (best is None or error < best[0]):
      best = (error, rows)
  return None if best is None else best[1].take(slice(0, 200_000))


def main(data: Path, out: Path) -> None:
  out.mkdir(parents=True, exist_ok=True)
  segments = load_segments(data)
  cars = sorted({s.car for s in segments})
  total = max(cars) + 1
  everyone = list(range(total))
  results: dict = {"date": datetime.date.today().isoformat(), "sources": SOURCES, "segments": len(segments), "cars": len(cars),
                   "openpilot_longitudinal_segments": sum(s.source == "openpilot" for s in segments),
                   "openpilot_longitudinal_cars": len({s.car for s in segments if s.source == "openpilot"}), "speed_bins": SPEEDS}
  results["stop_shapes"] = stop_shapes(segments)
  (out / "results.json").write_text(json.dumps(results, indent=1))

  stats = long_stats(segments, total)
  fit = long_fit(stats, everyone)
  results["long"] = {"fit": fit, "spread": long_spread(stats, cars, fit)}
  # the same fit from aReqRaw, to see which of the two the car follows
  smoothed = [s.request for s in segments]
  for s in segments:
    s.request = s.raw_request
  raw = long_fit(long_stats(segments, total), everyone)
  for s, request in zip(segments, smoothed, strict=True):
    s.request = request
  results["long"]["from_areq_raw"] = {r: {k: raw[r][k] for k in ("delay", "tau", "rmse")} for r in REGIMES}
  for source in ("factory", "openpilot"):
    part = [s for s in segments if s.source == source]
    results["long"][source] = long_fit(long_stats(part, total), everyone)
  without = {k: long_fit(stats, [c for c in everyone if c % FOLDS != k]) for k in range(FOLDS)}
  stops = logged_stops(segments)
  results["long"]["stops"] = validate_stops(stops, without)
  results["long"]["hard_braking"] = hard_braking(segments, fit)
  results["long"]["creep"] = creep(segments)

  st = steer_stats(segments, total)
  steer = steer_fit(st, everyone)
  results["steer"] = {"fit": steer, "spread": steer_spread(st, cars, steer), "speed_bins": STEER_SPEEDS,
                      "large_angles": large_angles(segments),
                      "held_out": validate_steer(segments, {k: steer_fit(st, [c for c in everyone if c % FOLDS != k]) for k in range(FOLDS)})}
  (out / "results.json").write_text(json.dumps(results, indent=1))
  results["learned"] = steering_models(data, segments)
  (out / "results.json").write_text(json.dumps(results, indent=1))
  print(json.dumps(results))


if __name__ == "__main__":
  main(Path(sys.argv[1]), Path(sys.argv[2]))
