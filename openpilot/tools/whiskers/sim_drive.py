#!/usr/bin/env python3
"""Drive the whole stack in a closed loop on the desk and report what happened.

Real processes: manager, modeld (on the PC's GPU), radard, plannerd, controlsd, card, selfdrived, locationd,
calibrationd and WhiskersPilot's dmonitoringd. Simulated: the cameras, the road (simple_world.py) and the car: a Sonata with
panda's real safety code between it and WhiskersPilot (sonata_car.py), or upstream's Honda.

  . $WHISKERS_LAB/gpu.env       # LD_LIBRARY_PATH for CUDA, see docs/whiskerspilot/LAB.md
  python openpilot/tools/whiskers/sim_drive.py curves
  python openpilot/tools/whiskers/sim_drive.py stopped --log /tmp/sim.log
  python openpilot/tools/whiskers/sim_drive.py revealed --strong-braking   # Stronger Emergency Braking on
  python openpilot/tools/whiskers/sim_drive.py revealed --radar gateway    # the radar and its AEB stay on
  python openpilot/tools/whiskers/sim_drive.py revealed --radar-points off # only once: a radar that doesn't report objects
  python openpilot/tools/whiskers/sim_drive.py clutter --radar-points on   # a radar full of things that aren't in the way
  python openpilot/tools/whiskers/sim_drive.py follow --set WhiskersSmoothStops=1
  python openpilot/tools/whiskers/sim_drive.py follow+WhiskersSmoothStops=1  # the same, as one word, for CI's sim input

Most Sonatas of this model have a radar that doesn't report the objects it sees, so WhiskersPilot follows cars by camera alone
(docs/whiskerspilot/RADAR.md). The emergencies, revealed and panic, therefore run twice, without and with those reports. The
other drives run without them, unless --radar-points on.

This shows that the pieces work together, engage and stay engaged with driver monitoring off. It is not evidence of how
the Sonata drives: the pictures are drawings, and the driving model learned from real video.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from multiprocessing import Queue
from pathlib import Path

os.environ["WHISKERS_PC_ONNX"] = "1"
os.environ["CI"] = "1"  # no UI process
os.environ["BLOCK"] = "soundd"  # no audio device

import numpy as np

from opendbc.car.interfaces import ACCEL_MIN
from openpilot.cereal import log as schema, messaging
from openpilot.common.constants import CV
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params, ParamKeyType
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.realtime import DT_MDL
from openpilot.whiskers.tight_turn import ALERT_TYPE

SIM_DIR = Path(BASEDIR) / "openpilot/tools/sim"
SERVICES = ['selfdriveState', 'onroadEvents', 'managerState', 'driverMonitoringState', 'carState', 'modelV2', 'whiskersModelState', 'radarState',
            'radarTracks', 'whiskersLaneChange', 'longitudinalPlan', 'whiskersBrakeTest', 'whiskersSpeedPlan',
            'whiskersRoadMemory', 'whiskersKeepRight', 'carControl']
LANE = 3.6
NOTICING_FRAMES = 100  # 5 s
STRAIGHT = [(1000, 0)]
CLUTTER = [(150., 0.0, 110.), (260., -2.6, 60.), (300., 0.3, 45.), (380., 2.8, 80.), (450., 0.0, 120.), (452., -3.5, 90.), (560., -1.9, 40.), (640., 0.0, 25.)]
CLUTTER_SLOW = [(60. + 20. * i, side, 50.) for i, side in enumerate((0.0, -2.4, 0.4, 2.6, -1.9, 0.0, -2.2, 0.0, 1.9, -2.6, 0.2, 0.0, -2.0, 2.4))]
SCENARIOS = {
  "straight": {"road": STRAIGHT, "speed": 20., "lead": None, "lead_gap": 0., "seconds": 25.},
  "curves": {"road": [(300, 0), (250, 600), (200, 0), (250, -700)], "speed": 20., "lead": None, "lead_gap": 0., "seconds": 45.},
  # a lane of 3 m, where the driving model cuts the curves to 16 cm from the line: Stay Between the Lines keeps it 29 cm away (measured once each)
  "narrow": {"road": [(130, 0), (200, 350), (60, 0), (200, -350)], "speed": 17., "lead": None, "lead_gap": 0., "seconds": 30., "lane": 3.0},
  # a country road without lines, 7 m wide, and the car starts with its left side in the middle: Keep Right Without Lines moves it over
  "unmarked": {"road": [(260, 0), (120, 200), (60, 0), (120, -200)], "speed": 11., "lead": None, "lead_gap": 0., "seconds": 45., "lane": 3.5,
               "lines": False, "place": -0.8},
  "follow": {"road": STRAIGHT, "speed": 20., "lead": [(0, 20.), (8, 20.), (14, 12.), (22, 12.), (28, 20.)], "lead_gap": 35., "seconds": 40.},
  "stopping": {"road": STRAIGHT, "speed": 15., "lead": [(0, 15.), (6, 15.), (14, 0.)], "lead_gap": 30., "seconds": 30.},
  "stopped": {"road": STRAIGHT, "speed": 15., "lead": [(0, 15.), (0.1, 0.)], "lead_gap": 170., "seconds": 30.},
  # emergencies: traffic ahead changes lanes and there is a stopped car, and a car ahead that brakes as hard as it can
  "revealed": {"road": STRAIGHT, "speed": 20., "lead": [(0, 0.)], "lead_gap": 260., "reveal": 65., "seconds": 25.},
  "panic": {"road": STRAIGHT, "speed": 20., "lead": [(0, 20.), (7, 20.), (10, 0.)], "lead_gap": 32., "seconds": 25.},
  # what a radar reports and nobody has to brake for: signs over the road, a manhole cover, parked cars and posts beside it. The camera sees none of it.
  # First on an empty road, then behind a slow car, where the standing things are close to the speed of the car ahead
  "clutter": {"road": STRAIGHT, "speed": 20., "lead": None, "lead_gap": 0., "seconds": 35., "clutter": CLUTTER},
  "clutter_slow": {"road": STRAIGHT, "speed": 8., "lead": [(0, 8.)], "lead_gap": 16., "seconds": 45., "clutter": CLUTTER_SLOW},
  # behind a car that drives as fast, with bridges and signs in line with it, one after the other: nothing of them may count
  "clutter_follow": {"road": STRAIGHT, "speed": 20., "lead": [(0, 20.)], "lead_gap": 45., "seconds": 40.,
                     "clutter": [(100. + 45. * i, side, 120.) for i, side in enumerate((0.0, 0.4, -0.5, 0.0, 0.3, 0.0, -0.3, 0.0, 0.5, 0.0, 0.0, -0.4))]},
  # and at a crawl, where upstream stops for an object of the radar that the camera doesn't see
  "clutter_crawl": {"road": STRAIGHT, "speed": 3., "lead": None, "lead_gap": 0., "seconds": 25., "clutter": [(28., 0.0, 24.), (60., 0.0, 24.)]},
  # the brake test of docs/whiskerspilot/BRAKING.md. It turns Stronger Emergency Braking on by itself
  "brake_test": {"road": [(4000, 0)], "speed": 11., "lead": None, "lead_gap": 0., "seconds": 125.},
  # the same document's short version, one stop: engaging with Set starts it, and the gas drives on afterwards
  "one_stop": {"road": [(4000, 0)], "speed": 10., "lead": None, "lead_gap": 0., "seconds": 40., "gas": (17., 20.)},
  # the driver signals and never touches the wheel: with the setting on the car changes lanes, with it off it stays
  "signal": {"road": STRAIGHT, "speed": 25., "lead": None, "lead_gap": 0., "seconds": 35., "signals": [(12., 14., "left")]},
  "signal_off": {"road": STRAIGHT, "speed": 25., "lead": None, "lead_gap": 0., "seconds": 35., "signals": [(12., 14., "left")]},
  # the same on a two-way road, where the lane to the left is for oncoming traffic: nothing happens without a nudge
  "signal_two_way": {"road": STRAIGHT, "speed": 25., "lead": None, "lead_gap": 0., "seconds": 35., "signals": [(12., 14., "left")]},
  # the exit is on the left: WhiskersPilot asks for the signal, the driver taps it, the car changes lanes
  "route": {"road": STRAIGHT, "speed": 25., "lead": None, "lead_gap": 0., "seconds": 40.,
            "route": {"type": "off ramp", "modifier": "slight left", "distance": 1300., "lanes": [True, False]}},
  # the same with the settings as they come: after the signal the driver's nudge starts it
  "route_nudge": {"road": STRAIGHT, "speed": 25., "lead": None, "lead_gap": 0., "seconds": 40.,
                  "route": {"type": "off ramp", "modifier": "slight left", "distance": 1300., "lanes": [True, False], "nudge": True}},
  # and with the signal, but without the nudge, it stays in its lane
  "route_no_nudge": {"road": STRAIGHT, "speed": 25., "lead": None, "lead_gap": 0., "seconds": 40.,
                     "route": {"type": "off ramp", "modifier": "slight left", "distance": 1300., "lanes": [True, False]}},
  # a turn that is too tight for the car: it says so once, goes on driving as if nothing had been said, and is quiet after it. Nobody takes the turn
  "tight_turn": {"road": STRAIGHT, "speed": 15., "lead": None, "lead_gap": 0., "seconds": 30.,
                 "route": {"type": "turn", "modifier": "right", "distance": 300., "lanes": []}},
  # the same with the driver's signal: the car slows down for the turn, says "You Turn" and drives on, because there is no road to turn into. The usual driving
  # model is not told to turn, also with Try Tight Turns. (It doesn't stay in its lane on a drawn right angle, told or not, so that can't be tried here.)
  "corner": {"road": STRAIGHT, "speed": 13., "lead": None, "lead_gap": 0., "seconds": 45., "signals": [(14., 27., "right")], "map_info": {"reach": 600.},
             "route": {"type": "turn", "modifier": "right", "distance": 300., "lanes": []}},
  # the driver answers that slowdown with the gas, in front of the corner, and lets go: the car doesn't brake for the corner a second time
  "corner_gas": {"road": STRAIGHT, "speed": 13., "lead": None, "lead_gap": 0., "seconds": 45., "signals": [(14., 27., "right")], "map_info": {"reach": 600.},
                 "route": {"type": "turn", "modifier": "right", "distance": 300., "lanes": []}, "gas": (20., 22.)},
  # the same signal without a route: the map knows a street to the left, a driveway, the street that is meant and one behind it
  "signal_corner": {"road": STRAIGHT, "speed": 13., "lead": None, "lead_gap": 0., "seconds": 45.,
                    "map_info": {"signal": (195., 315.), "branches": [(250., -90., False), (262., 90., True), (300., 90., False), (420., 90., False)]}},
  # a highway exit that the driver signals for and takes: the ramp's curve is good for some 35 mph
  "signal_exit": {"road": [(1000, 0), (150, 130), (1500, 0)], "speed": 27., "lead": None, "lead_gap": 0., "seconds": 60.,
                  "map_info": {"signal": (-200., 60.), "exit": {"at": 896., "curve": 104., "radius": 130., "taken": True}}},
  # and one to the left that he passes: there is another lane on that side, so the signal is for that. It is off 60 m before the ramp
  "exit_passed": {"road": STRAIGHT, "speed": 27., "lead": None, "lead_gap": 0., "seconds": 50.,
                  "map_info": {"signal": (-170., -60.), "exit": {"at": 896., "curve": 104., "radius": 130., "taken": False, "left": True}}},
  # Keep Steering After Braking: the driver brakes twice, the car steers through the bend without the speed control, and Set brings that back. Later the brake
  # again and then Cancel, which ends everything
  "brake": {"road": [(260, 0), (300, 500), (900, 0)], "speed": 20., "lead": None, "lead_gap": 0., "seconds": 40.,
            "brake": [(6., 7.5), (10., 10.5), (30., 31.)], "presses": [(20., "set"), (37., "cancel")]},
  # Keep Steering After Braking, and a route is set while the driver brakes: the driving model changes once the car stands, although WhiskersPilot is on
  "new_route": {"road": STRAIGHT, "speed": 13., "lead": None, "lead_gap": 0., "seconds": 40., "brake": [(6., 15.)], "presses": [(20., "set")],
                "gas": (22., 24.), "route": {"type": "turn", "modifier": "right", "distance": 3000., "lanes": [], "from": 7.}},
  # the same without a route, to tell what comes from the change
  "brake_stop": {"road": STRAIGHT, "speed": 13., "lead": None, "lead_gap": 0., "seconds": 40., "brake": [(6., 15.)], "presses": [(20., "set")],
                 "gas": (22., 24.)},
  # nobody answers "Are You There?": the car stops in its lane and stays there. The question comes after seconds instead of half an hour
  "nobody": {"road": STRAIGHT, "speed": 20., "lead": None, "lead_gap": 0., "seconds": 75.},
  # the map knows curves that are too fast to take at this speed: the car slows down before them and drives on
  "map_curve": {"road": [(500, 0), (150, 140), (400, 0), (150, -140)], "speed": 25., "lead": None, "lead_gap": 0., "seconds": 45.,
                "map_info": {"curves": True}},
  # a road that was driven five times, with a stop that neither the camera nor a map knows: roadmemd, mapinfod and the planner between them stop there
  "known_road": {"road": [(450, 0), (150, 140), (400, 0), (150, -140)], "speed": 25., "lead": None, "lead_gap": 0., "seconds": 60., "stops": [850.]},
  # a stop sign that only the map knows about: the car stops at it by itself, and waits for the gas. No warning, there is nothing to warn of
  "map_stop": {"road": STRAIGHT, "speed": 15., "lead": None, "lead_gap": 0., "seconds": 45., "map_info": {"stop": 300.}},
  # the driver signals in front of that sign: it is for the turn, so nothing is said about a lane change, and the car stops as before
  "stop_signal": {"road": STRAIGHT, "speed": 15., "lead": None, "lead_gap": 0., "seconds": 45., "map_info": {"stop": 300.}, "signals": [(18.5, 45., "right")]},
  # the set speed follows the limit: up from the start, further up at the sign, and down in time for the lower one
  "limits": {"road": STRAIGHT, "speed": 13., "lead": None, "lead_gap": 0., "seconds": 60.,
             "map_info": {"reach": 600., "limits": [(0., 30), (200., 45), (700., 30)]}},
  # from a street with 30 onto a ramp that bends, and from it onto a highway with 65: up for the merge after the bend and not in it
  "ramp": {"road": [(200, 0), (120, 110), (2500, 0)], "speed": 13., "lead": None, "lead_gap": 0., "seconds": 55.,
           "map_info": {"curves": True, "reach": 1500., "limits": [(0., 30), (60., 0), (700., 65)], "highway": (60., 700., 65)}},
  # a bend that takes most of the steering torque: angle steering has it before it begins, and torque again after it, see spas_steering.py
  "tight_bend": {"road": [(220, 0), (70, 43), (900, 0)], "speed": 10.2, "lead": None, "lead_gap": 0., "seconds": 45.},
  # the driver speeds up from walking pace with the gas: angle steering begins while the foot is on it (0.1 s after engaging), and has the bend later on
  "gas_start": {"road": [(300, 0), (110, 100), (900, 0)], "speed": 4., "lead": None, "lead_gap": 0., "seconds": 45., "gas": (0.0, 5.0)},
  # and one at 23 mph, just below where the power steering no longer holds an angle for more than 5 s
  "fast_bend": {"road": [(300, 0), (90, 62), (900, 0)], "speed": 10.2, "lead": None, "lead_gap": 0., "seconds": 45.},
  # a short one at 31 mph that takes nearly all of the torque: by angle for less than 5 s, if the model shows it in time
  "short_bend": {"road": [(300, 0), (36, 70), (900, 0)], "speed": 13.9, "lead": None, "lead_gap": 0., "seconds": 45.},
  # straight and two easy bends at 23 mph, about the fastest with angle steering all the time: does the car weave, and does the wheel wobble?
  # (until home36 at 29, hence its name)
  "thirty": {"road": [(300, 0), (130, 140), (170, 0), (130, -140), (900, 0)], "speed": 10.2, "lead": None, "lead_gap": 0., "seconds": 60.},
  # the same at 39 mph, where torque steers since home35
  "forty": {"road": [(350, 0), (150, 400), (200, 0), (150, -400), (900, 0)], "speed": 17.4, "lead": None, "lead_gap": 0., "seconds": 60.},
  # the driver brakes to a stop, turns the wheel, shifts to Park and lets go of it and of the brake: the wheel turns to the middle by itself
  "park": {"road": STRAIGHT, "speed": 8., "lead": None, "lead_gap": 0., "seconds": 32., "brake": [(6., 14.5)], "park": (14., 200.)},
  # the same with Complete Stop off: one warning, and the car drives on, because the warning never brakes
  "map_stop_off": {"road": STRAIGHT, "speed": 15., "lead": None, "lead_gap": 0., "seconds": 30., "map_info": {"stop": 300.}},
}
SIGNALED = ("signal_corner", "signal_exit", "exit_passed")  # what WhiskersSignalTurn does
LANE_CHANGE_PARAMS = {"signal": ["WhiskersAutoLaneChange"], "signal_two_way": ["WhiskersAutoLaneChange"],
                      "route": ["WhiskersAutoLaneChange", "WhiskersRouteLaneChange"],
                      "route_nudge": ["WhiskersRouteLaneChange"], "route_no_nudge": ["WhiskersRouteLaneChange"]}
LANES_MOVED = {"signal": -1, "route": -1, "route_nudge": -1}  # where the car should be at the end; 0 for the others
BRAKE_TESTS = {"brake_test": "LongitudinalManeuverMode", "one_stop": "WhiskersBrakeTest"}
EMERGENCIES = ("revealed", "panic")  # the usual limit can't avoid these, so a collision is a result and not a failure
# may end with the car waiting for the gas (approach.py). Behind a car that moves on it must not
HOLDS = ("nobody", "map_stop", "stop_signal", "known_road", *BRAKE_TESTS, *EMERGENCIES)


def write_sim_map(path: Path, one_way: bool) -> None:
  """The straight test road, for roadd."""
  from openpilot.tools.whiskers.simple_world import on_earth
  from openpilot.tools.whiskers.small_map import write_map
  points = [on_earth((x, 0.0))[::-1] for x in (-500, 5000)]
  write_map(path, [(np.array(points), {"kind": "highway", "kind_detail": "trunk"} | ({"oneway": "yes"} if one_way else {}))])


def remember_road(road, pattern: list[tuple[float, float]], stops: list[float]) -> None:
  """Five made-up drives of the whole road for roadmemd, on five days, by hand. Each stopped at these places of the road's pattern, and took its curves at
  29 mph."""
  from openpilot.tools.whiskers.simple_world import on_earth
  from openpilot.whiskers import road_memory
  from openpilot.whiskers.tests.test_road_memory import Way
  from openpilot.whiskers.tests.test_road_memory import drive as made_up
  way = object.__new__(Way)
  way.course, way.bend = road.heading, np.gradient(road.heading)
  way.lat, way.lon = np.array([on_earth(xy) for xy in road.points]).T
  again = sum(length for length, _ in pattern)
  places = [at + n * again for n in range(int(len(way) // again)) for at in stops]
  memory = road_memory.Memory()
  for i in range(5):
    arrays = made_up(way, day=20000 + i, speed=20.0, stops=[(at, 3.0) for at in places], seed=i, curve_speed=13.0, long_on=0.0, lat_on=0.0)
    memory.add(road_memory.passes_of(arrays, f"made up {i}"))
  road_memory.folder().mkdir(parents=True, exist_ok=True)
  memory.save(road_memory.folder() / "roads.npz")


def put_setting(params: Params, setting: str) -> None:
  """setting: Param=value, in the type that params_keys.h gives the param"""
  key, _, text = setting.partition("=")
  kind = params.get_type(key)
  if kind == ParamKeyType.BOOL:
    params.put_bool(key, text.lower() in ("1", "true", "on"), block=True)
  else:
    params.put(key, int(text) if kind == ParamKeyType.INT else float(text) if kind == ParamKeyType.FLOAT else text, block=True)


def drive(name: str, startup: float, log: Path, honda: bool = False, strong_braking: bool = False, radar: str = "stock", points: bool = True,
          settings: tuple[str, ...] = (), car_model: str = "simple", seed: int | None = None) -> dict:
  from openpilot.tools.sim.bridge.common import QueueMessageType
  from openpilot.tools.whiskers.simple_world import Road, SimpleBridge
  from openpilot.whiskers import new_defaults
  scenario = dict(SCENARIOS[name])
  stops = scenario.pop("stops", None)
  params = Params()
  new_defaults.follow(params)  # or manager does it when it starts, over what is chosen here: --strong-braking could not be left out
  for param in LANE_CHANGE_PARAMS.get(name, []):
    params.put_bool(param, True, block=True)
  params.put_bool("WhiskersStrongBraking", strong_braking, block=True)
  os.environ["WHISKERS_SIM_STEER_AFTER_BRAKING"] = "1" if name in ("brake", "new_route", "brake_stop") else "0"
  if name == "nobody":
    params.put("WhiskersAttentionCheck", 30, block=True)
    params.put_bool("WhiskersUnansweredStop", True, block=True)
    os.environ["WHISKERS_ASK_AFTER"] = "8"
  if "map_info" in scenario:
    params.put_bool("WhiskersMapCurves", "curves" in scenario["map_info"], block=True)
    params.put_bool("WhiskersCurveSpeed", "curves" not in scenario["map_info"], block=True)  # or it slows down first, and the map has nothing to do
    os.environ["BLOCK"] += ",mapinfod"  # simple_world.py speaks for it
  params.put_bool("WhiskersFullStop", name != "map_stop_off", block=True)
  if name in ("corner", "corner_gas"):
    params.put_bool("WhiskersTryTurns", True, block=True)
    params.put_bool("WhiskersTurnSpeed", True, block=True)
  if name in ("limits", "ramp"):
    params.put_bool("WhiskersAutoSetSpeed", True, block=True)
    params.put("WhiskersLimitOver", 5, block=True)
  if name in ("tight_bend", "fast_bend", "gas_start", "short_bend"):
    params.put_bool("WhiskersCurveSpeed", False, block=True)  # it stays that tight
  if name in SIGNALED:
    params.put_bool("WhiskersSignalTurn", True, block=True)
    params.put_bool("WhiskersCurveSpeed", False, block=True)  # as above
  if stops is not None:
    remember_road(Road(scenario["road"]), scenario["road"], stops)
    for param in ("WhiskersRoadMemory", "WhiskersLearnedCurves", "WhiskersLearnedStops", "WhiskersLearnedMargin"):
      params.put_bool(param, True, block=True)
    params.put_bool("WhiskersCurveSpeed", False, block=True)  # as above
  params.put_bool("WhiskersRadarOnCameraSide", radar == "camera", block=True)
  for setting in settings:
    put_setting(params, setting)
  if name in LANE_CHANGE_PARAMS and honda:
    os.environ["WHISKERS_SIM_BSM"] = "1"
  if name in ("signal", "signal_two_way"):
    write_sim_map(log.with_suffix(".pmtiles"), one_way=name == "signal")
    params.put("NavTilesPath", str(log.with_suffix(".pmtiles")), block=True)
  if "route" in scenario:
    os.environ["BLOCK"] += ",navd,mapsd"  # simple_world.py speaks for navd
  out = open(log, "wb")
  bridge = SimpleBridge(sonata=not honda, radar_wiring=radar, radar_points=points, car_model=car_model, seed=seed,
                        **(scenario | {"road": Road(scenario["road"]), "trace": str(log.with_suffix(".trace"))}))
  manager = subprocess.Popen(["./launch_openpilot.sh"], cwd=SIM_DIR, stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                             env=os.environ | {"FINGERPRINT": "HONDA_CIVIC_2022" if honda else "HYUNDAI_SONATA"})
  queue = Queue()
  process = bridge.run(queue)
  sm = messaging.SubMaster(SERVICES)
  before, during, dm_levels, model_ms = Counter(), Counter(), Counter(), []
  model_t: list[float] = []
  models: list[list] = []  # when it changed: [seconds, driving model, waiting, WhiskersPilot is on, m/s]
  noticing: list[list] = []  # frame by frame, from when any sensor has a car ahead
  alerts: list[tuple[float, str]] = []
  set_speeds: list[tuple[float, int]] = []  # when it changed: (seconds, mph)
  chimes: list[float] = []  # of the tight turn warning
  sound = ""
  lanes_left: list[tuple[float, int, str]] = []  # when it changed: (seconds, lanes seen to the left, what holds the change)
  engaged_frames = frames = lead_frames = radar_lead_frames = 0
  first_lead: dict | None = None
  engaged_at, down, manager_up = None, [], False
  speed_end, hardest, stop_began = 0.0, 0.0, None
  brakes_for: Counter = Counter()  # what the planner braked for
  test_steps: list[tuple[float, str]] = []  # of the one-stop brake test: (seconds, step)
  test_braked, model_warned = 0.0, 0
  kept_right: list[float] = []  # m/s^2
  corner: dict = {"frames": 0, "hardest": 0.0, "why": [], "speed_after": None, "model_turns": 0.0}
  map_curve: dict = {"frames": 0, "hardest": 0.0, "why": []}
  signaled: dict = {"frames": 0, "hardest": 0.0, "why": [], "speeds": []}
  signaled_at = 0.0
  known: dict = {"curve_frames": 0, "stop_frames": 0, "hardest": 0.0, "why": [], "stopped_before_line_m": None, "on_a_known_road": 0.0}
  known_frames = memory_frames = 0
  approach: Counter = Counter()  # frames that approach.py slowed down for each reason, and that it held the car
  control: list[tuple[float, bool, bool, bool, bool]] = []  # when it changed: (seconds, on, steering, speed control, the driver's brake)
  begin = time.monotonic()
  try:
    while process.is_alive():
      sm.update(50)
      now = time.monotonic() - begin
      if (engaged_at is None and now > startup) or (engaged_at is not None and now - engaged_at > scenario["seconds"] + 20):
        break
      if sm.updated['driverMonitoringState']:
        dm_levels[str(sm['driverMonitoringState'].alertLevel)] += 1
      if sm.updated['whiskersModelState'] and engaged_at is not None:
        state = sm['whiskersModelState']
        if not models or models[-1][1:3] != [str(state.activeModel), str(state.pendingModel)]:
          on, speed = sm['selfdriveState'].enabled, round(sm['carState'].vEgo, 1)
          models.append([round(now - engaged_at, 1), str(state.activeModel), str(state.pendingModel), on, speed])
      if sm.updated['modelV2'] and engaged_at is not None:
        model_ms.append(sm['modelV2'].modelExecutionTime * 1e3)
        model_t.append(sm.logMonoTime['modelV2'] * 1e-9)
        if len(sm['modelV2'].meta.desireState) > schema.Desire.turnRight:
          corner["model_turns"] = max(corner["model_turns"], round(sm['modelV2'].meta.desireState[schema.Desire.turnRight], 2))
        if len(noticing) < NOTICING_FRAMES and len(sm['modelV2'].leadsV3):
          seen, lead = sm['modelV2'].leadsV3[0], sm['radarState'].leadOne
          ahead = [p.dRel for p in sm['radarTracks'].points if abs(p.yRel) < 1.5]
          if noticing or ahead or seen.prob > 0.1 or lead.present:
            noticing.append([round(model_t[-1] - model_t[0], 2), round(min(ahead), 1) if ahead else None, round(seen.prob, 2), round(seen.x[0], 1),
                             round(seen.v[0], 1), round(lead.modelProb, 2) if lead.present else None, round(lead.vLead, 1) if lead.present else None,
                             round(sm['longitudinalPlan'].aTarget, 1)])
      if sm.updated['longitudinalPlan'] and engaged_at is not None and sm['longitudinalPlan'].aTarget < -0.5 and sm['carState'].vEgo > 0.5:
        plan = sm['longitudinalPlan']
        brakes_for["hard braking" if plan.aTarget < ACCEL_MIN - 1e-3 else str(plan.longitudinalPlanSource)] += 1
      if sm.updated['whiskersSpeedPlan'] and engaged_at is not None:
        plan = sm['whiskersSpeedPlan']
        approach.update([str(plan.approach.reason)] * (plan.approach.reason not in ("", "nothing")) + ["held"] * plan.approach.holding)
        if plan.slowedBy == 'routeTurn':
          corner["frames"] += 1
          corner["hardest"], corner["speed_after"] = round(min(corner["hardest"], plan.accel), 2), round(sm['carState'].vEgo, 1)
        if plan.routeTurn.why and plan.routeTurn.why not in corner["why"]:
          corner["why"].append(str(plan.routeTurn.why))
        if plan.slowedBy in ('signalTurn', 'signalExit'):
          signaled["frames"] += 1
          signaled["hardest"] = round(min(signaled["hardest"], plan.accel), 2)
        for wish in (plan.signalTurn, plan.signalExit):
          if wish.why and wish.why not in signaled["why"]:
            signaled["why"].append(str(wish.why))
        if name in SIGNALED and (now - signaled_at >= 1):
          mph = round(sm['carState'].vEgo * CV.MS_TO_MPH)
          signaled["speeds"].append(f"{now - engaged_at:.0f} s: {mph} mph, {plan.accel:.1f} {plan.slowedBy}")
          signaled_at = now
        if plan.slowedBy == 'mapCurve':
          map_curve["frames"] += 1
          map_curve["hardest"] = round(min(map_curve["hardest"], plan.accel), 2)
        if plan.mapCurve.why and plan.mapCurve.why not in map_curve["why"]:
          map_curve["why"].append(str(plan.mapCurve.why))
        for field, wish in (("curve", plan.learnedCurve), ("stop", plan.learnedStop)):
          if plan.slowedBy == ("learnedCurve" if field == "curve" else "learnedStop"):
            known[f"{field}_frames"] += 1
            known["hardest"] = round(min(known["hardest"], plan.accel), 2)
          if wish.why and wish.why not in known["why"]:
            known["why"].append(str(wish.why))
        if plan.learnedStop.active and sm['carState'].vEgo < 0.1 and known["stopped_before_line_m"] is None:
          known["stopped_before_line_m"] = round(plan.learnedStop.distance, 1)
      if sm.updated['whiskersRoadMemory'] and engaged_at is not None:
        memory_frames += 1
        known_frames += sm.valid['whiskersRoadMemory']
        known["on_a_known_road"] = round(known_frames / memory_frames, 2)
      if sm.updated['whiskersKeepRight'] and engaged_at is not None:
        kept_right.append(sm['whiskersKeepRight'].accel)
      if sm.updated['managerState']:
        if name in BRAKE_TESTS and not manager_up:  # the manager clears it when it starts
          params.put_bool(BRAKE_TESTS[name], True, block=True)
        manager_up = True
        down = sorted(p.name for p in sm['managerState'].processes if p.shouldBeRunning and not p.running)
      if sm.updated['carState'] and engaged_at is not None:
        speed_end = sm['carState'].vEgo
        if (mph := round(sm['carState'].vCruise * CV.KPH_TO_MPH)) != (set_speeds[-1][1] if set_speeds else 0):
          set_speeds.append((round(now - engaged_at, 1), mph))
        if stop_began is not None:
          hardest = min(hardest, sm['carState'].aEgo)
        elif sm.seen['selfdriveState'] and sm['selfdriveState'].alertText1.startswith("Stopping"):
          stop_began = round(now - engaged_at, 1)
      if sm.updated['onroadEvents']:
        for e in sm['onroadEvents']:
          if e.noEntry or e.softDisable or e.immediateDisable:
            (before if engaged_at is None else during)[str(e.name)] += 1
      if sm.updated['whiskersBrakeTest'] and engaged_at is not None:
        step, test_braked = str(sm['whiskersBrakeTest'].step), round(sm['whiskersBrakeTest'].braked, 2)
        model_warned += step == "brake" and sm['modelV2'].meta.hardBrakePredicted
        if not test_steps or test_steps[-1][1] != step:
          test_steps.append((round(now - engaged_at, 1), step))
      if sm.updated['whiskersLaneChange'] and engaged_at is not None:
        state = (sm['whiskersLaneChange'].lanesLeft, str(sm['whiskersLaneChange'].waitingFor))
        if not lanes_left or lanes_left[-1][1:] != state:
          lanes_left.append((round(now - engaged_at, 1), *state))
      if sm.updated['carControl'] and engaged_at is not None:
        CC = sm['carControl']
        if not control or control[-1][1:] != (CC.enabled, CC.latActive, CC.longActive, sm['carState'].brakePressed):
          control.append((round(now - engaged_at, 1), CC.enabled, CC.latActive, CC.longActive, sm['carState'].brakePressed))
      if sm.updated['selfdriveState'] and engaged_at is not None:
        text = sm['selfdriveState'].alertText1
        if not alerts or alerts[-1][1] != text:
          alerts.append((round(now - engaged_at, 1), text))
        before_this, sound = sound, f"{sm['selfdriveState'].alertSound} {sm['selfdriveState'].alertType}"
        if sound != before_this and sound == f"prompt {ALERT_TYPE}":
          chimes.append(round(now - engaged_at, 1))
      if sm.updated['selfdriveState']:
        if sm['selfdriveState'].active and engaged_at is None:
          engaged_at = now
        if engaged_at is not None and process.is_alive():
          frames += 1
          engaged_frames += sm['selfdriveState'].active
          lead = sm['radarState'].leadOne
          lead_frames += lead.present
          radar_lead_frames += lead.present and lead.radar
          if lead.present and first_lead is None:
            first_lead = {"after_s": round(now - engaged_at, 1), "distance_m": round(lead.dRel, 1), "speed": round(lead.vLead, 1)}
  finally:
    process.terminate()
    os.killpg(manager.pid, signal.SIGINT)
    try:
      manager.wait(15)
    except subprocess.TimeoutExpired:
      os.killpg(manager.pid, signal.SIGKILL)
    process.join(10)
    if process.is_alive():
      process.kill()
    out.close()
  ended = {}
  while not queue.empty():
    m = queue.get()
    if m.type == QueueMessageType.TERMINATION_INFO:
      ended = m.info
  return {
    "scenario": name, "engaged_after_s": round(engaged_at, 1) if engaged_at else None, "engaged_share": round(engaged_frames / frames, 3) if frames else 0.0,
    "drive": ended, "lead_seen_share": round(lead_frames / frames, 2) if frames else 0.0, "first_lead": first_lead,
    "noticing: s, radar m, model sure, m, m/s, lead sure, m/s, asks m/s^2": [" ".join(map(str, row)) for row in noticing],
    "radar_points": points, "lead_by_radar_share": round(radar_lead_frames / lead_frames, 2) if lead_frames else None,
    "model_ms_median": round(float(np.median(model_ms)), 1) if model_ms else None, "model_hz": round(len(model_ms) / max(frames / 100, 1e-6), 1),
    # the longest the car drove on an old plan, and how much of the time it did for over 0.15 s: what a busy PC does to a run
    "model_gap_max_s": round(float(np.diff(model_t).max()), 2) if len(model_t) > 1 else None,
    "model_late_share": round(float(sum(g for g in np.diff(model_t) if g > 0.15) / max(model_t[-1] - model_t[0], 1e-6)), 3) if len(model_t) > 1 else None,
    "dm_messages_by_alert_level": dict(dm_levels), "events_before_engaging": dict(before.most_common(8)), "events_while_driving": dict(during.most_common(6)),
    "braked_for": dict(brakes_for.most_common()), "models": models,
    "approach_s": {reason: round(n * DT_MDL, 1) for reason, n in approach.most_common()},
    "keep_right": {"messages": len(kept_right), "steers_s": round(float(np.sum(np.abs(kept_right) > 0.02)) * DT_MDL, 1),
                   "most": round(float(np.max(np.abs(kept_right))), 2)} if kept_right else None,
    "set_speeds_mph": set_speeds,
    "corner": corner, "map_curve": map_curve, "signaled": signaled,
    "known_road": known, "alerts": [a for a in alerts if a[1]], "lanes_left": lanes_left, "tight_turn_chimes": chimes,
    "tight_turn_shown": [(at, alerts[i + 1][0] if i + 1 < len(alerts) else None) for i, (at, text) in enumerate(alerts)
                         if text in ("You Steer", "Be Ready to Steer")],
    "control": control, "processes_down": down,
    "speed_end": round(speed_end, 2), "stop_began_s": stop_began, "hardest_after_stop_began": round(hardest, 2),
    "one_stop": {"steps": test_steps, "braked": test_braked, "result": params.get("WhiskersBrakeTestResult"), "still_on": params.get_bool("WhiskersBrakeTest"),
                 "frames_model_would_warn": model_warned} if test_steps else None,
  }


def slow_down(rate: float) -> None:
  """Start over with every clock and wait, in every process, at a fraction of real time: 20 Hz by those clocks also on a busy PC."""
  library = Path(tempfile.mkdtemp()) / "slow_clock.so"
  subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-o", library, Path(__file__).with_name("slow_clock.c"), "-ldl"], check=True)
  clocks = {"REAL": time.CLOCK_REALTIME, "MONO": time.CLOCK_MONOTONIC, "BOOT": time.CLOCK_BOOTTIME}
  env = os.environ | {"LD_PRELOAD": str(library), "SLOW_CLOCK_RATE": str(rate)}
  env |= {f"SLOW_CLOCK_{name}": str(time.clock_gettime_ns(clock)) for name, clock in clocks.items()}
  os.execve(sys.executable, [sys.executable, *sys.argv], env)


def both_ways(log: Path) -> list[int]:
  """The same drive without and with radar points, each in a process of its own"""
  codes = []
  for points in ("off", "on"):
    print(f"radar points {points}:", flush=True)
    codes.append(subprocess.run([sys.executable, *sys.argv, "--radar-points", points, "--log", str(log.with_stem(f"{log.stem}_points_{points}"))]).returncode)
  return codes


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("scenario", help=f"one of {', '.join(SCENARIOS)}, with +Param=value for each setting to choose, and +radar=gateway or " +
                                  "+radar-points=on for these options")
  p.add_argument("--set", dest="settings", action="append", default=[], metavar="Param=value", help="choose a setting for the drive")
  p.add_argument("--startup", type=float, default=120)
  p.add_argument("--log", type=lambda path: Path(path).resolve(), default=Path("/tmp/whiskers_sim.log"))  # manager runs in another folder
  p.add_argument("--car", choices=("simple", "fitted"), default="simple", help="the Sonata's response: see sonata_model.py")
  p.add_argument("--seed", type=int, help="with --car fitted: one car drawn from the spread between cars")
  p.add_argument("--honda", action="store_true", help="upstream's simulated Honda, without panda's safety code")
  p.add_argument("--strong-braking", action="store_true", help="Stronger Emergency Braking on")
  p.add_argument("--radar", choices=("stock", "gateway", "camera"), default="stock",
                 help="how the radar is wired: with a gateway or on the camera side of the harness it and its emergency braking stay on")
  p.add_argument("--radar-points", choices=("on", "off", "both"),
                 help="whether the radar reports the objects it sees. If not given: both in turn for the emergencies, and off for the others")
  p.add_argument("--angles", choices=("no", "yes", "drops", "fails", "faults", "failfault", "returns", "stays"), default="no",
                 help="whether the power steering takes steering by angle, or drops it after 3 s each time, or in the middle of a turn, " +
                 "or with a short fault, or both, or lets go after 3 s once, or then with a fault that stays")
  p.add_argument("--rate", type=float, default=1.0, help="slow motion for a busy PC, such as 0.4: see model_hz, which should be 20")
  args = p.parse_args()
  name, *chosen = args.scenario.split("+")
  if name not in SCENARIOS or not all("=" in c for c in [*chosen, *args.settings]):
    p.error(f"unknown scenario or setting in {args.scenario!r}")
  for option in [c for c in chosen if c.startswith(("radar", "angles="))]:  # whiskers-ci only gives a scenario's name
    chosen.remove(option)
    p.parse_args([args.scenario, f"--{option}"], namespace=args)
  if args.rate < 1.0 and "SLOW_CLOCK_RATE" not in os.environ:
    slow_down(args.rate)
  points = args.radar_points or ("both" if name in EMERGENCIES and not args.honda else "off")
  if points == "both":
    return max(both_ways(args.log))
  os.environ["SIM_TAKES_ANGLES"] = args.angles
  with OpenpilotPrefix():
    result = drive(name, args.startup, args.log, args.honda, args.strong_braking or name in BRAKE_TESTS, args.radar, points == "on",
                   (*chosen, *args.settings), args.car, args.seed)
  print(json.dumps(result, indent=2))
  end = result["drive"]
  panda = end.get("car") or {}
  braked = name not in BRAKE_TESTS or panda.get("hardest_request", 0.0) < -5.9
  if name == "one_stop":
    steps = [step for _, step in result["one_stop"]["steps"]] if result["one_stop"] else []
    braked = (braked and steps == ["speedUp", "hold", "brake", "done", "finished", "off"] and end["speed_min"] == 0.0 and end["speed_end"] > 5.0 and
              panda["blocked_by_gas"] < 6)
  if name == "known_road":
    found = result["known_road"]
    braked = (found["curve_frames"] > 20 and found["stop_frames"] > 20 and found["hardest"] >= -2.3 and found["on_a_known_road"] > 0.8 and
              end.get("speed_min") == 0.0 and found["stopped_before_line_m"] is not None and found["stopped_before_line_m"] < 4.0)
  shown = result["tight_turn_shown"]  # in two parts if a more urgent alert came in between
  told = len(result["tight_turn_chimes"]) == 1 and shown[-1][1] is not None if name in ("tight_turn", "corner") else not shown
  answered = name != "nobody" or (result["stop_began_s"] is not None and result["speed_end"] < 0.3 and
                                           -2.5 < result["hardest_after_stop_began"] < -0.5 and result["alerts"][-1][1].startswith("Stopped"))
  stop_warnings = [text for _, text in result["alerts"]].count("Stop Sign Ahead")
  told = (told or name == "corner_gas") and stop_warnings == (name == "map_stop_off")  # with a foot on the gas it may keep "You Turn" to itself
  if name == "narrow":
    told = told and (end.get("line_gap_min_m") or 0.0) > 0.2
  if name == "unmarked" and "WhiskersKeepRight=0" not in (*chosen, *args.settings):
    room = end.get("road_edge_m") or {"least": 0.0, "last_10_s": 9.0}
    told = told and room["least"] > 0.4 and room["last_10_s"] < 1.6 and (result["keep_right"] or {}).get("steers_s", 0.0) > 3.0
  if name == "map_curve":
    braked = result["map_curve"]["frames"] > 20 and result["map_curve"]["hardest"] >= -1.6 and end.get("speed_min", 99.) < 21.
  if name == "corner":
    braked = (result["corner"]["frames"] > 20 and result["corner"]["hardest"] >= -2.4 and end.get("speed_min", 99.) < 6.5 and
              result["corner"]["model_turns"] < 0.5 and "You Turn" in [text for _, text in result["alerts"]] and end.get("distance_m", 0.0) > 330)
  if name == "signal_corner":
    braked = result["signaled"]["frames"] > 20 and result["signaled"]["hardest"] >= -2.4 and end.get("speed_min", 99.) < 6.5 and result["speed_end"] > 10.
  if name == "signal_exit":
    braked = result["signaled"]["frames"] > 20 and result["signaled"]["hardest"] >= -1.6 and end.get("speed_min", 99.) < 18.
  if name == "exit_passed":
    braked = end.get("speed_min", 0.) > 25.
  if name == "corner_gas":  # it did slow down for it before the gas. After it GAS_SPEED (9.5) is meant, and the model brakes a bit more at times: 8.6 to 9.4
    # in 18 drives, and 6.7 to 7.5 in three without that rule. 8.8 failed by chance
    braked = (result["corner"]["frames"] > 5 and result["corner"]["hardest"] >= -2.4 and (end.get("speed_min_after_gas") or 0.0) > 8.0 and
              end.get("distance_m", 0.0) > 400)
  if name == "stop_signal":
    told = told and not any("Lane" in text for _, text in result["alerts"])
  if name in ("route_nudge", "route_no_nudge"):  # it did ask
    told = told and any("Signal Left" in text for _, text in result["alerts"])
  if name == "limits":
    braked = [mph for _, mph in result["set_speeds_mph"]][-3:] == [35, 50, 35] and abs(result["speed_end"] * CV.MS_TO_MPH - 35) < 3
  if name == "ramp":
    braked = [mph for _, mph in result["set_speeds_mph"]][-2:] == [35, 70] and result["speed_end"] * CV.MS_TO_MPH > 58
  if name in ("map_stop", "stop_signal"):
    braked = result["speed_end"] < 0.3 and 285 < end.get("distance_m", 0.0) <= 301 and bool(result["approach_s"].get("held"))
  if name.startswith("clutter"):  # it goes on as if nothing were there
    speed = SCENARIOS[name]["speed"]
    braked = end.get("speed_min", 0.0) > speed - 2.0 and end.get("hardest_brake", -9.0) > -1.0 and not panda.get("aeb_braked_s")
    if name == "clutter_crawl":  # the driving model itself may stop at this speed on a drawn road, also without a radar. What counts is the car ahead
      braked = result["lead_seen_share"] == 0.0 and not {"lead0", "lead1"} & set(result["braked_for"])
  blocked, share = panda.get("blocked") or {}, 0.95
  if name == "brake":
    modes = [mode for _, *mode in result["control"] if mode != [True, False, False, False]]  # in the moment the brake is let go
    settled = [mode for i, mode in enumerate(modes) if i == 0 or mode != modes[i - 1]]
    on, braking, steering, off = [True, True, True, False], [True, False, False, True], [True, True, False, False], [False, False, False, False]
    braked = [mode for mode in settled if mode in (on, braking, steering, off)] == [on, braking, steering, braking, steering, on, braking, steering, off]
    texts = [text for _, text in result["alerts"]]
    told = told and "Steering Only" in texts and "Speed Control Off" in texts
    blocked, share = {} if sum(blocked.values()) < 40 else blocked, 0.8  # panda feels the driver's foot a moment before WhiskersPilot does
  if name in ("new_route", "brake_stop"):
    changes = [m for before, m in zip(result["models"], result["models"][1:], strict=False) if m[1] != before[1]]
    braked = ([m[1] for m in changes] == ["knav"] * (name == "new_route") and all(m[3] and m[4] < 0.3 and m[0] < 15.0 for m in changes) and
              all(on for t, on, *_ in result["control"] if t > 0.5) and end["speed_end"] > 5.0)
    blocked, share = {} if sum(blocked.values()) < 40 else blocked, 0.8
  if name == "park":
    straightens = args.angles == "yes" and "WhiskersSpasStraighten=0" not in (*chosen, *args.settings)
    told = told and ("Straightening Wheel" in [text for _, text in result["alerts"]]) == straightens
    braked = (end.get("steer_parked_deg") or 0.0) > 190 and (abs(end["steer_end_deg"]) < 5 if straightens else end["steer_end_deg"] > 190) and \
             result["speed_end"] == 0.0
    blocked, share = {} if sum(blocked.values()) < 40 and "0x390" not in blocked else blocked, 0.1  # as for "brake"
  if args.angles == "faults":  # angle_ended.py: torque takes over at once, and nobody is frightened
    texts = [text for _, text in result["alerts"]]
    told = told and "Usual Steering Took Over" in texts and not any("TAKE CONTROL" in text.upper() for text in texts)
  if args.angles in ("returns", "stays"):  # angle_off.py: steering by angle again before there is anything to say, or not at all
    texts = [text for _, text in result["alerts"]]
    told = told and ("Steer Tight Turns" in texts if args.angles == "stays" else "Steer Tight Turns for Now" not in texts)
  by_angle = panda.get("steered_by_angle_s", 0.0)
  as_expected = {"no": by_angle == 0.0, "drops": by_angle > 0.5 * end.get("seconds", 0.0), "fails": by_angle > 3.0, "failfault": by_angle > 3.0,
                 "faults": by_angle > 12.0, "returns": by_angle > 12.0, "stays": 2.0 < by_angle < 5.0,
                 "yes": by_angle > 0.6 * end.get("seconds", 0.0)}[args.angles]
  if args.angles == "yes" and name in ("ramp", "short_bend"):  # over 25 mph all the time: by angle for less than the power steering's 5 s
    as_expected = by_angle < 5.0
  if args.angles == "yes" and name == "corner":  # up to 29 mph before and after it
    as_expected = by_angle > 10.0
  if name == "park" and args.angles == "yes":  # before the brake, and the wheel after it
    as_expected = by_angle > 5.0
  if name == "gas_start" and args.angles == "yes":  # the gas takes it to 26 mph: torque until it is back at 25, about 14 s
    as_expected = by_angle > 25.0
  if name == "stop_signal" and args.angles == "yes":  # until the driver's signal pauses the steering below 10 mph, signal_pause.py
    as_expected = 15.0 < by_angle < 27.0
  false_speeds = panda.get("false_speeds") or {}  # for the power steering, spas_steering.py
  in_place = abs(end["lane_offset_end_m"] - LANE * LANES_MOVED.get(name, 0)) < 1.0
  held_right = name in HOLDS or not result["approach_s"].get("held")
  ok = (braked and told and answered and held_right and
        result["engaged_after_s"] is not None and result["engaged_share"] > share and set(result["dm_messages_by_alert_level"]) == {"none"} and
        end.get("reason") in (("timeout", "collision") if name in EMERGENCIES else ("timeout",)) and
        in_place and as_expected and not blocked and not panda.get("relay_malfunction") and false_speeds.get("blocked", 0) <= false_speeds.get("sent", 0))
  print("PASS" if ok else f"FAIL (manager log: {args.log})")
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())
