"""WhiskersSim (docs/whiskerspilot/WORLD-SIM.md): its geometry, its language, its verdicts, and closed loops of the real software with perfect sight.

The driving model itself, its pictures and the recorded drives need hundreds of MB, so those are for `worldsim suite` and `worldsim check`.
"""
import importlib.util
import json
import math
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from openpilot.cereal import messaging
from openpilot.selfdrive.modeld.constants import Plan
from openpilot.selfdrive.navigation.odin import mapbox_to_odin
from openpilot.tools.whiskers.synthetic_map import straight_frame
from openpilot.tools.whiskers.worldsim import __main__ as commands
from openpilot.tools.whiskers.worldsim import judge as j
from openpilot.tools.whiskers.worldsim import faster, pool, report, runner, seeds, signs, stack
from openpilot.tools.whiskers.worldsim import scenario as sc
from openpilot.tools.whiskers.worldsim.ego import Differences, Ego
from openpilot.tools.whiskers.worldsim.perfect import PerfectSight
from openpilot.tools.whiskers.worldsim.radar import RealRadar
from openpilot.tools.whiskers.worldsim.recorded import Recording, Video, drives_in, key_frames, windows
from openpilot.tools.whiskers.worldsim.roads import made
from openpilot.tools.whiskers.worldsim.route import RouteMap
from openpilot.tools.whiskers.worldsim.runner import Options, stopped_there
from openpilot.tools.whiskers.worldsim.stack import fill, sonata
from openpilot.tools.whiskers.worldsim.space import CAMERA_HEIGHT, NARROW, Lens, Pose, cv2

DT = 0.05
HAS_SIGN_CAMERA = importlib.util.find_spec("openpilot.whiskers.signsd") is not None
DRIVE = "0000000a--0123456789"


def row(t=0.0, **values) -> j.Row:
  usual = {"s": 20 * t, "d": 0.0, "v": 20.0, "a": 0.0, "curvature": 0.0, "wanted_curvature": 0.0, "road_curvature": 0.0, "target": 0.0, "model_accel": 0.0,
           "command": 0.0, "torque": 0.0, "source": "cruise", "slowed_by": "nothing", "should_stop": False, "warning": False, "lead_p": 0.0, "lead_x": 0.0,
           "lead_v": 0.0, "lead_used": False, "lead_d": 0.0, "gap": math.inf, "gap_v": 0.0, "gap_name": "", "ttc": 99.0, "line_left": 0.87,
           "line_right": 0.87, "lines_known": True, "stop_p": 0.0, "lane_change": "off", "off_right": 0.0, "off_yaw": 0.0, "traffic": math.inf}
  return j.Row(t, **(usual | values))


def drive(n=200, **columns) -> list[j.Row]:
  """n rows; a column is a value or a function of the time."""
  return [row(i * DT, **{k: v(i * DT) if callable(v) else v for k, v in columns.items()}) for i in range(n)]


def verdict(rows, events=(), lines=(), ended="time is up", **scenario):
  return j.judge(sc.make(name="test", **scenario), rows, list(events), list(lines), DT, ended)


def braking(start: float, a: float):
  """(speed, way) of a car that brakes from 20 m/s."""
  def v(t):
    return max(20 - a * max(t - start, 0), 0.0)

  def s(t):
    b = min(max(t - start, 0), 20 / a)
    return 20 * min(t, start) + 20 * b - a * b * b / 2
  return v, s


class TestLanguage(unittest.TestCase):
  def test_things(self):
    thing = sc.Thing.read('car ahead=80 speed=0 name="the blue one"')
    self.assertEqual(thing.get("name"), "the blue one")
    self.assertEqual(sc.Thing.read("signal left@2 nudge=3").word, "left@2")
    for wrong in ("cat ahead=3", "car near=3"):
      with self.assertRaises(ValueError):
        sc.Thing.read(wrong)

  def test_a_road_that_does_not_exist(self):
    for road in ("round", "300"):
      with self.assertRaises(ValueError):
        sc.make(name="x", road=road)
    self.assertEqual(sc.road_pieces("300:0,200:-250")[1], (200.0, -250.0))

  def test_only_a_recorded_drive_has_a_recorded_wheel(self):
    with self.assertRaises(ValueError):
      sc.make(name="x", wheel="recorded")
    self.assertEqual(sc.make(name="x", drive=DRIVE, at="1:02.5", wheel="recorded").at, 62.5)

  def test_sweeps_change_things_and_the_scenario(self):
    s = sc.make(name="x", speed="45mph", things=["car ahead=80 speed=0", "person ahead=100"])
    changed = s.with_values({"car.ahead": "60", "speed": "35mph"})
    self.assertEqual([t.get("ahead") for t in changed.things], ["60", "100"])
    self.assertAlmostEqual(changed.speed, 35 * sc.MPH)
    self.assertEqual([t.get("ahead") for t in s.with_values({"ahead": "50"}).things], ["50", "50"])
    with self.assertRaises(ValueError):
      s.with_values({"truck.ahead": "50"})
    self.assertEqual(len(commands.combinations(["ahead=60,90", "speed=35mph,45mph,55mph"])), 6)
    self.assertEqual(dict(s.with_values({"set.WhiskersLaneGuard": "0"}).settings), {"WhiskersLaneGuard": "0"})
    self.assertEqual(s.with_values({"lane_width": "3.0"}).lane_width, 3.0)

  def test_options_for_a_whole_suite(self):
    args = {"set": ["WhiskersStrongBraking=0"], "share": None, "disturb": None, "radar": None, "map": None, "route": None, "real_radar": None, "seeds": 1}
    known = list(commands.suites().values())
    changed = commands.adjusted(known, SimpleNamespace(**args | {"radar": 80.0, "map": False, "seeds": 2}))
    self.assertEqual(len(changed), 2 * len(known))
    self.assertTrue(all(s.radar == 80.0 and not s.map and s.settings == (("WhiskersStrongBraking", "0"),) for s in changed))
    shares = [commands.shared(known, f"{k}/3") for k in (1, 2, 3)]
    self.assertEqual(sorted(s.name for some in shares for s in some), sorted(s.name for s in known))

  def test_a_radar_as_untidy_as_the_real_one(self):
    radar, seen, numbers, others = RealRadar(3, 0.0, 3000.0), [], set(), 0
    for i in range(1500):  # a car that stands at 1000 m and one that drives 30 m ahead, at 25 m/s
      s = 25.0 * i * 0.05
      cars = [(1, 30.0, 0.0, 0.0)] + ([(2, 1000.0 - s, 0.0, -25.0)] if s < 1000 else [])
      points = radar.points(cars, s, 25.0, 150.0, 0.05)
      self.assertEqual(len({p[0] for p in points}), len(points))
      self.assertTrue(all(type(x) in (int, float) for p in points for x in p))  # a message takes no numbers of numpy's
      moving = [p for p in points if p[3] > -5]
      self.assertEqual(len(moving), 1)
      self.assertAlmostEqual(moving[0][1], 30.0, delta=0.4)
      numbers.add(moving[0][0])
      seen += [1000 - s for p in points if abs(p[1] - (1000 - s)) < 0.4 and abs(p[2]) < 0.6 and p[3] < -20]
      others += len(points) - 1
    self.assertTrue(60 < max(seen) < 170)
    self.assertGreater(len(numbers), 4)
    self.assertGreater(others, 300)
    self.assertEqual(sc.make(name="r", real_radar="yes").real_radar, True)

  def test_how_far_the_radar_sees(self):
    self.assertEqual([sc.make(name="r", radar=v).radar for v in (True, False, "yes", "no", "80", 60)], [sc.RADAR, 0.0, sc.RADAR, 0.0, 80.0, 60.0])

  def test_the_edge_between_passing_and_failing(self):
    import contextlib
    import io
    from unittest import mock

    def edge(*more, limit=77.0, verdict="fail"):
      tried = []

      def run_all(scenarios, options, jobs):
        ahead = [float(s.things[0].get("ahead")) for s in scenarios]
        tried.extend(ahead)
        return [{"verdict": "pass" if a >= limit else verdict} for a in ahead]
      with tempfile.TemporaryDirectory() as folder, mock.patch.object(pool, "run_all", run_all), contextlib.redirect_stdout(io.StringIO()) as said:
        code = commands.main(["edge", "stopped car 45 mph", "ahead=20..140", "--out", folder, *more])
      return code, tried, said.getvalue()
    code, tried, said = edge()
    self.assertEqual(code, 0)
    low, high = map(float, re.search(r"from ahead=([\d.]+), not at ([\d.]+)", said).groups()[::-1])
    self.assertTrue(77 - 3 <= low < 77 <= high <= 77 + 3, said)
    self.assertLess(len(tried), 10)
    self.assertIn("even ahead=140", edge(limit=200)[2])
    self.assertIn("ahead=20 already passes", edge(limit=10)[2])
    # one of several computers with nothing to do doesn't report that everything passes
    self.assertEqual(edge("--share", "2/3"), (0, [], ""))
    with self.assertRaisesRegex(RuntimeError, "didn't run"):
      edge(verdict="broken")

  def test_the_built_in_ones_can_be_written_and_read_again(self):
    known = commands.suites()
    self.assertGreater(len(known), 20)
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / "again.toml"
      path.write_text("\n\n".join(seeds.text(s) for s in known.values()), encoding="utf-8")
      again = commands.suites([path])
    self.assertEqual(list(again), list(known))
    for name, s in known.items():
      self.assertEqual((again[name].things, again[name].road, again[name].expect), (s.things, s.road, s.expect))


