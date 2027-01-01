"""What the cards on the driving screen say: the next stop or light, and the set speed that is offered"""
import openpilot.cereal.messaging as messaging
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.whiskers.overlays.set_speed_offer import words
from openpilot.selfdrive.ui.whiskers.overlays.stop_ahead import next_seen


def signs(*stops: dict):
  msg = messaging.new_message('whiskersRoadSigns', valid=True)
  msg.whiskersRoadSigns.looking = True
  msg.whiskersRoadSigns.stops = [{"kind": "signal", "distance": 50.0, "camera": True, **stop} for stop in stops]
  return msg.as_reader().whiskersRoadSigns


class TestOverlayStops(OpenpilotTestCase):
  def test_poles_are_no_lights(self):
    """0000004f: telephone poles, trees and yellow signs that only the camera took for a light"""
    assert next_seen(signs({}), 0.0, 13.0) is None
    assert next_seen(signs({}, {"kind": "stopSign", "distance": 70.0, "onMap": True, "sure": True}), 0.0, 13.0) == ("stopSign", 70.0, "other")

  def test_real_lights(self):
    for known in ({"onMap": True}, {"onMap": True, "camera": False}, {"sure": True}, {"action": "stop", "lamp": "red"}):
      seen = next_seen(signs(known), 0.0, 13.0)
      assert seen is not None and seen[:2] == ("signal", 50.0), known
    assert next_seen(signs({"onMap": True, "lamp": "green"}), 0.0, 13.0) == ("signal", 50.0, "green")

  def test_which_button(self):
    """Bryan pressed SET - for 35 with 30 set"""
    assert words(35 * 1.609344, 30 * 1.6, False) == ("RES +", "for 35")
    assert words(35 * 1.609344, 45 * 1.6, False) == ("SET -", "for 35")
    assert words(50.0, 80.0, True) == ("SET -", "for 50")
