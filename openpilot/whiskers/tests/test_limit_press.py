"""One press for a new speed limit: the real button code of cruise.py with buttons as the car sends them (WhiskersPilot)."""
from collections import defaultdict
from types import SimpleNamespace

from opendbc.car.structs import car

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.cruise import VCruiseHelper
from openpilot.whiskers.limit_press import AHEAD_SECONDS, PARAM, SHOWN_SECONDS, LimitPress

ButtonType = car.CarState.ButtonEvent.Type
UP, DOWN = ButtonType.accelCruise, ButtonType.decelCruise
MPH = CV.MPH_TO_MS


class Messages(dict):
  """What a SubMaster has of the map"""
  def __init__(self):
    super().__init__()
    self.updated, self.valid = defaultdict(bool), defaultdict(bool)


class Drive:
  """card's loop around the set speed"""
  def __init__(self, choice: int = 2, metric: bool = False, pcm: bool = False):
    params = Params()
    params.put(PARAM, choice, block=True)
    CP = car.CarParams.new_message(pcmCruise=pcm)
    self.helper, self.metric = VCruiseHelper(CP), metric
    self.press_for_limit = self.helper.limit_press = LimitPress(params, not pcm)
    self.sm = Messages()
    self.limit, self.next, self.away = 0.0, 0.0, 0.0
    self.frame, self.was, self.v = 0, False, 45 * MPH
    self.map_sends = True

  def step(self, events=(), enabled: bool = True, gas: bool = False, standstill: bool = False) -> None:
    unit = CV.KPH_TO_MS if self.metric else MPH
    self.sm.updated['whiskersMapInfo'] = self.frame % 100 == 0 and self.map_sends
    if self.sm.updated['whiskersMapInfo']:
      self.sm.valid['whiskersMapInfo'] = True
      self.sm['whiskersMapInfo'] = SimpleNamespace(speedLimit=self.limit * unit, nextSpeedLimit=self.next * unit, nextSpeedLimitDistance=self.away)
    CS = car.CarState.new_message(vEgo=self.v, gasPressed=gas, cruiseState={"available": True, "standstill": standstill},
                                  buttonEvents=[{"type": kind, "pressed": down} for kind, down in events])
    self.press_for_limit.update(self.sm, CS.vEgo, self.helper.v_cruise_kph, enabled, self.metric)
    self.helper.update_v_cruise(CS, enabled, self.metric)
    if enabled and not self.was:
      self.helper.initialize_v_cruise(CS, 40)
    self.was = enabled
    self.frame += 1

  def go(self, seconds: float, **kwargs) -> None:
    for _ in range(round(seconds / DT_CTRL)):
      self.step(**kwargs)

  def press(self, button, seconds: float = 0.2, **kwargs) -> None:
    self.step([(button, True)], **kwargs)
    self.go(seconds, **kwargs)
    self.step([(button, False)], **kwargs)
    self.step(**kwargs)

  def set_to(self, mph: float) -> None:
    self.helper.v_cruise_kph = round(mph * (1.0 if self.metric else 1.6), 1)
    self.go(1.0)

  @property
  def speed(self) -> int:
    return round(self.helper.v_cruise_kph / (1.0 if self.metric else CV.MPH_TO_KPH))

  @property
  def offer(self) -> int:
    return round(self.press_for_limit.offer / (1.0 if self.metric else CV.MPH_TO_KPH))


