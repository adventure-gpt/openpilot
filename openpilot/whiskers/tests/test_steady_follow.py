"""Steadier behind cars: less gas for little changes, all of it when the car ahead really drives off. The second half with the real planner."""
import math
from types import SimpleNamespace

import numpy as np

from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers.lead_scenarios import MPH, Scenario, simulate
from openpilot.whiskers.steady_follow import SteadyFollow

FOLLOW = 1.45


def after(speeds, v_ego=27.0, gap=46.0, planned=0.5, signal=False, enabled=True, present=True) -> float:
  rule = SteadyFollow(enabled, DT_MDL)
  for v in speeds:
    out = rule.update(v_ego, SimpleNamespace(present=present, dRel=gap, vLead=v), signal, FOLLOW, planned)
  return out


class TestSteadyFollow(OpenpilotTestCase):
  def test_a_little_faster_for_a_moment(self):
    speeds = [27.0] * 200 + [27.7] * 20
    assert 0.0 <= after(speeds) < 0.1
    for name, change in {"off": {"enabled": False}, "to pass": {"signal": True}, "nothing ahead": {"present": False}, "much room": {"gap": 85.0},
                         "in town": {"v_ego": 14.0}}.items():
      assert after(speeds, **change) == 0.5, name

  def test_it_drives_off(self):
    assert after([27.0] * 200 + list(np.linspace(27.0, 31.0, 80)), planned=0.8) == 0.8

  def test_we_have_to_catch_up(self):
    """After a bend, behind a car that is steadily 4 m/s faster: drive 00000021, 10:31, where the driver pressed the gas"""
    assert after([31.0] * 100, planned=0.9) == 0.9
    assert after([27.4] * 100, planned=0.9) < 0.2  # hardly slower: that is sway

  def test_never_more_and_never_less_braking(self):
    rng = np.random.default_rng(3)
    rule = SteadyFollow(True, DT_MDL)
    for _ in range(3000):
      planned = float(rng.uniform(-3.5, 2.0))
      speed = math.nan if rng.random() < 0.01 else float(rng.uniform(-1, 40))
      lead = SimpleNamespace(present=bool(rng.random() > 0.02), dRel=float(rng.uniform(0, 150)), vLead=speed)
      out = rule.update(float(rng.uniform(0, 40)), lead, False, FOLLOW, planned)
      assert out == planned if planned <= 0.0 else 0.0 <= out <= planned

  def drive(self, on: bool, lead, seconds: float, speed: float):
    Params().put_bool("WhiskersSteadyFollow", on, block=True)
    result = simulate(Scenario("", speed, 6.0 + FOLLOW * speed, lead, duration=seconds))
    assert not result.collided
    return np.array(result.trace)

  def test_behind_a_car_that_varies(self):
    speed = 60 * MPH
    lead = [(t, speed - 2.0 + 0.7 * math.sin(2 * math.pi * t / 11.0)) for t in np.arange(0.0, 90.0, 0.25).tolist()]
    sways = {on: np.ptp(self.drive(on, lead, 90.0, speed)[800:, 4]) for on in (False, True)}
    assert sways[True] < 0.8 * sways[False], sways
