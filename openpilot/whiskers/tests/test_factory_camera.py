"""Following cars with the Sonata's own camera (setting WhiskersFactoryCameraLead): from the car's messages to radard, the simulation, and the tool that
compares it with the cruise radar. The messages themselves are tested in opendbc's car/hyundai/tests/test_camera_objects.py."""
import os
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from opendbc.can import CANPacker
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, use_camera_objects
from openpilot.cereal import messaging
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA, RadarD
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.selfdrive.test.process_replay.test_processes import segments
from openpilot.tools.lib.filereader import FileReader
from openpilot.tools.lib.logreader import save_log
from openpilot.tools.lib.openpilotci import get_url
from openpilot.tools.whiskers import lead_check
from openpilot.tools.whiskers.lead_scenarios import CAMERA_LIST, SOURCES, Messages, compare_sources, print_sources, sonata
from openpilot.tools.whiskers.sonata_car import FactoryCameraList, Radar

V = 20.0


def model(d: float, v: float, prob: float = 0.9):
  msg = messaging.new_message("modelV2", valid=True)
  msg.modelV2.velocity.x = [V]
  for lead in msg.modelV2.init("leadsV3", 3):
    lead.prob = prob
    lead.x, lead.y, lead.v, lead.a = [d + RADAR_TO_CAMERA], [0.0], [v], [0.0]
    lead.xStd, lead.yStd, lead.vStd = [3.0], [0.5], [2.0]
  return msg


def car_state(v: float = V):
  msg = messaging.new_message("carState", valid=True)
  msg.carState.vEgo = v
  return msg


class Drive:
  """The Sonata's messages through its real RadarInterface into the real radard, both at their own rates"""

  def __init__(self, on: bool = True):
    CP = sonata()
    if on:
      assert use_camera_objects(CP)
    self.RI = interfaces[CAR.HYUNDAI_SONATA].RadarInterface(CP)
    self.radard, self.sm = RadarD(CP.radarDelay), Messages()
    self.wheels, self.listed = CANPacker("hyundai_can_generated"), FactoryCameraList()
    self.frame = 0

  def run(self, seconds: float, gap: float, v_lead: float, camera, v: float = V, sends: bool = True):
    speeds = {f"WHL_SPD_{wheel}": v * 3.6 for wheel in ("FL", "FR", "RL", "RR")}
    for _ in range(round(seconds / DT_CTRL)):
      self.frame += 1
      msgs = [self.wheels.make_can_msg("WHL_SPD11", 0, speeds)] + (self.listed.send(self.frame, gap, v_lead) if sends else [])
      data = self.RI.update([(round(self.frame * DT_CTRL * 1e9), msgs)])
      if data is not None:
        self.sm.receive(modelV2=camera.modelV2, carState=car_state(v).carState)
        self.radard.update(self.sm, data)
    return self.radard.radar_state


class TestLead(unittest.TestCase):
  def test_both_cameras_agree(self):
    """The camera of the 3X takes the car ahead to be faster than it is; the car's own knows better"""
    for on in (False, True):
      state = Drive(on).run(2.0, 40.0, 14.0, model(41.0, 17.0))
      self.assertEqual((state.leadOne.present, state.leadOne.radar), (True, on))
      self.assertAlmostEqual(state.leadOne.vLead, 14.0 if on else 17.0, delta=0.2)
      self.assertAlmostEqual(state.leadOne.dRel, 40.0 if on else 41.0, delta=0.5)
      self.assertAlmostEqual(state.leadOne.yRel, 0.0, delta=0.1)

  def test_does_not_decide_alone(self):
    """Above walking pace a car that only the list has is no lead, and one at another distance doesn't replace WhiskersPilot's own"""
    self.assertFalse(Drive().run(2.0, 40.0, 14.0, model(40.0, 14.0, prob=0.1)).leadOne.present)
    lead = Drive().run(2.0, 100.0, 14.0, model(40.0, 14.0)).leadOne
    self.assertEqual((lead.present, lead.radar), (True, False))
    self.assertAlmostEqual(lead.dRel, 40.0, delta=0.1)

  def test_list_stops(self):
    """WhiskersPilot's own camera goes on alone, without an error: those would end the drive"""
    drive = Drive()
    self.assertTrue(drive.run(2.0, 40.0, 14.0, model(41.0, 17.0)).leadOne.radar)
    state = drive.run(0.5, 40.0, 14.0, model(41.0, 17.0), sends=False)
    self.assertEqual((state.leadOne.present, state.leadOne.radar), (True, False))
    self.assertFalse(any(state.radarErrors.to_dict().values()))

  def test_walking_pace(self):
    """Upstream's rule for radars holds for the list too: below 4 m/s something close in front counts even if the driving model doesn't see it"""
    self.assertTrue(Drive().run(2.0, 8.0, 0.0, model(8.0, 0.0, prob=0.1), v=2.0).leadOne.present)
    self.assertFalse(Drive(False).run(2.0, 8.0, 0.0, model(8.0, 0.0, prob=0.1), v=2.0).leadOne.present)