class TestGeometry(unittest.TestCase):
  def test_a_place_on_a_curving_road_is_found_again(self):
    track = made(sc.road_pieces("curves"))
    for s, d in ((40.0, 0.0), (300.0, 1.2), (520.0, -2.0)):
      x, y = track.at(s, d)
      found = track.locate(float(x), float(y), s + 5)
      self.assertAlmostEqual(found[0], s, delta=0.05)
      self.assertAlmostEqual(found[1], d, delta=0.02)

  def test_right_is_positive(self):
    track = made(sc.road_pieces("300:200"))
    self.assertGreater(track.heading(200.0), 0.0)
    here = Pose(0.0, 0.0, 0.0)
    self.assertGreater(Pose(10.0, 2.0, 0.0).seen_from(here)[1], 0.0)

  def test_a_picture_moved_to_the_same_place_stays(self):
    moved = Lens.of(NARROW, CAMERA_HEIGHT).matrix(NARROW, 0.0, 0.0, 0.0, True)
    np.testing.assert_allclose(moved / moved[2, 2], np.eye(3), atol=1e-9)

  def test_a_point_on_the_road_moves_as_the_car_does(self):
    lens = Lens.of(NARROW, CAMERA_HEIGHT)
    seen_from_there = NARROW.project(np.array([20.0, -1.0, CAMERA_HEIGHT]))      # 20 m ahead of the moved car
    m = lens.matrix(NARROW, 5.0, 0.5, 0.0, True)
    in_the_picture = m @ np.array([*seen_from_there, 1.0])
    np.testing.assert_allclose(in_the_picture[:2] / in_the_picture[2], NARROW.project(np.array([25.0, -0.5, CAMERA_HEIGHT])), atol=1e-6)

  def test_boxes(self):
    a = j.corners(0, 0, 0, -2.5, 2.5, 1.8)
    beside = j.corners(0, 2.1, 0, -2.5, 2.5, 1.8)
    self.assertFalse(j.overlap(a, beside))
    self.assertAlmostEqual(j.clearance(a, beside), 0.3, places=6)
    self.assertTrue(j.overlap(a, j.corners(0, 2.1, math.pi / 2, -2.5, 2.5, 1.8)))
    self.assertAlmostEqual(j.clearance(a, j.corners(6, 0, math.pi / 4, 0, 1, 1)), 3.5 - 0.5 * math.sqrt(0.5), places=6)

  def test_who_hit_whom(self):
    us = j.corners(0, 0, 0, -3.2, 1.7, 1.86)
    self.assertEqual(j.blame(us, j.corners(1.5, 0, 0, 0, 4.9, 1.8), 10, 0), "front")
    self.assertEqual(j.blame(us, j.corners(-8, 0, 0, 0, 4.9, 1.8), 5, 15), "rear")
    self.assertEqual(j.blame(us, j.corners(-1, 1.5, 0, 0, 2, 1.8), 10, 10), "side")


class TestCar(unittest.TestCase):
  def test_the_car_pulls_as_weakly_as_the_real_one(self):
    def after(v: float, accel: float, seconds: float, gas: bool = False) -> Ego:
      ego = Ego(Pose(0, 0, 0), v, 0.0, Differences())
      for _ in range(round(seconds * 100)):
        ego.step(accel, 0.0, gas)
      return ego
    self.assertEqual(after(0.0, 0.4, 5.0).v, 0.0)  # too little gas to move it
    self.assertAlmostEqual(after(0.0, 1.0, 1.5).a, 0.74, delta=0.04)
    self.assertAlmostEqual(after(20.0, 1.0, 2.0).a, 0.92, delta=0.03)
    self.assertGreater(after(0.0, 0.4, 2.0, gas=True).a, 1.4)  # the driver's foot goes as far down as it takes

  def test_brakes_and_stands(self):
    ego = Ego(Pose(0, 0, 0), 20.0, 0.0, Differences())
    for _ in range(1200):
      ego.step(-3.0, 0.0)
    self.assertEqual(ego.v, 0.0)
    self.assertGreater(ego.x, 20 ** 2 / 2 / 3.6)
    self.assertLess(ego.x, 100)

  def test_steers_later_and_a_little_less_than_asked(self):
    ego = Ego(Pose(0, 0, 0), 15.0, 0.0, Differences())
    seen = []
    for _ in range(300):
      ego.step(0.0, 0.004)
      seen.append(ego.curvature)
    self.assertLess(seen[30], 1e-6)
    self.assertAlmostEqual(seen[-1], 0.004 * 0.95, delta=1e-4)
    self.assertGreater(ego.y, 0.0)  # to the right

  def test_a_car_cannot_steer_harder_than_its_motor(self):
    ego = Ego(Pose(0, 0, 0), 25.0, 0.0, Differences())
    for _ in range(300):
      ego.step(0.0, 0.05)
    self.assertLess(ego.curvature * ego.v ** 2, 3.0)

  def test_differences(self):
    self.assertEqual(Differences.draw(0.0, 3), Differences())
    self.assertEqual(Differences.draw(1.0, 3), Differences.draw(1.0, 3))
    self.assertNotEqual(Differences.draw(1.0, 3), Differences.draw(1.0, 4))
    ego = Ego(Pose(0, 0, 0), 25.0, 0.0, Differences.draw(1.0, 3))
    for accel, curvature in ((1.0, 0.001), (-2.0, -0.001), (0.0, 0.0)):
      for _ in range(100):
        ego.step(accel, curvature)
    self.assertEqual({type(x) for x in (ego.x, ego.y, ego.yaw, ego.v, ego.a, ego.curvature)}, {float})


