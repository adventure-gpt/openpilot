"""Angle steering turns in when it is due, not when torque would have to begin (WhiskersSpasOnTime)"""
import math

from opendbc.car.hyundai.values import allow_spas_test
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers import spas_steering
from openpilot.whiskers.spas_steering import ANSWERS, MOST_WAIT, SpasSteering
from openpilot.whiskers.tests.test_spas_steering import Car, bends, params_of_car, plan

V, DELAY = 8.5, 0.405  # m/s, 19 mph, and what the 3X has learned
S_BEND = bends((40, 75, 0.014), (72, 110, -0.02))  # from one side to the other


class Waits(Car):
  """Asked for the curvature in DELAY seconds, as the real one is"""
  def __init__(self, waits, delay=DELAY, **more):
    super().__init__(**more)
    self.spas.waits = waits
    real, self.track = self.spas.update, []
    self.spas.update = lambda *args: real(*args, delay=delay)

  def drive(self, road, v, seconds, begin=True):
    self.road = lambda x: 0.0
    if begin:
      self.begin(v)
    self.cs.vEgo, self.at, self.ahead_of = v, 0.0, road
    self.road = road
    step = self.spas.steer

    def steer(cs, cc, *args, **more):
      cc.actuators.curvature = road(self.at + DELAY * cs.vEgo)
      return step(cs, cc, *args, **more)
    self.spas.steer = steer
    for _ in range(round(seconds * 100)):
      self.step()
      self.track.append((self.at, self.angle))
    return self

  def curvature(self, at):
    angle = min(self.track, key=lambda p: abs(p[0] - at))[1]
    return -self.spas.VM.calc_curvature(math.radians(angle), self.cs.vEgo, 0.0)


class TestOnTime(OpenpilotTestCase):
  def changes_side(self, car):
    return next(at for (at, angle), (_, later) in zip(car.track[200:], car.track[201:], strict=False) if at > 60 and angle * later <= 0)

  def test_from_a_right_bend_to_a_left_one(self):
    assert allow_spas_test(params_of_car(), 45)
    early, due = (Waits(waits).drive(S_BEND, V, 14) for waits in (False, True))
    assert early.spas.state == due.spas.state == "steer" and not due.refused
    begins = next(x / 10 for x in range(600, 1000) if S_BEND(x / 10) * S_BEND(x / 10 + 0.1) <= 0)
    assert 2.0 < begins - self.changes_side(early) < 4.0, "the fault: it changed sides more than 2 m before the road"
    assert abs(begins - self.changes_side(due)) < 1.0
    off = [sum(abs(car.curvature(at) - S_BEND(at)) for at in range(40, 110)) for car in (early, due)]
    assert off[1] < 0.5 * off[0]
    assert abs(due.curvature(95) - S_BEND(95)) < 0.002, "and it turns as far as before"

  def test_a_tight_corner_begins_as_early_as_before(self):
    corner = bends((40, 62, 1 / 9.0))
    early, due = (Waits(waits).drive(corner, 5.9, 11) for waits in (False, True))
    wide = [max(abs(a[1]) for a in car.track) for car in (early, due)]
    assert min(wide) > 130
    assert abs(wide[1] - wide[0]) < 10
    for at in range(38, 50):
      assert abs(abs(early.curvature(at)) - abs(due.curvature(at))) < 0.008, at

  def one(self, waits=True, motor=None):
    spas = SpasSteering(params_of_car(), waits=waits, motor=motor)
    return spas, Car(v=V).cs

  def test_what_is_due(self):
    spas, cs = self.one()
    out = [spas.on_time(i * 0.4, cs, DELAY) for i in range(100)]  # 40 degrees per second
    assert abs(out[-1] - (99 - round((DELAY - ANSWERS) * 100)) * 0.4) < 0.5
    out = [spas.on_time(39.6, cs, DELAY) for _ in range(40)]
    assert out[-1] == 39.6, "on a steady bend it changes nothing"

  def test_the_motor_gets_the_time_it_needs(self):
    for motor in (None, 80.0):
      spas, cs = self.one(motor=motor)
      for _ in range(50):
        spas.on_time(0.0, cs, DELAY)
      now = spas.on_time(60.0, cs, DELAY)  # all at once
      missing = 60.0 - (motor or 120.0) * (DELAY - ANSWERS)
      assert missing / 2 < now < missing / 2 + 5, "half of what the motor cannot do in time"

  def test_never_more_than_was_asked_for(self):
    spas, cs = self.one()
    asked = []
    for i in range(1000):
      asked.append(60 * math.sin(i / 17) + 25 * math.sin(i / 5))
      last = asked[-round(MOST_WAIT * 100) - 1:]
      assert min(last) - 1e-6 <= spas.on_time(asked[-1], cs, DELAY) <= max(last) + 1e-6

  def test_slow_or_tight_or_off_it_does_not_wait(self):
    for waits, v, wheel, path in ((False, V, 0.0, 0.0), (True, 4.0, 0.0, 0.0), (True, V, 140.0, 0.0), (True, V, 0.0, 0.1)):
      spas, cs = self.one(waits)
      cs.vEgo, cs.steeringAngleDeg = v, wheel
      spas.see_path(plan(lambda x, k=path: k, 0.0, v))
      assert [spas.on_time(i * 0.4, cs, DELAY) for i in range(60)] == [i * 0.4 for i in range(60)], (waits, v, wheel, path)

  def test_any_delay(self):
    for delay, wait in ((None, 0.16), (math.nan, 0.16), (0.05, 0.0), (0.65, MOST_WAIT)):
      spas, cs = self.one()
      out = [spas.on_time(i * 0.4, cs, delay) for i in range(100)]
      assert abs(out[-1] - (99 - wait * 100) * 0.4) < 0.5, delay

  def test_the_setting(self):
    class Settings(dict):
      def get(self, name, return_default=False):
        return super().get(name, name != spas_steering.RESULT or None)
    for value in (True, False):
      spas = spas_steering.create(params_of_car(), Settings({spas_steering.ON_TIME: value, spas_steering.RESULT: None}))
      assert spas is not None and spas.waits == value
