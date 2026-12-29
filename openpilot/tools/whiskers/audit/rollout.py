#!/usr/bin/env python3
"""rollout.py OUT.npz VARIANT_JSON|@FILE.json:FIRST-LAST DIR ROUTE [MAP.sqlite]: a virtual car along a recorded road, with the version's own planner and
map code.

The driving model isn't run: its recorded plan is taken by PLACE. Where the virtual car is faster or slower than the recorded one was, the plan keeps
that difference on open road and loses it where the plan slows down. How much the model minds a difference was measured with looplong.py, which runs
the model on the video, for the drives whose video is there: 4,678 pairs of the same place at two speeds gave -0.026 m/s^2 for each m/s (ANSWER). It
hardly minds. This makes every minute with a recorded plan usable, also of the drive whose video is not there. Nobody touches the pedals; after two
seconds at a standstill the driver presses the gas, as WhiskersPilot asks for."""

import hashlib
import importlib.util
import json
import os
import sys
import time

import numpy as np

import measure as M

if os.environ.get("APPROACH"):  # another version of this one file, in an otherwise equal tree
  _spec = importlib.util.spec_from_file_location("openpilot.whiskers.approach", os.environ["APPROACH"])
  sys.modules[_spec.name] = importlib.util.module_from_spec(_spec)
  _spec.loader.exec_module(sys.modules[_spec.name])
  print("approach.py is", os.environ["APPROACH"], hashlib.md5(open(os.environ["APPROACH"], "rb").read()).hexdigest()[:8])

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.sonata_model import Brakes, fitted

DT = 0.05
T = np.array(ModelConstants.T_IDXS)
ANSWER = -0.026  # 1/s
S_ALL = ('carControl', 'carState', 'controlsState', 'radarState', 'modelV2', 'selfdriveState', 'vehicleParameters', 'whiskersMapInfo', 'navInstruction')
COLS = (
  "t S v a i v_rec a_model a_plan reason stopping holding push set lat gas low lowx lead lead_v " + "hint stop_at asked_sign src map_dist map_kind map_sure off"
).split()


class Feed:
  def __init__(self):
    self.data = {k: getattr(messaging.new_message(k), k) for k in S_ALL}
    self.alive, self.valid, self.updated = dict.fromkeys(S_ALL, True), dict.fromkeys(S_ALL, True), dict.fromkeys(S_ALL, False)
    self.alive['navInstruction'] = self.valid['navInstruction'] = self.valid['whiskersMapInfo'] = False
    self.logMonoTime, self.recv_time, self.seen = dict.fromkeys(S_ALL, 0), dict.fromkeys(S_ALL, 0.0), dict.fromkeys(S_ALL, True)

  def __getitem__(self, s):
    return self.data[s]

  def all_checks(self, *_):
    return True