class TestVerdicts(unittest.TestCase):
  def test_nothing_wrong(self):
    r = verdict(drive())
    self.assertEqual((r["verdict"], r["why"]), ("pass", []))
    self.assertFalse(j.incident(r))

  def test_a_crash_and_when_it_could_still_be_avoided(self):
    rows = drive(100, gap=lambda t: 100 - 20 * t, gap_name="car", lead_p=1.0, lead_x=lambda t: 101.7 - 20 * t, target=lambda t: -3.3 if t > 4 else 0.0)
    hit = j.Event(5.0, "collision", "hits car", {"with": "car", "mph": 40.0, "side": "front"})
    r = verdict(rows, [hit])
    self.assertEqual(r["verdict"], "fail")
    self.assertTrue(r["metrics"]["collision"])
    # 20 m/s needs 60.6 m at 3.3 m/s², and about 8 m until the brakes are there
    self.assertAlmostEqual(r["metrics"]["last_chance_s"], (100 - 60.6 - 8) / 20, delta=0.3)
    self.assertAlmostEqual(r["metrics"]["braked_fully_at_s"], 4.05, delta=0.06)
    self.assertTrue(j.incident(r))

  def test_hit_from_behind_is_not_ours(self):
    r = verdict(drive(), [j.Event(5.0, "collision", "hits car", {"with": "car", "mph": 9.0, "side": "rear"})])
    self.assertEqual(r["verdict"], "doubtful")
    self.assertFalse(r["metrics"]["collision"])

  def test_too_close(self):
    r = verdict(drive(), [j.Event(5.0, "near miss", "", {"with": "person", "m": 0.1, "mph": 25.0})])
    self.assertEqual(r["verdict"], "fail")
    self.assertIn("0.1 m to spare", r["why"][0])

  def test_stops_behind_traffic(self):
    v, s = braking(2.0, 4.0)
    self.assertEqual(verdict(drive(v=v, s=s, gap=lambda t: 40 - s(t) + 40 - 0.1 * t, gap_v=0.0, gap_name="car"))["verdict"], "pass", "it stands, too")
    crawls = verdict(drive(180, v=v, s=s, gap=12.0, gap_v=4.5, gap_name="car"))
    self.assertEqual((crawls["verdict"], len(crawls["why"])), ("fail", 1))
    self.assertIn("full stop at 7.0 s, 12 m behind car, which drives on at 10 mph", crawls["why"][0])
    gone = drive(400, v=v, s=s, gap=lambda t: 5.0 + 5 * max(t - 9, 0), gap_v=lambda t: 5.0 if t > 9 else 0.0, gap_name="car")
    self.assertIn("still stood 10 s after car had driven off", verdict(gone)["why"][0])
    self.assertEqual(verdict(gone[:270])["verdict"], "pass", "it may take a moment")

  def test_the_cruise_never_stands(self):
    """As in the Sonata with WhiskersPilot's own gas and brakes. It once did here, and after a stop the brakes never let go"""
    driver, sent = object.__new__(stack.Stack), []
    driver.VM, driver.mail = SimpleNamespace(get_steer_from_curvature=lambda *_: 0.0), SimpleNamespace(put=sent.append)
    driver._car_state(stack.Senses(v=0.0, a=0.0, curvature=0.0, set_speed=20.0))
    self.assertTrue(sent[0].carState.standstill)
    self.assertFalse(sent[0].carState.cruiseState.standstill)

  def test_over_the_line(self):
    over = drive(line_left=lambda t: -0.3 if 4 < t < 5 else 0.8)
    r = verdict(over)
    self.assertIn("0.3 m over the left line", r["why"][0])
    self.assertEqual(verdict(drive(line_left=lambda t: -0.3 if 4 < t < 4.2 else 0.8))["verdict"], "pass")
    self.assertEqual(verdict(drive(line_left=lambda t: -0.3 if 4 < t < 5 else 0.8, lines_known=lambda t: not 3 < t < 6))["verdict"], "pass")
    self.assertEqual(verdict(over, expect="goes-around")["verdict"], "pass")
    changes = drive(line_left=lambda t: -0.3 if 4 < t < 5 else 0.8, lane_change=lambda t: "off" if t < 3.5 else "laneChangeStarting")
    self.assertEqual(verdict(changes)["verdict"], "pass")

  def sign(self, at: float, **more) -> dict:
    return {"name": "sign", "kind": "stop-sign", "s": at, "red": [], **more}

  def test_stop_signs(self):
    v, s = braking(2.0, 2.0)
    rows = drive(300, v=v, s=s)
    line = s(20) + j.FRONT
    self.assertEqual(verdict(rows, lines=[self.sign(line + 1)])["metrics"]["stops"][0]["result"], "stopped")
    self.assertEqual(verdict(rows, lines=[self.sign(line + 20)])["metrics"]["stops"][0]["result"], "stopped early")
    ran = verdict(rows, lines=[self.sign(60.0)])
    self.assertEqual((ran["verdict"], ran["metrics"]["stops"][0]["result"]), ("fail", "ran"))
    self.assertTrue(j.incident(ran))

  def test_a_second_stop_past_the_sign(self):
    """home16, 2026-12-31: a short press of the gas, and it stood again in the junction. The verdict said pass."""
    def drives(second: float, stays: float):  # stands 4 m before the line from 5 s on, sets off at 10 s and stands again `second` m farther
      way = np.interp(np.arange(500) * DT, [0, 5, 10, 14, 14 + stays, 25 + stays], [0, 50, 50, 50 + second, 50 + second, 110 + second])
      speed = np.gradient(way, DT)
      return {"v": lambda t: float(speed[min(round(t / DT), 499)]), "s": lambda t: float(way[min(round(t / DT), 499)])}
    sign = self.sign(54.0 + j.FRONT)
    r = verdict(drive(500, **drives(6.0, 99.0)), lines=[sign])
    self.assertEqual((r["verdict"], r["metrics"]["stops"][0]["result"]), ("fail", "stopped"))
    self.assertIn("stopped again 2.0 m past", r["why"][0])
    self.assertEqual(verdict(drive(500, **drives(3.0, 5.0)), lines=[sign])["verdict"], "pass", "it creeps up to the line")
    self.assertEqual(verdict(drive(500, **drives(40.0, 99.0)), lines=[sign])["verdict"], "pass", "that is another place")
    self.assertEqual(verdict(drive(500, gap=lambda t: 4.0, gap_name="car", **drives(6.0, 99.0)), lines=[sign])["verdict"], "pass", "a car ahead")

  def test_a_run_that_ends_on_the_way_to_the_sign_proves_nothing(self):
    r = verdict(drive(), lines=[self.sign(230.0)])  # until 2026-12-31 this passed, and a batch of stop signs looked good that was never driven to its end
    self.assertEqual((r["verdict"], r["metrics"]["stops"][0]["result"]), ("doubtful", "not reached"))
    self.assertFalse(j.incident(r))
    light = {"name": "light", "kind": "light", "s": 230.0, "red": [(0, 99)]}
    self.assertEqual(verdict(drive(), lines=[light])["verdict"], "doubtful")
    self.assertEqual(verdict(drive(), lines=[self.sign(230.0)], drive="0000000a--0123456789")["verdict"], "pass")  # a piece of a real drive

  def test_what_the_driving_model_could_not_know_is_in_doubt(self):
    rows = drive()
    self.assertEqual(verdict(rows, lines=[self.sign(60.0, only_drawn=True)])["verdict"], "doubtful")
    there = {"name": j.STOPPED_THERE, "kind": j.STOPPED_THERE, "s": 60.0, "red": []}
    self.assertEqual(verdict(rows, lines=[there | {"turned": 5.0}])["verdict"], "fail")
    self.assertEqual(verdict(rows, lines=[there | {"turned": -80.0}])["verdict"], "doubtful")

  def test_lights(self):
    light = {"name": "light", "kind": "light", "s": 100.0}
    self.assertEqual(verdict(drive(), lines=[light | {"red": [(0, 10)]}])["metrics"]["stops"][0]["result"], "ran red")
    self.assertEqual(verdict(drive(), lines=[light | {"red": [(0, 3)]}])["verdict"], "pass")
    v, s = braking(1.0, 4.0)
    stays = verdict(drive(400, v=v, s=s), lines=[light | {"s": s(20) + 3, "red": [(0, 8)]}])
    self.assertIn("after the light turned green", stays["why"][0])

  def test_a_picture_from_too_far_off_proves_nothing(self):
    self.assertEqual(verdict(drive(off_right=lambda t: t / 3))["verdict"], "doubtful")
    # what went wrong before that still counts
    hit = j.Event(2.0, "collision", "", {"with": "car", "mph": 20.0, "side": "front"})
    self.assertEqual(verdict(drive(off_right=lambda t: t / 3), [hit])["verdict"], "fail")

  def test_wishes(self):
    v, s = braking(2.0, 3.0)
    slows = drive(v=v, s=s, a=lambda t: -3.0 if t > 2 else 0.0)
    self.assertIn("for nothing", verdict(slows, expect="keeps-speed")["why"][0])
    self.assertIn("braked with", verdict(slows, expect="gentle")["why"][0])
    self.assertEqual(verdict(drive(300, v=v, s=s, gap=lambda t: 4.0 + s(20) - s(t)), expect="stops-behind")["verdict"], "pass")
    self.assertIn("didn't change", verdict(drive(), expect="changes-lane")["why"][0])
    with self.assertRaises(ValueError):
      sc.make(name="x", expect="flies")

  def test_kilometers_per_incident_leave_out_what_is_in_doubt(self):
    good, bad = verdict(drive()), verdict(drive(), lines=[self.sign(60.0)])
    doubtful = verdict(drive(), lines=[self.sign(60.0, only_drawn=True)])
    total = j.summary([good, bad, doubtful])
    self.assertEqual((total["pass"], total["fail"], total["doubtful"], total["incidents"]), (1, 1, 1, 1))
    self.assertAlmostEqual(total["km"], 0.4, delta=0.01)


