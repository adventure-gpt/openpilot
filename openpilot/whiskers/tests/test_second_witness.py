"""Trusting a car that two sensors see (setting WhiskersSecondWitness): in radard, in HardBrake, and what it brings in the simulation."""
import tempfile
import unittest
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

from opendbc.can import CANPacker
from opendbc.car.interfaces import ACCEL_MIN
from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA, RadarD
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.tools.lib.logreader import save_log
from openpilot.tools.whiskers import witness_check
from openpilot.tools.whiskers.lead_scenarios import MPH, Camera, Messages, Scenario, simulate, sonata
from openpilot.tools.whiskers.sonata_car import FactoryCameraList
from openpilot.whiskers import second_witness
from openpilot.whiskers.hard_brake import CONFIRM_FRAMES, HardBrake
from openpilot.whiskers.second_witness import FRAMES, HARD_BRAKE_PROB, HINT, KNOWN_FRAMES, LEFT_FRAMES, OLD_ENOUGH, STANDS_FRAMES, Rushes, witnessed

V = 20.0
Point = tuple[float, float, float]  # distance, side (left positive), speed over ground


def model_message(prob: float, seen: Point, v: float, path: float = 0.0, unsure: float = 3.0):
  """path: how far to the left the road is at 100 m. unsure: about the distance, in m"""
  msg = messaging.new_message("modelV2")
  msg.modelV2.velocity.x = [v]
  msg.modelV2.position.x, msg.modelV2.position.y = [0.0, 50.0, 100.0], [0.0, -path / 4, -path]
  for lead in msg.modelV2.init("leadsV3", 3):
    lead.prob = prob
    lead.x, lead.y, lead.v, lead.a = [seen[0] + RADAR_TO_CAMERA], [-seen[1]], [seen[2]], [0.0]
    lead.xStd, lead.yStd, lead.vStd = [unsure], [0.5], [2.0]
  return msg


class Drive:
  """The real radard, frame by frame"""

  def __init__(self, on: bool = True):
    self.radard, self.sm = RadarD(second_witness=on), Messages()

  def step(self, prob: float, model: Point, points: dict[int, Point], v: float = V, path: float = 0.0, unsure: float = 3.0):
    msg = model_message(prob, model, v, path, unsure)
    state = messaging.new_message("carState")
    state.carState.vEgo = v
    data = car.RadarData(points=[car.RadarData.RadarPoint(trackId=i, dRel=p[0], yRel=p[1], vRel=p[2] - v) for i, p in points.items()])
    self.sm.receive(modelV2=msg.modelV2.as_reader(), carState=state.carState.as_reader())
    self.radard.update(self.sm, data)
    self.sm.receive(radarState=self.radard.radar_state)
    return self.radard.radar_state.leadOne

  def run(self, frames: int, *args, **kwargs):
    for _ in range(frames):
      lead = self.step(*args, **kwargs)
    return lead


