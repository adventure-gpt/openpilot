"""One press for a new speed limit: the real button code of cruise.py with buttons as the car sends them (WhiskersPilot)."""
from collections import defaultdict
from types import SimpleNamespace

from opendbc.car.structs import car

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.cruise import VCruiseHelper
from openpilot.whiskers.limit_press import AHEAD_SECONDS, AUTO_PARAM, OVER_PARAM, PARAM, SHOWN_SECONDS, LimitPress
from openpilot.whiskers.tests.test_brake_pause import with_option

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
  def __init__(self, choice: int = 2, metric: bool = False, pcm: bool = False, over: int | None = None, CP=None):
    params = Params()
    params.put_bool(AUTO_PARAM, over is not None, block=True)
    params.put(OVER_PARAM, over or 0, block=True)
    params.put(PARAM, choice, block=True)
    CP = CP or car.CarParams.new_message(pcmCruise=pcm)
    self.helper, self.metric = VCruiseHelper(CP), metric
    self.press_for_limit = self.helper.limit_press = LimitPress(params, not pcm)
    self.sm = Messages()
    self.limit, self.next, self.away = 0.0, 0.0, 0.0
    self.frame, self.was, self.v = 0, False, 45 * MPH
    self.map_sends = True
    self.on_route, self.road = False, "Main Street"
    self.highway, self.curves = (0.0, 0.0), []

  def step(self, events=(), enabled: bool = True, gas: bool = False, standstill: bool = False, brake: bool = False) -> None:
    unit = CV.KPH_TO_MS if self.metric else MPH
    self.sm.updated['whiskersMapInfo'] = self.frame % 100 == 0 and self.map_sends
    if self.sm.updated['whiskersMapInfo']:
      self.sm.valid['whiskersMapInfo'] = True
      self.sm['whiskersMapInfo'] = SimpleNamespace(speedLimit=self.limit * unit, nextSpeedLimit=self.next * unit, nextSpeedLimitDistance=self.away,
                                                        onRoute=self.on_route, roadName=self.road,
                                                        highwayDistance=self.highway[0], highwayLimit=self.highway[1] * unit,
                                                        curves=[SimpleNamespace(start=a, end=b, radius=r) for a, b, r in self.curves])
    CS = car.CarState.new_message(vEgo=self.v, gasPressed=gas, brakePressed=brake, cruiseState={"available": True, "standstill": standstill},
                                  buttonEvents=[{"type": kind, "pressed": down} for kind, down in events])
    new = self.press_for_limit.update(self.sm, CS.vEgo, self.helper.v_cruise_kph, self.helper.has_speed_control(enabled), self.metric)
    if new is not None:  # as card does
      self.helper.v_cruise_kph = new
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