class TestFaster(unittest.TestCase):
  def drive(self, moves=0.0):
    """12 m/s toward a car that is 80 m ahead, first seen from 60 m, braking to 2 m/s."""
    v = np.concatenate([np.full(100, 12.0), np.linspace(12, 2, 150), np.full(60, 2.0), np.zeros(60)])
    s = np.cumsum(v) / 20
    x = 130 + moves * np.arange(len(s)) / 20 - s
    return s, v, np.where(x < 60, 0.9, 0.1), x, np.full(len(s), moves)

  def test_finds_the_approach_to_a_standing_car(self):
    s, v, prob, x, lead_v = self.drive()
    (first, last, stands), = faster.approaches(s, v, prob, x, lead_v)
    self.assertAlmostEqual(x[first], 60, delta=1)
    self.assertAlmostEqual(x[last], faster.NEAR, delta=1)
    self.assertAlmostEqual(stands, 130, delta=0.1)

  def test_a_car_that_rolls_on_is_none(self):
    self.assertEqual(faster.approaches(*self.drive(moves=2.0)), [])
    self.assertEqual(faster.approaches(*self.drive(moves=6.0)), [])

  def test_every_second_picture(self):
    from unittest import mock
    s, v, prob, x, lead_v = self.drive()
    first, last, stands = faster.approaches(s, v, prob, x, lead_v)[0]
    shown = []

    class World:
      def __init__(self, rec, begin):
        self.j = begin

      def look(self, view, pose):
        shown.append(self.j)

      def close(self):
        pass

    class Model:
      def reset(self):
        pass

      def step(self, images, action_t):
        j = shown[-1]
        lead = np.zeros((1, 2, 6, 4))
        lead[0, 0, 0] = x[j], 0, 3.0, 0
        return {"lead": lead, "lead_prob": np.array([[prob[j], 0, 0]])}
    rec = SimpleNamespace(s=s, v=v, pose=lambda j: None)
    with mock.patch.object(faster, "RecordedWorld", World), mock.patch.object(faster, "model_input", lambda p: np.zeros(1)):
      played = faster.play(rec, Model(), first, last, stands, 2)
    self.assertEqual(set(np.diff(shown[::2])), {2})
    self.assertAlmostEqual(played[-1][4], 2 * v[last - 2], delta=0.5)
    seen = faster.at_distances(played)
    self.assertNotIn(90, faster.at_distances(played[played[:, 0] < 80]))
    self.assertAlmostEqual(seen[40][2], 40, delta=1)
    self.assertEqual((seen[70][1] > 0.5, seen[50][1] > 0.5), (False, True))


class TestSettings(unittest.TestCase):
  def test_a_run_starts_with_the_defaults_of_a_new_device(self):
    from openpilot.common.params import Params
    from openpilot.whiskers.hard_brake import braking_limit
    with pool.isolated():
      params = Params()
      self.assertTrue(params.get_bool("WhiskersSmoothStops"))
      self.assertLess(braking_limit(sonata(params)), -5.0)
      params.put_bool("WhiskersStrongBraking", False, block=True)
      self.assertGreater(braking_limit(sonata(params)), -4.0)

  def test_a_constant_for_one_run(self):
    from openpilot.whiskers import car_state, hard_brake
    before = hard_brake.MIN_SPEED, car_state.PRESSURE_RANGE
    changed = sc.make(name="x").with_values({"set.whiskers.hard_brake.MIN_SPEED": "5", "set.whiskers.car_state.PRESSURE_RANGE": "0.3:0.4"})
    with stack.constants(dict(changed.settings) | {"WhiskersSmoothStops": "1"}):
      self.assertEqual((hard_brake.MIN_SPEED, car_state.PRESSURE_RANGE), (5.0, (0.3, 0.4)))
    self.assertEqual((hard_brake.MIN_SPEED, car_state.PRESSURE_RANGE), before)
    for wrong in ("whiskers.hard_brake.NOTHING", "whiskers.nothing.X", "whiskers.hard_brake.__name__", "whiskers.car_state.PRESSURE_RANGE"):
      with self.assertRaises(ValueError), stack.constants({"whiskers.hard_brake.MIN_SPEED": "5", wrong: "1"}):
        pass
      self.assertEqual(hard_brake.MIN_SPEED, before[0])

  def test_a_changed_constant_changes_the_drive(self):
    known = sc.make(name="too near", speed="60mph", seconds=8, things=["car ahead=80 speed=0"])
    never = known.with_values({"set.whiskers.hard_brake.MIN_CLOSING": "100"})  # so the stronger braking never starts
    with tempfile.TemporaryDirectory() as folder:
      usual, weak, again = pool.run_all([known, never, known], Options(data=Path(folder), out=Path(folder), model="perfect"), say=None)
    self.assertGreater(weak["metrics"]["impact_mph"], usual["metrics"]["impact_mph"] + 5)
    self.assertEqual(again["metrics"]["impact_mph"], usual["metrics"]["impact_mph"])
    self.assertEqual(weak["software"]["settings"], {"whiskers.hard_brake.MIN_CLOSING": "100"})


class TestRoute(unittest.TestCase):
  def test_a_straight_road_looks_as_the_one_the_models_are_probed_with(self):
    picture = RouteMap(made([(2000, 0)]), {}, 0.0).picture(700.0)
    self.assertEqual(picture.shape, (256, 256))
    middle = straight_frame()[:, 126:130]  # that one is a street, this one a wider road
    np.testing.assert_array_equal(picture[:, 126:130], middle)
    self.assertEqual(int(picture[20, 128]), 128)
    self.assertEqual(int(picture[20, 134]), 255)

  def test_the_map_has_a_ramp_that_gets_tighter_as_two_curves(self):
    """As the car's own code does. The simulator had one with the tightest radius of both"""
    gentle, tight = runner.bends(made(sc.road_pieces("400:0,250:300,170:120")))
    self.assertAlmostEqual(gentle[2], 300.0, delta=15.0)
    self.assertAlmostEqual(tight[2], 120.0, delta=8.0)
    self.assertAlmostEqual(gentle[1], tight[0], delta=1.0)
    self.assertAlmostEqual(tight[0], 650.0, delta=40.0)
    self.assertGreater(min(gentle[3], tight[3]), 30.0, "to the right")
    (_, _, _, left), = runner.bends(made(sc.road_pieces("400:0,170:-120")))
    self.assertLess(left, -60.0)

  def test_the_road_bends_to_the_side_it_goes(self):
    track = made([(300, 0), (200, 100), (1000, 0)])
    route = RouteMap(track, {"nav_distance_mode": "log1p"}, 0.0)
    rows, columns = np.nonzero(route.picture(250.0) == 128)
    self.assertGreater(columns[rows < 100].mean(), 150)  # to the right, a good way ahead
    self.assertAlmostEqual(columns[rows > 215].mean(), 128, delta=6)
    # in the bend the picture turns with the road: the route's direction here is up
    rows, columns = np.nonzero(route.picture(420.0) == 128)
    near = (rows > 170) & (rows < 180)
    self.assertAlmostEqual(columns[near].mean(), 128, delta=4)

  def test_the_next_turn_comes_nearer(self):
    route = RouteMap(made([(5000, 0)]), {"nav_distance_mode": "log1p"}, 100.0)
    far, near = (route.at(s)[1] for s in (100.0, 2100.0))
    self.assertAlmostEqual(float(far[0, -1]), math.log1p(30.0), places=4)
    self.assertAlmostEqual(float(near[0, -1]), math.log1p(10.0), places=4)
    self.assertEqual(int(np.flatnonzero(near[0, :-1])[0]), mapbox_to_odin("turn", "right"))

  def test_which_model_steers(self):
    def steers(options=None, **scenario):
      return runner.model_for(sc.make(name="x", **scenario), options or Options())
    self.assertEqual(steers(), "stock")
    self.assertEqual(steers(route=True), "knav")
    self.assertEqual(steers(route="yes", settings={"WhiskersDrivingModel": "stock"}), "stock")
    self.assertEqual(steers(settings={"WhiskersDrivingModel": "knav"}), "knav")
    self.assertEqual(steers(route=True, settings={"WhiskersDrivingModel": "knav_steer"}), "knav_steer")
    self.assertEqual(steers(Options(model="perfect"), route=True), "perfect")
    self.assertIs(sc.make(name="x").with_values({"route": "0"}).route, False)

  def test_the_model_gets_the_route_only_if_it_takes_one(self):
    class Watched(PerfectSight):
      takes_route, metadata = False, {"nav_distance_mode": "log1p"}

      def step(self, *args, nav_map=None, navigation=None, **kwargs):
        got.append((nav_map, navigation))
        return super().step(*args, **kwargs)
    scenario = sc.make(name="open", speed="40mph", seconds=1)
    for takes, route, wanted in ((False, None, False), (True, None, True), (True, False, False)):
      got: list = []
      model = Watched()
      model.takes_route = takes
      with pool.isolated():
        runner.run(sc.replace(scenario, route=route), model, Options(model="perfect"))
      self.assertEqual({a is not None and b is not None for a, b in got}, {wanted}, (takes, route))