class TestConfirm(unittest.TestCase):
  def test_a_hint_and_a_sensor(self):
    """A standing car, 65 m away, of which the camera has only a hint"""
    there: Point = (65.0, 0.0, 0.0)
    drive, frames = Drive(), 0
    while not drive.step(HINT + 0.05, (68.0, 0.2, 1.0), {7: there}).present:
      frames += 1
      self.assertLess(frames, 20)
    self.assertEqual(frames + 1, max(FRAMES, OLD_ENOUGH))
    lead = drive.radard.radar_state.leadOne
    self.assertTrue(lead.radar)
    self.assertAlmostEqual(lead.dRel, 65.0)
    self.assertLess(lead.modelProb, HARD_BRAKE_PROB)  # HardBrake stays out of it

    self.assertFalse(Drive(False).run(50, HINT + 0.05, (68.0, 0.2, 1.0), {7: there}).present, "without the setting")

  def test_neither_alone(self):
    there: Point = (65.0, 0.0, 0.0)
    self.assertFalse(Drive().run(100, 0.45, there, {}).present, "the camera's hint alone")
    for v_lead in (0.0, 15.0):
      for prob in (0.0, HINT - 0.02):
        self.assertFalse(Drive().run(100, prob, (65.0, 0.0, v_lead), {7: (65.0, 0.0, v_lead)}).present, "the sensor alone")

  def test_they_have_to_mean_the_same_car(self):
    for name, other in (("distance", (45.0, 0.0, 0.0)), ("side", (65.0, 2.5, 0.0)), ("speed", (65.0, 0.0, 6.0))):
      self.assertFalse(Drive().run(100, 0.45, (65.0, 0.0, 0.0), {7: other}).present, name)

  def test_the_model_underestimates_closing(self):
    """At 45 mph the model typically takes a standing car for one that moves at 15% of our speed, and at times 35%. Another car is further off"""
    for moving, confirmed in ((3.02, True), (7.0, True), (9.0, False), (15.0, False), (-3.5, False)):
      lead = Drive().run(20, 0.35, (65.0, 0.0, moving), {7: (65.0, 0.0, 0.0)})
      self.assertEqual(lead.present, confirmed, moving)

  def test_does_not_flicker(self):
    """Once confirmed, it stays through a weaker hint, and goes when the hint is gone or the sensor loses it"""
    there: Point = (65.0, 0.0, 0.0)
    for prob, points, stays in ((HINT - 0.1, {7: there}, True), (0.05, {7: there}, False), (0.4, {}, False)):
      drive = Drive()
      self.assertTrue(drive.run(20, 0.3, there, {7: there}).present)
      self.assertEqual(drive.run(3, prob, there, points).present, stays)

  def test_becomes_the_ordinary_lead(self):
    there: Point = (65.0, 0.0, 0.0)
    drive = Drive()
    drive.run(20, 0.3, there, {7: there})
    lead = drive.run(20, 0.95, there, {7: there})
    self.assertTrue(lead.radar)
    self.assertAlmostEqual(lead.modelProb, 0.95, places=3)


class TestNearer(unittest.TestCase):
  """As in one of Bryan's drives: the model was 91 to 97% sure of a car, which it had at 54 m, while the car's own camera had one at 26 m in the path"""
  FAR: Point = (53.6, 0.0, 8.0)
  CUT_IN: Point = (25.9, 0.8, 5.5)

  def test_cut_in(self):
    lead = Drive().run(10, 0.91, self.FAR, {1: self.CUT_IN}, v=13.6)
    self.assertAlmostEqual(lead.dRel, 25.9, places=4)
    self.assertEqual(lead.modelProb, 0.0)  # the certainty was about the other one: HardBrake stays out of it
    self.assertAlmostEqual(Drive(False).run(10, 0.91, self.FAR, {1: self.CUT_IN}, v=13.6).dRel, 53.6, places=4)

  def test_what_does_not_count(self):
    for name, prob, point, path in (("the model sees nobody", 0.0, self.CUT_IN, 0.0), ("next lane", 0.91, (25.9, 3.5, 5.5), 0.0),
                                    ("it stands", 0.91, (25.9, 0.0, 0.0), 0.0), ("hardly nearer", 0.91, (48.0, 0.0, 8.0), 0.0),
                                    ("the road turns away from it", 0.91, (45.0, 0.0, 12.0), 12.0)):
      far = (53.6, 0.0, 8.0) if name != "the road turns away from it" else (90.0, 10.0, 12.0)
      lead = Drive().run(40, prob, far, {1: point}, v=13.6, path=path)
      self.assertFalse(lead.present and abs(lead.dRel - point[0]) < 1.0 and lead.modelProb == 0.0, name)

  def test_a_curve(self):
    """In the path is what is on the road's own line"""
    lead = Drive().run(10, 0.91, (90.0, 10.0, 12.0), {1: (45.0, 2.6, 12.0)}, path=12.0)
    self.assertAlmostEqual(lead.dRel, 45.0, places=4)

  def test_it_leaves(self):
    drive = Drive()
    drive.run(10, 0.91, self.FAR, {1: self.CUT_IN}, v=13.6)
    self.assertAlmostEqual(drive.run(2, 0.91, self.FAR, {1: (25.9, 1.3, 5.5)}, v=13.6).dRel, 25.9, places=4)
    self.assertAlmostEqual(drive.run(2, 0.91, self.FAR, {1: (25.9, 1.8, 5.5)}, v=13.6).dRel, 53.6, places=4)

  def test_the_nearest(self):
    lead = Drive().run(10, 0.91, self.FAR, {1: self.CUT_IN, 2: (15.0, 0.0, 6.0)}, v=13.6)
    self.assertAlmostEqual(lead.dRel, 15.0, places=4)


