"""The message that the car's own cruise control has the speed (whiskers/cars_cruise.py)."""
from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers import notices
from openpilot.whiskers.cars_cruise import ALERT_TYPE, SHOW_SECONDS, CarsCruise


def drive(source, seconds: float, engaged=True, covered=False) -> float:
  """Seconds that it was on the screen"""
  shown, on = "", 0
  for _ in range(round(seconds * 100)):
    alert = source.update(None, None, engaged, shown, False)
    shown = alert.alert_type if alert is not None and not covered else ""
    on += bool(shown)
  return on / 100


class TestCarsCruise(OpenpilotTestCase):
  def source(self, available: bool, ours: bool) -> CarsCruise:
    CP = car.CarParams.new_message(alphaLongitudinalAvailable=available, openpilotLongitudinalControl=ours)
    params = Params()
    params.put("CarParams", CP.to_bytes(), block=True)
    source = CarsCruise()
    source.read_settings(params)
    return source

  def test_said_once_from_the_first_time_it_steers(self):
    source = self.source(available=True, ours=False)
    assert drive(source, 600, engaged=False) == 0
    assert drive(source, 5, covered=True) == 0, "it waits for its turn"
    assert abs(drive(source, 60) - SHOW_SECONDS) < 0.1
    assert drive(source, 600) == 0, "once"
    alert = self.source(available=True, ours=False).update(None, None, True, "", False)
    assert alert.alert_type == ALERT_TYPE and "brake yourself" in alert.alert_text_2

  def test_silent_when_whiskerspilot_has_the_speed(self):
    assert drive(self.source(available=True, ours=True), 60) == 0

  def test_silent_in_a_car_that_never_gives_it(self):
    assert drive(self.source(available=False, ours=False), 60) == 0

  def test_before_the_car_is_known(self):
    source = CarsCruise()
    source.read_settings(Params())
    assert drive(source, 60) == 0

  def test_selfdrived_says_it(self):
    assert ("WhiskersFullStop", CarsCruise) in notices.SOURCES