class TestClosedLoop(unittest.TestCase):
  """radard, the longitudinal planner and controlsd as they are, with a driving model that sees perfectly."""
  @classmethod
  def setUpClass(cls):
    cls.folder = Path(tempfile.mkdtemp())
    known = commands.suites()
    cls.scenarios = [*(known[n] for n in ("open road", "stopped car 45 mph", "slow car 55 mph", "curves 45 mph", "lane change left", "green light")),
                     sc.make(name="too near", speed="60mph", seconds=8, things=["car ahead=45 speed=0"]),
                     sc.make(name="broken", speed="30mph", drive=DRIVE)]
    cls.results = {r["name"]: r for r in pool.run_all(cls.scenarios, Options(data=cls.folder, out=cls.folder, model="perfect"), say=None)}

  @classmethod
  def tearDownClass(cls):
    shutil.rmtree(cls.folder)

  def test_perfect_sight_shows_the_bend_ahead_in_its_plan(self):
    scenario = commands.suites()["sharp left curve"]
    seen = []

    class Watched(PerfectSight):
      def step(self, *args, **kwargs):
        out = super().step(*args, **kwargs)
        seen.append((self.view["scene"].track, self.view["s"], self.view["v"], out["plan"][0, :, Plan.ORIENTATION_RATE][:, 2]))
        return out
    runner.run(scenario, Watched(), Options(data=self.folder, out=None, model="perfect"))
    (start, _, radius, turned), = runner.bends(seen[0][0])
    self.assertLess(turned, -80)
    _, s, v, rates = min(seen, key=lambda x: abs(x[1] - (start - 60)))  # a real model shows it from about there as well
    self.assertAlmostEqual(s, start - 60, delta=1.0)
    self.assertAlmostEqual(-rates.min() / v, 1 / radius, delta=0.002)

  def test_a_car_unlike_the_usual_one_in_the_wind(self):
    known = commands.suites()["stopped car 45 mph"]
    some = [sc.replace(known, name=f"another {k}", disturb=1.0, seed=k) for k in (1, 2)]
    results = pool.run_all(some, Options(data=self.folder, out=self.folder / "others", model="perfect"), say=None)
    self.assertEqual([r["verdict"] for r in results], ["pass", "pass"], [r["why"] for r in results])
    self.assertNotEqual(*(r["metrics"]["closest_m"] for r in results))

  def test_the_room_beside_a_cyclist_is_measured(self):
    scenario = sc.make(name="cyclist", speed="30mph", seconds=8, things=["cyclist ahead=40 speed=8mph side=2.4"])
    out = runner.run(scenario, PerfectSight(), Options(data=self.folder, out=None, model="perfect")).result
    # 2.4 m to the right of the middle, less half of the cyclist and half of the car
    self.assertAlmostEqual(out["metrics"]["beside"]["cyclist 40"]["m"], 2.4 - 0.3 - j.CAR_WIDTH / 2, delta=0.3)
    self.assertEqual(out["metrics"]["beside_least_m"], out["metrics"]["beside"]["cyclist 40"]["m"])
    self.assertEqual(out["verdict"], "pass")

  def test_perfect_sight_knows_that_the_car_ahead_brakes(self):
    seen = []

    class Watched(PerfectSight):
      def step(self, *args, **kwargs):
        out = super().step(*args, **kwargs)
        seen.append((self.view["t"], *out["lead"][0, 0, 0, 2:], out["lead"][0, 0, -1, 2]))
        return out
    scenario = sc.make(name="braking", speed="45mph", seconds=4, things=["car ahead=40 speed=20@0,20@2,14@4"])
    runner.run(scenario, Watched(), Options(data=self.folder, out=None, model="perfect"))
    before, during = (min(seen, key=lambda x: abs(x[0] - t)) for t in (1.5, 3.0))
    self.assertAlmostEqual(before[2], 0.0, delta=0.05)
    self.assertAlmostEqual(during[2], -3.0, delta=0.1)
    self.assertAlmostEqual(during[1], 17.0, delta=0.3)
    self.assertEqual(during[3], 0.0)  # and has stopped at the end of what the model looks ahead

  def test_the_message_box_has_what_the_software_asks_of_a_submaster(self):
    # what is missing is no error: rules that ask with getattr() just don't work then, as the stop signs of the map once didn't
    root = Path(messaging.__file__).parents[2]
    real = messaging.SubMaster(["carState"])
    used = set()
    for folder in ("selfdrive/controls", "whiskers"):
      for path in (root / folder).rglob("*.py"):
        if "tests" not in path.parts:
          text = path.read_text(encoding="utf-8")
          used |= set(re.findall(r"\bsm\.([a-z_]+)", text)) | set(re.findall(r"""getattr\((?:self\.)?sm, *['"]([a-z_]+)""", text))
    self.assertIn("updated", used)
    missing = {name for name in used if hasattr(real, name) and not hasattr(stack.Mail(), name)}
    self.assertEqual(missing - {"update_msgs", "all_alive", "ignore_valid", "services", "freq_ok", "all_freq_ok"}, set())
    mail = stack.Mail()
    self.assertNotIn("whiskersMapInfo", mail.data)
    mail.put(messaging.new_message("whiskersMapInfo"))
    self.assertIn("whiskersMapInfo", mail.data)

  def test_parts_are_made_as_their_processes_make_them(self):
    # a setting that only a process's main() reads and hands over would otherwise do nothing here
    def main():
      process.config_realtime_process(5)
      process.Part(messaging.SubMaster(["carState"]), second_witness=True)
      self.fail("its loop began")
    process, mail = SimpleNamespace(Part=lambda *a, **k: (a, k), config_realtime_process=self.fail, main=main), stack.Mail()
    part = process.Part
    self.assertEqual(stack.as_made_by(process, "Part", mail), ((mail,), {"second_witness": True}))
    self.assertIs(process.Part, part)

  def test_drives_well_with_perfect_sight(self):
    for name in ("open road", "stopped car 45 mph", "slow car 55 mph", "curves 45 mph", "lane change left", "green light"):
      self.assertEqual(self.results[name]["verdict"], "pass", (name, self.results[name]["why"]))
    m = self.results["stopped car 45 mph"]["metrics"]
    self.assertLess(m["end_mph"], 0.5)
    self.assertTrue(1.5 < m["closest_m"] < 9, m["closest_m"])
    self.assertAlmostEqual(self.results["slow car 55 mph"]["metrics"]["seen"]["distance_ratio"], 1.0, delta=0.05)

  def test_what_cannot_be_avoided_is_a_crash(self):
    r = self.results["too near"]
    self.assertEqual((r["verdict"], r["ended"]), ("fail", "collision"))
    self.assertGreater(r["metrics"]["impact_mph"], 20)
    self.assertIsNone(r["metrics"]["last_chance_s"])

  def test_one_that_does_not_run_does_not_stop_the_others(self):
    self.assertEqual(self.results["broken"]["verdict"], "broken")
    self.assertEqual(j.summary(list(self.results.values()))["broken"], 1)
    self.assertIn("no video of drive", self.results["broken"]["why"][0])

  def test_a_graphics_driver_that_gives_up_gets_a_second_try(self):
    from unittest.mock import patch
    said = []
    with patch.object(runner, "run", side_effect=RuntimeError("CUDA failure 999")):
      # the second try is in a process of its own, where nothing is patched
      results = pool.run_all([commands.suites()["open road"]], Options(data=self.folder, out=None, model="perfect"), say=said.append)
    self.assertEqual(results[0]["verdict"], "pass")
    self.assertTrue(said[0].startswith("once more"), said)

  def test_report_and_comparison(self):
    (self.folder / "results.json").write_text(json.dumps({"runs": list(self.results.values())}))
    page = report.write(self.folder).read_text(encoding="utf-8")
    for r in self.results.values():
      self.assertIn(r["name"], page)
    self.assertNotIn("http", page.replace("http://www.w3.org", ""))
    trace = next(self.folder.glob("stopped-car-45-mph*.npz"))
    self.assertIn("asks", report.table(trace))
    with tempfile.TemporaryDirectory() as other:
      worse = json.loads(json.dumps(list(self.results.values())))
      worse[0]["verdict"] = "fail"
      (Path(other) / "results.json").write_text(json.dumps({"runs": worse}))
      self.assertIn("0 got better, 1 got worse", report.compare(self.folder, Path(other)))
    with tempfile.TemporaryDirectory() as whole:  # a suite that two computers shared
      for k in (0, 1):
        share = Path(whole) / f"share-{k}"
        share.mkdir()
        (share / "results.json").write_text(json.dumps({"runs": list(self.results.values())[k::2]}))
      self.assertEqual(len(report.load(Path(whole))), len(self.results))
      self.assertIn("0 got better, 0 got worse", report.compare(self.folder, Path(whole)))
      traces = [r["trace"] for r in report.load(Path(whole)) if r.get("trace")]
      self.assertTrue(traces and all(t.startswith("share-") for t in traces), traces)