class TestMerges(unittest.TestCase):
  """Drive 00000020, 57:46: 34 m ahead a slower car slides over from the right, and the model gives a distance between it and the car before it"""
  def seconds(self, on: bool = True, unsure: float = 25.0, seen: float = 48.0, slides: float = 1.2, slower: float = 3.5, gap: float = 34.0) -> float:
    """How long that car counts before it is in the path"""
    drive, counted = Drive(on), 0
    for k in range(40):  # 2 s
      side = -3.3 + slides * k * DT_MDL
      if side > -second_witness.IN_PATH - 0.05:
        break
      lead = drive.step(0.95, (seen, -1.0, V), {1: (gap, side, V - slower), 2: (seen + 16.0, -0.8, V + 1.0)}, unsure=unsure)
      counted += abs(lead.dRel - gap) < 0.1
    return counted * DT_MDL

  def test_sooner(self):
    assert self.seconds() > 0.9
    assert self.seconds(on=False) == 0.0

  def test_only_then(self):
    for name, case in {"the model is sure": {"unsure": 3.0}, "nobody ahead": {"seen": 105.0}, "it stays in its lane": {"slides": 0.1},
                       "it is faster": {"slower": -3.0}, "beside us": {"gap": 5.0}}.items():
      assert self.seconds(**case) == 0.0, name

  def test_it_changes_its_mind(self):
    drive = Drive()
    for k in range(50):
      side = -3.3 + 1.2 * min(k, 25) * DT_MDL
      lead = drive.step(0.95, (48.0, -1.0, V), {1: (34.0, side, V - 3.5), 2: (64.0, -0.8, V + 1.0)}, unsure=25.0)
      if k == 24:
        self.assertAlmostEqual(lead.dRel, 34.0, places=3)
    assert abs(lead.dRel - 34.0) > 5.0


class TestStays(unittest.TestCase):
  """As in the simulator: the model has a standing car 7 m further away than it is, in the last meters before it"""
  def approach(self, on: bool = True, last: Point = (19.2, 0.0, 3.5), prob: float = 0.98, side: float = 0.0, frames: int = 1):
    drive = Drive(on)
    for i in range(30):
      d = 27.0 - 0.5 * i  # 12.5 m at the end, where the model has 18.9 m
      lead = drive.step(0.98, (d + 2.0 + 0.15 * i, 0.0, 3.5), {1: (d, 0.0, 0.0)}, v=10.0)
    self.assertEqual(lead.radar, on)
    for _ in range(frames):
      lead = drive.step(prob, last, {1: (12.2, side, 0.0)}, v=10.0)
    return lead

  def test_stays(self):
    lead = self.approach()
    self.assertTrue(lead.radar)
    self.assertAlmostEqual(lead.dRel, 12.2, places=4)
    self.assertGreater(lead.modelProb, 0.9)  # so HardBrake goes on
    without = self.approach(on=False)
    self.assertFalse(without.radar)
    self.assertGreater(without.dRel, 18.0)

  def test_goes(self):
    for name, how in (("the model means another car", {"last": (30.0, 0.0, 12.0)}), ("it left the path", {"side": 1.8}),
                      ("the model is no longer sure", {"prob": 0.0, "frames": 20})):
      lead = self.approach(**how)
      self.assertFalse(lead.present and lead.radar, name)

  def test_does_not_come_back(self):
    """After a jump the object has to be the model's car again first"""
    lead = self.approach(last=(30.0, 0.0, 12.0), frames=10)
    self.assertFalse(lead.radar)

  def test_walking_pace(self):
    """Below 4 m/s radard takes the nearest object without asking the model. The car that was followed keeps the model's certainty, others get none"""
    for on, track, model_at, sure in ((True, 1, 9.5, True), (True, 2, 9.5, False), (True, 1, 25.0, False), (False, 1, 9.5, False)):
      drive = Drive(on)
      drive.run(20, 0.98, (6.0, 0.0, 0.5), {1: (5.0, 0.0, 0.0)}, v=6.0)
      lead = drive.run(5, 0.98, (model_at, 0.0, 0.5), {track: (2.0 if track == 2 else 4.0, 0.0, 0.0)}, v=3.5)
      self.assertTrue(lead.radar)
      self.assertEqual(lead.modelProb > 0.9, sure, (on, track, model_at))

  def test_only_a_car_that_was_followed(self):
    lead = Drive().run(30, 0.98, (19.2, 0.0, 3.5), {1: (12.2, 0.0, 0.0)}, v=10.0)
    self.assertFalse(lead.radar)


