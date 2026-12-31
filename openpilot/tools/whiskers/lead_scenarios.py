#!/usr/bin/env python3
"""Stopped and slow lead scenarios for the Sonata with openpilot longitudinal (factory AEB off).

Runs the real radard, the real planner (LongitudinalPlanner and its MPC) and the real LongControl against a plant that
brakes like the Sonata: the limit the controller and panda allow, the jerk limit openpilot sends, and the delay and lag
measured on public logs of nine Sonatas with openpilot longitudinal. Upstream's maneuver tests assume perfect, instant
actuation, and a radar that reports every object exactly.

Every scenario runs four ways: with the radar reporting objects and without, each with the usual 3.5 m/s^2 limit and with
Stronger Emergency Braking. Most Sonatas of this model don't report objects (docs/whiskerspilot/RADAR.md). Then radard has only
the camera's estimate, and that is off by as much as in public drives, see TYPICAL and POOR.

The camera is only sure of the lead from a chosen distance on: noticing a stopped car late is the real weak spot (NHTSA
PE26007), so the interesting result is how late is too late.

  python openpilot/tools/whiskers/lead_scenarios.py                          # everything: scorecard, scenarios, envelope, grid
  python openpilot/tools/whiskers/lead_scenarios.py --scorecard              # only the stopped-car scorecard, half a minute
  python openpilot/tools/whiskers/lead_scenarios.py --scorecard --compare    # and what changed since the committed reference
  python openpilot/tools/whiskers/lead_scenarios.py --json out.json
  python openpilot/tools/whiskers/lead_scenarios.py --sources                # what the car's own camera brings (WhiskersFactoryCameraLead)
  python openpilot/tools/whiskers/lead_scenarios.py --car fitted --seeds 5   # the scorecard with the fitted car and five cars from its spread

This is a planner and control simulation. It does not show whether the camera or radar will see a stopped car.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict, deque
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, CarControllerParams, HyundaiSafetyFlags, min_accel
from opendbc.car.structs import car
from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.selfdrive.controls.lib.longcontrol import LongControl, LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA, RadarD
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.sonata_model import KINDS, MEASURED_BRAKING, Brakes, FactoryCamera, Longitudinal, fitted
from openpilot.whiskers.smooth_stops import lead_is_close

GAS_JERK = 3.0         # m/s^3, the limits openpilot sends the car in SCC14
BRAKE_JERK = 5.0       # it sends 10 while braking harder than 3.5 m/s^2; whether the car follows that is unknown, so it isn't assumed
BRAKE_LAG = 0.4        # s, first-order response. With the 0.1 s left of CarParams' delay, the best fit to 101 real braking episodes
CRASH_GAP = 0.4        # m, as in upstream's maneuver tests
MPH = CV.MPH_TO_MS
SUBSTEPS = round(DT_MDL / DT_CTRL)
RADAR_RANGE = 150.0    # m, as in sonata_car.py. In public Sonata logs the radar first reports a standing car anywhere from 179 m down to 15 m
STANDS_FOR = 2.0       # s, after which a car behind a parked one isn't going to move again
CAMERA_LIST = "list"   # in place of radar points: the list of the car's own camera


@dataclass(frozen=True)
class Camera:
  """What the camera makes of the car ahead, next to the truth."""
  distance: float = 1.0            # share of the real distance, when closing in fast
  closing: float = 1.0             # share of the real closing speed, when closing in fast
  braking: float = 1.0             # share of the other car's real acceleration
  ramp: float = 0.0                # s, from the first hint to certainty. 0: sure at once


EXACT = Camera()
FAST = 8.0  # m/s. Below this closing speed the errors in distance and speed shrink with it, to nothing at a standstill
# The camera's estimate against radar, in the 20 of comma's public test drives (opendbc's routes) that have both, with models older than this
# fork's. Closing in fast, it had the distance right in the middle and one time in ten 10% or more too far. It took the other car to be faster
# than it was, by 9 to 19% of the closing speed on four drives and 58% on a fifth. Behind a standing car, below 4 m/s, it was right to about
# 0.3 m and 0.3 m/s. Of a car that braked it saw 33 and 45% of the braking (two drives).
TYPICAL = Camera(distance=1.00, closing=0.85, braking=0.40)
POOR = Camera(distance=1.10, closing=0.80, braking=0.40)


@dataclass
class Scenario:
  name: str
  ego: float                       # m/s
  gap: float                       # m, initial, bumper to bumper
  lead: list[tuple[float, float]]  # (time, speed) breakpoints
  detect: float = 1e9              # m, the camera isn't sure of the lead beyond this gap
  radar_detect: float | None = None  # m, nor does the radar report it beyond this one. None: the same, as behind other traffic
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
  hard_braking: bool = False       # whether braking beyond the usual limit was asked for
  warning_ttc: float | None = None  # s to the impact when "BRAKE!" came on
  trace: list = field(default_factory=list, repr=False)


def sonata(strong: bool = False) -> car.CarParams:
  interface = interfaces[CAR.HYUNDAI_SONATA]
  CP = interface.get_params(CAR.HYUNDAI_SONATA, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)
  if strong:
    CP.safetyConfigs[-1].safetyParam |= HyundaiSafetyFlags.STRONG_BRAKING.value
  return CP


class Messages(dict):
  """The parts of a SubMaster that radard and the planner use, with real messages in it. What nobody sent is empty and not valid, as there: with a KeyError
  or without 'updated' the slowdowns for curves, turns and the camera are off from the first plan on, and nothing says so"""

  class Sent(dict):
    def __init__(self, messages: Messages):
      super().__init__()
      self.messages = messages

    def __missing__(self, service: str) -> bool:
      return service in self.messages

  def __init__(self):
    super().__init__()
    self.seen, self.valid, self.alive, self.updated = (self.Sent(self) for _ in range(4))
    self.recv_frame, self.logMonoTime = Counter(), Counter()
    self.data, self.empty = self, {}

  def __missing__(self, service: str) -> Any:
    if service not in self.empty:
      self.empty[service] = getattr(messaging.new_message(service).as_reader(), service)
    return self.empty[service]

  def all_checks(self) -> bool:
    return True

  def receive(self, **messages) -> None:
    self.update(messages)
    self.recv_frame.update(messages.keys())


class Plant:
  """From what openpilot sends to what the car does. Without a fitted car: a delay and a lag, the same for braking and accelerating"""

  def __init__(self, CP, brake_lag: float, car_model: Longitudinal | None):
    self.lag = brake_lag
    self.fitted = None if car_model is None else Brakes(car_model, DT_CTRL)
    self.delay = deque([0.0] * max(1, round((CP.longitudinalActuatorDelay - brake_lag) / DT_CTRL)))

  def step(self, command: float, a: float, v: float) -> float:
    if self.fitted is None:
      self.delay.append(command)
      return a + (self.delay.popleft() - a) * DT_CTRL / self.lag
    target, lag = self.fitted.step(command, v)
    return a + (target - a) * DT_CTRL / lag


def simulate(s: Scenario, CP=None, brake_lag: float = BRAKE_LAG, points: bool | str = True, camera: Camera = TYPICAL, early=None,
             smooth=None, car_model: Longitudinal | None = None, witness: bool = False) -> Result:
  """points: whether the radar reports objects. The camera is the same either way: with them radard takes the distance and speed from the radar.
  With CAMERA_LIST it takes them from the car's own camera, what the setting WhiskersFactoryCameraLead does.
  early: an EarlySlowdownSource, what the setting WhiskersEarlySlowdown does in plannerd (openpilot/whiskers/early_slowdown.py).
  witness: what the setting WhiskersSecondWitness does in radard and plannerd (openpilot/whiskers/second_witness.py).
  smooth: a SmoothStops, what the setting WhiskersSmoothStops does in controlsd (openpilot/whiskers/smooth_stops.py)."""
  CP = CP or sonata()
  planner, control, radard = LongitudinalPlanner(CP, init_v=s.ego), LongControl(CP), RadarD(CP.radarDelay, second_witness=witness, crawl_seen=True)
  planner.second_witness = witness
  planner.slowdowns.sources.pop("earlySlowdown", None)  # on by default, but here it is what the caller says
  slowdowns = set(planner.slowdowns.sources)
  sm: Any = Messages()
  lead_t, lead_v = zip(*s.lead, strict=True)
  x, v, a, command = 0.0, s.ego, 0.0, 0.0
  x_lead = s.gap
  plant = Plant(CP, brake_lag, car_model)
  hinted_at = hard_braking = warning_ttc = None
  radar_sees, stood, factory_camera = False, 0.0, FactoryCamera(DT_MDL)
  radar_detect = min(s.detect if s.radar_detect is None else s.radar_detect, RADAR_RANGE)
  limits = min_accel(CP), CarControllerParams.ACCEL_MAX
  min_gap, max_brake, min_ttc, trace = s.gap, 0.0, float('inf'), []
  steps_ahead = np.array(ModelConstants.LEAD_T_IDXS)

  for step in range(round(s.duration / DT_MDL)):
    t = step * DT_MDL
    v_lead = float(np.interp(t, lead_t, lead_v))
    gap = x_lead - x
    if hinted_at is None and gap <= s.detect:
      hinted_at = t
    certainty = 0.0 if hinted_at is None else min((t - hinted_at) / camera.ramp, 1.0) if camera.ramp > 0 else 1.0

    model, radar = log.ModelDataV2(), car.RadarData()
    # what the camera sees
    fast = min(max(v - v_lead, 0.0) / FAST, 1.0)
    distance = max(gap, 0.0) * (1 + (camera.distance - 1) * fast)
    v_seen = v_lead + (1 - camera.closing) * fast * max(v - v_lead, 0.0)
    a_seen = camera.braking * float(np.interp(t + DT_MDL, lead_t, lead_v) - v_lead) / DT_MDL
    future_v = np.maximum(v_seen + a_seen * steps_ahead, 0.0)
    future_x = distance + RADAR_TO_CAMERA + np.concatenate(([0.0], np.cumsum(np.diff(steps_ahead) * (future_v[1:] + future_v[:-1]) / 2)))
    for j, m in enumerate(model.init('leadsV3', len(ModelConstants.LEAD_T_OFFSETS))):
      m.prob, m.probTime, m.t = certainty, ModelConstants.LEAD_T_OFFSETS[j], ModelConstants.LEAD_T_IDXS
      m.x, m.y, m.v = future_x.tolist(), [0.0] * len(steps_ahead), future_v.tolist()
      m.a = np.where(future_v > 0.0, a_seen, 0.0).tolist()
      m.xStd, m.yStd, m.vStd = [max(0.05 * gap, 0.5)] * len(steps_ahead), [0.5] * len(steps_ahead), [1.0] * len(steps_ahead)
    # the end-to-end model is assumed not to brake for the lead at all: the lead policy alone has to handle it
    model.action.desiredAcceleration = float(a + 0.5)

    radar_sees = radar_sees or gap <= radar_detect
    if points == CAMERA_LIST:
      if (listed := factory_camera.see(gap if radar_sees else float('inf'), v_lead)) is not None:
        radar.points = [car.RadarData.RadarPoint(trackId=1, dRel=listed[0], yRel=0.0, vRel=float(listed[1] - v))]
    elif points and radar_sees:
      radar.points = [car.RadarData.RadarPoint(trackId=1, dRel=float(max(gap, 0.0)), yRel=0.0, vRel=float(v_lead - v))]

    sm.receive(modelV2=model, carState=car.CarState(vEgo=v, aEgo=a, standstill=v < 0.01, vCruise=float(s.ego * CV.MS_TO_KPH)),
               controlsState=log.ControlsState(longControlState=control.long_control_state),
               selfdriveState=log.SelfdriveState(personality=s.personality), vehicleParameters=log.VehicleParameters())
    radard.update(sm, radar)
    sm.receive(radarState=radard.radar_state, radarTracks=radar)
    planner.update(sm)
    assert set(planner.slowdowns.sources) == slowdowns, f"failed, and off without a word: {slowdowns - set(planner.slowdowns.sources)}"
    if early is not None:
      slowdown = early.update(sm, v, a, float(planner.output_a_target))
      if slowdown is not None:
        planner.output_a_target = min(planner.output_a_target, slowdown)

    hard_braking = hard_braking or planner.hard_brake.active

    for _ in range(SUBSTEPS):
      CS = car.CarState(vEgo=v, aEgo=a)
      wanted = float(np.clip(control.update(True, CS, float(planner.output_a_target), bool(planner.output_should_stop), limits), *limits))
      if smooth is not None:
        lead = radard.radar_state.leadOne
        close = lead.present and lead_is_close(lead.dRel, -lead.vRel)
        wanted = smooth.update(v, wanted, float(planner.output_a_target), bool(planner.fcw), close,
                               stopping=control.long_control_state == LongCtrlState.stopping)
      command += float(np.clip(wanted - command, -BRAKE_JERK * DT_CTRL, GAS_JERK * DT_CTRL))
      a = plant.step(command, a, v)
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
      if planner.fcw and warning_ttc is None:
        warning_ttc = max(gap, 0.0) / closing
    trace.append((t, gap, v, v_lead, a, float(planner.output_a_target)))
    if gap < CRASH_GAP:
      return Result(s.name, True, max(closing, 0.0) / MPH, gap, max_brake, 0.0, None, bool(hard_braking), warning_ttc, trace)
    stood = stood + DT_MDL if v < 0.01 and v_lead == 0.0 and t >= lead_t[-1] else 0.0
    if stood > STANDS_FOR:
      break
  return Result(s.name, False, 0.0, min_gap, max_brake, min_ttc, gap if v < 0.1 else None, bool(hard_braking), warning_ttc, trace)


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


def avoidable(s: Scenario, CP=None, brake_lag: float = BRAKE_LAG, car_model: Longitudinal | None = None) -> bool:
  """Whether any planner could avoid the collision: full braking, through the same actuator limits, from the first
  moment there is a reason to (the lead is visible, and slower than the car or starting to slow)."""
  CP = CP or sonata()
  lead_t, lead_v = zip(*s.lead, strict=True)
  x, v, a, command, x_lead, braking = 0.0, s.ego, 0.0, 0.0, s.gap, False
  plant = Plant(CP, brake_lag, car_model)
  for step in range(round(s.duration / DT_CTRL)):
    v_lead = float(np.interp(step * DT_CTRL, lead_t, lead_v))
    braking = braking or (x_lead - x <= s.detect and v_lead < v - 0.01)
    if braking:
      command = max(command - BRAKE_JERK * DT_CTRL, min_accel(CP))
    a = plant.step(command, a, v)
    v = max(0.0, v + a * DT_CTRL)
    x, x_lead = x + v * DT_CTRL, x_lead + v_lead * DT_CTRL
    if x_lead - x < CRASH_GAP:
      return False
    if braking and v <= v_lead:
      return True
  return True


def required_distance(ego: float, lead: float, CP=None, brake_lag: float = BRAKE_LAG, points: bool = True,
                      car_model: Longitudinal | None = None) -> float:
  """The shortest distance (m) at which the camera has to be sure of the car to still avoid a collision."""
  CP = CP or sonata()
  low, high = 2.0, 400.0
  while high - low > 1.0:
    mid = (low + high) / 2
    if simulate(Scenario("", ego, mid, [(0, lead)]), CP, brake_lag, points, car_model=car_model).collided:
      low = mid
    else:
      high = mid
  return high


def physical_minimum(ego: float, lead: float, CP, car_model: Longitudinal | None = None) -> float:
  """The shortest distance at which immediate full braking, through the same actuator, still avoids a collision."""
  low, high = 1.0, 400.0
  while high - low > 0.5:
    mid = (low + high) / 2
    low, high = (low, mid) if avoidable(Scenario("", ego, mid, [(0, lead)]), CP, car_model=car_model) else (mid, high)
  return high


def grid() -> list[Scenario]:
  """A stopped car that only becomes visible at a given distance, for every speed and distance where it matters."""
  return [Scenario(f"{mph} mph, {gap} m", mph * MPH, float(gap), [(0, 0)], duration=15.)
          for mph in (25, 35, 45, 55, 65) for gap in range(10, 201, 10) if 1.0 <= gap / (mph * MPH) <= 7.0]


# The stopped-car scorecard: the same inputs every time, so that two versions can be compared.
# Speeds: Euro NCAP's stationary car (CCRs, Crash Avoidance Frontal Collisions v1.2), 10 to 80 km/h, and IIHS's (FCP 2.0), 50, 60 and 70 km/h,
# all with the car straight ahead. The protocols let the car see the target from far away. When the camera is sure of it isn't known for
# this car, so it is part of the inputs: IIHS's test run starts 5.4 s ahead of the target.
CARD_KPH = (10, 20, 30, 40, 50, 60, 70, 80)
IIHS_KPH = (50, 60, 70)
IIHS_WARNING = 2.1               # s before the impact, the latest that counts
CARD_SURE = (5.0, 4.0, 3.0, 2.0)  # s before the impact when the camera becomes sure of the car
SETUPS = tuple((points, strong) for points in (False, True) for strong in (False, True))  # radar points, Stronger Emergency Braking
SETUP_NAMES = {(points, strong): f"{'radar points' if points else 'camera only'}, {'stronger' if strong else 'usual limit'}" for points, strong in SETUPS}
REFERENCE = Path(__file__).with_name("scorecard.json")


def card_scenario(kph: int, sure: float) -> Scenario:
  v = kph * CV.KPH_TO_MS
  return Scenario(f"{kph} km/h, sure {sure:.0f} s ahead", v, v * (sure + 1.0), [(0, 0)], detect=v * sure, radar_detect=RADAR_RANGE)


def ncap_points(kph: int, impact_mph: float) -> float:
  """The share of the points Euro NCAP gives for an impact at this speed (figure 5-1 and the colors' values)."""
  worst = 1 if kph <= 20 else 2 if kph == 30 else 3 if kph == 40 else 4  # how many bands of 10 km/h still earn something
  impact = impact_mph * MPH * CV.MS_TO_KPH
  if impact <= 0.0:
    return 1.0
  band = int(np.ceil(impact / 10.0))
  return 0.25 * (worst - band) if band < worst else 0.0


def _card(job: tuple) -> dict:
  kph, sure, points, strong, camera, *car_model = job
  r = simulate(card_scenario(kph, sure), sonata(strong), points=points, camera=camera, car_model=car_model[0] if car_model else None)
  return {"impact_mph": round(r.impact_mph, 1), "closest_m": round(r.min_gap, 1), "hardest": round(-r.max_brake, 1),
          "warning_s": None if r.warning_ttc is None else round(r.warning_ttc, 1)}


def scorecard(run: Callable, car_model: Longitudinal | None = None) -> dict:
  """run: a map() over jobs. {setup: {"km/h, seconds": result}}, with the typical camera, and the camera-only ones again with a poor one."""
  setups = [(SETUP_NAMES[p, s], p, s, TYPICAL) for p, s in SETUPS] + [(f"{SETUP_NAMES[p, s]}, poor camera", p, s, POOR) for p, s in SETUPS if not p]
  jobs = [(name, kph, sure, points, strong, camera) for name, points, strong, camera in setups for kph in CARD_KPH for sure in CARD_SURE]
  card: dict = defaultdict(dict)
  for (name, kph, sure, *_), result in zip(jobs, run(_card, [(*j[1:], car_model) for j in jobs]), strict=True):
    card[name][f"{kph}, {sure:.0f}"] = result
  return dict(card)


def card_totals(cells: dict) -> dict:
  tests = [(int(k.split(",")[0]), r) for k, r in cells.items()]
  iihs = [r for kph, r in tests if kph in IIHS_KPH]
  return {"hits": sum(r["impact_mph"] > 0 for _, r in tests), "tests": len(tests),
          "mean_impact_mph": round(float(np.mean([r["impact_mph"] for _, r in tests])), 1),
          "ncap_share": round(float(np.mean([ncap_points(kph, r["impact_mph"]) for kph, r in tests])), 2),
          "iihs_warned": sum(r["warning_s"] is not None and r["warning_s"] >= IIHS_WARNING for r in iihs), "iihs_tests": len(iihs)}


def print_scorecard(card: dict) -> None:
  names = [SETUP_NAMES[setup] for setup in SETUPS]
  print("Stopped-car scorecard: impact speed in mph, - when the car stops in time")
  print(f"In each column, the camera is sure of the stopped car {', '.join(f'{s:.0f}' for s in CARD_SURE)} s before the impact")
  print(f"{'':20s}" + "".join(f"{n:28s}" for n in names))
  for kph in CARD_KPH:
    row = f"{kph} km/h ({kph * CV.KPH_TO_MS / MPH:.0f} mph){' *' if kph in IIHS_KPH else ''}"
    cells = [[card[n][f"{kph}, {s:.0f}"]["impact_mph"] for s in CARD_SURE] for n in names]
    print(f"{row:20s}" + "".join(f"{''.join(f'{c:4.0f} ' if c else '   - ' for c in cell):28s}" for cell in cells))
  print("* also IIHS's speeds\n")
  for name, cells in card.items():
    t = card_totals(cells)
    print(f"{name:40s} hits {t['hits']:2d} of {t['tests']}, mean impact {t['mean_impact_mph']:4.1f} mph, {t['ncap_share']:.0%} of Euro NCAP's points, " +
          f"warns {IIHS_WARNING} s ahead in {t['iihs_warned']} of {t['iihs_tests']} at IIHS's speeds")


def load_card(path: Path = REFERENCE) -> dict:
  """From the committed reference, one line for each test, or from a --json file"""
  data = json.loads(path.read_text())
  if "scorecard" in data:
    return data["scorecard"]
  card: dict = defaultdict(dict)
  for key, r in data.items():
    name, test = key.split("|")
    card[name][test] = r
  return dict(card)


def compare_cards(old: dict, new: dict) -> list[tuple[str, str, float, float]]:
  """(setup, test, impact before, impact now) where the impact speed differs by more than rounding"""
  return [(name, test, before, now) for name, cells in new.items() for test, r in cells.items()
          if abs((now := r["impact_mph"]) - (before := old.get(name, {}).get(test, r)["impact_mph"])) > 0.15]


def _scenario(job: tuple) -> tuple[Result, bool]:
  (s, car_model), (points, strong) = job
  CP = sonata(strong)
  r = simulate(s, CP, points=points, car_model=car_model)
  return r, r.collided and not avoidable(s, CP, car_model=car_model)


def _envelope(job: tuple) -> tuple[float, float]:
  (mph, car_model), (points, strong) = job
  CP = sonata(strong)
  return required_distance(mph * MPH, 0.0, CP, points=points, car_model=car_model), physical_minimum(mph * MPH, 0.0, CP, car_model)


SOURCES = {False: "WhiskersPilot's camera alone", CAMERA_LIST: "with the car's own camera", True: "with radar points"}


def compare_sources(run: Callable, car_model: Longitudinal | None = None) -> dict:
  """The scenarios and the scorecard's tests, for each source of the distance and speed of the car ahead. run: a map() over jobs"""
  ways = [(points, strong) for strong in (False, True) for points in SOURCES]
  items = scenarios()
  results = iter(run(_scenario, [((s, car_model), way) for s in items for way in ways]))
  out: dict = {"scenarios": {s.name: {way: next(results)[0] for way in ways} for s in items}, "totals": {}}
  cells = [(kph, sure) for kph in CARD_KPH for sure in CARD_SURE]
  impacts = iter(run(_card, [(*cell, *way, TYPICAL, car_model) for way in ways for cell in cells]))
  for way in ways:
    out["totals"][way] = card_totals({f"{kph}, {sure:.0f}": next(impacts) for kph, sure in cells})
  return out


def print_sources(result: dict) -> None:
  def outcome(r: Result) -> str:
    return (f"HITS at {r.impact_mph:.0f} mph" if r.collided else f"ok, closest {r.min_gap:.1f} m") + f", {-r.max_brake:.1f}"

  for strong in (False, True):
    print(f"\n{'Stronger Emergency Braking' if strong else 'Usual braking limit':72s}" + "".join(f"{name:32s}" for name in SOURCES.values()))
    for name, ways in result["scenarios"].items():
      print(f"{name:72s}" + "".join(f"{outcome(ways[points, strong]):32s}" for points in SOURCES))
    totals = [result["totals"][points, strong] for points in SOURCES]
    print(f"{'The scorecard of a stopped car':72s}" + "".join(f"{f'hits {t['hits']} of {t['tests']}, mean {t['mean_impact_mph']} mph':32s}" for t in totals))


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--scorecard", action="store_true", help="only the stopped-car scorecard")
  p.add_argument("--sources", action="store_true", help="only the comparison of the cameras and the radar as the source of the car ahead")
  p.add_argument("--compare", nargs="?", type=Path, const=REFERENCE, help="show what changed since this --json file, or since the committed reference")
  p.add_argument("--save-reference", action="store_true", help="make this scorecard the committed reference")
  p.add_argument("--json")
  p.add_argument("--jobs", type=int, default=8)
  p.add_argument("--car", choices=KINDS, default="simple", help="how the car's brakes answer: the simple numbers, or those fitted to public logs")
  p.add_argument("--seeds", type=int, default=0, help="with --car fitted: the scorecard again for this many cars drawn from the spread")
  args = p.parse_args()
  if args.save_reference and args.car != "simple":
    p.error("the committed reference is the simple car's")
  CP = sonata()
  print(f"Sonata: usual braking limit {min_accel(CP)} m/s^2, with Stronger Emergency Braking {min_accel(sonata(True))} m/s^2, " +
        f"{CP.longitudinalActuatorDelay:.2f} s until the brakes answer")
  car_model = fitted()[0] if args.car == "fitted" else None
  print(f"Simulated car: {args.car}. Public logs have no braking requests beyond {MEASURED_BRAKING:.0f} m/s^2: " +
        "what the car does with harder ones is assumed, not measured\n")
  if args.sources:
    with ProcessPoolExecutor(args.jobs) as pool:
      print_sources(compare_sources(pool.map, car_model))
    return 0
  out: dict = {}
  failed = 0

  with ProcessPoolExecutor(args.jobs) as pool:
    def every_way(f: Callable, items: list) -> list[tuple]:
      results = list(pool.map(f, [(item, setup) for item in items for setup in SETUPS]))
      return [tuple(results[i:i + len(SETUPS)]) for i in range(0, len(results), len(SETUPS))]

    card = out["scorecard"] = scorecard(pool.map, car_model)
    print_scorecard(card)
    if car_model is not None and args.seeds:
      totals = [{name: card_totals(cells) for name, cells in scorecard(pool.map, fitted(seed)[0]).items()} for seed in range(args.seeds)]
      out["seeds"] = totals
      print(f"\nAcross {args.seeds} cars drawn from the spread (lowest to highest):")
      for name in totals[0]:
        hits, speeds = [t[name]["hits"] for t in totals], [t[name]["mean_impact_mph"] for t in totals]
        print(f"  {name:40s} hits {min(hits)} to {max(hits)}, mean impact {min(speeds):.1f} to {max(speeds):.1f} mph")
    if args.compare is not None:
      changes = compare_cards(load_card(args.compare), card)
      total = sum(map(len, card.values()))
      print(f"\nSince {args.compare.name}: " + ("nothing changed" if not changes else f"{len(changes)} of {total} impact speeds changed"))
      for name, test, before, now in changes:
        print(f"  {name}: {test} s: {before:.1f} -> {now:.1f} mph")
    if args.save_reference:
      lines = [f"  {json.dumps(name + '|' + test)}: {json.dumps(r)}" for name, cells in card.items() for test, r in cells.items()]
      REFERENCE.write_text("{\n" + ",\n".join(lines) + "\n}\n")

    if not args.scorecard:
      results = every_way(_scenario, [(s, car_model) for s in scenarios()])
      print(f"\n{'':66s} " + "".join(f"{SETUP_NAMES[setup]:36s}" for setup in SETUPS))
      for ways in results:
        cells = []
        for (points, _), (r, unavoidable) in zip(SETUPS, ways, strict=True):
          failed += points and r.collided and not unavoidable
          note = "" if not r.collided else " (unavoidable)" if unavoidable else " <-- AVOIDABLE"
          cells.append((f"HITS at {r.impact_mph:.0f} mph{note}" if r.collided else f"ok, closest {r.min_gap:.1f} m") + f", {-r.max_brake:.1f}")
        print(f"{ways[0][0].scenario:66s} " + "".join(f"{c:36s}" for c in cells))

      print("\nHow far away the camera has to be sure of a stopped car for the car to stop in time (in brackets: immediate full braking):")
      print(f"{'':10s}" + "".join(f"{SETUP_NAMES[setup]:28s}" for setup in SETUPS))
      envelope, speeds = [], (25, 35, 45, 55, 65, 75)
      for mph, ways in zip(speeds, every_way(_envelope, [(mph, car_model) for mph in speeds]), strict=True):
        envelope.append({"mph": mph, "needed_m": [round(w[0], 1) for w in ways],
                         "physical_minimum_m": [round(w[1], 1) for w in ways]})
        print(f"  {mph} mph  " + "".join(f"{f'{w[0]:4.0f} m ({w[1]:.0f})':28s}" for w in ways))

      cells = every_way(_scenario, [(s, car_model) for s in grid()])
      totals = [{"hits": sum(c[i][0].collided for c in cells), "mean_impact_mph": round(float(np.mean([c[i][0].impact_mph for c in cells])), 1)}
                for i in range(len(SETUPS))]
      print(f"\nA stopped car that comes into view 1 to 7 s ahead, {len(cells)} speeds and distances (impact speeds averaged over all):")
      for t, setup in zip(totals, SETUPS, strict=True):
        print(f"  {SETUP_NAMES[setup]}: hits {t['hits']}, mean impact {t['mean_impact_mph']} mph")
      worse = [f"{c[i][0].scenario} ({'radar points' if SETUPS[i][0] else 'camera only'})" for c in cells for i in (0, 2)
               if c[i + 1][0].impact_mph > c[i][0].impact_mph + 0.5]
      print("Worse with stronger braking: " + (", ".join(worse) or "none"))
      failed += len(worse)

      def plain(r: Result) -> dict:
        return {k: v for k, v in asdict(r).items() if k != 'trace'}
      out |= {"setups": [SETUP_NAMES[setup] for setup in SETUPS], "scenarios": [[plain(r) for r, _ in ways] for ways in results], "envelope": envelope,
              "grid": [[plain(r) for r, _ in ways] for ways in cells], "grid_totals": totals}

  if args.json:
    Path(args.json).write_text(json.dumps(out, indent=2))
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
