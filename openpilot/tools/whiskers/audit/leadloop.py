#!/usr/bin/env python3
"""leadloop.py CASES.npz OUT.json [NAME...]: which part makes the braking behind a car late? The build's own planner drives a virtual Sonata behind the car
that was really ahead, and one thing is changed at a time.

CASES.npz comes from lead_cases.py. The other car goes as it did in truth. The virtual car sees it with the errors that the 3X had at that moment ("seen"),
without them ("true"), or as the Sonata's own camera saw it ("eye", with radard's own filter). "nobrakelag": the car does at once what is asked. "nomodel": the
lead planner and WhiskersPilot's own rules alone, without what the driving model asks. What the recorded car did beyond what was asked of it (hills) is added.
"as driven" has to come close to the recording; if it doesn't, the others prove nothing. Where the driver braked, the virtual car goes on alone.

Runs on Linux with the build's tree on PYTHONPATH (solver and params built)."""

import json
import os
import sys

import numpy as np

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.sonata_model import Brakes, fitted

DT = 0.05
T = np.array(ModelConstants.T_IDXS)
ANSWER = -0.026  # 1/s, how much the model minds another speed than the recorded one: rollout.py
SERVICES = ('carControl', 'carState', 'controlsState', 'radarState', 'modelV2', 'selfdriveState', 'vehicleParameters', 'whiskersMapInfo', 'navInstruction')
MPH = 2.23694

VARIANTS = {
  "as driven": {},
  "true sight": {"sight": "true"},
  "car's camera": {"sight": "eye"},
  "no brake lag": {"lag": False},
  # which part of what the Sonata's camera says makes the difference
  "camera's distance": {"sight": "eye", "parts": "d"},
  "camera's speed": {"sight": "eye", "parts": "v"},
  "camera's braking": {"sight": "eye", "parts": "a"},
  "camera's speed and braking": {"sight": "eye", "parts": "va"},
  "2 m shorter": {"shorter": 2.0},
  # the 3X alone, with the other car's braking taken from how its speed changes, as radard does with a radar. An experiment
  "3X, braking from speed": {"own": True},
  "3X, the harder of both": {"own": True, "harder": True},
  "without the model": {"model": False},
  "Aggressive": {"mood": 0},
  "Standard": {"mood": 1},
  "Relaxed": {"mood": 2},
  "without More Room": {"params": {"WhiskersLeadRoom": False}},
  "without Early Braking": {"params": {"WhiskersEarlyBraking": False}},
  "camera and Standard": {"sight": "eye", "mood": 1},
  "true sight, no lag": {"sight": "true", "lag": False},
  "braking remembered": {"tau": 1.5},
  "remembered, foresight": {"tau": 1.5, "rule": {}},
  "remembered, camera, foresight": {"tau": 1.5, "rule": {}, "sight": "eye"},
  # what could be done about it: brake evenly for where the car ahead will stand if it goes on braking as it does. An experiment, not a finished rule
  "foresight": {"rule": {}},
  "foresight, camera": {"rule": {}, "sight": "eye"},
  "foresight, late": {"rule": {"start": 0.9, "least": 1.5}},
  "foresight, Relaxed": {"rule": {}, "mood": 2},
}


class Feed:
  def __init__(self):
    self.data = {k: getattr(messaging.new_message(k), k) for k in SERVICES}
    self.alive, self.valid, self.updated = dict.fromkeys(SERVICES, True), dict.fromkeys(SERVICES, True), dict.fromkeys(SERVICES, True)
    for k in ('navInstruction', 'whiskersMapInfo'):
      self.alive[k] = self.valid[k] = self.updated[k] = False
    self.logMonoTime, self.recv_time, self.seen = dict.fromkeys(SERVICES, 0), dict.fromkeys(SERVICES, 0.0), dict.fromkeys(SERVICES, True)

  def __getitem__(self, s):
    return self.data[s]

  def all_checks(self, *_):
    return True


