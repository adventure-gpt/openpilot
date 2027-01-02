"""Angle steering as home41 has it: it waits until an angle is due, gives way to a lighter hand, and the speed test runs beside that"""
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.spas_steering import LIGHT_TOUCH, ON_TIME, SPEED_ONE, create
from openpilot.whiskers.speed_steps import SpeedSteps
from openpilot.whiskers.tests.test_spas_steering import MPH, CheckedCar, bends, params_of_car

DELAY = 0.405  # s, lateralDelay on the 3X


class Home41(CheckedCar):
  """Both settings on. The curvature is asked for so far ahead as on the 3X"""
  def __init__(self, trials=False, **more):
    super().__init__(**more)
    self.spas.waits = self.spas.light = True
    if trials:
      self.spas.one = SpeedSteps(True, {"steps": [{"every": 9}]})
      self.spas.said_yes = True  # the driver has said yes
      self.panda.set_alternative_experience(self.spas.one.alternative_experience)
    real = self.spas.update

    def update(cs, cc, *args):
      if self.road is not None:
        cc.actuators.curvature = self.road(self.at + DELAY * cs.vEgo)
      return real(cs, cc, *args, delay=DELAY)
    self.spas.update = update

  @property
  def first(self):
    return self.saved["speedOne"]["steps"][0]


class TestTogether(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_alternative_experience(0)
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_each_setting_is_its_own(self):
    params = Params()
    for name in (None, ON_TIME, LIGHT_TOUCH, SPEED_ONE):
      for other in (ON_TIME, LIGHT_TOUCH, SPEED_ONE):
        params.remove(other)
      if name is not None:
        params.put(name, name == SPEED_ONE, block=True)    # the other way than it is by default
      spas = create(params_of_car(), params)
      assert (spas.waits, spas.light, spas.one.on) == (name != ON_TIME, name != LIGHT_TOUCH, name == SPEED_ONE), name

  def trial(self, **more):
    return Home41(trials=True, v=30 * MPH, clock=1.5, **more).on_a_straight_road().engage()

  def test_the_speed_test_ends_as_before(self):
    car = self.trial()                                     # 1 km/h doesn't help: one fault, and that is the answer
    car.run(60)
    assert car.faults == 1 and car.first["faults"] == 1 and car.saved["speedOne"]["answer"].startswith("no") and not car.refused
    car = self.trial()                                     # it helps: three times 12 s
    car.only_zero = True
    car.run(150)
    assert car.happened() == ["ask", "steers", "oneHeld"] * 3 and car.first["held"] == 3 and not car.faults and not car.refused

  def test_a_light_hand_ends_a_trial_and_it_counts_for_nothing(self):
    for side in (-1, 1):
      car = self.trial().run(3)
      assert car.spas.trial and car.spas.state == "steer"
      car.hand = side * 120.0
      car.run(0.15)
      assert car.spas.state in ("cancel", "off")
      car.run(40)                                          # it stays there: no new one begins, and none is used up
      assert car.happened().count("ask") == car.spas.trials == 1 and not car.faults and not car.refused and car.torque > 3000
      assert not (car.first["held"] or car.first["faults"] or car.first["left"])
      car.hand = 0.0
      car.run(3)
      assert car.spas.state == "steer" and car.spas.trial and car.spas.trials == 2

  def test_bends_end_it_only_by_the_hand(self):
    """The wheel's own swing on the sensor, and a slow motor: no pause for nothing, and the wait doesn't keep the hand from it"""
    road = bends((60, 100, 0.014), (97, 140, -0.02), (160, 185, 0.05), (200, 260, -0.03))
    for motor in (80.0, 125.0):
      for hand in (0.0, 120.0):
        car = Home41(v=8.5, clock=1.5)
        car.motor, car.swing, car.road = motor, 446.0 * (not hand), road
        car.engage()
        while car.at < 75:
          car.step()
        assert car.spas.state == "steer" and car.happened() == ["ask", "steers"], (motor, car.happened())
        car.hand = hand
        car.run(0.2)
        assert (car.spas.state == "steer") == (not hand), motor
        if not hand:
          while car.at < 300:
            car.step()
          assert car.happened() == ["ask", "steers"] and car.spas.state == "steer", (motor, car.happened())
        assert not car.refused and not car.faults

  def test_a_short_bend_above_25_is_over_before_the_fault(self):
    """By angle it now ends a quarter of a second later than until home40"""
    for mph, meters in ((26, 33), (30, 36), (35.5, 40)):
      for side in (-1, 1):
        car = Home41(v=mph * MPH, clock=1.5)
        car.road = bends((150, 150 + meters, side * 2.9 / (mph * MPH) ** 2))
        car.engage()
        dropped = 0
        while car.at < 210 + meters:
          car.step()
          dropped += car.spas.dropped
        assert car.happened()[:2] == ["ask", "steers"] and not car.faults and not dropped and car.longest < 440 and not car.refused, (mph, car.happened())
