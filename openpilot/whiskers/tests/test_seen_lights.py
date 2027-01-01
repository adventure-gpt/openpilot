"""Traffic lights that the road camera sees, at places that were only learned (seen_lights.py), with real messages."""
import unittest

from openpilot.cereal import messaging
from openpilot.whiskers.seen_lights import KEPT, RED_AND_GREEN, SeenLights

RED = {"id": 1, "kind": "signal", "distance": 60.0, "camera": True, "strong": True, "lamp": "red", "action": "stop"}
GREEN = RED | {"lamp": "green", "action": "nothing"}
DARK = GREEN | {"lamp": "other"}
OTHER_LANE = GREEN | {"distance": 80.0}  # with the same number, as signsd does it


def told(*looks: tuple[dict, ...], looking: bool = True) -> SeenLights:
  """After these messages of a car that stands still"""
  lights = SeenLights()
  for stops in looks:
    message = messaging.new_message('whiskersRoadSigns')
    message.whiskersRoadSigns.looking, message.whiskersRoadSigns.stops = looking, list(stops)
    lights.read(message.as_reader().whiskersRoadSigns)
  return lights


class TestSeenLights(unittest.TestCase):
  def test_what_is_a_light(self):
    assert told((GREEN,)).light(50.0) and told((GREEN,)).go(50.0)
    assert told((RED,)).light(50.0) and not told((RED,)).go(50.0)
    for nothing in (DARK, GREEN | {"why": RED_AND_GREEN}, GREEN | {"lamp": "yellow"}, RED | {"action": "nothing"}, GREEN | {"strong": False},
                    GREEN | {"camera": False}, GREEN | {"distance": float("nan")}, GREEN | {"kind": "stopSign"}):
      assert not told((nothing,)).light(50.0) and not told((nothing,)).go(50.0), nothing
    assert not told((GREEN,), looking=False).light(50.0)

  def test_only_near_the_place(self):
    lights = told((GREEN,))
    assert lights.go(25.0) and lights.go(95.0) and not lights.go(15.0) and not lights.go(105.0)

  def test_a_red_one_on_the_way(self):
    """clear() is for lights on the map. A red light nearer than the green one, or that signsd isn't sure of, may be ours"""
    for red in (RED, RED | {"distance": 5.0, "action": "nothing"}, RED | {"distance": 80.0, "action": "nothing", "strong": False}):
      assert not told((GREEN, red)).clear(60.0), red
      assert not told((GREEN, red), *[(GREEN,)] * (KEPT - 1)).clear(60.0) and told((GREEN, red), *[(GREEN,)] * (KEPT + 1)).clear(60.0), red
    assert told((GREEN,)).clear(60.0) and told((GREEN, RED | {"distance": 160.0, "action": "nothing"})).clear(60.0)

  def test_a_red_light_to_stop_for(self):
    assert told((RED,)).stops(60.0) and told((RED,)).stops(27.0) and told((RED,)).stops(95.0)
    assert not told((RED,)).stops(105.0) and not told((RED | {"distance": 130.0},)).stops(60.0)
    for other in (GREEN, RED | {"action": "nothing"}, RED | {"kind": "stopSign"}, RED | {"camera": False}):
      assert not told((other,)).stops(60.0), other
    assert told((RED,), (DARK,)).stops(60.0), "one look doesn't count"
    assert not told((RED,), (GREEN,)).stops(60.0), "but green does, at once"
    assert not told((RED,), *[(DARK,)] * 2).stops(60.0)
    lights = told((RED,))
    lights.update({}, 10.0, 0.5)
    assert lights.stops(55.0)
    lights.update({}, 10.0, 0.6)
    assert not lights.stops(50.0), "nobody looks anymore"

  def test_a_stop_sign_in_sight(self):
    sign = {"id": 3, "kind": "stopSign", "distance": 48.0, "camera": True, "action": "stop"}
    assert not told((GREEN, sign)).light(50.0) and not told((GREEN, sign)).go(50.0)
    assert told((GREEN, sign | {"action": "nothing"})).go(50.0), "one for the road beside ours"

  def test_the_last_clear_color_counts(self):
    assert told((GREEN,), (DARK,)).go(50.0) and told((GREEN,), (GREEN | {"lamp": "yellow"},)).go(50.0)
    assert not told((GREEN,), (RED,)).go(50.0) and not told((GREEN,), (RED,), (DARK,)).go(50.0)
    turned = [(RED,), *[(GREEN,)] * (KEPT + 1)]
    assert not told(*turned[:-1]).go(50.0) and told(*turned).go(50.0), "two seconds after it has turned"

  def test_another_lanes_green(self):
    """As on a recorded drive: ours is red and can't be read for a second, and a green one is beside it, or in the same group"""
    both = GREEN | {"why": RED_AND_GREEN}
    for looks in (((RED, OTHER_LANE),), ((OTHER_LANE, RED),), ((RED, OTHER_LANE), (DARK, OTHER_LANE), (OTHER_LANE,), (DARK, OTHER_LANE)),
                  ((RED, OTHER_LANE), (DARK, both), (RED,), (DARK, both)), ((OTHER_LANE,), (OTHER_LANE, RED), (both,))):
      assert not told(*looks).go(50.0) and told(*looks).light(50.0), looks
    assert told((RED, OTHER_LANE), *[(OTHER_LANE,)] * (KEPT + 1)).go(50.0)

  def test_a_mistake_is_dropped_and_what_is_passed_too(self):
    assert told((GREEN,), *[()] * KEPT).go(50.0) and not told((GREEN,), *[()] * (KEPT + 1)).go(50.0)
    lights = told((GREEN,))
    lights.drive(40.0)
    assert lights.go(10.0) and not lights.go(70.0), "the camera is off now: it still counts"
    lights.drive(30.0)
    assert not lights.go(0.0)


if __name__ == "__main__":
  unittest.main()