def filtered(v):
  """Speed, acceleration and how long it lasts, as radard makes them from a radar track's speed"""
  from openpilot.selfdrive.controls.radard import KalmanParams, Track

  out, track = [], None
  for x in v:
    if not np.isfinite(x):
      track = None
      out.append((np.nan, 0.0, 0.3))
      continue
    if track is None:
      track = Track(0, float(x), KalmanParams(DT))
    track.update(50.0, 0.0, 0.0, float(x))
    out.append((track.vLeadK, track.aLeadK, float(track.aLeadTau.x)))
  return np.array(out)


def needed(v, gap, other, other_a, room=5.0):
  """The even braking that ends `room` behind the car ahead if it goes on as it does"""
  left = max(gap - room, 1.0)
  to_match = max(v - other, 0.0) ** 2 / (2 * left)
  return max(to_match, v**2 / (2 * (left + other**2 / (-2 * other_a)))) if other_a < -0.4 else to_match


def plan_here(plan, ahead, v, v_then):
  """The model's plan for a car that is `ahead` m farther on than the recorded one was, at another speed: what it plans stays at its place on the road"""
  x, w = np.maximum.accumulate(plan[0] + np.arange(33) * 1e-4), np.maximum(plan[2], 0.0)
  off, X, U, dt = v - v_then, [0.0], [max(v, 0.0)], 0.2
  for n in range(1, 51):
    goal = float(np.interp(X[-1] + ahead, x, w))
    U.append(max(goal + off * np.exp(n * dt * ANSWER) * min(goal / max(v_then, 1.0), 1.0), 0.0))
    X.append(X[-1] + (U[-1] + U[-2]) / 2 * dt)
  tt = np.arange(51) * dt
  return np.interp(T, tt, X), np.interp(T, tt, U)


class Foresight:
  """The even braking (m/s^2) that ends `room` m behind the place where the car ahead comes to stand, once that takes `start`. From what the planner is told
  alone. `least`: a braking car ahead is expected to brake at least this hard, `lag`: s until our own brakes answer"""

  def __init__(self, start=0.6, keep=0.35, least=1.0, room=5.0, lag=0.5, brakes=0.4, smooth=0.4, most=2.5, jerk=1.5):
    self.__dict__.update(locals())
    self.a, self.on, self.out = 0.0, False, 0.0

  def cap(self, ask, v, lead):
    need = 0.0
    if lead.present:
      self.a += (float(lead.aLeadK) - self.a) * DT / (self.smooth + DT)
      other = max(float(lead.vLead), 0.0)
      if self.a < -self.brakes or other < 1.0:
        way = other**2 / (2 * max(-self.a, self.least))
        need = v**2 / (2 * max(float(lead.dRel) - self.room - self.lag * v + way, 1.0))
    else:
      self.a = 0.0
    self.on = need > (self.keep if self.on else self.start) and v > 2.0
    goal = min(need, self.most) if self.on else 0.0
    self.out += float(np.clip(goal - self.out, -2 * self.jerk * DT, self.jerk * DT))
    return min(ask, -self.out) if self.out > 0.05 else ask


