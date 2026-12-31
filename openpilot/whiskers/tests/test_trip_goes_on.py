from unittest.mock import patch

from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation.unfinished_trip import GOES_ON
from openpilot.whiskers import notices, trip_goes_on


class TestTripGoesOn(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.source = trip_goes_on.TripGoesOn()

  def seconds_shown(self, seconds: float, covered: bool = False) -> float:
    """For how long it wants to be on the screen, when it is there or something else covers it"""
    shown, frames = "", 0
    for i in range(round(seconds / DT_CTRL)):
      if i % 10 == 0:
        self.source.read_settings(self.params)
      alert = self.source.update(None, None, False, shown, False)
      frames += alert is not None
      shown = "startup/permanent" if covered else alert.alert_type if alert is not None else ""
    return frames * DT_CTRL

  def test_only_when_a_trip_goes_on(self):
    assert self.seconds_shown(5) == 0

  def test_once_and_not_behind_something_else(self):
    self.params.put_bool(GOES_ON, True, block=True)
    self.seconds_shown(20, covered=True)
    self.assertAlmostEqual(self.seconds_shown(30), trip_goes_on.SHOW_SECONDS, delta=0.1)
    assert self.seconds_shown(30) == 0

  def test_gone_when_the_route_is(self):
    self.params.put_bool(GOES_ON, True, block=True)
    assert self.seconds_shown(2) > 1.9
    self.params.remove(GOES_ON)
    assert self.seconds_shown(5) < 0.2

  def test_how_to_end_it(self):
    self.params.put_bool(GOES_ON, True, block=True)
    for on, text in ((True, "Hold Cancel for 5 seconds to end it"), (False, "End Route in Settings ends it")):
      with patch.object(trip_goes_on.features, "on", lambda params, name, on=on: on):
        self.source.read_settings(self.params)
      assert self.source.update(None, None, False, "", False).alert_text_2 == text

  def test_it_is_one_of_the_notices(self):
    assert ("WhiskersContinueTrip", trip_goes_on.TripGoesOn) in notices.SOURCES
