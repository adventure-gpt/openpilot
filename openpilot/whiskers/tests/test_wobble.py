"""Whether a wheel that swings by itself is told from one that only steers"""
import math
import random

from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.wobble import Wobble


def drive(wheel, seconds, mph=35.0, asked=lambda t: 0.0, torque=lambda t: 0.0):
  w, found = Wobble(), []
  for i in range(round(seconds * 100)):
    t = i / 100
    v = mph(t) if callable(mph) else mph
    found += [f for f in [w.update(v, wheel(t), asked(t), torque(t))] if f]
  return w, found


def sine(degrees, hz):
  return lambda t: degrees * math.sin(2 * math.pi * hz * t)


class TestWobble(OpenpilotTestCase):
  def test_found_with_its_speed_and_rate(self):
    for hz in (0.7, 1.0, 2.0, 4.0, 10.0):
      for degrees in (1.0, 2.0, 5.0):
        w, found = drive(sine(degrees, hz), 10, asked=sine(0.3, hz), torque=sine(200, hz))
        assert len(found) == 1 and found[0]["mph"] == 35.0 and abs(found[0]["hz"] - hz) <= 0.15 * hz + 0.1, (hz, degrees, found)
        assert abs(found[0]["degrees"] - degrees) < 0.15 * degrees and abs(found[0]["asked"] - 0.3) < 0.11 and abs(found[0]["torque"] - 200) < 30
        assert w.speeds["35-40"]["wobbleSeconds"] > 10 - 3.5 / hz - 1.1 and w.result()["fromMph"] == 35.0

  def test_rms(self):
    w, _ = drive(sine(1.0, 2.0), 20, asked=sine(0.5, 2.0), torque=sine(300, 10.0))
    s = w.speeds["35-40"]
    assert abs(s["wheelRms"] - 0.71) < 0.03 and abs(s["askedRms"] - 0.35) < 0.03 and abs(s["torqueRms"] - 212) < 6, s

  def test_from_what_speed(self):
    w, found = drive(lambda t: (0.2 if t < 20 else 1.5) * math.sin(2 * math.pi * 2 * t), 40, mph=lambda t: 20 + t / 2)
    assert len(found) == 1 and 30 <= w.result()["fromMph"] < 31.5, found
    assert w.speeds["20-25"]["wobbleSeconds"] == 0 < w.speeds["35-40"]["wobbleSeconds"], w.speeds
    w, _ = drive(sine(1.5, 2), 20, mph=lambda t: 40 - t / 2)
    assert w.result()["fromMph"] < 32

  def test_steering_is_none(self):
    random.seed(1)
    noise = [random.gauss(0, 0.15) for _ in range(6000)]
    for wheel, mph in ((lambda t: 0.0, 35), (lambda t: 40 * math.sin(t / 3), 20), (sine(10, 0.3), 35), (lambda t: 30 * min(1.0, t), 15),
                       (sine(0.6, 2), 35), (sine(1.5, 2), 12), (lambda t: 3 * t, 30), (lambda t: noise[round(t * 100)], 38),
                       (lambda t: 5.0 * (1 < t % 20 < 1.5), 35)):
      w, found = drive(wheel, 60, mph=mph)
      assert not found and w.result() == {"fromMph": None, "worst": None}, found

  def test_in_a_bend_too(self):
    for bend in (lambda t: 3 * t, lambda t: 20 * math.sin(t / 2)):
      _, found = drive(lambda t, b=bend: b(t) + 2.0 * math.sin(2 * math.pi * 2 * t), 15)
      assert found

  def test_again_after_a_while_and_after_a_pause(self):
    _, found = drive(lambda t: 2 * math.sin(4 * math.pi * t) if t % 10 < 3 else 0.0, 30)
    assert len(found) == 3
    w = Wobble()
    for n in range(20):                                    # never four in a row
      for i in range(70):
        assert w.update(35.0, 2 * math.sin(4 * math.pi * i / 100), 0.0, 0.0) is None, n
      w.reset()

  def test_the_worst_one(self):
    w, _ = drive(lambda t: (1 + t / 5) * math.sin(4 * math.pi * t), 20, mph=lambda t: 30 + t / 2)
    assert w.result()["worst"]["mph"] > 38 and w.result()["worst"]["degrees"] > 4