class TestStands(unittest.TestCase):
  """The end of a queue at 65 mph: the car stands, and the model takes it for one that drives"""
  V = 29.0

  def approach(self, share: float = 0.8, says: float = 20.0, on: bool = True, frames: int = 30, renumber: int = 99, side: float = 0.0, first: float = 125.0,
               drives: bool = False):
    """drives: the radar has the car that the model sees, too.
    share: how much of our speed the model's distance shrinks with. says: the speed it gives the car. The object stands, straight ahead"""
    drive, self.radar_since = Drive(on), None
    for i in range(frames):
      went = self.V * DT_MDL * i
      points = {2 if i >= renumber else 1: (first - went, side, 0.0)} | ({9: (first + 1.0 - share * went, 0.0, says)} if drives else {})
      lead = drive.step(0.9, (first - share * went, 0.0, says), points, v=self.V)
      if lead.radar and lead.vLead < 3.0 and self.radar_since is None:
        self.radar_since = i
    return lead

  def test_a_car_that_stands(self):
    lead = self.approach()
    self.assertTrue(lead.radar)
    self.assertAlmostEqual(lead.vLead, 0.0, places=3)
    self.assertGreater(lead.modelProb, 0.8)  # so HardBrake counts on it
    self.assertLessEqual(self.radar_since, STANDS_FRAMES + 1)
    self.assertFalse(self.approach(on=False).radar)  # radard alone keeps to the model's 45 mph

  def test_stays_through_a_new_number(self):
    self.assertTrue(self.approach(renumber=20).radar)

  def test_only_a_sign_behind_the_car(self):
    """The radar has the car itself late. Then the model says how far it is"""
    drive = Drive()
    for i in range(30):
      went = self.V * DT_MDL * i
      lead = drive.step(0.9, (112.0 - 0.8 * went, 0.0, 20.0), {1: (128.0 - went, 0.0, 0.0)}, v=self.V)
    self.assertTrue(lead.radar)
    self.assertAlmostEqual(lead.vLead, 0.0, places=3)
    self.assertAlmostEqual(lead.dRel, min(112.0 - 0.8 * went, 128.0 - went), places=1)

  def test_a_bridge_over_a_car_that_drives(self):
    for name, how in (("the model's distance hardly shrinks", {"share": 0.3}), ("the model sees it as fast as us", {"says": 27.0}),
                      ("beside the path", {"side": 2.0})):
      with self.subTest(name):
        self.approach(drives=True, **how)
        self.assertIsNone(self.radar_since)

  def test_not_before_it_is_sure(self):
    self.approach(frames=OLD_ENOUGH - 1)
    self.assertIsNone(self.radar_since)

  def test_the_model_changes_to_another_car(self):
    drive = Drive()
    for i in range(30):
      went = self.V * DT_MDL * i
      lead = drive.step(0.9, (125.0 - 0.8 * went, 0.0, 20.0) if i < 25 else (60.0, 0.0, 28.0), {1: (125.0 - went, 0.0, 0.0)}, v=self.V)
    self.assertFalse(lead.radar)


