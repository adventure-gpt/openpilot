import unittest
from types import SimpleNamespace

from openpilot.common.realtime import DT_MDL
from openpilot.whiskers.lead_ease import LeadEase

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
