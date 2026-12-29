"""Stop signs that the car learns (known_stops.py), on the made-up towns of test_mapinfo.py."""
import unittest

from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation.known_stops import KnownStops
from openpilot.whiskers.tests.test_mapinfo import MapTestCase, TestExpected


class TestKnownStops(MapTestCase):
  def setUp(self):
    super().setUp()
    self.town = TestExpected.junction(across=True)
    self.file = self.folder / "whiskers" / "known.json"

  def pass_by(self, known: KnownStops, slowest: float, lead: float | None = None, line: float = 392.0, bearing: float = 0.0, mapinfo=None):
    """North over the crossing at 400 m, once a second, as slow as this at the line. Returns what was told 100 m before it."""
    car, told, north = mapinfo or self.car(self.town), None, 200.0
    while north < 560.0:
      ahead = car.drive(0.0, north if bearing == 0.0 else 800.0 - north, bearing=bearing)
      stops = known.tell(ahead.stops, ahead.line)
      if told is None and north >= 292.0:
        told = next((s for s in stops if s.kind == md.STOP), None)
      at_line = abs(north - line) < 5.0
      known.drive(slowest if at_line else 9.0, lead)
      north += 8.0
    return told

  def test_after_two_stops_it_is_one(self):
    known = KnownStops(self.file)
    first, second, third = (self.pass_by(known, 0.0) for _ in range(3))
    assert first.basis == md.GUESSED and not first.faces_us
    assert second.basis == md.LEARNED and not second.faces_us and second.road_ends, "once: slow down for it"
    assert third.basis == md.LEARNED and third.faces_us
    assert len(known.places) == 1 and known.places[0].stops == 3
    again = KnownStops(self.file)
    assert self.pass_by(again, 9.0).faces_us, "it is in the file"
    assert not self.pass_by(KnownStops(None), 0.0).faces_us

  def test_driven_through_it_is_forgotten(self):
    known = KnownStops(self.file)
    for slowest in (0.0, 0.0, 9.0, 9.0, 9.0):
      self.pass_by(known, slowest)
    told = self.pass_by(known, 9.0)
    assert told.basis == md.GUESSED and not told.faces_us

  def test_what_says_nothing(self):
    known = KnownStops(None)
    self.pass_by(known, 0.0, lead=6.0)
    self.pass_by(known, 2.0)
    self.pass_by(known, 0.0, line=300.0)
    assert not known.places, "behind a car, rolling, and somewhere on the way"

  def test_the_other_way_is_another_sign(self):
    known = KnownStops(None)
    for _ in range(2):
      self.pass_by(known, 0.0)
    assert self.pass_by(known, 9.0).faces_us
    assert not self.pass_by(known, 9.0, bearing=180.0).faces_us

  def test_a_damaged_file(self):
    self.file.parent.mkdir(parents=True)
    self.file.write_text("{")
    assert KnownStops(self.file).places == []


if __name__ == "__main__":
  unittest.main()