def map_messages(D, path, with_route, older=0.0):
  """What mapinfod would say, once a second of the recorded drive: [(distance driven, message bytes)]"""
  from pathlib import Path
  from openpilot.selfdrive.navigation import map_details as md, mapinfod, road_ahead
  from openpilot.selfdrive.navigation.helpers import MAX_ADVANCE_SECONDS

  details, info = md.MapDetails(Path(path)), []
  s, lat, lon = D["dist"], D["gps_lat"], D["gps_lon"]
  ok = (lat != 0) & (lon != 0)
  route = None
  if with_route:
    keep, last = [], -1e9
    for i in np.flatnonzero(ok):
      if s[i] - last >= 12:
        keep.append(i)
        last = s[i]
    route = mapinfod.RouteAhead(np.column_stack([lon[keep], lat[keep]]))
  previous = heading = None
  # the receiver gives a position once a second: mapinfod adds what was driven since (helpers.traveled_since_fix).
  # Without that every line is up to 15 m too far away
  arrived = np.concatenate([[True], (np.diff(lat) != 0) | (np.diff(lon) != 0)])
  arrived = np.maximum.accumulate(np.where(arrived, np.arange(len(s)), 0))
  for i in range(30, len(s), 20):
    # older: gps_age.py's finding, if the version counted it in
    moved = float(D["v"][arrived[i]]) * (min((i - arrived[i]) * DT, MAX_ADVANCE_SECONDS) + older)
    k = min(int(np.searchsorted(s, s[i] - 15)), i - 26)
    if not ok[i] or D["gap"][max(i - 20, 0) : i + 1].any():
      previous = None
      continue
    if k >= 0 and D["v"][i] > 3 and ok[k]:
      heading = float(np.degrees(np.arctan2((lon[i] - lon[k]) * np.cos(np.radians(lat[i])), lat[i] - lat[k])) % 360)
    if heading is None:
      continue
    at = road_ahead.match(details, lon[i], lat[i], heading, 20.0, previous)
    previous = (at.edge, at.direction) if at is not None else None
    ahead = mapinfod.along_road(details, at, moved) if at is not None else None
    if route is not None:
      here = route.tracker.project(lon[i], lat[i]) + moved
      if route.tracker.distance_from(lon[i], lat[i]) < mapinfod.ON_ROUTE:
        route.update(details, here)
        limit, following, distance = road_ahead.speed_limits(route.pieces, here)
        curves = [
          road_ahead.Curve(c.start - here, c.end - here, c.radius, c.heading, c.advisory)
          for c in route.curves
          if c.end > here and c.start < here + road_ahead.HORIZON
        ]
        ahead = mapinfod.Ahead(
          limit,
          following,
          distance,
          road_ahead.stops_on(route.pieces, here),
          curves[: road_ahead.MAX_CURVES],
          True,
          "",
          details.path.name,
          min(max(float(route.tracker.distance[-1]) - here, 0.0), road_ahead.HORIZON),
        )
    info.append((s[i], mapinfod.message(ahead).to_bytes()))
  return info


def hills(D):
  """What the real car did beyond what the car model makes of the recorded plan, by place: hills, wind, and where the model is wrong. m/s^2.
  Without it the virtual car keeps speeds that the real one did not: at 0 m/s^2 asked for it lost speed on every rise."""
  n = len(D["v"])
  want = np.zeros(n)
  plant = None
  for i in range(n):
    if plant is None or D["gap"][i]:
      plant, a = Brakes(fitted()[0], DT), D["a"][i]
    goal, tau = plant.step(float(D["plan_a"][i]), float(D["v"][i]))
    a += (goal - a) * DT / (tau + DT)
    want[i] = a
  ok = (D["long_on"] > 0) & (D["gas"] == 0) & (D["brake"] == 0) & (D["v"] > 4)
  ok = np.convolve(~ok, np.ones(41), "same") < 0.5  # and a second either side
  w = np.ones(41)
  part = np.cumsum(D["gap"])
  out = np.zeros(n)
  for p in np.unique(part):
    I = np.flatnonzero(part == p)
    if len(I) < 60 or not ok[I].any():
      continue
    good = np.convolve(ok[I], w, "same")
    mean = np.convolve(np.where(ok[I], D["a"][I] - want[I], 0.0), w, "same") / np.maximum(good, 1)
    known = np.flatnonzero(good > 10)
    if not len(known):
      continue
    near = np.interp(I - I[0], known, mean[known])
    away = np.min(np.abs((I - I[0])[:, None] - known[np.clip(np.searchsorted(known, I - I[0])[:, None] + np.array([-1, 0]), 0, len(known) - 1)]), axis=1)
    out[I] = np.clip(near * np.exp(-away / 60.0), -0.8, 0.8)
  return out