class TestAlone(unittest.TestCase):
  """In the dark: the model puts a standing car much too far away and takes it for one that drives"""
  V = 24.4

  def approach(self, prob: float = 0.6, says: float = 21.0, further: float = 1.45, on: bool = True, others: dict[int, Point] | None = None, still: float = 0.0,
               side: float = 0.0, v: float = V, frames: int = 25):
    drive, self.since = Drive(on), None
    for i in range(frames):
      gap = 100.0 - v * DT_MDL * i
      lead = drive.step(prob, (further * gap, 0.0, says), {1: (gap, side, still)} | (others or {}), v=v)
      if lead.radar and lead.radarTrackId == 1 and self.since is None:
        self.since = i
    self.gap = gap
    return lead

  def test_the_radars_place_counts(self):
    lead = self.approach()
    self.assertAlmostEqual(lead.dRel, self.gap, places=1)
    self.assertAlmostEqual(lead.vLead, 0.0, places=3)
    self.assertLessEqual(self.since, OLD_ENOUGH)
    self.assertFalse(self.approach(on=False).radar)

  def test_no_hard_braking_while_the_model_is_unsure(self):
    """HardBrake takes less than 80% only where the two agree about the distance"""
    drive = Drive()
    for i in range(25):
      gap = 100.0 - self.V * DT_MDL * i
      drive.step(0.6, (1.45 * gap, 0.0, 21.0), {1: (gap, 0.0, 0.0)}, v=self.V)
    self.assertFalse(witnessed(drive.sm)[0])

  def test_unsure_for_a_moment(self):
    drive, there = Drive(), []
    for i, prob in enumerate([0.45] * 16 + [0.3] * 4 + [0.45] * 4 + [0.2]):
      gap = 100.0 - self.V * DT_MDL * i
      there.append(drive.step(prob, (1.45 * gap, 0.0, 21.0), {1: (gap, 0.0, 0.0)}, v=self.V).radar)
    self.assertTrue(all(there[STANDS_FRAMES + 1:-1]))
    self.assertFalse(there[-1])

  def test_the_models_distance_rushes_to_it(self):
    """Then it is about that car, and HardBrake needs no 80%"""
    for name, corrects, expected in (("112 to 80 m in half a second", 45.0, True), ("as fast as we drive", 0.0, False)):
      with self.subTest(name):
        drive, rushes = Drive(), Rushes()
        for i in range(26):
          gap = 100.0 - self.V * DT_MDL * i
          drive.step(0.6, (gap + 40.0 - corrects * DT_MDL * max(i - 14, 0), 0.0, 20.0), {1: (gap, 0.0, 0.0)}, v=self.V)
          rushing = rushes.update(drive.sm)
        self.assertEqual(rushing, expected)
        self.assertEqual(witnessed(drive.sm, rushing)[0], expected)

  def test_when_it_does_not_count(self):
    for name, how in (("the radar has the car that the model sees", {"others": {9: (118.0, 0.3, 21.0)}}),
                      ("one drives beyond it, so it is a bridge", {"others": {9: (160.0, 1.0, 25.0)}}),
                      ("one leaves our lane", {"others": {9: (30.0, 2.0, 24.0)}}), ("the model isn't sure", {"prob": 0.35}), ("as fast as us", {"says": 24.6}),
                      ("far nearer than the model's car", {"further": 2.2}), ("beside the path", {"side": 2.0}), ("it moves", {"still": 2.5}),
                      ("slowly", {"v": 12.0, "says": 9.0})):
      with self.subTest(name):
        self.approach(**how)
        self.assertIsNone(self.since)

  def test_a_sign_under_a_car_that_the_model_follows(self):
    """In WhiskersSim, 63 mph: the car ahead was out of the radar's sight, 0.7 mph slower than us for the model, and ours braked fully for a sign at 55 m"""
    v = 28.1
    for name, sure_for, prob, counts in (("followed for long", 60, 0.99, False), ("and less sure of it by now, it drives away", 60, 0.45, False),
                                         ("the model has only just seen it", 0, 0.6, True)):
      with self.subTest(name):
        drive = Drive()
        for i in range(sure_for):
          drive.step(0.99, (108.0 + (-1) ** i, 0.0, 27.8), {}, v=v)
        leads = [drive.step(prob, (108.0 + (-1) ** i, 0.0, 27.8), {1: (90.0 - v * DT_MDL * i, 0.0, 0.0)}, v=v) for i in range(25)]
        self.assertEqual(any(lead.radar for lead in leads), counts)

  def test_behind_a_car_that_pulls_out(self):
    """What the model followed before says nothing about the car that stood in front of it"""
    drive = Drive()
    for _ in range(60):
      drive.step(0.99, (40.0, 0.0, self.V), {9: (40.0, 0.0, self.V)}, v=self.V)
    for i in range(25):
      gap = 100.0 - self.V * DT_MDL * i
      lead = drive.step(0.6, (1.45 * gap, 0.0, 21.0), {1: (gap, 0.0, 0.0)}, v=self.V)
    self.assertTrue(lead.radar)
    self.assertAlmostEqual(lead.vLead, 0.0, places=3)

  def test_a_car_pulls_out_and_the_model_stays_sure(self):
    """It has followed that car for long and goes on being as sure for a moment, but what stands there now is the car behind it (simulated cut-outs, 65 mph).
    What the car ahead has driven past is a sign, though, also just before it does"""
    for name, side_after, model_at, stands_at, counts in (("it leaves our lane and the radar's sight", 3.6, 68.0, 75.0, True),
                                                          ("it drives out of sight, still ahead", None, 60.0, 50.0, False),
                                                          ("the same, just before the sign", None, 60.0, 64.0, False),
                                                          ("it only sways", 1.4, 60.0, 50.0, False)):
      with self.subTest(name):
        drive = Drive()
        for _ in range(60):
          drive.step(0.99, (60.0, 0.0, 23.5), {9: (60.0, 0.0, 23.5)}, v=self.V)
        for i in range(20):
          drive.step(0.99, (60.0, 0.0, 23.5), {} if side_after is None else {9: (60.0, side_after * (i + 1) / 20, 23.5)}, v=self.V)
        since = None
        for i in range(30):
          points = {1: (stands_at - self.V * DT_MDL * i, 0.0, 0.0)} | ({9: (60.0, side_after, 23.5)} if side_after == 1.4 else {})
          lead = drive.step(0.95, (model_at + (-1) ** i, 0.0, 23.0), points, v=self.V)
          if lead.radar and lead.radarTrackId == 1 and since is None:
            since = i
        if counts:
          self.assertIsNotNone(since)
          self.assertLessEqual(since, OLD_ENOUGH)
        else:
          self.assertIsNone(since)

  def test_the_radar_renumbers_the_car_that_pulls_out(self):
    """Half way out of our lane it gets a new number (simulated cut-out, 65 mph, 90 m). It is still the car that was ahead"""
    drive, since = Drive(), None
    for _ in range(60):
      drive.step(0.99, (60.0, 0.0, 23.5), {9: (60.0, 0.0, 23.5)}, v=self.V)
    for i in range(20):
      side = 3.6 * (i + 1) / 20
      drive.step(0.9, (60.0 + 1.2 * (i + 1), 0.0, 23.5), {9 if side < 2.0 else 10: (60.0, side, 23.5)}, v=self.V)
    for i in range(20):
      lead = drive.step(0.95, (84.0 + (-1) ** i, 0.0, 23.0), {1: (72.0 - self.V * DT_MDL * i, 0.0, 0.0), 10: (60.0, 3.6, 23.5)}, v=self.V)
      if lead.radar and lead.radarTrackId == 1 and since is None:
        since = i
    self.assertIsNotNone(since)
    self.assertLessEqual(since, OLD_ENOUGH)

  def test_the_model_slides_over_to_the_car_behind(self):
    """The same where the radar doesn't see the car leave: the model's distance grows faster than that car drives, up to the one that stands"""
    drive, since = Drive(), None
    for _ in range(60):
      drive.step(0.99, (60.0, 0.0, 23.5), {9: (60.0, 0.0, 23.5)}, v=self.V)
    for i in range(28):
      gap = 110.0 - self.V * DT_MDL * i
      lead = drive.step(0.95, (min(60.0 + 1.5 * i, 84.0), 0.0, 23.0), {1: (gap, 0.0, 0.0)}, v=self.V)
      if lead.radar and lead.radarTrackId == 1 and since is None:
        since = gap
    self.assertIsNotNone(since)
    self.assertGreater(since, 84.0)

  def test_a_car_that_left_is_forgotten_in_time(self):
    """After LEFT_FRAMES the model may follow the next one, and a sign under that one doesn't count again"""
    drive = Drive()
    for i in range(60):
      drive.step(0.99, (60.0, 0.0, 23.5), {9: (60.0, 3.6 * max(i - 40, 0) / 20, 23.5)}, v=self.V)
    for i in range(LEFT_FRAMES + KNOWN_FRAMES + STANDS_FRAMES + 5):
      drive.step(0.99, (75.0 + (-1) ** i, 0.0, 23.5), {}, v=self.V)
    leads = [drive.step(0.99, (75.0 + (-1) ** i, 0.0, 23.5), {1: (70.0 - self.V * DT_MDL * i, 0.0, 0.0)}, v=self.V) for i in range(25)]
    self.assertFalse(any(lead.radar for lead in leads))


