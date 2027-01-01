"""Steady Speed on Hills: a car that answers a slope 1.2 s late, as measured, keeps its speed better, and braking stays as firm."""
import math
from types import SimpleNamespace

import numpy as np

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers.hill_speed import AHEAD, GAS, MOST, HillSpeed
from openpilot.whiskers.long_extras import LongExtras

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


class TestSlopeAhead(OpenpilotTestCase):
  """The car as measured on nine drives: it lacks twice what it has not found of the slope yet, for 0.6 s, and a request takes 0.6 s"""
  def off(self, seen: str, wave=8.0, steep=0.05) -> float:
    rule, found, asked, lacks = HillSpeed(DT), 0.0, [0.0] * 60, []
    for i in range(6000):
      pitch, soon = (steep * math.sin(2 * math.pi * t / wave) + 1e-6 for t in (i * DT, i * DT + AHEAD))
      slope = 9.81 * math.sin(pitch)
      found += (slope - found) * DT / 0.6
      asked.append(rule.update(15.0, 0.0, True, pitch, {"none": None, "right": soon - pitch, "nonsense": math.nan, "double": 2 * (soon - pitch)}[seen]))
      lacks.append(asked[-61] - 2.0 * (slope - found))
    return float(np.sqrt(np.mean(np.square(lacks[1000:]))))

  def test_the_view_ahead_helps(self):
    for wave in (6.0, 10.0, 20.0):
      assert self.off("right", wave) < 0.7 * self.off("none", wave), wave
      assert self.off("double", wave) < 1.3 * self.off("none", wave), wave
    assert self.off("nonsense") == self.off("none")

  def test_limits_with_it(self):
    rule = HillSpeed(DT)
    out = np.array([rule.update(15.0, 0.0, True, 0.001, 0.0 if i < 200 else 1.0) for i in range(400)])
    assert out.max() <= MOST and np.abs(np.diff(out)).max() < 0.0101
    assert rule.update(15.0, -1.0, True, 0.001, 1.0) == -1.0, "firm braking is never made weaker"

  def test_it_comes_and_goes(self):
    rule = HillSpeed(DT)
    out = np.array([rule.update(15.0, 0.0, True, 0.03, None if i // 100 % 2 else 0.05) for i in range(1000)])
    assert np.abs(np.diff(out)).max() < 0.0101

  def test_from_the_model_message(self):
    extras, CS = LongExtras(sonata(), Params()), SimpleNamespace(vEgo=15.0)
    extras.smooth = None

    class Messages(dict):
      updated, alive, valid = {"modelV2": True}, {"modelV2": True}, {"modelV2": True}

    def told(pitches):
      sm = Messages(modelV2=SimpleNamespace(orientation=SimpleNamespace(y=pitches)))
      for _ in range(50):
        out = extras.accel(sm, CS, 0.0, True, pitch=0.001)
      assert extras.hills is not None, "it failed, and was switched off"
      return out
    assert told([0.0] * ModelConstants.IDX_N) == 0.0
    assert told([0.05 * min(t, 1.0) for t in ModelConstants.T_IDXS]) > 0.1, "a rise that the car isn't on yet"
    told([])
    assert extras.climb is None
    told([0.05] * ModelConstants.IDX_N)
    Messages.alive = {"modelV2": False}
    told([0.05] * ModelConstants.IDX_N)
    assert extras.climb is None, "an old message doesn't count"