class TestByItself(OpenpilotTestCase):
  def on_the_road(self, limit: float = 35, over: int = 5, v: float | None = None, **kwargs) -> Drive:
    d = Drive(choice=0, over=over, **kwargs)
    d.limit, d.v = limit, (limit if v is None else v) * (CV.KPH_TO_MS if d.metric else MPH)
    d.go(3.0)
    if d.offer:  # Set took the car's speed, and that stays
      d.press(UP if d.offer > d.speed else DOWN)
      d.press_for_limit.own = None  # as if it had been taken by itself
    return d

  def test_limit_plus(self):
    for over in (-5, 0, 3, 5, 15):
      d = self.on_the_road(over=over)
      assert d.speed == 35 + over, "from the start"
      d.limit = 50
      d.go(2.5)
      assert d.speed == 50 + over and d.press_for_limit.by_itself and not d.offer
      d.limit = 45
      d.go(2.5)
      assert d.speed == 45 + over
      d.go(30.0)
      assert d.speed == 45 + over and not d.press_for_limit.by_itself
    d = self.on_the_road(50, 5, metric=True)
    d.limit = 80
    d.go(2.5)
    assert d.speed == 85

  def test_what_the_driver_sets_stays(self):
    d = self.on_the_road()
    for _ in range(4):
      d.press(UP)
    d.go(60.0)
    assert d.speed == 44
    d.go(5.0, enabled=False)
    d.go(0.1)
    d.helper.v_cruise_kph = 44 * 1.6
    d.go(3.0)
    assert d.speed == 44, "also after turning it off, and on with Resume"
    d.limit = 55
    d.go(2.5)
    assert d.speed == 60, "until the limit changes"
    d.press(DOWN)
    assert d.speed == 59

  def turned_on(self, limit: float, v: float, last: float = 0.0) -> Drive:
    """With Set, or with Resume if there is a last set speed"""
    d = Drive(choice=0, over=5)
    d.limit, d.v = limit, v * MPH
    d.go(3.0, enabled=False)
    d.press_for_limit.last_on = round(last * 1.6, 1)
    d.go(0.1)
    d.helper.v_cruise_kph = round((last or v) * 1.6, 1)
    return d

  def test_turned_on_with_set_above_the_limit(self):
    d = self.turned_on(30, 42)
    d.go(3.0)
    self.assertEqual((d.speed, d.offer), (42, 35))
    d.go(30.0)
    self.assertEqual((d.speed, d.offer), (42, 0))
    d.limit = 25
    d.go(3.0)
    self.assertEqual(d.speed, 30, "until the limit changes")
    d = self.turned_on(30, 42)
    d.go(3.0)
    d.press(DOWN)
    self.assertEqual(d.speed, 35, "or with one press")
    d = self.turned_on(50, 42)
    d.go(3.0)
    self.assertEqual(d.speed, 55, "a little below it the limit counts")
    d = self.turned_on(55, 42)
    d.go(3.0)
    self.assertEqual((d.speed, d.offer), (42, 60), "far below it Set counts")
    d = self.turned_on(30, 32, last=70)
    d.go(3.0)
    self.assertEqual(d.speed, 35, "an old speed from another road")

  def test_one_press_takes_the_raise_after_set_back(self):
    """0x3d, 8:38: Set took 25 mph after a turn, the limit made it 35, and it took six presses to get back"""
    d = self.turned_on(30, 25)
    d.go(2.0)
    self.assertEqual(d.speed, 35)
    d.press(DOWN)
    self.assertEqual(d.speed, 25)
    d.press(DOWN)
    self.assertEqual(d.speed, 24, "the next one is an ordinary press")
    d.go(60.0)
    self.assertEqual((d.speed, d.offer), (24, 0), "and it is their own speed")
    d.limit = 45
    d.go(2.5)
    self.assertEqual(d.speed, 24 if d.offer else 50, "until the limit changes")

  def test_a_held_press_takes_the_raise_after_set_back(self):
    # as on 0x3d, where it was held for 0.7 s. Where the usual 5 of a held press are more than the raise, it does those
    for limit, v, raised, end in ((30, 25, 35, 25), (35, 33, 40, 33), (35, 34, 40, 34), (35, 36, 36, 35)):
      d = self.turned_on(limit, v)
      d.go(2.0)
      self.assertEqual(d.speed, raised)
      d.press(DOWN, 0.7)
      self.assertEqual(d.speed, end, f"{limit} {v}")

  def test_what_is_no_raise_to_take_back(self):
    for change, end in (("late", 34), ("up", 36), ("faster", 34), ("lowest", 34), ("resume", 34)):
      d = self.turned_on(30, 5 if change == "lowest" else 25, last=28 if change == "resume" else 0)
      if change == "lowest":
        d.helper.v_cruise_kph = 40.0  # what Set gives a car that is starting
      d.go(2.0)
      self.assertEqual(d.speed, 35, change)
      if change == "faster":
        d.v = 32 * MPH
      d.go(8.0 if change == "late" else 0.5)
      d.press(UP if change == "up" else DOWN)
      self.assertEqual(d.speed, end, change)

  def test_a_new_limit_on_the_way_is_no_raise_after_set(self):
    d = self.on_the_road()
    d.limit = 50
    d.go(2.5)
    d.press(DOWN)
    self.assertEqual(d.speed, 54)

  def test_turned_on_and_set_in_the_same_frame(self):
    # as in the logs, and with the same set speed as the last time
    for v, last, end in ((42, 42, 42), (32, 70, 35)):
      d = Drive(choice=0, over=5)
      d.limit, d.v = 30, v * MPH
      d.go(3.0, enabled=False)
      rule, speed = d.press_for_limit, round(last * 1.6, 1)
      rule.last_on = speed
      for _ in range(300):
        d.sm.updated['whiskersMapInfo'] = False
        rule.age = 0.0
        speed = rule.update(d.sm, d.v, speed, True, False) or speed
      self.assertEqual(round(speed / 1.6), end)

  def test_set_with_the_button_before_the_limit_is_known(self):
    for pressed_at, end in ((0.4, 80), (5.0, 75)):  # s before the map has the highway's
      d = self.turned_on(0, 42)
      d.go(10.0)
      d.helper.v_cruise_kph = 80 * 1.6
      d.go(pressed_at)
      d.limit = 70
      d.go(2.5)
      self.assertEqual(d.speed, end, f"{pressed_at}")
    self.assertEqual(self.after_a_press(45), 45, "below it, too")

  def after_a_press(self, speed: float) -> int:
    d = self.turned_on(0, 42)
    d.go(10.0)
    d.helper.v_cruise_kph = speed * 1.6
    d.go(0.4)
    d.limit, d.v = 70, 60 * MPH
    d.go(3.0)
    return d.speed

  def test_turned_on_shortly_before_a_lower_limit(self):
    d = self.turned_on(50, 57)
    d.next, d.away = 35, 150.0
    d.go(1.9)
    self.assertEqual(d.speed, 57)
    d.go(3.0)
    self.assertEqual(d.speed, 40, "what they have set was for the road before the sign")

  def test_a_higher_limit_never_lowers_what_they_set(self):
    d = self.on_the_road(55)
    d.set_to(79)
    for limit, seconds in ((65, 5.0), (70, 60.0), (74, 60.0)):
      d.limit = limit
      d.go(seconds)
      self.assertEqual((d.speed, d.offer), (79, 0), f"{limit}")
    d.limit = 80
    d.go(3.0)
    self.assertEqual(d.speed, 85, "more than what they set")
    d.set_to(90)
    d.limit = 65
    d.go(3.0)
    self.assertEqual(d.speed, 70, "a lower one counts")

  def test_a_higher_limit_for_a_moment(self):
    d = self.on_the_road(55)
    d.set_to(79)
    for limit in (65, 55):  # the map takes a road beside this one for the car's
      d.limit = limit
      d.go(10.0)
      self.assertEqual(d.speed, 79, f"{limit}")
    d.limit = 65
    d.go(60.0)
    d.limit = 55
    d.go(3.0)
    self.assertEqual(d.speed, 60, "a new one, long after")

  def test_a_higher_limit_after_one_that_was_only_offered(self):
    for own in (False, True):
      d = self.on_the_road(65)
      if own:
        d.set_to(69)
      d.limit = 35  # much lower, no route: only offered
      d.go(30.0)
      self.assertEqual(d.speed, 69 if own else 70)
      d.limit = 45
      d.go(3.0)
      self.assertEqual(d.speed, 50, "70 is not for this road")

  def test_another_road_for_a_moment(self):
    d = self.on_the_road()
    for _ in range(4):
      d.press(UP)
    d.limit = 25
    d.go(5.0)
    assert d.speed == 30
    d.limit = 35
    d.go(3.0)
    assert d.speed == 44, "back to the driver's own, not to 40"
    d.limit = 25
    d.go(60.0)
    d.limit = 35
    d.go(3.0)
    assert d.speed == 40, "a road that they come back to later starts anew"

  def test_road_beside_a_highway(self):
    d = self.on_the_road(65)
    assert d.speed == 70
    d.limit = 35
    for _ in range(3000):
      d.step()
      assert d.speed == 70, "nobody brakes from 70 to 40 for a guess"
    d.limit = 65
    d.go(3.0)
    assert d.speed == 70
    d.limit = 35  # an exit after all
    d.go(30.0)
    d.v = 49 * MPH
    d.go(0.1)
    assert d.speed == 40
    d = self.on_the_road(65)
    d.limit, d.on_route = 35, True
    d.go(2.5)
    assert d.speed == 40, "the route goes there"

  def test_highway_beside_the_road(self):
    d = self.on_the_road(35)
    d.v = 40 * MPH
    d.limit = 65
    for _ in range(3000):
      d.step()
      assert d.speed == 40, "nobody speeds up from 40 to 70 for a guess"
    d.limit = 0
    d.go(2.0)
    d.v = 52 * MPH
    d.go(2.0)
    assert d.speed == 40, "nor later, where the map knows nothing"
    d.limit = 65
    d.go(2.0)
    assert d.speed == 70, "on the highway"
    for route, v, limit, speed in ((True, 40, 65, 70), (False, 53, 65, 70), (False, 40, 50, 55), (False, 49, 65, 40)):
      d = self.on_the_road(35)
      d.v, d.limit, d.on_route = v * MPH, limit, route
      d.go(2.5)
      assert d.speed == speed, (route, v, limit)
    assert d.offer
    d.press(UP)
    assert d.speed == 70, "one press takes it"

  def toll(self, on_route: bool, v: float, set_speed: float) -> Drive:
    """A highway, 100 m before the low limit of a toll plaza"""
    d = self.on_the_road(65, v=v)
    d.on_route = on_route
    d.set_to(set_speed)
    d.next, d.away = 35, 100.0
    return d

  def test_toll_plaza(self):
    for on_route in (False, True):
      for v in (30, 48, 65):  # out of the toll booth, or past it in the open lanes
        d = self.toll(on_route, v, 72)
        d.go(3.0)
        self.assertEqual((d.speed, d.offer), (72, 0), f"{on_route} {v}")
        d.limit, d.next, d.away = 35, 65, 900.0
        for _ in range(35):
          d.go(1.0)
          self.assertEqual(d.speed, 72, f"{on_route} {v}")
        d.limit, d.next = 65, 0
        d.go(10.0)
        self.assertEqual(d.speed, 72, "their own speed is still theirs")

  def test_toll_plaza_in_two_steps(self):
    for low, then in ((25, 35), (35, 65), (45, 65)):
      d = self.toll(True, 65, 70)
      d.next = low
      d.go(3.0)
      d.limit, d.next, d.away = low, then, 440.0
      d.go(12.0)
      self.assertEqual(d.speed, 70, f"{low} {then}")
      if then < 65:
        d.limit, d.next, d.away = then, 65, 280.0
        d.go(9.0)
        self.assertEqual(d.speed, 70, "the second step")
        d.next = 0  # no, it stays
        d.limit = then + 5
        d.go(3.0)
        self.assertEqual(d.speed, then + 10)

  def test_a_town_after_the_highway(self):
    d = self.on_the_road(65)
    d.on_route = True
    for limit, then in ((40, 0), (25, 40), (40, 25), (30, 40), (40, 0)):
      d.limit, d.next, d.away = limit, then, 900.0
      d.go(3.0)
      self.assertEqual(d.speed, limit + 5)

  def test_the_highway_goes_on_after_a_low_limit(self):
    """By itself also when the car is slow by then, if the map had said that this road goes on so"""
    for says, end in ((True, 75), (False, 40)):
      d = self.on_the_road(35, v=40)
      self.assertEqual(d.speed, 40)
      for away in (60.0, 42.0, 24.0, 6.0):
        d.next, d.away = (70, away) if says else (0, 0.0)
        d.go(1.0)
        self.assertEqual(d.speed, 40, "not before the sign")
      d.limit, d.next, d.away = 70, 0, 0.0
      d.go(3.0)
      self.assertEqual(d.speed, end, f"{says}")
    d = self.on_the_road(35, v=40)
    d.next, d.away = 70, 800.0  # the highway that this street leads to, and the map takes the car to be on it already
    d.go(2.0)
    d.limit, d.next = 70, 0
    d.go(3.0)
    self.assertEqual(d.speed, 40)

  def test_toll_plaza_after_turning_it_on(self):
    d = self.toll(False, 0.0, 66)
    d.go(1.0, enabled=False)
    d.limit, d.next, d.away, d.v = 35, 65, 900.0, 45 * MPH
    d.go(3.0, enabled=False)
    d.go(0.1)
    d.set_to(66)
    d.go(20.0)
    self.assertEqual(d.speed, 66)

  def test_toll_plaza_by_a_press(self):
    d = self.toll(False, 60, 70)
    d.limit, d.next, d.away = 35, 65, 900.0
    d.go(3.0)
    self.assertEqual((d.speed, d.offer), (70, 40))
    d.press(DOWN)
    self.assertEqual(d.speed, 40)

  def test_no_toll_plaza(self):
    # it stays low; it goes on down; it goes down in steps; a village on a slower road
    for limits, end in (((65, 35, 0), 40), ((65, 45, 35), 50), ((65, 50, 65), 55), ((55, 35, 55), 40)):
      d = self.on_the_road(limits[0])
      d.on_route = True
      d.limit, d.next, d.away = limits[1], limits[2], 900.0
      d.go(3.0)
      self.assertEqual(d.speed, end, f"{limits}")

  def test_much_lower_is_offered_to_a_press(self):
    d = self.on_the_road(65)
    d.limit = 35
    d.go(3.0)
    assert d.offer == 40
    d.press(DOWN)
    assert d.speed == 40
    d = self.on_the_road(65)
    d.limit = 35
    d.go(3.0)
    d.press(UP)
    d.v = 40 * MPH
    d.go(5.0)
    assert d.speed == 71, "the driver has chosen"

  def test_lower_ones_in_time_and_higher_ones_at_the_sign(self):
    d = self.on_the_road(45)
    d.next, d.away = 35, (AHEAD_SECONDS - 1) * d.v
    d.go(2.5)
    assert d.speed == 40
    d = self.on_the_road(45)
    d.next, d.away = 55, 1.0 * d.v
    d.go(2.5)
    assert d.speed == 50
    d.limit, d.next = 55, 0
    d.go(2.5)
    assert d.speed == 60

  def test_ramp_onto_a_highway(self):
    # as recorded: a loop of 54 m, and he sped up 20 m before its end, with 200 m left to a highway with 70
    d = self.on_the_road(30, v=28)
    d.limit, d.next, d.away, d.highway = 0, 70, 480.0, (480.0, 70)
    d.curves = [(-20.0, 330.0, 54.0), (4000.0, 4180.0, 612.0)]
    d.go(5.0)
    assert d.speed == 35, "in the loop"
    d.away, d.highway, d.curves = 180.0, (180.0, 70), [(-25.0, 28.0, 54.0), (3700.0, 3880.0, 612.0)]
    d.go(2.5)
    assert d.speed == 75 and d.press_for_limit.by_itself
    d.go(10.0)
    d.limit, d.next, d.away, d.highway = 70, 0, 0.0, (0.0, 0.0)
    d.go(30.0)
    assert d.speed == 75, "and it stays on the highway"

  def test_ramp_with_another_curve(self):
    d = self.on_the_road(30, v=28)
    d.limit, d.highway = 0, (400.0, 65)
    d.curves = [(-50.0, 10.0, 60.0), (150.0, 260.0, 60.0)]
    d.go(5.0)
    assert d.speed == 35, "it would only have to slow down again"
    d.curves = [(150.0, 260.0, 300.0), (500.0, 600.0, 60.0)]
    d.go(3.0)
    assert d.speed == 70, "a wide one, and one that is on the highway already"

  def test_ramp_that_curves_until_shortly_before_the_highway(self):
    # its limit is near enough to be offered before the curve is over
    d = self.on_the_road(30, v=28)
    d.v = 36 * MPH
    d.limit, d.next, d.away, d.highway, d.curves = 0, 65, 110.0, (110.0, 65), [(-25.0, 50.0, 59.0)]
    d.go(3.0)
    assert d.speed == 35 and d.offer
    d.away, d.highway, d.curves = 80.0, (80.0, 65), [(-25.0, 20.0, 59.0)]
    d.go(1.5)
    assert d.speed == 70

  def test_ramp_from_a_street_without_a_limit(self):
    # in towns the map has none for every other street. 35 there doesn't mean slower than the highway
    for seconds, speed in ((20.0, 70), (0.5, 35)):  # but on the ramp Set is for the ramp
      d = Drive(choice=0, over=5)
      d.limit, d.v = 0, 35 * MPH
      d.go(seconds)
      assert d.speed == 35
      d.highway = (200.0, 65)
      d.go(3.0)
      assert d.speed == speed and (d.speed == 70 or d.offer), seconds

  def test_what_the_driver_sets_on_a_ramp_stays(self):
    d = self.on_the_road(30, v=28)
    d.limit, d.highway = 0, (400.0, 65)
    d.go(3.0)
    assert d.speed == 70
    d.press(DOWN)
    d.go(3.0)
    d.limit, d.highway = 65, (0.0, 0.0)
    d.go(30.0)
    assert d.speed == 69

  def test_a_ramp_never_lowers_it(self):
    d = self.on_the_road(65)
    for highway in ((900.0, 55), (900.0, 0), (0.0, 65)):
      d.limit, d.highway = 0, highway
      d.go(5.0)
      assert d.speed == 70, highway

  def test_after_braking_with_only_the_steering_on(self):
    drive = self.on_the_road(CP=with_option())
    drive.go(2.0)
    self.assertEqual(drive.speed, 40)
    drive.go(1.0, brake=True)
    drive.v, drive.limit = 20 * MPH, 45
    drive.go(5.0)
    self.assertEqual(drive.speed, 40, "a new limit changes nothing while the speed control is off")
    drive.press(DOWN)
    self.assertEqual(drive.speed, 25, "Set takes the speed of now, or the lowest one")
    drive.go(3.0)
    self.assertEqual((drive.speed, drive.offer), (25, 50), "rolling at 20 mph where 45 is allowed, maybe in snow: only offered")
    drive.press(UP)
    self.assertEqual(drive.speed, 50)

  def test_set_below_the_limit_stays(self):
    for limit, v, speed in ((45, 25, 25), (45, 12, 25), (45, 18, 25), (55, 20, 25), (50, 30, 30), (55, 40, 40), (65, 45, 45), (40, 30, 30)):
      for last in (0, 25, 40, 70):  # whatever was set before
        d = Drive(choice=0, over=5)
        d.limit, d.v = limit, v * MPH
        d.go(3.0, enabled=False)
        d.press_for_limit.last_on = round(last * 1.6, 1)
        d.go(3.0)
        self.assertEqual((d.speed, d.offer), (speed, limit + 5), f"{limit} {v} {last}")
        d.go(60.0)
        self.assertEqual(d.speed, speed)

  def test_set_near_the_limit_or_at_the_lowest_speed_follows_it(self):
    for limit, v, speed in ((35, 0, 25), (45, 0, 25), (45, 8, 25), (30, 21, 25), (30, 14, 25), (40, 35, 35), (65, 57, 57), (35, 33, 33)):
      d = Drive(choice=0, over=5)
      d.limit, d.v = limit, v * MPH
      d.go(3.0, enabled=False)
      d.go(0.5)
      self.assertEqual(d.speed, speed)
      d.go(3.0)
      self.assertEqual((d.speed, d.offer), (limit + 5, 0), f"{limit} {v}")

  def test_set_again_doesnt_bring_an_older_speed_back(self):
    for v, speed in ((5, 25), (42, 42)):  # the lowest one there is, for a car that is starting, and a little below the limit
      d = self.on_the_road(50, v=26 * MPH)
      d.set_to(26 if v > 25 else 15)
      d.go(3.0)
      d.go(2.0, enabled=False)
      d.v = v * MPH
      d.press_for_limit.last_on = 0.0
      d.helper.v_cruise_kph = speed * 1.6
      for _ in range(50):
        d.go(0.1)
        self.assertGreaterEqual(d.speed, speed)
      self.assertEqual(d.speed, 55)

  def test_out_of_a_parking_lot_the_streets_limit_waits_for_the_street(self):
    for speed, before, after in ((20, 20, 30), (40, 30, 30)):  # drive 0x3a: 20 set, and 7 s before the street it was 30. A lower one still counts early
      d = Drive(choice=0, over=5)
      d.limit, d.v = 0, 18 * MPH
      d.go(3.0, enabled=False)
      d.press(DOWN)
      d.set_to(speed)
      d.go(10.0)
      d.next, d.away = 25, 50.0
      d.go(5.0)
      self.assertEqual(d.speed, before)
      d.limit, d.next, d.away = 25, 0, 0.0
      d.go(3.0)
      self.assertEqual(d.speed, after)

  def test_set_where_the_map_knows_no_limit(self):
    for seconds, speed, offer in ((1.0, 25, 50), (30.0, 50, 0)):  # just before the limit is known, or a while ago on another street
      d = self.turned_on(0, 25)
      d.go(seconds)
      self.assertEqual(d.speed, 25)
      d.limit = 45
      d.go(5.0)
      self.assertEqual((d.speed, d.offer), (speed, offer), f"{seconds}")

  def test_resume_follows_the_limit(self):
    d = self.turned_on(45, 40, last=30)
    d.go(3.0)
    self.assertEqual(d.speed, 50, "30 was for another road")

  def test_a_lower_limit_never_raises_it(self):
    for before, own, after in ((65, 45, 55), (45, 25, 35), (65, 63, 60), (55, 50, 50), (65, 50, 50)):
      for on_route in (False, True):
        d = self.on_the_road(before)
        d.on_route = on_route
        d.set_to(own)
        d.go(10.0)
        d.limit = after
        d.go(30.0)
        self.assertEqual(d.speed, own, f"{before} {own} {after}")

  def test_well_below_the_limit_new_ones_are_only_offered(self):
    d = self.on_the_road(65)
    d.set_to(45)
    for limit, speed in ((55, 45), (45, 45), (65, 45), (70, 45), (35, 40), (25, 30), (50, 45), (35, 40), (65, 45)):  # for minutes, in snow
      d.limit = limit
      d.go(3.0)
      self.assertEqual(d.speed, speed, f"{limit}")
      d.go(60.0)
      self.assertEqual(d.speed, speed, f"{limit}")
    d.limit = 70
    d.go(3.0)
    self.assertEqual((d.speed, d.offer), (45, 75), "a higher one is offered")
    d.limit = 65
    d.go(3.0)
    d.go(5.0, enabled=False)
    d.go(0.1)
    d.helper.v_cruise_kph = 45 * 1.6
    d.limit = 65
    d.go(5.0)
    self.assertEqual(d.speed, 45, "also after Resume")
    d.press(UP)
    self.assertEqual(d.speed, 70, "one press, and it follows again")
    d.limit = 55
    d.go(3.0)
    self.assertEqual(d.speed, 60)

  def test_close_to_the_limit_it_goes_on_following(self):
    d = self.on_the_road(35)
    d.set_to(33)
    d.go(5.0)
    d.limit = 45
    d.go(3.0)
    self.assertEqual(d.speed, 50)

  def test_well_below_the_limit_metric(self):
    d = self.on_the_road(100, metric=True)
    d.set_to(70)
    for limit in (80, 110):
      d.limit = limit
      d.go(30.0)
      self.assertEqual(d.speed, 70)

  def test_a_press_shortly_before_a_higher_limit_shows(self):
    for before, end in ((0.1, 51), (0.5, 51), (1.5, 51), (6.0, 70)):  # s: they have seen the sign, or it was for the old limit
      d = self.on_the_road(45)
      d.v = 55 * MPH
      while d.frame % 100 != round(100 - before * 100) % 100:
        d.step()
      d.helper.v_cruise_kph = round(51 * 1.6, 1)
      d.go(before)
      d.limit = 65
      d.go(20.0)
      self.assertEqual(d.speed, end, f"{before}")

  def test_a_press_shortly_before_a_lower_limit(self):
    d = self.on_the_road(45)
    d.press(UP)
    d.limit = 35
    d.go(3.0)
    self.assertEqual(d.speed, 40, "a lower one still counts")

  def test_a_press_as_the_new_limit_shows(self):
    d = self.on_the_road(45)
    while d.frame % 100:
      d.step()
    d.limit = 55
    d.go(0.3)  # the map has it, and it doesn't count yet
    d.helper.v_cruise_kph = 55 * 1.6
    d.go(20.0)
    self.assertEqual(d.speed, 55, "they were quicker, and it is their choice for this one")
    d.limit = 45
    d.go(3.0)
    self.assertEqual(d.speed, 50)

  def test_a_parallel_road(self):
    for on_route in (False, True):
      for limit in (45, 50, 35, 30):
        for name in ("Frontage Road", ""):
          d = self.on_the_road(65)
          d.on_route = on_route
          for _ in range(3):
            d.limit, d.road = limit, name
            for _ in range(100):
              d.go(0.1)
              self.assertEqual(d.speed, 70, f"{on_route} {limit} {name}")
            d.limit, d.road = 65, "Main Street"
            d.go(10.0)
            self.assertEqual(d.speed, 70)

  def test_another_road_with_a_lower_limit(self):
    d = self.on_the_road(65)
    d.limit, d.road = 50, "Another Highway"
    d.go(2.5)
    self.assertEqual((d.speed, d.offer), (70, 0))
    d.go(2.0)
    self.assertEqual((d.speed, d.offer), (70, 55), "a press takes it")
    d.go(10.0)
    self.assertEqual(d.speed, 55, "it is still there")
    d = self.on_the_road(65)
    d.limit, d.road = 50, "Another Highway"
    d.go(5.0)
    d.v = 52 * MPH
    d.go(0.1)
    self.assertEqual(d.speed, 55, "the car is slow already")

  def test_the_same_road_with_a_lower_limit(self):
    d = self.on_the_road(65)
    d.limit = 50
    d.go(2.5)
    self.assertEqual(d.speed, 55)
    d = self.on_the_road(65)
    d.next, d.away = 50, 60.0
    d.go(0.9)
    d.limit, d.next, d.road = 50, 0, "Its Other Name"
    d.go(2.5)
    self.assertEqual(d.speed, 55, "the map had said so")

  def test_no_limit(self):
    d = self.on_the_road()
    for limit in (0, 5, 120):
      d.limit = limit
      d.go(10.0)
      assert d.speed == 40, limit
    d.limit, d.v = 85, 75 * MPH
    d.go(3.0)
    assert d.speed == 89, "never more than cruise control can do"
    d.map_sends = False
    d.go(10.0)
    assert d.speed == 89

  def test_off(self):
    d = Drive(choice=0)
    d.limit = 50
    d.go(3.0)
    assert not d.press_for_limit.by_itself and d.helper.v_cruise_kph == d.helper.v_cruise_kph_last
    d = Drive(choice=0, over=5, pcm=True)
    d.limit = 50
    d.go(3.0)
    assert not d.press_for_limit.auto and not d.offer, "the car's own cruise control takes no set speed from here"