class TestHardBrake(unittest.TestCase):
  CP = sonata(strong=True)

  def ask(self, prob: float, model: Point, points: dict[int, Point], on: bool = True, warning: bool = False):
    drive, law = Drive(on), HardBrake(self.CP, -6.0)
    for _ in range(30):
      drive.step(prob, model, points)
      if warning:
        state = messaging.new_message("carState")
        state.carState.vEgo, state.carState.stockFcw = V, True
        drive.sm.receive(carState=state.carState)
      out = law.update(V, 0.0, drive.sm["radarState"], witnessed(drive.sm) if on else None)
    return out

  def test_less_certainty_is_enough_with_a_witness(self):
    near: Point = (38.0, 0.0, 0.0)
    self.assertIsNone(self.ask(0.6, near, {1: near}, on=False))
    self.assertLess(self.ask(0.6, near, {1: near}), ACCEL_MIN)
    self.assertLess(self.ask(0.9, near, {}), ACCEL_MIN)  # as before
    self.assertIsNone(self.ask(0.6, near, {}), "no witness")
    self.assertIsNone(self.ask(0.6, near, {1: (38.0, 0.0, 9.0)}), "one that says something else")
    self.assertLess(self.ask(0.6, (38.0, 0.0, 4.0), {1: near}), ACCEL_MIN)
    self.assertIsNone(self.ask(0.6, (38.0, 0.0, 7.0), {1: near}), "enough for ordinary braking, not for this")
    self.assertIsNone(self.ask(0.45, near, {1: near}), "too little of a hint")
    self.assertLess(self.ask(0.6, near, {}, warning=True), ACCEL_MIN)  # the factory's own warning is one too
    self.assertIsNone(self.ask(0.0, near, {1: near}, warning=True))

  def test_goes_on_for_the_same_object(self):
    """Up close the model gets unsure of the car and puts it further away. Braking that has begun goes on for the object that called for it, no other"""
    unsure: Point = (38.0, 0.0, 0.0)
    near: Point = (30.0, 0.0, 0.0)
    for on, prob, goes_on in ((True, 0.6, True), (False, 0.6, False), (True, 0.4, False)):
      drive, law = Drive(on), HardBrake(self.CP, -6.0)

      def ask(prob: float, model: Point, points: dict[int, Point], frames: int, drive=drive, law=law, on=on):
        for _ in range(frames):
          drive.step(prob, model, points)
          out = law.update(V, 0.0, drive.sm["radarState"], witnessed(drive.sm) if on else None)
        return out

      self.assertLess(ask(0.98, near, {1: near}, 30), ACCEL_MIN)
      self.assertEqual(ask(prob, unsure, {1: near}, 30) is not None, goes_on, (on, prob))
      # another object, or the same one after a while without it, is new braking, and that needs the model again
      self.assertIsNone(ask(prob, unsure, {2: (25.0, 0.0, 0.0)}, 30), (on, prob))
      self.assertIsNone(ask(prob, unsure, {1: near}, 30), (on, prob))

  def test_goes_on_through_a_gap(self):
    """One frame in which the radar missed the car, renumbered it, or the camera was unsure ended the braking 5 m behind the car"""
    unsure: Point = (38.0, 0.0, 0.0)
    near: Point = (30.0, 0.0, 0.0)
    cases = (({}, 0.6, 3, True), ({}, 0.6, 12, False), ({2: near}, 0.6, 12, True), ({1: near}, 0.3, 3, True), ({1: near}, 0.3, 12, False),
             ({2: (36.0, 0.0, 0.0)}, 0.6, 3, True))
    for gap, prob, frames, goes_on in cases:
      drive, law, out = Drive(), HardBrake(self.CP, -6.0), []
      after = {2: near} if gap == {2: near} else {1: near}
      for p, model, points in [(0.98, near, {1: near})] * 30 + [(prob, unsure, gap)] * frames + [(0.6, unsure, after)] * 20:
        drive.step(p, model, points)
        out.append(law.update(V, 0.0, drive.sm["radarState"], witnessed(drive.sm)) is not None)
      self.assertTrue(out[29])
      self.assertEqual(all(out[29:]), goes_on, (gap, prob, frames, out[29:]))

  def test_frames(self):
    """The setting takes away none of HardBrake's own checks"""
    law, drive = HardBrake(self.CP, -6.0), Drive()
    drive.run(20, 0.6, (38.0, 0.0, 0.0), {1: (38.0, 0.0, 0.0)})
    out = [law.update(V, 0.0, drive.sm["radarState"], (True, True)) is not None for _ in range(CONFIRM_FRAMES)]
    self.assertEqual(out, [False] * (CONFIRM_FRAMES - 1) + [True])


