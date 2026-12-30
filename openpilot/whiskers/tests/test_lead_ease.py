import unittest
from unittest.mock import patch
from types import SimpleNamespace

from openpilot.common.realtime import DT_MDL
from openpilot.tools.whiskers.lead_scenarios import MPH, Scenario, simulate, sonata
from openpilot.whiskers import approach
from openpilot.whiskers.lead_ease import SURE_SOON, LeadEase

DELAY, FOLLOW = 0.5, 1.8


def asked(planned: float, v: float = 33.0, gap: float = 100.0, speed: float = 28.0, accel: float = 0.0, after: bool = False, frames: int = 40,
          **other) -> float:
  rule = LeadEase(DT_MDL, DELAY)
  lead = SimpleNamespace(**({"present": True, "radar": True, "modelProb": 0.95, "dRel": gap, "vLead": speed, "aLeadK": accel} | other))
  return [rule.update(v, 0.0, lead, after, FOLLOW, planned) for _ in range(frames)][-1]


class TestLeadEase(unittest.TestCase):
  def test_a_slower_car_far_ahead(self):
    """Drive 0000001d, 34:00: 71 mph, a car 11 mph slower 3 s ahead, and 0.8 m/s^2 where 0.3 were enough"""
    assert -0.5 < asked(-0.8) < -0.25

  def test_never_harder_and_never_gas(self):
    for planned in (0.5, 0.0, -0.1, -0.5, -3.5):
      assert planned <= asked(planned) <= max(planned, 0.0), planned

  def test_the_planner_decides(self):
    for what in ({"radar": False}, {"present": False}, {"modelProb": 0.6}, {"after": True}, {"gap": 50.0}, {"speed": 0.0}, {"accel": -3.0}, {"v": 4.0},
                 {"dRel": float("nan")}, {"frames": 4}):
      assert asked(-0.8, **what) == -0.8, what

  def test_it_comes_and_goes_without_a_jab(self):
    rule, last = LeadEase(DT_MDL, DELAY), -0.8
    for k in range(80):
      out = rule.update(33.0, 0.0, SimpleNamespace(present=True, radar=True, modelProb=0.95, dRel=100.0 - 0.7 * k, vLead=28.0, aLeadK=0.0), False, FOLLOW, -0.8)
      assert abs(out - last) < 0.16, k
      last = out
    assert out == -0.8  # 1.3 s behind it

  def test_another_car(self):
    rule = LeadEase(DT_MDL, DELAY)
    lead = {"present": True, "radar": True, "modelProb": 0.95, "vLead": 28.0, "aLeadK": 0.0}
    for _ in range(20):
      rule.update(33.0, 0.0, SimpleNamespace(dRel=100.0, **lead), False, FOLLOW, -0.8)
    assert rule.update(33.0, 0.0, SimpleNamespace(dRel=85.0, **lead), False, FOLLOW, -0.8) == -0.8

  def test_a_car_that_the_camera_only_expects(self):
    """Drive 0000001d, 39:47: nobody ahead, a radar object 110 m away with 51 mph that never came ahead, and 1.5 m/s^2 at 73 mph"""
    lead = SimpleNamespace(present=True, radar=True, modelProb=0.57, dRel=113.0, vLead=22.8, aLeadK=0.0)
    asks = {}
    for sure in (0.9, SURE_SOON):
      rule = LeadEase(DT_MDL, DELAY, sure)
      asks[sure] = [rule.update(32.6, 0.0, lead, False, FOLLOW, -1.5) for _ in range(40)][-1]
    assert asks[0.9] == -1.5 and -1.1 < asks[SURE_SOON] < -0.5, asks


class TestMerging(unittest.TestCase):
  def test_a_slower_car_that_merges_close(self):
    """Drive 00000020, 57:51: 6 mph slower, 1 s ahead at 64 mph. The real radard, planner and LongControl, also where that car then brakes"""
    print()
    eased = []
    for name, gap, lead, brakes in (("drives on, 30 m", 30., [(0, 58)], False),
                                    ("drives on, 24 m", 24., [(0, 58)], False), ("3 mph slower, 26 m", 26., [(0, 61)], False),
                                    ("then brakes with 3", 30., [(0, 58), (1, 58), (9.6, 0)], True),
                                    ("then brakes with 5", 30., [(0, 58), (1, 58), (6.2, 0)], True),
                                    ("brakes with 5 after 3 s", 30., [(0, 58), (3, 58), (8.2, 0)], True)):
      for points in (True, False):
        got = []
        for settle in (100.0, approach.LEAD_CLOSE_SETTLE):
          with patch.object(approach, "LEAD_CLOSE_SETTLE", settle):
            got.append(simulate(Scenario(name, 64 * MPH, gap, [(t, v * MPH) for t, v in lead], duration=20.), sonata(), points=points))
        r0, r1 = got
        print(f"{name:24s} {'radar' if points else 'camera'} brakes {-r0.max_brake:.2f} -> {-r1.max_brake:.2f}, " +
              f"least gap {r0.min_gap:.1f} -> {r1.min_gap:.1f} m, hit {r0.impact_mph:.0f} -> {r1.impact_mph:.0f} mph")
        if brakes:
          assert r1.impact_mph <= r0.impact_mph + 1.0 and r1.min_gap > r0.min_gap - 1.5, name
        else:
          assert not r1.collided and r1.min_gap > r0.min_gap - 3.0, name
          eased.append(abs(r0.max_brake) - abs(r1.max_brake))
    assert max(eased) > 0.2, "the limit has to act somewhere"