class TestSimulation(unittest.TestCase):
  # The list says how fast the car ahead is 0.3 s late. Behind one that brakes harder than we can, that costs a few mph: known, and in RADAR.md.
  # There it is held against a radar with exact speeds: the simulated camera model reports 40% of the braking at once, which a real one doesn't, and
  # since lead_braking.py it does better than that radar in one of them
  LATE = {"traffic ahead stops at 5 m/s^2 from 45 mph", "traffic ahead brakes at 8 m/s^2 from 65 mph"}

  def test_better_except_behind_very_hard_braking(self):
    with ProcessPoolExecutor(4) as pool:
      result = compare_sources(pool.map)
    print_sources(result)
    totals = result["totals"]
    for strong in (False, True):
      for name, ways in result["scenarios"].items():
        alone, listed = ways[False, strong], ways[CAMERA_LIST, strong]
        if name in self.LATE:
          alone = ways[True, strong]
        self.assertLessEqual(listed.impact_mph, alone.impact_mph + (5.0 if name in self.LATE else 0.5), (name, strong))
        self.assertLessEqual(listed.collided, alone.collided, (name, strong, "a collision that is avoided without the list"))
      self.assertLessEqual(totals[CAMERA_LIST, strong]["mean_impact_mph"], totals[False, strong]["mean_impact_mph"])
      stops = result["scenarios"]["traffic ahead stops at 3 m/s^2 from 45 mph"]
      self.assertFalse(stops[CAMERA_LIST, strong].collided, "the car's own camera sees the braking")
      self.assertGreater(stops[CAMERA_LIST, strong].min_gap, 4.0)
    self.assertEqual(set(SOURCES), {False, CAMERA_LIST, True})


class TestLeadCheck(unittest.TestCase):
  def test_report(self):
    """A made-up minute behind a car that brakes, with the cruise radar on"""
    radar, listed, wheels = Radar("stock", True, False), FactoryCameraList(), CANPacker("hyundai_can_generated")
    CP = messaging.new_message("carParams", valid=True)
    CP.carParams.carFingerprint = str(CAR.HYUNDAI_SONATA)
    msgs, gap, v_lead = [CP], 45.0, V
    speeds = {f"WHL_SPD_{wheel}": V * 3.6 for wheel in ("FL", "FR", "RL", "RR")}
    for frame in range(1, 1201):
      now = frame * DT_CTRL
      v_lead = V if now < 6 else max(V - 2.0 * (now - 6), 14.0) if now < 10 else V
      gap = max(gap + (v_lead - V) * DT_CTRL, 5.0)
      can = [wheels.make_can_msg("WHL_SPD11", 0, speeds), *radar.send(now, frame, V, gap, v_lead), *listed.send(frame, gap, v_lead)]
      msgs.append(messaging.log_from_bytes(can_list_to_can_capnp(can)).as_builder())
      if frame % 5 == 0:
        msgs += [car_state(), model(gap * 1.05, V - 0.6 * (V - v_lead))]
      for msg in msgs[-3 if frame % 5 == 0 else -1:]:
        msg.logMonoTime = round(now * 1e9)
    msgs[0].logMonoTime = 1
    with tempfile.TemporaryDirectory() as d:
      path = str(Path(d) / "rlog.zst")
      save_log(path, [msg.as_reader() for msg in msgs])
      report = lead_check.check(path)
    text = lead_check.text(report)
    self.assertEqual(report.car, "HYUNDAI_SONATA")
    self.assertGreater(len(report.rows), 200)
    self.assertGreater(sum(row[-1] for row in report.rows), 0.9 * len(report.rows), "the list was used")
    hard = lead_check.braking(lead_check.np.array(report.rows))
    self.assertGreater(len(hard), 10)
    self.assertLess(abs(hard[:, 7] - hard[:, 2]).mean(), abs(hard[:, 4] - hard[:, 2]).mean(), text)
    self.assertIn("of the braking", text)

  @unittest.skipUnless(os.environ.get("CI"), "downloads a drive")
  def test_public_drive(self):
    """The Sonata of upstream's process replay: everything from the recorded messages on is real"""
    route, _, number = dict(segments)["HYUNDAI"].rpartition("--")
    try:
      with FileReader(get_url(route, number, "rlog.zst")) as f:
        recorded = f.read()
    except Exception as e:
      self.skipTest(f"no download: {e}")
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "rlog.zst"
      path.write_bytes(recorded)
      report = lead_check.check(str(path))
    print(lead_check.text(report).replace(str(path), route))
    self.assertEqual(report.car, "HYUNDAI_SONATA")
    self.assertGreater(report.lists, 0)

  def test_nothing_to_compare_with(self):
    CP = messaging.new_message("carParams", valid=True)
    CP.carParams.carFingerprint = "TOYOTA_COROLLA_TSS2"
    with tempfile.TemporaryDirectory() as d:
      path = str(Path(d) / "rlog.zst")
      save_log(path, [CP.as_reader()])
      text = lead_check.text(lead_check.check(path))
    self.assertIn("nothing to compare with", text)
    self.assertIn("not a 2020 to 2023 Sonata", text)


if __name__ == "__main__":
  unittest.main()
