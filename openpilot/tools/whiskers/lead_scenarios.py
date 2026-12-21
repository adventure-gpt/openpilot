#!/usr/bin/env python3
"""Stopped and slow lead scenarios for the Sonata with openpilot longitudinal (factory AEB off).

Runs the real planner (LongitudinalPlanner, its MPC and radard's lead tracking) and the real LongControl against a
plant with the Sonata's limits: the -3.5 m/s^2 the controller and panda allow, a jerk limit, the actuator delay from
CarParams and a first-order brake response. Upstream's maneuver tests assume perfect, instant actuation.

The lead only exists for the planner from a chosen detection distance on: noticing a stopped car late is the real
weak spot (NHTSA PE26007), so the interesting result is how late is too late.

  python openpilot/tools/whiskers/lead_scenarios.py            # scenarios and the detection envelope
  python openpilot/tools/whiskers/lead_scenarios.py --json out.json

This is a planner and control simulation. It does not show whether the camera or radar will see a stopped car.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from dataclasses import asdict, dataclass, field

import numpy as np

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, CarControllerParams
from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.selfdrive.controls.lib.longcontrol import LongControl
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA, KalmanParams, Track
from openpilot.selfdrive.modeld.constants import ModelConstants

JERK_LIMIT = 3.0       # m/s^3, the jerk the Hyundai controller requests in SCC
BRAKE_LAG = 0.3        # s, first-order brake and powertrain response (assumed, to be measured on the car)
CRASH_GAP = 0.4        # m, as in upstream's maneuver tests
MPH = CV.MPH_TO_MS
SUBSTEPS = round(DT_MDL / DT_CTRL)


@dataclass
class Scenario:
  name: str
  ego: float                       # m/s
  gap: float                       # m, initial, bumper to bumper
  lead: list[tuple[float, float]]  # (time, speed) breakpoints
  detect: float = 1e9              # m, the lead is unknown to the planner beyond this gap
  duration: float = 30.0
  personality: int = 1             # log.LongitudinalPersonality: aggressive 0, standard 1, relaxed 2


@dataclass
class Result:
  scenario: str
  collided: bool
  impact_mph: float
  min_gap: float
  max_brake: float
  min_ttc: float
  stopped_gap: float | None = None
  trace: list = field(default_factory=list, repr=False)


def sonata() -> car.CarParams:
  interface = interfaces[CAR.HYUNDAI_SONATA]
  return interface.get_params(CAR.HYUNDAI_SONATA, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)


def simulate(s: Scenario, CP=None, brake_lag: float = BRAKE_LAG) -> Result:
  CP = CP or sonata()
  planner, control = LongitudinalPlanner(CP, init_v=s.ego), LongControl(CP)
  lead_t, lead_v = zip(*s.lead, strict=True)
  track = None
  x, v, a, command = 0.0, s.ego, 0.0, 0.0
  x_lead = s.gap
  delay = deque([0.0] * max(1, round((CP.longitudinalActuatorDelay - brake_lag) / DT_CTRL)))
  seen = False
  min_gap, max_brake, min_ttc, trace = s.gap, 0.0, float('inf'), []
  steps_ahead = np.array(ModelConstants.LEAD_T_IDXS)

  for step in range(round(s.duration / DT_MDL)):
    t = step * DT_MDL
    v_lead = float(np.interp(t, lead_t, lead_v))
    gap = x_lead - x
    seen = seen or gap <= s.detect
    radar, model = log.RadarState(), log.ModelDataV2()
    if seen:
      if track is None:
        track = Track(0, v_lead, KalmanParams(DT_MDL))
      track.update(max(gap, 0.0), 0.0, v_lead - v, v_lead)
      lead = log.RadarState.LeadData(**(track.get_RadarState(1.0) | {'present': True}))
      radar.leadOne = radar.leadTwo = lead
    for j, m in enumerate(model.init('leadsV3', len(ModelConstants.LEAD_T_OFFSETS))):
      m.prob, m.probTime, m.t = (1.0 if seen else 0.0), ModelConstants.LEAD_T_OFFSETS[j], ModelConstants.LEAD_T_IDXS
      future_v = np.interp(t + steps_ahead, lead_t, lead_v)
      horizons = [np.linspace(0, h, 20) for h in steps_ahead]
      m.x = [gap + RADAR_TO_CAMERA + float(np.trapezoid(np.interp(t + h, lead_t, lead_v), h)) for h in horizons]
      m.v, m.a = future_v.tolist(), [0.0] * len(steps_ahead)
    # the end-to-end model is assumed not to brake for the lead at all: the lead policy alone has to handle it
    model.action.desiredAcceleration = float(a + 0.5)
    planner.update({
      'radarState': radar, 'modelV2': model, 'carState': car.CarState(vEgo=v, aEgo=a, standstill=v < 0.01, vCruise=float(s.ego * CV.MS_TO_KPH)),
      'controlsState': log.ControlsState(longControlState=control.long_control_state), 'selfdriveState': log.SelfdriveState(personality=s.personality),
      'vehicleParameters': log.VehicleParameters()})

    for _ in range(SUBSTEPS):
      CS = car.CarState(vEgo=v, aEgo=a)
      wanted = control.update(True, CS, float(planner.output_a_target), bool(planner.output_should_stop),
                              (CarControllerParams.ACCEL_MIN, CarControllerParams.ACCEL_MAX))
      wanted = float(np.clip(wanted, CarControllerParams.ACCEL_MIN, CarControllerParams.ACCEL_MAX))
      command += float(np.clip(wanted - command, -JERK_LIMIT * DT_CTRL, JERK_LIMIT * DT_CTRL))
      delay.append(command)
      a += (delay.popleft() - a) * DT_CTRL / brake_lag
      v += a * DT_CTRL
      if v <= 0.0:
        v, a = 0.0, max(a, 0.0)
      x += v * DT_CTRL
      x_lead += v_lead * DT_CTRL
    gap = x_lead - x
    closing = v - v_lead
    min_gap, max_brake = min(min_gap, gap), min(max_brake, a)
    if closing > 0.5:
      min_ttc = min(min_ttc, max(gap, 0.0) / closing)
    trace.append((t, gap, v, v_lead, a, float(planner.output_a_target)))
    if gap < CRASH_GAP:
      return Result(s.name, True, max(closing, 0.0) / MPH, gap, max_brake, 0.0, None, trace)
  return Result(s.name, False, 0.0, min_gap, max_brake, min_ttc, gap if v < 0.1 else None, trace)


def scenarios() -> list[Scenario]:
  out = []
  for mph, detect in ((25, 60), (35, 80), (45, 110), (55, 140), (65, 180)):
    out.append(Scenario(f"stopped car ahead, {mph} mph, seen at {detect} m", mph * MPH, 250., [(0, 0)], detect=detect))
  for mph, slow, detect in ((45, 15, 80), (55, 25, 90), (65, 35, 100), (70, 45, 100)):
    out.append(Scenario(f"slow car ahead, {mph} mph closing on {slow} mph, seen at {detect} m", mph * MPH, 200., [(0, slow * MPH)], detect=detect))
  out += [
    Scenario("traffic ahead stops at 3 m/s^2 from 45 mph", 45 * MPH, 34., [(0, 45 * MPH), (5, 45 * MPH), (5 + 45 * MPH / 3, 0)], duration=40.),
    Scenario("traffic ahead stops at 5 m/s^2 from 45 mph", 45 * MPH, 34., [(0, 45 * MPH), (5, 45 * MPH), (5 + 45 * MPH / 5, 0)], duration=40.),
    Scenario("cut-in 20 m ahead, 15 mph slower, at 55 mph", 55 * MPH, 20., [(0, 40 * MPH)]),
    Scenario("lead changes lanes and reveals a stopped car 70 m ahead at 45 mph", 45 * MPH, 70., [(0, 0)]),
    Scenario("creeping traffic: 10 mph, stops, moves again", 10 * MPH, 8., [(0, 10 * MPH), (4, 10 * MPH), (7, 0), (14, 0), (18, 10 * MPH)], duration=35.),
    Scenario("stopped car revealed 40 m ahead at 45 mph", 45 * MPH, 40., [(0, 0)]),
    Scenario("traffic ahead brakes at 8 m/s^2 from 65 mph", 65 * MPH, 48., [(0, 65 * MPH), (5, 65 * MPH), (5 + 65 * MPH / 8, 0)], duration=40.),
  ]
  return out


def avoidable(s: Scenario, CP=None, brake_lag: float = BRAKE_LAG) -> bool:
  """Whether any planner could avoid the collision: full braking, through the same actuator limits, from the first
  moment there is a reason to (the lead is visible, and slower than the car or starting to slow)."""
  CP = CP or sonata()
  lead_t, lead_v = zip(*s.lead, strict=True)
  x, v, a, command, x_lead, braking = 0.0, s.ego, 0.0, 0.0, s.gap, False
  delay = deque([0.0] * max(1, round((CP.longitudinalActuatorDelay - brake_lag) / DT_CTRL)))
  for step in range(round(s.duration / DT_CTRL)):
    v_lead = float(np.interp(step * DT_CTRL, lead_t, lead_v))
    braking = braking or (x_lead - x <= s.detect and v_lead < v - 0.01)
    if braking:
      command = max(command - JERK_LIMIT * DT_CTRL, CarControllerParams.ACCEL_MIN)
    delay.append(command)
    a += (delay.popleft() - a) * DT_CTRL / brake_lag
    v = max(0.0, v + a * DT_CTRL)
    x, x_lead = x + v * DT_CTRL, x_lead + v_lead * DT_CTRL
    if x_lead - x < CRASH_GAP:
      return False
    if braking and v <= v_lead:
      return True
  return True


def required_distance(ego: float, lead: float, CP=None, brake_lag: float = BRAKE_LAG) -> float:
  """The shortest detection distance (m) that still avoids a collision."""
  CP = CP or sonata()
  low, high = 2.0, 400.0
  while high - low > 1.0:
    mid = (low + high) / 2
    if simulate(Scenario("", ego, mid, [(0, lead)]), CP, brake_lag).collided:
      low = mid
    else:
      high = mid
  return high


def physical_minimum(ego: float, lead: float, CP) -> float:
  """The shortest distance at which immediate full braking, through the same actuator, still avoids a collision."""
  low, high = 1.0, 400.0
  while high - low > 0.5:
    mid = (low + high) / 2
    low, high = (low, mid) if avoidable(Scenario("", ego, mid, [(0, lead)]), CP) else (mid, high)
  return high


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--json")
  args = p.parse_args()
  CP = sonata()
  print(f"Sonata: braking limit {CarControllerParams.ACCEL_MIN} m/s^2, actuator delay {CP.longitudinalActuatorDelay:.2f} s\n")
  results, failed = [], 0
  for s in scenarios():
    r = simulate(s, CP)
    results.append(r)
    unavoidable = r.collided and not avoidable(s, CP)
    failed += r.collided and not unavoidable
    verdict = f"HITS at {r.impact_mph:.0f} mph" if r.collided else f"ok, closest {r.min_gap:.1f} m"
    note = "   (full braking at the limit hits too)" if unavoidable else "   <-- AVOIDABLE" if r.collided else ""
    print(f"{s.name:66s} {verdict:20s} brakes {r.max_brake:5.1f} m/s^2{note}")
  print("\nHow far away a stopped car has to be seen for the car to stop in time:")
  envelope = []
  for mph in (25, 35, 45, 55, 65, 75):
    need, best = required_distance(mph * MPH, 0.0, CP), physical_minimum(mph * MPH, 0.0, CP)
    envelope.append({"mph": mph, "needed_m": round(need, 1), "physical_minimum_m": round(best, 1), "seconds": round(need / (mph * MPH), 1)})
    print(f"  {mph} mph: {need:4.0f} m ({need / (mph * MPH):.1f} s away); immediate full braking needs {best:.0f} m")
  if args.json:
    with open(args.json, 'w') as f:
      json.dump({"scenarios": [{k: v for k, v in asdict(r).items() if k != 'trace'} for r in results], "envelope": envelope}, f, indent=2)
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
