"""The tools that read the radar's object reports out of the car's raw messages, while WhiskersPilot ignores them."""
import tempfile
import unittest
from pathlib import Path

import openpilot.cereal.messaging as messaging
from opendbc.can import CANPacker
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.tools.lib.logreader import save_log
from openpilot.tools.whiskers import radar_check, reports_check, witness_check
from openpilot.tools.whiskers.radar_objects import RadarObjects
from openpilot.tools.whiskers.reports_check import Moment, Report, verdict
from openpilot.tools.whiskers.sonata_car import Radar

DT = 0.01


def can_message(can, now: float):
  msg = messaging.log_from_bytes(can_list_to_can_capnp(can)).as_builder()
  msg.logMonoTime = round(now * 1e9)
  return msg


def model_message(d: float, v: float, prob: float, v_ego: float):
  msg = messaging.new_message("modelV2", valid=True)
  msg.modelV2.velocity.x = [v_ego]
  for lead in msg.modelV2.init("leadsV3", 3):
    lead.prob = prob
    lead.x, lead.y, lead.v, lead.a = [d + RADAR_TO_CAMERA], [0.0], [v], [0.0]
    lead.xStd, lead.yStd, lead.vStd = [3.0], [0.5], [2.0]
  return msg


class RecordedDrive(unittest.TestCase):
  """As WhiskersPilot records it with the setting on: radarTracks is there and empty, and the reports are on bus 1"""

  def record(self, seconds: float, ego, lead, prob, cruise_radar: bool = True, reports: bool = True, off: float = 0.0, fast: float = 0.0,
             brakes=lambda t: False, camera=None) -> str:
    """ego(t): speed. lead(t): (distance, speed). prob: of the distance, how sure the camera is. off, fast: how wrong the reported distance and speed are.
    camera(t): distance and speed of the car that it sees, if that isn't what the radar has"""
    reporting, cruise, wheels = Radar("stock", True, reports), Radar("stock", True, False), CANPacker("hyundai_can_generated")
    msgs = []
    for frame in range(1, round(seconds / DT)):
      now = frame * DT
      v, (d, v_lead) = ego(now), lead(now)
      can = [wheels.make_can_msg("WHL_SPD11", 0, {f"WHL_SPD_{w}": v * 3.6 for w in ("FL", "FR", "RL", "RR")})]
      can += [m for m in reporting.send(now, frame, v, d + off, v_lead + fast) if m[2] == 1]
      can += cruise.send(now, frame, v, d, v_lead) if cruise_radar else []
      msgs.append(can_message(can, now))
      if frame % 5 == 0:
        state, tracks = messaging.new_message("carState", valid=True), messaging.new_message("radarTracks", valid=True)
        state.carState.vEgo, state.carState.brakePressed = v, brakes(now)
        seen = (d * 1.04, v_lead + 0.8) if camera is None else camera(now)
        new = [state, tracks, model_message(*seen, prob(d), v)]
        for msg in new:
          msg.logMonoTime = round(now * 1e9)
        msgs += new
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    path = str(Path(folder.name) / "rlog.zst")
    save_log(path, [msg.as_reader() for msg in msgs])
    return path


class TestRadarObjects(unittest.TestCase):
  def test_reads_what_the_radar_sends(self):
    objects, radar = RadarObjects(), Radar("stock", True, True)
    for frame in range(0, 20, 5):
      objects.update(can_message(radar.send(0.0, frame, 20.0, 50.0, 12.0), 1.0 + frame * DT).as_reader())
    self.assertEqual(objects.sets, 4)
    points = objects.current(1.2).points
    self.assertEqual(len(points), 1)
    self.assertAlmostEqual(points[0].dRel, 50.0, delta=0.05)
    self.assertAlmostEqual(points[0].vRel, -8.0, delta=0.01)
    self.assertTrue(objects.there(1.2))
    self.assertFalse(objects.there(2.0) or len(objects.current(2.0).points), "the radar went off")