def plan_from(D, j, v):
  """The recorded plan at this place for a car that is here at another speed"""
  x, w, yaw = D["plan"][j][0].astype(float), np.maximum(D["plan"][j][2].astype(float), 0.0), D["plan"][j][3].astype(float)
  off = v - D["v"][j]
  if abs(off) < 0.15:
    return x, D["plan"][j][2].astype(float), yaw
  place = np.maximum.accumulate(x + np.arange(33) * 1e-4)
  bend = yaw / np.maximum(w, 1.0)
  dt = 0.1
  X, U = [0.0], [max(v, 0.0)]
  for n in range(1, 101):
    goal = float(np.interp(X[-1], place, w))
    goal += off * np.exp(n * dt * ANSWER) * min(goal / max(D["v"][j], 1.0), 1.0)
    U.append(max(goal, 0.0))
    X.append(X[-1] + (U[-1] + U[-2]) / 2 * dt)
  tt = np.arange(101) * dt
  xs, us = np.interp(T, tt, X), np.interp(T, tt, U)
  return xs, us, np.interp(xs, place, bend) * us


def without_the_foot(D):
  """The plan as it was just before the driver braked, fixed to the road until the car drove on: the recorded plan after that holds the driver's own braking.
  The model would have seen more on the way there, so this is the worst case for a stop, not what is likely."""
  D = dict(D)
  for k in ("plan", "v", "m_a", "m_stop"):
    D[k] = np.array(D[k])
  s, speed, braked = D["dist"], np.array(D["v"]), 0
  part = np.cumsum(D["gap"])
  for a, b in M.runs(D["brake"] > 0, 60):
    k = a - 4
    if k < 0 or part[k] != part[min(b, len(s) - 1)] or speed[k] < 4:
      continue
    x, w, bend = (
      D["plan"][k][0].astype(float),
      np.maximum(D["plan"][k][2].astype(float), 0.0),
      D["plan"][k][3].astype(float) / np.maximum(D["plan"][k][2].astype(float), 1.0),
    )
    place = np.maximum.accumulate(x + np.arange(33) * 1e-4)
    end = int(np.searchsorted(s, s[b - 1] + 15))
    braked += 1
    for j in range(k, min(end, len(s))):
      X, U = [s[j] - s[k]], [float(np.interp(s[j] - s[k], place, w))]
      for _ in range(100):
        U.append(float(np.interp(X[-1], place, w)))
        X.append(X[-1] + (U[-1] + U[-2]) / 2 * 0.1)
      tt = np.arange(101) * 0.1
      xs, us = np.interp(T, tt, X), np.interp(T, tt, U)
      D["plan"][j][0], D["plan"][j][2], D["plan"][j][3] = xs - X[0], us, np.interp(xs, place, bend) * us
      D["v"][j], D["m_stop"][j] = max(U[0], 0.1), U[5] < 0.3
      D["m_a"][j] = (U[5] - U[0]) / 0.5
  print("brakings of the driver taken out of the plan:", braked)
  return D


def why_off(rule, w):
  """What keeps Keep Up Speed from pushing now, by the version's own conditions"""
  if rule is None or not rule.on.floor or w is None:
    return "switched off"
  from openpilot.whiskers import approach as ap

  c = float(rule._curve_speeds(w, 0.2).min())
  here = rule._from_here(w)
  planned = np.maximum(w.speeds, 0.0)
  checks = (
    ("slow", w.v < ap.FLOOR_SPEED),
    ("busy", w.busy),
    ("car", any(d < ap.FLOOR_LEAD * w.v or s < w.v for d, s in w.leads)),
    ("hint of a car", w.hint > ap.FLOOR_HINT and not w.leads),
    ("turn", w.turn < ap.FLOOR_TURN),
    ("map ahead", here < w.v),
    ("braking", rule.out is not None),
    ("stopping", rule.stop_at is not None or rule.holding),
    ("model brakes", w.a_model < ap.FLOOR_MODEL),
    ("model's plan", bool(planned.min() < ap.FLOOR_PLAN * w.v)),
    ("just cleared", rule.clear_for < ap.FLOOR_CLEAR),
    ("model objects", rule.feels < ap.FLOOR_FADE[1]),
    ("bend", c < w.v + 0.5),
    ("near the set speed", w.v_set < w.v + 1.0),
    ("map's limit", w.limit > 0 and w.limit + ap.OVER_LIMIT < w.v + 0.5),
  )
  return next((n for n, x in checks if x), "pushing" if rule.push > 0.05 else "other")


