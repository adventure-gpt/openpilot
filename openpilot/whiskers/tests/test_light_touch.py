"""WhiskersSpasLightTouch: a mean of 100 on the torque sensor lets go of the angle, if it is a hand. Before it took 150. Against panda's real safety code"""
import math

from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.spas_steering import LIGHT_HAND, LIGHT_TOUCH, create
from openpilot.whiskers.tests.test_spas_steering import Car, params_of_car


class TestLightTouch(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  @staticmethod
  def steers(light=True, v=9.0):
    car = Car(v=v).on_a_straight_road()
    car.spas.light = light
    car.engage().run(2)
    assert car.spas.state == "steer" and car.happened() == ["ask", "steers"]
    return car

  @staticmethod
  def until_it_lets_go(car, seconds=1.0):
    for i in range(round(seconds * 100)):
      car.step()
      if car.spas.state != "steer":
        return i + 1
    return None

  def test_the_setting(self):
    assert Params().get(LIGHT_TOUCH, return_default=True) and create(params_of_car(), Params()).light
    Params().put(LIGHT_TOUCH, False, block=True)
    assert not create(params_of_car(), Params()).light

  def test_a_light_hand_is_enough(self):
    for hand in (-140, -105, 105, 140):
      for swing in (0, 15):
        car = self.steers()
        car.swing, car.hand = swing, hand
        assert self.until_it_lets_go(car) <= 11, (hand, swing)
        assert car.cs.steeringPressed and car.cs.steeringTorque * hand > 0 and car.happened()[-1] == "cancel" and not car.refused
        old = self.steers(light=False)
        old.swing, old.hand = swing, hand
        assert self.until_it_lets_go(old, 3) is None and not old.cs.steeringPressed

  def test_a_lighter_one_is_not(self):
    for hand in (-95, 95):
      car = self.steers()
      car.hand = hand
      assert self.until_it_lets_go(car, 5) is None and not car.cs.steeringPressed

  def test_never_later_than_before(self):
    for rises in (200, 400, 1000, 4000, 20000):            # of the sensor's units per second
      for side in (-1, 1):
        took = []
        for light in (True, False):
          car = self.steers(light)
          for i in range(200):
            car.hand = side * min(300.0, rises * (i + 1) / 100)
            car.step()
            if car.spas.state != "steer":
              break
          took.append(i)
        assert took[0] <= took[1] and (rises > 1000 or took[1] - took[0] >= 4), (rises, side, took)

  def test_a_knock_on_the_wheel_is_no_hand(self):
    # 0000004d 127 s: 0.02 s of a mean of 103. By the mean alone it would have let go, for nothing
    knock = [77, 74, 48, 8, -39, -71, -14, 111, 161, -62, -373, -417, -25, 400, 599, 483, 156, -202, -421, -404, -233, -80, 103, 186, 169, 111, 85, 36, -29]
    for side in (-1, 1):
      car = self.steers()
      means = []
      for torque in [*knock, *[0] * 50]:
        car.hand = side * torque
        car.step()
        means.append(abs(car.cs.steeringTorque))
      assert max(means) > LIGHT_HAND and car.spas.state == "steer" and car.happened() == ["ask", "steers"]

  def test_the_wheels_own_weight_is_no_hand(self):
    # 00000031, parked, hands off: the wheel begins to turn at 125 degrees per second
    push = [-26, -26, -26, -30, -53, -81, -118, -155, -179, -199, -199, -167, -106, -25, 37, 68, 47, 5]
    for turns in (True, False):
      car = self.steers(v=3.0)
      for torque in push:
        if turns:
          car.angle += 1.0
        car.hand = torque
        car.step()
      assert (car.spas.state == "steer") == turns            # the same push on a wheel that stands still is a hand

  def test_while_the_wheel_turns_fast_the_usual_hand_ends_it(self):
    for hand, ends in ((130, False), (170, True)):
      car = self.steers(v=3.0)
      car.road = lambda x: 0.07
      while abs(car.angle) < 60:
        car.step()
      before, car.hand = car.angle, hand
      assert (self.until_it_lets_go(car, 0.15) is not None) == ends and (ends or abs(car.angle - before) > 9), (hand, before, car.angle)

  def test_a_hand_that_stays_is_not_asked_against(self):
    car = self.steers()
    car.hand = 120.0
    car.run(10)
    assert car.happened().count("ask") == 1 and car.spas.state == "off" and car.torque > 900 and car.spas.why == "hand" and not car.refused
    car.hand = 0.0
    car.run(1.5)
    assert car.spas.state == "steer" and car.happened().count("ask") == 2 and not car.refused

  def test_a_hand_at_the_limit_costs_little(self):
    # it comes and goes over the limit: angle and torque take turns, and nothing steers only in the handshakes
    car = self.steers()
    for i in range(3000):
      car.hand = 100.0 + 15 * math.sin(i / 40)
      car.step()
    assert not car.refused and not car.spas.off_why and car.happened().count("ask") <= 13 and car.without <= 35 * car.happened().count("ask")

  def test_letting_go_by_itself_still_counts_as_that(self):
    # the wheel springs back then, and the sensor shows up to 126 for a moment (0000004f 155 s): no hand
    car = self.steers()
    car.eps.stat = 7
    car.step()
    car.hand = 125.0
    car.run(0.14)
    car.hand = 0.0
    car.run(0.1)
    assert "epsLeft" in car.happened() and "byHand" not in car.happened() and car.spas.drops == 1

  def test_nothing_changes_while_torque_steers(self):
    car = Car(v=20.0).on_a_straight_road().engage()
    car.hand = 120.0
    for _ in range(300):
      car.step()
      assert not car.cs.steeringPressed and car.cs.steeringTorque == 120.0
