"""Stop signs that the car learns (known_stops.py), on the made-up towns of test_mapinfo.py."""
import json
import unittest

from openpilot.cereal import messaging
from openpilot.selfdrive.navigation import map_details as md
from openpilot.selfdrive.navigation import mapinfod
from openpilot.selfdrive.navigation.known_stops import KnownStops, Place
from openpilot.whiskers.seen_lights import SeenLights
from openpilot.whiskers.tests.test_mapinfo import MapTestCase, TestExpected


HAND, OURS, PEDAL = {}, {"active": True, "enabled": True}, {"active": False, "enabled": True, "gas": True}  # the last: the driver's gas ends longActive


class Car(dict):
  """What mapinfod receives often"""
  def __init__(self, speed: float, lead: float | None = None, active: bool = False, enabled: bool = False, gas: bool = False):
    super().__init__()
    state, control, radar = (messaging.new_message(s) for s in ('carState', 'carControl', 'radarState'))
    state.carState.vEgo, state.carState.gasPressed = speed, gas
    control.carControl.longActive, control.carControl.enabled = active, enabled
    radar.radarState.leadOne.present, radar.radarState.leadOne.dRel = lead is not None, lead or 0.0
    self.update((m.which(), getattr(m.as_reader(), m.which())) for m in (state, control, radar))
    self.updated = self.valid = self.alive = dict.fromkeys(self, True)


class TestKnownStops(MapTestCase):
  def setUp(self):
    super().setUp()
    self.town = TestExpected.junction(across=True)
    self.file = self.folder / "whiskers" / "known.json"

  def pass_by(self, known: KnownStops, slowest: float, lead: float | None = None, line: float = 392.0, bearing: float = 0.0, mapinfo=None,
              seen: tuple = (), camera: bool = True, before: dict = HAND, moments: tuple = ()):
    """North over the crossing at 400 m, once a second, as slow as this at the line. Returns what was told 100 m before it.
    seen: things at the line that the camera sees from 90 m on. before: who drives up to the line. moments: (speed, who) there, instead of slowest"""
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
      for speed, who in (moments or ((slowest, before),)) if at_line else ((9.0, before),):
        mapinfod.driven(known, Car(speed, lead, **who))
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

  def learned(self, stops: int = 2, passes: int = 0) -> KnownStops:
    self.file.unlink(missing_ok=True)
    known = KnownStops(self.file)
    for slowest in [0.0] * stops + [9.0] * passes:
      self.pass_by(known, slowest)
    assert (known.places[0].stops, known.places[0].passes) == (stops, passes)
    return known

  def test_one_pass_outweighs_several_stops(self):
    for stops, passes, told in ((2, 0, True), (2, 1, False), (3, 1, False), (4, 1, True), (7, 2, False), (8, 2, True)):
      stop = self.pass_by(self.learned(stops, passes), 9.0)
      assert (stop.faces_us, stop.basis == md.LEARNED) == (told, told), (stops, passes)
    known = self.learned(2, 1)
    for _ in range(2):
      self.pass_by(known, 0.0, before=OURS)
    assert self.pass_by(known, 9.0).faces_us, "where it isn't learned, or not any more, the car's own stops count: it had another reason"

  def test_its_own_stop_confirms_nothing(self):
    known = self.learned()
    for _ in range(3):
      self.pass_by(known, 0.0, before=OURS)
    assert (known.places[0].stops, known.places[0].passes) == (2, 0)
    self.pass_by(known, 0.0, before=OURS, moments=((3.0, OURS), (1.0, HAND), (0.0, HAND)))
    assert known.places[0].stops == 3, "the driver braked, and that ended it: a person's stop"
    self.pass_by(known, 0.0)
    assert known.places[0].stops == 4

  def test_the_gas_pedal_is_a_correction(self):
    for slowest in (9.0, 3.9, 2.0, 0.8):
      known = self.learned()
      self.pass_by(known, 0.0, before=OURS, moments=((slowest, OURS), (slowest, PEDAL), (slowest + 2, PEDAL)))
      assert known.places[0].passes == 1 and not self.pass_by(known, 9.0).faces_us, slowest
      assert not KnownStops(self.file).places[0].certain

  def test_what_is_no_correction(self):
    """Pulling away after a stop, rolling through by hand, behind another car, and where nothing was learned yet"""
    for moments, lead in ((((2.0, OURS), (0.0, OURS), (0.0, PEDAL), (3.0, PEDAL)), None), (((2.0, HAND), (2.0, {"gas": True}), (4.0, {"gas": True})), None),
                          (((2.0, OURS), (2.0, PEDAL)), 8.0), (((2.0, OURS), (2.0, OURS)), None)):
      known = self.learned()
      self.pass_by(known, 0.0, lead, moments=moments)
      assert (known.places[0].stops, known.places[0].passes) == (2, 0), moments
    known = self.learned(1)
    self.pass_by(known, 0.0, moments=((2.0, OURS), (2.0, PEDAL)))
    assert (known.places[0].stops, known.places[0].passes) == (1, 0)

  def test_old_times_fade(self):
    known = KnownStops(None)
    for _ in range(3):  # years: many stops, and now and then one that looked like none
      for slowest in [0.0] * 9 + [9.0]:
        self.pass_by(known, slowest)
    assert self.pass_by(known, 0.0).faces_us and known.places[0].stops <= 10 and known.places[0].passes <= 2, known.places
    for _ in range(3):
      self.pass_by(known, 9.0)
    assert not self.pass_by(known, 9.0).faces_us, "a sign that is gone"

  def test_the_file_of_the_version_before(self):
    known = self.learned()
    place = {"latitude": known.places[0].latitude, "longitude": known.places[0].longitude, "heading": known.places[0].heading, "last": 1766990000}
    for stops, passes, told in ((10, 0, True), (10, 5, False), (2, 1, False), (1, 0, False)):
      self.file.write_text(json.dumps([place | {"stops": stops, "passes": passes}]))
      known = KnownStops(self.file)
      assert known.places == [Place(**place, stops=stops, passes=passes)] and self.pass_by(known, 0.0).faces_us == told, (stops, passes)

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