def main():
  out, variant, folder, route = sys.argv[1:5]
  if variant.startswith("@"):  # @file.json:first-last minute
    variant, _, minutes = variant[1:].partition(":")
    variant = json.dumps(dict(json.load(open(variant)), minutes=[int(q) for q in minutes.split("-")]))
  V = json.loads(variant)
  D = M.load(folder, route)
  s, n = D["dist"], len(D["dist"])
  params = Params()
  from openpilot.whiskers.features import FEATURES

  recorded = {}
  for f in sorted(__import__("glob").glob(f"{folder}/{route}*.npz")):
    z = np.load(f, allow_pickle=True)
    if "params" in z.files:
      recorded = dict(z["params"][0])
      if len(recorded) > 3:
        break
  names = {f.param: f for f in FEATURES}
  for k, f in names.items():
    if isinstance(f.default, bool):
      try:
        params.put_bool(k, bool(f.default), block=True)
      except Exception:
        print("this build has no setting", k)
  if V.get("recorded"):  # the drive's own switches, for what drove
    for k, x in recorded.items():
      if k in names and isinstance(names[k].default, bool) and x in ("0", "1"):
        params.put_bool(k, x == "1", block=True)
  for k, x in V.get("params", {}).items():
    if k in names:
      params.put_bool(k, bool(x), block=True)
    else:
      print("no such setting here:", k)
  CP = messaging.log_from_bytes(open(V.get("cp", "carparams.bin"), "rb").read()).carParams
  info = map_messages(D, sys.argv[5], V.get("route", False), V.get("older", 0.0)) if len(sys.argv) > 5 and V.get("map", True) else []
  for minute, second in V.get("without", []):  # what the map says at this place is taken out: a stop that no map has
    place = s[np.flatnonzero((D["minute"] == minute) & (np.abs(D["second"] - second) < 0.06))[0]]
    gone = 0
    for k, (at, raw) in enumerate(info):
      b = messaging.log_from_bytes(raw).as_builder()
      told = [y.to_dict() for y in b.whiskersMapInfo.stops]
      keep = [y for y in told if abs(at + y["distance"] - place) > 45]
      if len(keep) < len(told):
        gone += 1
        b.whiskersMapInfo.stops = keep
        info[k] = (at, b.to_bytes())
    print(f"taken out of the map at {minute}:{second}: told {gone} times")
  at_info = np.array([q[0] for q in info])
  rows, t0 = [], time.monotonic()
  part = np.cumsum(D["gap"])
  hill = hills(D) if V.get("hills", True) else np.zeros(n)
  if V.get("nofoot"):
    D = without_the_foot(D)
  eyes = None
  if V.get("eyes"):  # the model itself on the small pictures, near one place: {"eyes": folder, "around": [minute, second], "before": s, "after": s}
    from eyes import Eyes

    eyes = Eyes(V["eyes"], route)
    at = int(np.flatnonzero(D["minute"] == V["around"][0])[0] + V["around"][1] * 20)
    near = np.zeros(n, bool)
    near[max(at - int(V.get("before", 35) * 20), 0) : at + int(V.get("after", 4) * 20)] = True
  feed = Feed()
  first, last_minute = V.get("minutes", [0, 999])
  for p in np.unique(part):
    I = np.flatnonzero((part == p) & (D["minute"] >= first) & (D["minute"] <= last_minute) & (near if eyes else True))
    if len(I) < 200:
      continue
    planner = LongitudinalPlanner(CP)
    plant = Brakes(fitted()[0], DT)
    i, warm = 0, 100 if eyes else 40
    S, v, a = s[I[0]], D["v"][I[0]], 0.0
    stand = gas_left = 0.0
    end = s[I[-1]] - 2.0
    vset = 0.0
    seg = s[I]
    while S < end and i < 2 * len(I) + 2000:
      j = int(I[min(i, len(I) - 1)] if i < warm else I[np.clip(np.searchsorted(seg, S, side="right") - 1, 0, len(I) - 1)])
      if i < warm:
        S, v, a = s[j], D["v"][j], D["a"][j]
      if 20 < D["set"][j] < 200:
        vset = D["set"][j]
      elif vset == 0:
        near = D["set"][I][(D["set"][I] > 20) & (D["set"][I] < 200)]
        vset = float(near[0]) if len(near) else max(v * 3.6, 50.0)
      x, u, yaw = plan_from(D, j, v)
      off = v - D["v"][j]
      a_model = float(D["m_a"][j] + off * ANSWER)
      wr = D["plan"][j][2]
      if wr.min() < 0.7 * D["v"][j]:  # it slows down for something there: from another speed that takes another braking
        a_model -= float(np.clip((v**2 - D["v"][j] ** 2) / (2 * max(D["plan"][j][0][int(wr.argmin())], 5.0)), -2, 2))
      a_model = float(np.clip(a_model, -3.5, 2.0))
      gas = gas_left > 0
      m = messaging.new_message('modelV2')
      q = m.modelV2
      q.position.x, q.position.t, q.velocity.x, q.velocity.t = x.tolist(), T.tolist(), u.tolist(), T.tolist()
      q.orientationRate.z, q.orientationRate.t = yaw.tolist(), T.tolist()
      q.action.desiredAcceleration, q.action.shouldStop = a_model, bool(D["m_stop"][j] and v < 1.0)
      leads = q.init('leadsV3', 3)
      for l in leads:
        l.t, l.a, l.v, l.x = [0.0, 2.0, 4.0, 6.0, 8.0, 10.0], [0.0] * 6, [0.0] * 6, [0.0] * 6
      leads[0].prob, leads[0].a = float(D["ml_p"][j]), [float(D["ml_a"][j])] * 6
      if eyes:
        j_next = min(j + 1, n - 1)
        m = eyes.see(
          int(D["minute"][j]),
          int(round(D["second"][j] * 20)),
          float(np.clip(S - s[j], 0, max(s[j_next] - s[j], 0))),
          (0.0, D["cal_pitch"][j], D["cal_yaw"][j]),
          float(D["cal_h"][j]) or 1.22,
          max(v, 0.1),
          int(i * DT * 1e9) + 10**9,
        )
        q = m.modelV2
        u, x, a_model = np.array(q.velocity.x), np.array(q.position.x), float(q.action.desiredAcceleration)
      cs = messaging.new_message('carState')
      c = cs.carState
      c.vEgo, c.aEgo, c.vCruise, c.standstill, c.gasPressed = float(v), float(a), float(vset), bool(v < 0.01), bool(gas)
      c.leftBlinker, c.rightBlinker = bool(D["blink_l"][j]), bool(D["blink_r"][j])
      c.cruiseState.enabled = True
      ks = messaging.new_message('controlsState')
      ks.controlsState.longControlState, ks.controlsState.curvature = "off" if gas or i < warm else "pid", float(D["curv"][j])
      rs = messaging.new_message('radarState')
      for one, k in ((rs.radarState.leadOne, "lead"), (rs.radarState.leadTwo, "lead2")):
        if D[k][j]:
          one.present, one.dRel, one.vLead = True, max(float(D[k + "_d"][j] - (S - s[j])), 0.5), float(D[k + "_v"][j])
          one.vRel, one.vLeadK, one.modelProb, one.aLeadTau = one.vLead - float(v), one.vLead, float(D["lead_p"][j]), 1.5
          one.aLeadK = float(D["lead_a"][j]) if k == "lead" else 0.0
      ss = messaging.new_message('selfdriveState')
      ss.selfdriveState.enabled, ss.selfdriveState.personality = True, int(D["personality"][j])
      vp = messaging.new_message('vehicleParameters')
      vp.vehicleParameters.roll = float(D["roll"][j])
      feed.data.update(
        carState=c,
        controlsState=ks.controlsState,
        modelV2=q,
        radarState=rs.radarState,
        selfdriveState=ss.selfdriveState,
        vehicleParameters=vp.vehicleParameters,
      )
      feed.updated = dict.fromkeys(S_ALL, True)
      feed.updated['whiskersMapInfo'] = False
      feed.logMonoTime = dict.fromkeys(S_ALL, int(i * DT * 1e9) + 10**9)
      if len(at_info) and i % 20 == 0:
        k = int(np.searchsorted(at_info, S, side="right") - 1)
        if k >= 0 and S - at_info[k] < 60:
          b = messaging.log_from_bytes(info[k][1]).as_builder()
          d = float(S - at_info[k])
          for y in b.whiskersMapInfo.stops:
            y.distance = y.distance - d
          for y in b.whiskersMapInfo.curves:
            y.start, y.end = y.start - d, y.end - d
          b.whiskersMapInfo.reach = max(b.whiskersMapInfo.reach - d, 0.0)
          feed.data['whiskersMapInfo'], feed.valid['whiskersMapInfo'], feed.updated['whiskersMapInfo'] = b.whiskersMapInfo, b.valid, True
      planner.update(feed)
      a_plan = float(planner.output_a_target)
      rule = getattr(getattr(planner, "approach", None), "rule", None)
      reason = rule.reason if rule is not None else "nothing"
      z = int(u.argmin())
      mi = feed.data['whiskersMapInfo'].stops if feed.valid['whiskersMapInfo'] else []
      nx = next((y for y in mi if y.distance > -2), None)
      rows.append(
        (
          i * DT,
          S,
          v,
          a,
          j,
          D["v"][j],
          a_model,
          a_plan,
          reason,
          bool(rule and rule.stop_at is not None),
          bool(rule and rule.holding),
          rule.push if rule else 0.0,
          vset,
          D["curv"][j] * v * v,
          gas,
          u[z],
          x[z],
          D["lead_d"][j] if D["lead"][j] else 0.0,
          D["lead_v"][j] if D["lead"][j] else 0.0,
          q.leadsV3[0].prob,
          (rule.stop_at or 0.0) if rule else 0.0,
          rule.asked.get("sign", 0.0) if rule else 0.0,
          str(planner.mpc.source),
          nx.distance if nx is not None else -1.0,
          str(nx.kind) if nx is not None else "",
          bool(nx.facesUs) if nx is not None else False,
          why_off(rule, getattr(planner.approach, "world", None)) if V.get("why", True) and i % 4 == 0 else (rows[-1][-1] if rows else ""),
        )
      )
      if i >= warm:
        if gas:
          gas_left -= DT
          goal, tau = 1.4, 0.3
        else:
          stop = planner.output_should_stop
          goal, tau = plant.step(min(a_plan, -0.5) if stop and v <= 0.3 else a_plan, v)
          if v > 1.0:
            goal += hill[j]
        a += (goal - a) * DT / (tau + DT)
        w = max(v + a * DT, 0.0)
        S += (v + w) / 2 * DT
        v = w
        if v <= 0 and a < 0:
          a = 0.0
        stand = stand + DT if v < 0.1 else 0.0
        if stand > 2.0 and gas_left <= 0:
          gas_left, stand = 2.0, 0.0
      i += 1
  R = {c: np.array([r[k] for r in rows]) for k, c in enumerate(COLS)}
  np.savez_compressed(out, route=route, variant=variant, **R)
  print(f"{route} {len(rows)} frames in {time.monotonic() - t0:.0f} s -> {out}", flush=True)


if __name__ == "__main__":
  with OpenpilotPrefix():
    main()
