"""When angle steering holds the wheel before a stop, with real messages"""
from types import SimpleNamespace

from openpilot.cereal import messaging
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.last_meters import FAR, NEAR, SERVICES, LastMeters


class Messages(dict):
  def __init__(self, stopping=True, distance=4.0, seen=None, turn="", turn_at=0.0, nav_valid=True, missing=(), **lane):
    super().__init__({name: getattr(messaging.new_message(name), name) for name in SERVICES})
    plan = self['whiskersSpeedPlan']
    plan.approach.stopping, plan.approach.stopDistance = stopping, distance if stopping else 0.0
    if seen is not None:
      plan.seenStop.active, plan.seenStop.distance = True, seen
    self['navInstruction'].maneuverType, self['navInstruction'].maneuverDistance = turn, turn_at
    for name, value in lane.items():
      setattr(self['whiskersLaneChange'], name, value)
    self.alive = {name: name not in missing for name in SERVICES}
    self.valid = self.alive | {'navInstruction': nav_valid}


def car(v=3.0, **more):
  return SimpleNamespace(**({"vEgo": v, "gasPressed": False, "leftBlinker": False, "rightBlinker": False} | more))


class TestLastMeters(OpenpilotTestCase):
  def test_near_a_stop(self):
    assert LastMeters().update(Messages(), car()) == 4.0
    assert LastMeters().update(Messages(stopping=False, seen=3.0), car()) == 3.0
    assert LastMeters().update(Messages(distance=-0.5), car()) == 0.0
    for sm in (Messages(stopping=False), Messages(distance=NEAR + 0.1), Messages(missing=('whiskersSpeedPlan',))):
      assert LastMeters().update(sm, car()) is None
    assert LastMeters().update(Messages(), car(7.0)) is None and LastMeters().update(Messages(), car(gasPressed=True)) is None
    assert LastMeters(False).update(Messages(), car()) is None

  def test_a_place_that_moves_a_little(self):
    rule = LastMeters()
    assert rule.update(Messages(distance=NEAR - 0.1), car()) and rule.update(Messages(distance=NEAR + 1), car())
    assert rule.update(Messages(distance=FAR + 0.1), car()) is None and rule.update(Messages(distance=NEAR + 1), car()) is None

  def test_not_where_a_turn_is_known(self):
    assert LastMeters().update(Messages(), car(leftBlinker=True)) is None
    assert LastMeters().update(Messages(), car(rightBlinker=True)) is None
    for name in ("turnOurs", "turnWaits", "turnFinish"):
      assert LastMeters().update(Messages(**{name: True}), car()) is None
    assert LastMeters().update(Messages(turn="turn", turn_at=12.0), car()) is None
    assert LastMeters().update(Messages(turn="turn", turn_at=400.0), car()) == 4.0
    assert LastMeters().update(Messages(turn="continue", turn_at=12.0), car()) == 4.0
    assert LastMeters().update(Messages(turn="turn", turn_at=12.0, nav_valid=False), car()) == 4.0

  def test_an_error_switches_it_off(self):
    rule = LastMeters()
    assert rule.update(SimpleNamespace(alive={}, valid={}), car()) is None and not rule.on
    assert rule.update(Messages(), car()) is None