def _drive(job: tuple):
  gap, mph, strong, ramp, witness = job
  s = Scenario("stopped car", mph * MPH, gap, [(0.0, 0.0)], detect=gap, radar_detect=gap, duration=15.0)
  return simulate(s, sonata(strong), points=True, camera=Camera(closing=0.85, braking=0.40, ramp=ramp), witness=witness)


class TestSimulation(unittest.TestCase):
  def test_stopped_car_at_65_m(self):
    """45 mph, a stopped car comes into view 65 m ahead, and the camera needs a while to become sure of it. With the setting it is never worse"""
    jobs = [(65.0, 45, strong, ramp, witness) for strong in (False, True) for ramp in (0.0, 1.0, 2.0, 3.5) for witness in (False, True)]
    with ProcessPoolExecutor(4) as pool:
      results = dict(zip(jobs, pool.map(_drive, jobs), strict=True))
    better = Counter()
    for (gap, mph, strong, ramp, witness), r in results.items():
      print(f"{mph} mph, {gap:.0f} m, {'stronger' if strong else 'usual'}, certain after {ramp} s, witness {witness}: impact {r.impact_mph:.1f} mph")
      if witness:
        before = results[gap, mph, strong, ramp, False].impact_mph
        self.assertLessEqual(r.impact_mph, before + 0.1)
        better[strong] += r.impact_mph < before - 1.0
    self.assertGreaterEqual(min(better[False], better[True]), 2, better)


