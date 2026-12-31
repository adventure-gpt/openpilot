"""Steady Speed on Hills: a car that answers a slope 1.2 s late, as measured, keeps its speed better, and braking stays as firm."""
import math

import numpy as np

from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.hill_speed import GAS, MOST, HillSpeed

DT = 0.01


def drive(on: bool, seconds=60.0, late=1.2, answers=0.5, wave=8.0, steep=0.05, v=15.0) -> np.ndarray:
  """The speed over hills of one wave length each wave s. The planner asks for 0.4 m/s^2 for each m/s that is missing"""
  rule, speed, a, found, speeds = HillSpeed(DT), v, 0.0, 0.0, []
  for i in range(int(seconds / DT)):
    pitch = steep * math.sin(2 * math.pi * i * DT / wave) + 1e-6
    slope = 9.81 * math.sin(pitch)
    found += (slope - found) * DT / late
    wanted = 0.4 * (v - speed)
    a += ((rule.update(speed, wanted, True, pitch) if on else wanted) - a) * DT / answers
    speed += (a + found - slope) * DT
    speeds.append(speed)
  return np.array(speeds[int(10 / DT):])


class TestHillSpeed(OpenpilotTestCase):
  def test_holds_the_speed(self):
    for wave in (6.0, 10.0, 20.0):
      with_it, without = np.abs(drive(True, wave=wave) - 15.0).max(), np.abs(drive(False, wave=wave) - 15.0).max()
      assert with_it < 0.65 * without, (wave, with_it, without)

  def test_a_car_that_is_quicker_or_slower(self):
    for late in (0.7, 1.8):
      assert np.abs(drive(True, late=late) - 15.0).max() < 0.9 * np.abs(drive(False, late=late) - 15.0).max(), late

  def after(self, pitches, wanted=0.0, v=15.0, active=True) -> list[float]:
    rule = HillSpeed(DT)
    return [rule.update(v, wanted, active, pitch) for pitch in pitches]

  def test_nothing_on_a_steady_slope(self):
    assert abs(self.after([0.06] * 1000)[-1]) < 1e-6 and self.after([0.06] * 10)[0] == 0.0
    assert abs(self.after([0.001] * 200 + [0.06] * 1000)[-1]) < 0.01

  def test_limits(self):
    rise = [0.001] * 200 + [0.15] * 100
    out = np.array(self.after(rise))
    assert 0.3 < out.max() <= MOST and np.abs(np.diff(out)).max() < 0.0101
    assert max(self.after(rise, wanted=1.4)) <= GAS and max(self.after(rise, wanted=1.8)) == 1.8

  def test_braking_stays(self):
    rise, crest = [0.001] * 200 + [0.15] * 100, [0.15] * 200 + [0.001] * 100
    assert set(self.after(rise, wanted=-1.0)) == {-1.0} and max(self.after(rise, wanted=-2.5)) == -2.5
    assert min(self.after(crest, wanted=-1.0)) < -1.2, "more of it where the road falls away"

  def test_braking_does_not_wait(self):
    rule = HillSpeed(DT)
    for pitch in [0.001] * 200 + [0.15] * 50:
      rule.update(15.0, 0.0, True, pitch)
    assert rule.extra > 0.2 and rule.update(15.0, -1.5, True, 0.15) == -1.5

  def test_off(self):
    rise = [0.001] * 200 + [0.15] * 100
    assert set(self.after(rise, active=False)) == {0.0} and set(self.after(rise, v=3.0)) == {0.0}
    assert set(self.after([0.0] * 100)) == {0.0} and self.after([0.0] * 100 + [0.1])[-1] == 0.0, "the slope isn't known yet"