def drive(c, CP, V):
  feed, planner, plant = Feed(), LongitudinalPlanner(CP), Brakes(fitted()[0], DT)
  n, warm = len(c["v"]), 40
  # what the car did beyond what was asked, by the same car model: hills, wind, wear
  ghost, extra, a = Brakes(fitted()[0], DT), np.zeros(n), c["a"][0]
  for i in range(n):
    goal, tau = ghost.step(float(c["cmd"][i]), float(c["v"][i]))
    a += (goal - a) * DT / (tau + DT)
    extra[i] = c["a"][i] - a if c["auto"][i] > 0.5 and c["v"][i] > 1.5 else np.nan
  good = np.flatnonzero(np.isfinite(extra))
  extra = np.interp(np.arange(n), good, extra[good]) if len(good) else np.zeros(n)
  extra = np.convolve(np.pad(extra, 20, mode="edge"), np.ones(41) / 41, "valid")
  eye, own = filtered(c["eye_v"]), filtered(np.where(c["r1_on"] > 0.5, c["r1_v"], np.nan))
  rule = Foresight(**V["rule"]) if "rule" in V else None
  place = c["dist"] + c["true_d"]
  S, v, a = c["dist"][0], c["v"][0], c["a"][0]
  out = []
  for i in range(n):
    if i < warm:
      S, v, a = c["dist"][i], c["v"][i], c["a"][i]
    off = v - c["v"][i]
    x, speeds = plan_here(c["plan"][i], S - c["dist"][i], v, c["v"][i])
    # the model answered to the gap that it saw. In another gap it would ask for that much more or less as the gap then takes
    more = (
      needed(v, place[i] - S, c["true_v"][i], c["true_a"][i]) - needed(c["v"][i], c["true_d"][i], c["true_v"][i], c["true_a"][i])
      if c["r1_on"][i] > 0.5
      else 0.0
    )
    a_model = float(np.clip(c["m_a"][i] + off * ANSWER - np.clip(more, -2.5, 2.5), -3.5, max(c["m_a"][i], 0.3)))
    m = messaging.new_message('modelV2')
    q = m.modelV2
    if not V.get("model", True):
      speeds, x, a_model = np.full(33, max(v, 0.5)), max(v, 0.5) * T, 2.0
    q.position.x, q.position.t, q.velocity.x, q.velocity.t = x.tolist(), T.tolist(), speeds.tolist(), T.tolist()
    q.orientationRate.z, q.orientationRate.t = [0.0] * 33, T.tolist()
    q.action.desiredAcceleration, q.action.shouldStop = a_model, bool(c["m_stop"][i] and v < 1.0 and V.get("model", True))
    leads = q.init('leadsV3', 3)
    for L in leads:
      L.t, L.a, L.v, L.x = [0.0, 2.0, 4.0, 6.0, 8.0, 10.0], [0.0] * 6, [0.0] * 6, [0.0] * 6
    leads[0].prob = float(c["r1_p"][i])
    gap = place[i] - S
    rs = messaging.new_message('radarState')
    one = rs.radarState.leadOne
    if c["r1_on"][i] > 0.5 and np.isfinite(gap):
      sight = V.get("sight", "seen")
      # radard: the braking counts for 0.3 s without radar, 1.5 with
      d, speed, brake, last = gap + (c["r1_d"][i] - c["true_d"][i]) - V.get("shorter", 0.0), c["r1_v"][i], c["r1_a"][i], V.get("tau", c["r1_tau"][i])
      if "own" in V and np.isfinite(own[i, 1]) and not (V.get("harder") and own[i, 1] > brake):
        brake, last = own[i, 1], own[i, 2]
      if sight == "eye" and np.isfinite(eye[i, 0]):
        parts = V.get("parts", "dva")
        d = gap + (c["eye_d"][i] - c["true_d"][i]) if "d" in parts else d
        speed = eye[i, 0] if "v" in parts else speed
        brake, last = (eye[i, 1], eye[i, 2]) if "a" in parts else (brake, last)
      elif sight == "true":
        d, speed, brake, last = gap, c["true_v"][i], c["true_a"][i], 1.5
      one.present, one.dRel, one.vLead, one.vLeadK, one.aLeadK, one.aLeadTau = True, max(float(d), 0.3), float(speed), float(speed), float(brake), float(last)
      one.vRel, one.modelProb = float(speed - v), float(c["r1_p"][i])
    cs, ks, ss, vp = (messaging.new_message(k) for k in ('carState', 'controlsState', 'selfdriveState', 'vehicleParameters'))
    k = cs.carState
    k.vEgo, k.aEgo, k.vCruise, k.standstill = float(v), float(a), float(c["set"][i]), bool(v < 0.01)
    k.cruiseState.enabled = True
    ks.controlsState.longControlState = "off" if i < warm else "pid"
    ss.selfdriveState.enabled, ss.selfdriveState.personality = True, int(V.get("mood", c["mood"][i]))
    feed.data.update(
      carState=k, controlsState=ks.controlsState, modelV2=q, radarState=rs.radarState, selfdriveState=ss.selfdriveState, vehicleParameters=vp.vehicleParameters
    )
    feed.logMonoTime = dict.fromkeys(SERVICES, int(i * DT * 1e9) + 10**9)
    planner.update(feed)
    ask = float(planner.output_a_target)
    if rule:
      ask = rule.cap(ask, v, one)
      planner.output_a_target = ask  # the next frame starts from it, as it would inside the planner
    out.append((i * DT, S, v, a, ask, gap, c["true_v"][i], int(planner.mpc.source)))
    if i < warm:
      plant.step(float(c["cmd"][i]), v)
      continue
    if planner.output_should_stop and v < 0.3:
      ask = min(ask, -0.5)
    if V.get("lag", True):
      goal, tau = plant.step(ask, v)
      a += (goal + (extra[i] if v > 1.0 else 0.0) - a) * DT / (tau + DT)
    else:
      a = ask
    w = max(v + a * DT, 0.0)
    S += (v + w) / 2 * DT
    v = w
    if v <= 0:
      a = max(a, 0.0)
  return np.array(out)


