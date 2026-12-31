"""Traffic lights that the road camera sees, at places that were only learned (seen_lights.py), with real messages."""
import unittest

from openpilot.cereal import messaging
from openpilot.whiskers.seen_lights import KEPT, RED_AND_GREEN, SeenLights

RED = {"id": 1, "kind": "signal", "distance": 60.0, "camera": True, "strong": True, "lamp": "red", "action": "stop"}
GREEN = RED | {"lamp": "green", "action": "nothing"}
DARK = GREEN | {"lamp": "other"}
OTHER_LANE = GREEN | {"distance": 80.0}  # with the same number, as signsd does it


def told_message(stops: tuple[dict, ...], looking: bool = True):
  message = messaging.new_message('whiskersRoadSigns')
  message.whiskersRoadSigns.looking, message.whiskersRoadSigns.stops = looking, list(stops)
  return message.as_reader().whiskersRoadSigns


def told(*looks: tuple[dict, ...], looking: bool = True) -> SeenLights:
  """After these messages of a car that stands still"""
  lights = SeenLights()
  for stops in looks:
    lights.read(told_message(stops, looking))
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

  def test_the_junction_behind_a_green_light(self):
    """clear() goes on until 30 m behind it, and red or a stop sign ends that"""
    lights = told((GREEN,))
    assert lights.clear(60.0) and not lights.clear(110.0)
    lights.drive(58.0)
    lights.read(told_message((GREEN | {"distance": 2.0},)))
    lights.drive(3.0)
    lights.drive(8.0)
    assert not lights.go(0.0) and lights.clear(0.0) and lights.clear(20.0) and not lights.clear(25.0)
    lights.drive(25.0)
    assert not lights.clear(0.0)
    red = told((RED,))
    red.drive(61.0)
    assert not red.clear(0.0)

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
