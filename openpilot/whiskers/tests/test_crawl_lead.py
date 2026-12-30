"""Below 9 mph, only cars that the camera saw (setting WhiskersCrawlSeen), through the real radard."""
import unittest

from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.radard import V_EGO_STATIONARY, RadarD
from openpilot.whiskers.tests import test_second_witness
from openpilot.whiskers.tests.test_second_witness import Point

CRAWL = 3.0
NOBODY: Point = (100.0, 0.0, CRAWL)
assert CRAWL < V_EGO_STATIONARY


class Drive(test_second_witness.Drive):
  def __init__(self, crawl: bool = True, witness: bool = False):
    super().__init__(witness)
    self.radard = RadarD(second_witness=witness, crawl_seen=crawl)


class TestCrawlLead(unittest.TestCase):
  def test_a_thing_that_only_the_radar_sees(self):
    for crawl in (False, True):
      self.assertEqual(Drive(crawl).run(40, 0.0, NOBODY, {3: (8.0, 0.8, 0.0)}, v=CRAWL).present, not crawl)

  def test_the_car_in_front_stays(self):
    """In the last meters the camera gets unsure of it"""
    drive = Drive()
    self.assertTrue(drive.run(10, 0.95, (9.0, 0.0, 1.0), {3: (8.5, 0.0, 1.0)}, v=CRAWL).radar)
    lead = drive.run(60, 0.0, NOBODY, {3: (4.0, 0.0, 0.0), 4: (2.0, 0.9, 0.0)}, v=CRAWL)
    self.assertTrue(lead.present and lead.radar)
    self.assertAlmostEqual(lead.dRel, 4.0)

  def test_the_radar_gives_it_another_number(self):
    drive = Drive()
    drive.run(10, 0.95, (9.0, 0.0, 1.0), {3: (8.5, 0.0, 1.0)}, v=CRAWL)
    drive.run(40, 0.0, NOBODY, {3: (4.0, 0.0, 0.0)}, v=CRAWL)
    self.assertTrue(drive.run(10, 0.0, NOBODY, {9: (3.8, 0.1, 0.1)}, v=CRAWL).present)
    self.assertFalse(drive.run(1, 0.0, NOBODY, {}, v=CRAWL).present)
    self.assertFalse(drive.run(10, 0.0, NOBODY, {5: (12.0, 0.1, 0.0)}, v=CRAWL).present, "another thing, elsewhere")

  def test_the_nearer_of_two(self):
    """As upstream: the car that was seen before is nearer than the one the camera is sure of now"""
    drive = Drive()
    drive.run(10, 0.95, (9.0, 0.0, 1.0), {3: (8.5, 0.0, 1.0)}, v=CRAWL)
    self.assertAlmostEqual(drive.run(10, 0.95, (20.0, 0.0, 2.0), {3: (8.0, 0.5, 1.0), 4: (20.0, 0.0, 2.0)}, v=CRAWL).dRel, 8.0)

  def test_faster_than_that(self):
    """The same frames give the same lead, with and without: nothing changes above 9 mph"""
    steps = [(0.95, (20.0, 0.0, 10.0))] * 10 + [(0.0, (100.0, 0.0, 10.0))] * round(3.0 / DT_MDL)
    drives = [Drive(crawl) for crawl in (False, True)]
    for prob, seen in steps:
      leads = [d.step(prob, seen, {3: (20.0, 0.0, 10.0), 4: (12.0, 0.5, 0.0)}, v=10.0).to_dict() for d in drives]
      self.assertEqual(*leads)

  def test_no_reports(self):
    for v in (CRAWL, 20.0):
      for prob in (0.95, 0.0):
        leads = [Drive(crawl).run(20, prob, (15.0, 0.0, 2.0), {}, v=v).to_dict() for crawl in (False, True)]
        self.assertEqual(*leads)

  def test_with_the_second_witness(self):
    """Trust a Car Two Sensors See still confirms a car that the camera has a hint of, and still doesn't brake for the radar alone"""
    for v, prob, present in ((20.0, 0.3, True), (20.0, 0.0, False), (CRAWL, 0.3, True), (CRAWL, 0.0, False)):
      self.assertEqual(Drive(witness=True).run(20, prob, (21.0, 0.0, 1.0), {3: (20.0, 0.0, 0.0)}, v=v).present, present, (v, prob))


if __name__ == "__main__":
  unittest.main()
