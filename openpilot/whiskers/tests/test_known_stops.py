"""Stop signs that the car learns (known_stops.py), on the made-up towns of test_mapinfo.py."""
import unittest

from openpilot.cereal import messaging
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation.known_stops import KnownStops
from openpilot.whiskers.seen_lights import SeenLights
from openpilot.whiskers.tests.test_mapinfo import MapTestCase, TestExpected


class TestKnownStops(MapTestCase):
  def setUp(self):
    super().setUp()
    self.town = TestExpected.junction(across=True)
    self.file = self.folder / "whiskers" / "known.json"

  def pass_by(self, known: KnownStops, slowest: float, lead: float | None = None, line: float = 392.0, bearing: float = 0.0, mapinfo=None,
              seen: tuple = (), camera: bool = True):
    """North over the crossing at 400 m, once a second, as slow as this at the line. Returns what was told 100 m before it.
    seen: things at the line that the camera sees from 90 m on"""
    car, told, north, lights = mapinfo or self.car(self.town), None, 200.0, SeenLights()
    while north < 560.0:
      ahead = car.drive(0.0, north if bearing == 0.0 else 800.0 - north, bearing=bearing)
      left, msg = line - north, messaging.new_message('whiskersRoadSigns')
      msg.whiskersRoadSigns.looking = camera
      msg.whiskersRoadSigns.stops = [{"distance": left, "camera": True, "strong": True} | s for s in seen if -5 < left < 90]
      lights.read(msg.as_reader().whiskersRoadSigns)
      stops = known.tell(ahead.stops, ahead.line, lights)
      lights.drive(8.0)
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
    assert second.basis == md.LEARNED and not second.faces_us and not second.road_ends, "once: approach.py slows down for it"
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

  RED = {"kind": "signal", "lamp": "red", "action": "stop"}
  GREEN = {"kind": "signal", "lamp": "green"}

  def test_a_light_is_not_learned(self):
    known = KnownStops(self.file)
    for lamp in (self.RED, self.GREEN, self.RED):
      self.pass_by(known, 0.0, seen=(lamp,))
    assert not known.places and not self.pass_by(known, 0.0).faces_us

  def test_a_light_that_was_learned_is_forgotten(self):
    for lamp, slowest, lead in ((self.GREEN, 9.0, None), (self.RED, 0.0, None), (self.RED, 0.0, 6.0), (self.GREEN, 2.0, None)):
      known = KnownStops(self.file)
      for _ in range(3):
        self.pass_by(known, 0.0)
      assert self.pass_by(known, slowest, lead, seen=(lamp,)).faces_us, "until it is passed, approach.py goes by the lamp"
      assert not known.places and not KnownStops(self.file).places, (lamp, slowest, lead)
      assert not self.pass_by(KnownStops(self.file), 9.0).faces_us

  def test_what_is_no_light(self):
    """Real signs are learned as before: with lights nearby that nobody can read, with the sign in sight, and without the camera"""
    sign = {"kind": "stopSign", "action": "stop"}
    for seen, camera in (((self.RED | {"action": "nothing"},), True), ((self.GREEN | {"strong": False},), True), ((self.GREEN | {"lamp": "yellow"},), True),
                         ((self.GREEN, sign), True), ((self.GREEN,), False), ((self.GREEN | {"camera": False},), True)):
      known = KnownStops(None)
      for _ in range(2):
        self.pass_by(known, 0.0, seen=seen, camera=camera)
      assert self.pass_by(known, 9.0, seen=seen, camera=camera).faces_us and known.places[0].stops == 2, (seen, camera)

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