class TestLimitPress(OpenpilotTestCase):
  def on_the_road(self, limit: float = 35, speed: float = 40, **kwargs) -> Drive:
    d = Drive(**kwargs)
    d.limit = limit
    d.go(3.0)
    d.set_to(speed)
    assert d.offer == 0 and d.speed == speed
    return d

  def test_one_press_up_and_down(self):
    d = self.on_the_road()
    d.limit = 50
    d.go(2.5)
    assert (d.offer, d.speed) == (55, 40), "offered, and nothing else happened"
    d.press(UP)
    assert (d.offer, d.speed) == (0, 55)
    d.press(UP)
    assert d.speed == 56, "the next press is an ordinary one"
    d.limit = 35
    d.go(2.5)
    assert d.offer == 40
    d.press(DOWN)
    assert d.speed == 40

  def test_the_limit_itself(self):
    d = self.on_the_road(choice=1, speed=35)
    d.limit = 45
    d.go(2.5)
    d.press(UP)
    assert d.speed == 45

  def test_metric(self):
    d = self.on_the_road(limit=50, speed=55, metric=True)
    d.limit = 80
    d.go(2.5)
    d.press(UP)
    assert d.speed == 85

  def test_the_other_button_is_what_it_was(self):
    d = self.on_the_road()
    d.limit = 50
    d.go(2.5)
    d.press(DOWN)
    assert (d.offer, d.speed) == (0, 39)
    d.press(UP)
    assert d.speed == 40, "the offer is over"

  def test_a_long_press_is_what_it_was(self):
    d = self.on_the_road()
    d.limit = 50
    d.go(2.5)
    d.press(UP, 0.8)
    assert (d.offer, d.speed) == (0, 45)
    d.limit = 65
    d.go(2.5)
    d.press(UP)
    d.press(DOWN, 0.8)
    assert d.speed == 65, "and it goes on from the new one in steps of 5"

  def test_a_press_that_was_on_its_way(self):
    """The button is down before the offer is there, or only just after"""
    d = self.on_the_road()
    d.limit = 50
    while not d.offer:
      d.step()
    d.press(UP)
    assert d.speed == 41

  def test_untaken(self):
    d = self.on_the_road()
    d.limit = 50
    d.go(2.5 + SHOWN_SECONDS)
    assert (d.offer, d.speed) == (0, 40)
    d.press(UP)
    assert d.speed == 41
    d.go(30.0)
    assert d.offer == 0, "once for each limit"

  def test_standing_does_not_use_it_up(self):
    d = self.on_the_road()
    d.limit, d.v = 50, 0.0
    d.go(60.0)
    assert d.offer == 55

  def test_a_little_before_the_sign(self):
    d = self.on_the_road()
    d.next, d.away = 50, (AHEAD_SECONDS + 3) * d.v
    d.go(3.0)
    assert d.offer == 0
    d.away = (AHEAD_SECONDS - 1) * d.v
    d.go(2.5)
    assert d.offer == 55

  def test_nothing_to_offer(self):
    d = self.on_the_road()
    for limit in (0, 35, 36, 5, 120):  # unknown, the old one again, what is set already, and what no road has
      d.limit = limit
      d.go(4.0)
      assert (d.offer, d.speed) == (0, 40), limit

  def test_for_a_moment(self):
    """The map takes the crossing road for the car's, in one message"""
    d = self.on_the_road()
    while d.frame % 100:
      d.step()
    d.limit = 50
    d.step()
    d.limit = 35
    for _ in range(500):
      d.step()
      assert d.offer == 0

  def test_the_map_is_gone(self):
    d = self.on_the_road()
    d.limit = 50
    d.go(2.5)
    d.map_sends = False
    d.go(4.0)
    assert d.offer == 0

  def test_after_turning_it_on(self):
    d = self.on_the_road()
    d.go(1.0, enabled=False)
    assert d.offer == 0
    d.v = 20 * MPH
    d.go(2.5)
    assert (d.speed, d.offer) == (25, 40), "from 25, that is what it starts with"
    d.press(UP)
    assert d.speed == 40

  def test_the_foot_on_the_gas(self):
    """- while the foot is on the gas takes no less than the car's speed, as before"""
    d = self.on_the_road(limit=50, speed=55)
    d.limit = 35
    d.go(2.5, gas=True)
    d.press(DOWN, gas=True)
    assert d.speed == 45

  def test_resume_from_a_stop(self):
    d = self.on_the_road()
    d.limit = 50
    d.go(2.5, standstill=True)
    d.press(UP, standstill=True)
    assert d.speed == 40, "+ sets off, as before"

  def test_off(self):
    for kwargs in ({"choice": 0}, {"pcm": True}):
      d = Drive(**kwargs)
      d.limit = 35
      d.go(3.0)
      d.limit = 50
      d.go(3.0)
      assert d.offer == 0, kwargs