class TestReportsCheck(RecordedDrive):
  def behind(self, **kw) -> Report:
    """A car ahead that slows down gently"""
    return reports_check.check(self.record(18.0, lambda t: 20.0, lambda t: (60.0 - 0.1 * t * t, 20.0 - 0.2 * t), lambda d: 0.95, **kw))

  def test_good_reports(self):
    report = self.behind()
    self.assertAlmostEqual(report.driven, 18.0, delta=0.5)
    self.assertGreater(report.used, 0.9 * report.cars)
    distance, speed = reports_check.within(report.rows)
    self.assertGreater(distance, 0.95)
    self.assertGreater(speed, 0.95)
    result, why = verdict([report])
    self.assertEqual(result, "not enough")
    self.assertEqual(len(why), 2, why)
    text = reports_check.text([report])
    self.assertIn("the camera alone at the same moments", text)
    self.assertIn("NOT ENOUGH", text)

  def test_wrong_distance(self):
    result, why = verdict([self.behind(off=4.0)])
    self.assertEqual(result, "not good")
    self.assertIn("the distance is right only", why[0])

  def test_with_whiskerspilots_gas_and_brake(self):
    """The cruise radar is silent then, and the reports go on: it still counts for what they would brake for"""
    report = self.behind(cruise_radar=False)
    self.assertEqual((report.cars, report.rows), (0, []))
    self.assertGreater(report.driven, 17.0)
    # by themselves they still tell something
    self.assertGreater(len(report.itself), 300)
    self.assertGreater(reports_check.fits(report.itself), 0.95)
    self.assertGreater(len(report.beside), 300)
    text = reports_check.text([report])
    self.assertIn("can't be compared", text)
    self.assertIn("the reported speed fits how the distance changes", text)
    self.assertEqual(verdict([report] * 4)[0], "not enough")

  def test_wrong_speed(self):
    """Also found without the cruise radar"""
    report = self.behind(cruise_radar=False, fast=1.5)
    result, why = verdict([report] * 4)
    self.assertEqual(result, "not good")
    self.assertIn("fits how the distance changes only 0%", why[0])

  def test_no_reports(self):
    report = self.behind(reports=False)
    self.assertEqual(report.driven, 0.0)
    self.assertIn("no objects", verdict([report])[1][0])

  def test_walking_pace(self):
    """Below 4 m/s upstream brakes for an object of the radar that the camera doesn't see at all. WhiskersCrawlSeen takes that away"""
    path = self.record(12.0, lambda t: 3.0, lambda t: (max(25.0 - 3.0 * t, 1.0), 0.0), lambda d: 0.0, cruise_radar=False)
    self.assertEqual(reports_check.check(path).moments, [])

  def test_braking_for_nothing(self):
    """The camera is sure of a car that drives on, and the only object near it stands"""
    def drive(**kw) -> Report:
      return reports_check.check(self.record(14.0, lambda t: 8.0, lambda t: (14.0 - 8.0 * (t - 7.0), 0.0) if 7.0 < t < 7.5 else (90.0, 8.0), lambda d: 0.95,
                                             cruise_radar=False, camera=lambda t: (15.0, 8.0), **kw))
    report = drive()
    self.assertEqual([x.why for x in report.moments], [""])
    result, why = verdict([report])
    self.assertEqual(result, "not good")
    self.assertIn("1 times it would have braked for nothing", why[0])
    self.assertIn("FOR NOTHING", reports_check.text([report]))

    report = drive(brakes=lambda t: t > 7.3)  # the driver did too
    self.assertEqual([x.why for x in report.moments], ["the driver braked"])

  def test_verdict(self):
    enough = Report("a", driven=2.5 * 3600, cars=8000, used=8000, rows=[(50.0, -1.0, 50.5, -1.2, 0.9)] * 8000)
    self.assertEqual(verdict([enough]), ("good", []))
    enough.moments = [Moment(1.0, 20.0, 30.0, 0.0, 2.0, why="the driver braked")]
    self.assertEqual(verdict([enough])[0], "good")
    enough.moments += [Moment(9.0, 20.0, 30.0, 0.0, 2.0)]
    self.assertEqual(verdict([enough])[0], "not good")


class TestOtherTools(RecordedDrive):
  def approach(self, reports: bool = True) -> str:
    """A standing car that the camera is unsure of until 40 m"""
    return self.record(14.0, lambda t: 12.0 if t < 12.0 else 0.0, lambda t: (max(150.0 - 12.0 * t, 6.0), 0.0),
                       lambda d: 0.95 if d < 40.0 else 0.35 if d < 70.0 else 0.0, cruise_radar=False, reports=reports)

  def test_witness_check(self):
    report = witness_check.check(self.approach())
    self.assertIn("which WhiskersPilot ignored", report.source)
    self.assertEqual(sum(x.kind == "confirm" for x in report.moments), 1)

  def test_radar_check(self):
    report = radar_check.check(self.approach())
    self.assertGreater(report.point_frames, 200)
    self.assertEqual((report.objects, report.stopped), (1, 1))
    self.assertEqual(radar_check.check(self.approach(reports=False)).point_frames, 0)


if __name__ == "__main__":
  unittest.main()