def sums(o):
  t, S, v, a, ask, gap, other, _ = o.T
  rel = v - np.nan_to_num(other, nan=1e3)
  live = slice(40, len(t))
  ttc = np.where(rel > 0.5, gap / np.maximum(rel, 0.01), 99.0)[live]
  smooth = np.convolve(a, np.ones(9) / 9, "same")
  k = 40 + int(smooth[live].argmin())
  low = 40 + int(v[live].argmin())
  first = np.flatnonzero(ask[live] < -0.5)
  far = max(S[low] - S[40], 1.0)
  return {
    "hardest": round(float(-smooth[k]), 2),
    "at_mph": round(float(v[k] * MPH)),
    "ttc": round(float(np.nanmin(ttc)), 1),
    "least_gap": round(float(np.nanmin(gap[live])), 1),
    "end_mph": round(float(v[low] * MPH)),
    "asks_after": round(float(first[0] * DT), 1) if len(first) else None,
    "even": round(float((v[40] ** 2 - v[low] ** 2) / 2 / far), 2),
  }


def main():
  z = np.load(sys.argv[1], allow_pickle=True)
  cases = z["cases"].tolist()
  only = sys.argv[3:]
  CP = messaging.log_from_bytes(z["car"].item()).carParams
  params = Params()
  result = {}
  wanted = [name.strip() for name in os.environ.get("VARIANTS", "").split(";") if name.strip()] or list(VARIANTS)
  for c in cases:
    if only and c["name"] not in only:
      continue
    result[c["name"]] = {"recorded": c["recorded"]}
    for name in wanted:
      V = VARIANTS[name]
      for k, x in {**c["params"], **V.get("params", {})}.items():
        try:
          params.put_bool(k, bool(x), block=True)
        except Exception:
          pass
      o = drive(c, CP, V)
      result[c["name"]][name] = sums(o)
      result[c["name"]][name]["track"] = np.round(o[::4], 2).tolist()
    print(c["name"], c["what"])
    for name, r in result[c["name"]].items():
      print(f"  {name:24}", {k: x for k, x in r.items() if k != "track"}, flush=True)
  json.dump(result, open(sys.argv[2], "w"))


if __name__ == "__main__":
  os.environ.setdefault("OMP_NUM_THREADS", "1")
  with OpenpilotPrefix():
    main()