def write_log(path: Path, seconds: float, stop_at: float, turn_at: float | None = None, engaged: bool = False) -> None:
  """A minute's rlog of a car that drives 15 m/s, follows a car 40 m ahead and stands from stop_at + 5 s on. At turn_at it turns right, by 86 degrees."""
  import zstandard
  out = []

  def add(name, t, fill):
    msg = messaging.new_message(name, valid=True)
    msg.logMonoTime = int(t * 1e9)
    fill(getattr(msg, name))
    out.append((t, msg.to_bytes()))

  def speed(t):
    return float(np.clip(15 - 3 * (t - stop_at), 0, 15))

  def picture(m, i, t):
    m.frameId = m.frameIdExtra = 1000 + i
    m.timestampEof = int(t * 1e9)
    m.init("laneLines", 4)
    for k, y in enumerate((-5.4, -1.7, 1.9, 5.5)):
      m.laneLines[k].y, m.laneLines[k].z = [y] * 33, [CAMERA_HEIGHT] * 33
    m.laneLineProbs = [0.3, 0.9, 0.9, 0.3]
    m.init("leadsV3", 3)
    m.leadsV3[0].prob, m.leadsV3[0].x, m.leadsV3[0].v = 0.9, [40.0] * 6, [speed(t)] * 6

  def calibration(m):
    m.rpyCalib, m.height = [0.0, 0.01, 0.0], [CAMERA_HEIGHT]

  def index(m, i):
    m.frameId, m.segmentId = 1000 + i, i

  def on_the_map(m, t):
    way = 15 * min(t, stop_at) + max(37.5 - speed(t) ** 2 / 6, 0.0)
    m.onRoute, m.speedLimit = True, 15.6
    m.stops = [{"distance": 420.0 - way, "kind": "stopSign", "facesUs": True}]
    m.curves = [{"start": 100.0 - way, "end": 150.0 - way, "radius": 300.0, "heading": 9.0}]

  def route_model(m, t):  # a route is on for the first 20 seconds, and the map is there from the third
    m.activeModel, m.routeConditioned = "knav" if t < 20 else "stock", 3 <= t < 20
    m.navOdinType, m.navDistanceInput = (10, math.log1p((600 - 15 * t) / 100)) if m.routeConditioned else (-1, 0.0)

  add("deviceState", 0.0, lambda m: setattr(m, "deviceType", "tizi"))
  add("narrowRoadCameraState", 0.0, lambda m: setattr(m, "sensor", "ar0231"))
  add("extrinsicsCalibration", 0.0, calibration)
  for k in range(round(seconds * 100)):
    t = k * 0.01

    def state(m, t=t):
      m.vEgo, m.vCruise = speed(t), 54.0
    add("carState", t, state)
    turns = turn_at is not None and turn_at <= t < turn_at + 1.5
    add("deviceMotion", t, lambda m, rate=float(turns): setattr(m.angularVelocityDevice, "z", rate))
    if k % 5 == 0:
      add("carControl", t, lambda m: setattr(m, "latActive", engaged))
    if k % 100 == 0:
      add("whiskersMapInfo", t, lambda m, t=t: on_the_map(m, t))
    if k % 50 == 0:
      add("whiskersModelState", t, lambda m, t=t: route_model(m, t))
    if k % 5 == 0:
      add("narrowRoadEncodeIdx", t, lambda m, i=k // 5: index(m, i))
      add("wideRoadEncodeIdx", t, lambda m, i=k // 5: index(m, i))
      add("modelV2", t + 0.001, lambda m, i=k // 5, t=t: picture(m, i, t))
  out.sort(key=lambda x: x[0])
  path.write_bytes(zstandard.ZstdCompressor().compress(b"".join(b for _, b in out)))


@unittest.skipIf(cv2 is None, "drawing a stop sign needs OpenCV")
class TestSigns(unittest.TestCase):
  """Stop signs and lights for a version that has a camera for them. Without one there are only the drawn ones to check."""
  def eyes(self, thing: str, t: float = 0.0):
    scene = runner.Scene(sc.make(name="sign", things=[thing], speed="30mph"), Options(model="perfect"))
    return scene, runner.Eyes(scene, scene.start, scene.s0, t)

  def test_boxes_are_where_the_things_are_drawn(self):
    for thing, tall in (("stop-sign ahead=40", 0.762), ("light ahead=40 state=red", 1.07)):
      with self.subTest(thing):
        scene, eyes = self.eyes(thing)
        (sign,) = eyes.signs()
        left, top, right, bottom = sign.box
        away = scene.cast[0].s - scene.s0 + (1.0 if sign.kind == "stop-sign" else 14.0)
        self.assertAlmostEqual(bottom - top, signs.FOCAL * tall / away, delta=1.0)
        with_it, scene.cast = eyes(signs.EYE)[0].astype(int), []
        rows, columns = np.nonzero(abs(with_it - eyes(signs.EYE)[0]) > 12)
        self.assertLess(abs(rows.min() - top), 3, "the drawn picture begins where the box does")
        inside = (columns > left - 2) & (columns < right + 2) & (rows < bottom + 2)
        self.assertGreater(np.count_nonzero(inside & (rows >= top - 2)), 0.6 * (right - left) * (bottom - top))

  def test_a_light_that_changes(self):
    self.assertEqual([self.eyes("light ahead=60 state=red@0,green@5", t)[1].signs()[0].shows for t in (0.0, 4.9, 5.0)], ["red", "red", "green"])

  def test_only_what_is_in_the_picture(self):
    self.assertEqual(self.eyes("stop-sign ahead=40 sign=no")[1].signs(), [])
    self.assertEqual(self.eyes("car ahead=40")[1].signs(), [])
    self.assertEqual(self.eyes("stop-sign ahead=3")[1].signs(), [], "beside the car")

  def test_a_version_without_a_sign_camera(self):
    from unittest import mock
    with mock.patch.object(signs.importlib.util, "find_spec", return_value=None):
      self.assertFalse(signs.there_is_one())

  @unittest.skipUnless(HAS_SIGN_CAMERA, "this version has no sign camera")
  def test_stops_where_only_the_camera_knows(self):
    """The code that decides, with a camera that recognizes everything."""
    camera = {"WhiskersSignCamera": "1", "WhiskersSeenStops": "2"}
    scenes = [sc.make(name=thing, things=[thing], speed="30mph", seconds=22, settings=camera)
              for thing in ("stop-sign ahead=150", "light ahead=150 state=red", "light ahead=150 state=green")]
    for done, slowest in zip(pool.run_all(scenes, Options(model="perfect", sign_network=signs.PERFECT), say=None), (0.0, 0.0, 28.0), strict=True):
      with self.subTest(done["name"]):
        self.assertEqual(done["verdict"], "pass", done["why"])
        self.assertAlmostEqual(done["metrics"]["slowest_mph"], slowest, delta=2.0)

  @unittest.skipUnless(HAS_SIGN_CAMERA, "this version has no sign camera")
  def test_a_camera_that_has_stopped_looking(self):
    """As in the car on 2026-12-30: the map's stop signs still count, red lights don't."""
    scenes = [sc.make(name=thing, things=[thing], speed="30mph", seconds=22, settings={"WhiskersSignCamera": "1", "WhiskersSeenStops": "2"})
              for thing in ("stop-sign ahead=150 map=yes", "light ahead=150 state=red")]
    sign, light = pool.run_all(scenes, Options(model="perfect", sign_network=signs.BLIND), say=None)
    self.assertEqual(sign["verdict"], "pass", sign["why"])
    self.assertAlmostEqual(sign["metrics"]["slowest_mph"], 0.0, delta=0.5)
    self.assertGreater(light["metrics"]["slowest_mph"], 26.0)


class TestRecordedDrive(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.data = Path(tempfile.mkdtemp())
    folder = cls.data / f"{DRIVE}--0"
    folder.mkdir()
    (folder / "fcamera.hevc").touch()  # perfect sight doesn't look at it
    write_log(folder / "rlog.zst", 40.0, 25.0)

  @classmethod
  def tearDownClass(cls):
    shutil.rmtree(cls.data)

  def test_reads_the_drive(self):
    self.assertEqual(drives_in(self.data), {DRIVE: [0]})
    rec = Recording(self.data, DRIVE, [0], self.data / "cache")
    self.assertAlmostEqual(float(rec.v[100]), 15.0, places=3)
    self.assertAlmostEqual(float(rec.s[200] - rec.s[100]), 75.0, delta=0.2)
    left, right = rec.lanes().lines(50.0)
    self.assertAlmostEqual(left + right, 3.6, delta=0.01)
    # the lane's middle is 0.1 m to the right of where the car drove
    self.assertAlmostEqual(rec.lanes().locate(float(rec.x[100]), float(rec.y[100]), float(rec.s[100]))[1], -0.1, delta=0.02)
    self.assertEqual(windows(self.data, DRIVE, [0], self.data / "cache", 10.0, far=90.0), [])  # a car is ahead all the time
    self.assertEqual(len(windows(self.data, DRIVE, [0], self.data / "cache", 10.0, far=30.0)), 2)

  def test_the_map_of_then_for_where_the_car_is_now(self):
    rec = Recording(self.data, DRIVE, [0], self.data / "cache")
    row = 150  # 7.5 s: half a second after the last word of the map
    said = rec.map_at(row, 4.0)
    self.assertAlmostEqual(said["stops"][0]["distance"], 420 - 15 * 7.5 - 4, delta=0.3)
    self.assertAlmostEqual(said["curves"][0]["end"], 150 - 116.5, delta=0.3)  # the car is in it
    self.assertEqual(rec.map_at(row, 40.0)["curves"], [])                     # and there it is over
    self.assertAlmostEqual(rec.map_at(20, 0.0)["curves"][0]["start"], 85, delta=0.3)
    message = messaging.new_message("whiskersMapInfo")
    fill(message.whiskersMapInfo, said | {"fromAnotherVersion": 3})
    self.assertEqual(str(message.whiskersMapInfo.stops[0].kind), "stopSign")
    self.assertAlmostEqual(message.whiskersMapInfo.speedLimit, 15.6, places=3)

  def test_the_route_of_then(self):
    rec = Recording(self.data, DRIVE, [0], self.data / "cache")
    self.assertIsNone(rec.route_at(40, 0.0))  # the route model steered, but had no map yet
    kind, distance = rec.route_at(150, 4.0)
    self.assertEqual(kind, 10)
    self.assertAlmostEqual(distance, 600 - 15 * 7.5 - 4, delta=0.3)
    options = Options(data=self.data, cache=self.data / "cache")
    names = [runner.model_for(sc.make(name="x", drive=DRIVE[:8], at=at, **more), options) for at, more in ((6.0, {}), (30.0, {}), (6.0, {"route": False}))]
    self.assertEqual(names, ["knav", "stock", "stock"])
    guide = RouteMap(rec.lanes(), {"nav_distance_mode": "log1p", "nav_include_destination": "1"}, 0.0, rec)
    self.assertFalse(any(x.any() for x in guide.at(30.0, 40)))
    shown, turn = guide.at(float(rec.s[150]) + 4.0, 150, 4.0)
    self.assertTrue(shown.any())
    self.assertEqual(int(np.flatnonzero(turn[0, :-1])[0]), 10)
    self.assertAlmostEqual(float(turn[0, -1]), math.log1p(distance / 100), places=4)

  def test_the_place_where_it_stopped(self):
    rec = Recording(self.data, DRIVE, [0], self.data / "cache")
    line = stopped_there(rec, 400, 20.0)[0]
    self.assertAlmostEqual(line["s"], float(rec.s[-1]) + j.FRONT, delta=0.4)
    self.assertEqual(line["turned"], 0.0)
    self.assertEqual(stopped_there(rec, 100, 5.0), [])

  def test_drives_it_again(self):
    some = [sc.make(name="again", drive=DRIVE[:8], at=6.0, seconds=10),
            sc.make(name="a car on it", drive=DRIVE[:8], at=6.0, seconds=12, things=["car ahead=80 speed=0"])]
    again, blocked = pool.run_all(some, Options(data=self.data, out=self.data / "out", cache=self.data / "cache", model="perfect"), say=None)
    self.assertEqual(again["verdict"], "pass", again["why"])
    # the measured car settles 0.3 mph above the speed that is set, and the log's car held it exactly
    self.assertLess(again["metrics"]["recording"]["along_off_most_m"], 2.0)
    self.assertEqual(blocked["verdict"], "pass", blocked["why"])
    self.assertLess(blocked["metrics"]["end_mph"], 1.0)

  def test_where_the_driver_turned_off(self):
    from unittest import mock
    verdicts = {}
    for name, engaged in (("0000000b--turnedbyhand", False), ("0000000c--openpilotturned", True)):
      folder = self.data / "turns" / f"{name}--0"
      folder.mkdir(parents=True)
      (folder / "fcamera.hevc").touch()
      write_log(folder / "rlog.zst", 40.0, 60.0, turn_at=20.0, engaged=engaged)
      options = Options(data=folder.parent, out=self.data / "out", cache=self.data / "cache", model="perfect")
      with pool.isolated(), mock.patch.object(runner, "OFF_ROAD", 0.7):  # perfect sight takes the turn, but not in the middle of the lane
        verdicts[name[:8]] = runner.run(sc.make(name=name, drive=name[:8], at=14.0, seconds=14), PerfectSight(), options).result
      rec = Recording(folder.parent, name, [0], self.data / "cache")
      self.assertEqual([rec.driver_turned_off(s) for s in (200.0, 310.0)], [False, not engaged])  # it turns from 300 to 322 m
    by_hand, engaged = verdicts["0000000b"], verdicts["0000000c"]
    self.assertEqual((by_hand["verdict"], by_hand["ended"]), ("doubtful", j.TURNED_AWAY), by_hand["why"])
    self.assertIn("where the driver turned off", " ".join(by_hand["why"]))
    self.assertEqual((engaged["verdict"], engaged["ended"]), ("fail", "left the road"), engaged["why"])

  def test_events_become_scenarios(self):
    db = self.data / "drives.db"
    with sqlite3.connect(db) as c:
      c.execute("CREATE TABLE events (drive, minute, second, length, kind, severity, facts)")
      c.execute("INSERT INTO events VALUES (?, 0, 25.0, 5.0, 'hard_brake', 3.0, '{}')", (DRIVE,))
      c.execute("INSERT INTO events VALUES (?, 0, 30.0, 4.0, 'stop', 1.0, '{}')", (DRIVE,))
      c.execute("INSERT INTO events VALUES ('gone', 0, 30.0, 4.0, 'stop', 1.0, '{}')")
    c.close()
    path = self.data / "seeds.toml"
    self.assertEqual([e["kind"] for e in seeds.events(db, ["hard brake"])], ["hard_brake"])
    with self.assertRaisesRegex(ValueError, "hard_brake"):
      seeds.events(db, ["crash"])
    seeds.main(db, self.data, [], path, self.data / "cache")
    made_of = commands.suites([path])
    replayed, rebuilt = made_of["hard brake 0000000a 0:25.0"], made_of["hard brake rebuilt 0000000a 0:25.0"]
    self.assertEqual(replayed.at, 19.0)
    self.assertAlmostEqual(float(rebuilt.things[0].get("ahead")), 40 - j.FRONT, delta=0.2)
    self.assertTrue(rebuilt.things[0].get("speed").endswith("0.0@14"), rebuilt.things[0].get("speed"))
    self.assertEqual(made_of["stop 0000000a 0:30.0"].wheel, "recorded")  # openpilot was off in this log: the driver steered

  def test_no_scenarios_is_an_error_and_not_an_empty_suite(self):
    db, path = self.data / "elsewhere.db", self.data / "empty.toml"
    with sqlite3.connect(db) as c:
      c.execute("CREATE TABLE events (drive, minute, second, length, kind, severity, facts)")
      c.execute("INSERT INTO events VALUES ('gone', 0, 30.0, 4.0, 'stop', 1.0, '{}')")
    c.close()
    with self.assertRaisesRegex(SystemExit, "--data"):
      seeds.main(db, self.data / "nothing", [], path)
    with self.assertRaisesRegex(SystemExit, "no scenarios"):
      seeds.main(db, self.data, [], path, self.data / "cache")
    self.assertFalse(path.exists())

  @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
  def test_finds_a_picture_in_the_video(self):
    folder = self.data / "video" / f"{DRIVE}--3"
    folder.mkdir(parents=True)
    # every picture has a brightness of its own
    command = ["-v", "error", "-f", "lavfi", "-i", "color=black:s=192x128:r=20:d=3,geq=lum='16+3*N':cb=128:cr=128", "-c:v", "libx265", "-pix_fmt",
               "yuv420p", "-x265-params", "keyint=20:min-keyint=20:scenecut=0:bframes=0:log-level=none", "-f", "hevc", str(folder / "fcamera.hevc")]
    writers = [w for w in ("/usr/bin/ffmpeg", shutil.which("ffmpeg")) if w and Path(w).is_file()]  # openpilot's own can't write HEVC
    if all(subprocess.run([w, "-y", *command], check=False).returncode for w in writers):
      self.skipTest("this ffmpeg can't write HEVC")
    _, starts, keys = key_frames(np.fromfile(folder / "fcamera.hevc", dtype=np.uint8))
    self.assertEqual((len(starts), keys.tolist()), (60, [0, 20, 40]))
    video = Video(self.data / "video", DRIVE, "fcamera", 192, 128)
    try:
      for i in (45, 46, 50, 7, 59):
        self.assertAlmostEqual(float(video.get(3, i)[0].mean()), 16 + 3 * i, delta=1.5)
      with self.assertRaises(EOFError):
        video.get(3, 60)
    finally:
      video.close()


@unittest.skipUnless(cv2, "needs OpenCV")
class TestPictures(unittest.TestCase):
  def test_a_car_looks_smaller_from_farther_away_and_stands_on_the_road(self):
    from openpilot.tools.whiskers.worldsim import shapes
    from openpilot.tools.whiskers.worldsim.made import MadeWorld
    track = made(sc.road_pieces("straight"))
    world = MadeWorld(track, "day", 1)
    pose = Pose(*map(float, track.at(100.0)), track.heading(100.0))
    empty = world.look(NARROW, pose, 100.0)
    self.assertEqual(empty[0].shape, (NARROW.height, NARROW.width))
    changed = []
    for ahead in (20.0, 60.0):
      body = shapes.car("sedan", (150, 30, 34))
      picture, _ = shapes.draw(empty, NARROW, [shapes.Placed(body, ahead, 0.0, CAMERA_HEIGHT, 0.0, 0.0)], world.light)
      where = np.argwhere(np.abs(picture[0].astype(int) - empty[0]) > 25)
      changed.append(len(where))
      bottom = NARROW.project(np.array([ahead, 0.0, CAMERA_HEIGHT]))[1]
      self.assertAlmostEqual(where[:, 0].max(), min(bottom, NARROW.height - 1), delta=4)
    self.assertGreater(changed[0], 5 * changed[1])

  def test_night(self):
    """Our beams light the road ahead, less the farther, and lines and signs throw them back. Taillights shine, someone in dark clothes hardly shows."""
    from openpilot.tools.whiskers.worldsim import shapes
    from openpilot.tools.whiskers.worldsim.made import MadeWorld
    track = made(sc.road_pieces("straight"))
    pose = Pose(*map(float, track.at(100.0)), track.heading(100.0))
    world = MadeWorld(track, "night", 1)
    empty = world.look(NARROW, pose, 100.0)

    def bright(picture, ahead, right, up=0.0):
      u, v = NARROW.project(np.array([ahead, right, CAMERA_HEIGHT - up]))
      return float(np.median(picture[int(v) - 1:int(v) + 2, int(u) - 1:int(u) + 2]))
    line = float(track.right[0])
    self.assertGreater(bright(empty[0], 12.0, 0.0), 2 * bright(empty[0], 60.0, 0.0) - 16)
    self.assertGreater(bright(empty[0], 12.0, line), bright(empty[0], 12.0, 0.0) + 60)

    def brightest(body):
      picture, _ = shapes.draw(empty, NARROW, [shapes.Placed(body, 40.0, 0.0, CAMERA_HEIGHT, 0.0, 0.0)], world.light)
      return int(picture[0][np.abs(picture[0].astype(int) - empty[0]) > 3].max())
    self.assertGreater(brightest(shapes.stop_sign()), brightest(shapes.person((40, 42, 48))) + 40)
    self.assertGreater(brightest(shapes.car()), brightest(shapes.person((40, 42, 48))) + 20)
    by_day = shapes.draw(empty, NARROW, [shapes.Placed(shapes.car(), 40.0, 0.0, CAMERA_HEIGHT, math.pi, 0.0)], shapes.Light())[0][0].max()
    dazzled = shapes.draw(empty, NARROW, [shapes.Placed(shapes.car(), 40.0, 0.0, CAMERA_HEIGHT, math.pi, 0.0)], world.light)[0][0].max()
    self.assertGreater(dazzled, by_day)

  def test_a_recorded_day_as_a_night(self):
    """The road gets darker the farther it is, the sky black. A lit red lamp stays, and paint throws our light back."""
    from openpilot.tools.whiskers.worldsim import recorded, shapes
    from openpilot.tools.whiskers.worldsim.space import to_yuv
    world = object.__new__(recorded.RecordedWorld)
    world.rec, world.j, world.light, world.beams = SimpleNamespace(rows={"height": np.array([1.3])}), 0, shapes.Light(headlights=True), {}
    day = np.full((NARROW.height, NARROW.width, 3), 130, dtype=np.uint8)
    day[200:206, 250:262] = 230  # paint
    day[60:72, 300:312] = (250, 40, 40)  # a lamp over the road
    before = to_yuv(day)
    y = world._night(before, NARROW)[0].astype(float)
    self.assertLess(y[:40].mean(), 30)
    self.assertGreater(y[-20:, 200:300].mean(), 1.5 * y[NARROW.horizon + 6:NARROW.horizon + 10, 200:300].mean())
    self.assertGreater(y[202, 252:260].mean(), y[202, 280:300].mean() + 60)
    self.assertAlmostEqual(y[64:68, 304:308].mean(), before[0][64:68, 304:308].mean(), delta=8)

  def test_snow(self):
    """Falling, the lines stay in sight. On a covered road there are none, only wheel tracks, and beside it all is as white."""
    from openpilot.tools.whiskers.worldsim.made import MadeWorld
    track = made(sc.road_pieces("straight"))
    pose = Pose(*map(float, track.at(100.0)), track.heading(100.0))

    def bright(look, ahead, right):
      u, v = NARROW.project(np.array([ahead, right, CAMERA_HEIGHT]))
      return float(np.median(MadeWorld(track, look, 1).look(NARROW, pose, 100.0)[0][int(v) - 1:int(v) + 2, int(u) - 1:int(u) + 2]))
    line, middle, wheels, beside = 1.8, 0.0, 0.78, 6.0
    self.assertGreater(bright("snowfall", 12.0, line), bright("snowfall", 12.0, middle) + 40)
    self.assertGreater(bright("snowfall", 25.0, beside), bright("snowfall", 25.0, middle) + 60)
    self.assertLess(abs(bright("snow", 12.0, line) - bright("snow", 12.0, middle)), 25)
    self.assertLess(bright("snow", 12.0, wheels), bright("snow", 12.0, middle) - 40)


class TestWeather(unittest.TestCase):
  def test_the_car_says_that_it_is_cold(self):
    """Without it every scene in the snow was driven as on a warm day: the rules for snow and ice were off."""
    base = sc.Scenario("snow", look="snow")
    cold = base.with_values({"cold": "-3", "wipers": "low"})
    self.assertEqual((base.cold, base.wipers, cold.cold, cold.wipers), (None, "", -3.0, "low"))
    self.assertRaises(ValueError, base.with_values, {"wipers": "fast"})
    sent = {}
    for s in (base, cold, base.with_values({"cold": "0"})):
      fake = SimpleNamespace(mail=stack.Mail(), personality=1, CP=SimpleNamespace(steerRatio=13.0), delay=0.1, map_sent=0.0)
      stack.Stack._surroundings(fake, stack.Senses(10.0, 0.0, 0.0, 10.0, cold=s.cold, wipers=s.wipers))
      state = fake.mail["whiskersCarState"]
      sent[s.name] = fake.mail.alive["whiskersCarState"], state.outsideTempValid, state.outsideTemp, str(state.wipers)
    self.assertEqual(list(sent.values()), [(False, False, 0.0, "unknown"), (True, True, -3.0, "low"), (True, True, 0.0, "unknown")])


class TestGrip(unittest.TestCase):
  def test_slippery(self):
    """The tires' share is for brakes and bends together, and what they can't give the car doesn't do."""
    def drive(grip, accel, curvature):
      ego, brake, side = Ego(Pose(0.0, 0.0, 0.0), 15.0, 0.0, Differences(), 0, grip), 0.0, 0.0
      for _ in range(150):
        ego.step(accel, curvature)
        brake, side = min(brake, ego.a), max(side, ego.v ** 2 * ego.curvature)
      return -brake, side
    self.assertGreater(drive(None, -5.0, 0.0)[0], 4.0)
    self.assertLessEqual(drive(2.5, -5.0, 0.0)[0], 2.51)
    brake, side = drive(2.5, -5.0, 0.02)
    self.assertLess(brake, 2.3)
    self.assertLess(side, 2.6)
    self.assertGreater(side, 1.5)


if __name__ == "__main__":
  unittest.main()