class TestWitnessCheck(unittest.TestCase):
  """The tool that says what the setting would have done on a recorded drive"""

  def check(self, prob, points: bool) -> witness_check.Report:
    """A made-up minute: a standing car, which the model becomes sure of at 40 m"""
    listed, wheels = FactoryCameraList(), CANPacker("hyundai_can_generated")
    msgs, gap = [], 150.0
    for frame in range(1, 1400):
      now, gap = frame * DT_CTRL, max(gap - 12.0 * DT_CTRL, 5.0)
      v = 12.0 if gap > 5.0 else 0.0
      can = [wheels.make_can_msg("WHL_SPD11", 0, {f"WHL_SPD_{w}": v * 3.6 for w in ("FL", "FR", "RL", "RR")})]
      can += [] if points else listed.send(frame, gap, 0.0)
      new = [messaging.log_from_bytes(can_list_to_can_capnp(can)).as_builder()]
      if frame % 5 == 0:
        state, radar = messaging.new_message("carState"), messaging.new_message("radarTracks")
        state.carState.vEgo, state.carState.brakePressed = v, gap < 30.0
        if points:
          radar.radarTracks.points = [car.RadarData.RadarPoint(trackId=1, dRel=gap, yRel=0.0, vRel=-v)]
        new += [state, radar, model_message(prob(gap), (gap, 0.0, 0.0), v)]
      for msg in new:
        msg.logMonoTime = round(now * 1e9)
      msgs += new
    with tempfile.TemporaryDirectory() as d:
      path = str(Path(d) / "rlog.zst")
      save_log(path, [msg.as_reader() for msg in msgs])
      return witness_check.check(path)

  def test_confirmed_earlier(self):
    report = self.check(lambda gap: 0.95 if gap < 40.0 else 0.35 if gap < 70.0 else 0.0, points=True)
    confirmed = [x for x in report.moments if x.kind == "confirm"]
    self.assertEqual(len(confirmed), 1)
    self.assertAlmostEqual(confirmed[0].distance, 68.0, delta=3.0)
    self.assertAlmostEqual(confirmed[0].sure_after, 2.3, delta=0.3)
    self.assertTrue(confirmed[0].driver_braked)
    self.assertIn("radar's objects", report.source)
    self.assertIn("confirm", witness_check.text(report))
    self.assertIn("confirm  1 times", witness_check.totals([report]))

  def test_nothing_to_confirm(self):
    for points in (False, True):
      self.assertEqual(self.check(lambda gap: 0.0, points).moments, [])
    self.assertIn("own camera", self.check(lambda gap: 0.95, points=False).source)


class TestOff(unittest.TestCase):
  def test_off_is_upstream(self):
    """Off by default, and then not even asked"""
    with mock.patch.object(second_witness.SecondWitness, "choose", side_effect=AssertionError):
      self.assertIsNone(RadarD().second_witness)
      Drive(False).run(5, 0.9, (50.0, 0.0, 10.0), {1: (20.0, 0.0, 10.0)})
    self.assertGreater(FRAMES * DT_MDL, 0.15)


if __name__ == "__main__":
  unittest.main()
