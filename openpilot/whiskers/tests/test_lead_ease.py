import unittest
from unittest.mock import patch
from types import SimpleNamespace

from openpilot.common.realtime import DT_MDL
from openpilot.tools.whiskers.lead_scenarios import MPH, Scenario, simulate, sonata
from openpilot.whiskers import lead_ease
from openpilot.whiskers.lead_ease import LeadEase
from openpilot.whiskers.smooth_stops import SmoothStops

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

  def test_the_last_meters_behind_a_standing_car(self):
    """Drive 00000021, 27:03: 10 mph, 18 m behind it, 1.2 asked, 0.8 are enough"""
    assert -1.05 < asked(-1.2, v=4.47, gap=18.2, speed=0.0) < -0.75
    for what in ({"speed": 1.0}, {"gap": 11.0}, {"v": 0.9}, {"v": 7.0, "gap": 25.0}, {"radar": False}, {"after": True}, {"frames": 8}):
      assert asked(-1.2, **({"v": 4.47, "gap": 18.2, "speed": 0.0} | what)) == -1.2, what

  def test_a_shorter_end_in_the_closed_loop(self):
    """The real radard, planner, LongControl and limo stop. Bryan's own foot, 10 to 5, 5 to 2 and 2 to 0 mph: 2.2, 1.6 and 1.9 s"""
    print()
    total = [0.0, 0.0]
    for name, ego, gap, lead in (("standing, 25 mph", 25, 120., [(0, 0)]), ("standing, 40 mph", 40, 220., [(0, 0)]), ("standing, 55 mph", 55, 300., [(0, 0)]),
                                 ("stops with 1, 30 mph", 30, 28., [(0, 30), (3, 30), (16.4, 0)]), ("stops with 2, 30 mph", 30, 28., [(0, 30), (3, 30), (9.7, 0)]),
                                 ("stops with 3, 45 mph", 45, 38., [(0, 45), (3, 45), (9.7, 0)]),
                                 ("slow line, 12 mph", 12, 12., [(0, 12), (3, 12), (7, 0)])):
      ends = []
      for on in (False, True):
        with patch.object(lead_ease, "STOOD", lead_ease.STOOD if on else 10 ** 9):
          r = simulate(Scenario(name, ego * MPH, gap, [(t, v * MPH) for t, v in lead], detect=120., duration=45.), sonata(), smooth=SmoothStops(limo=True))
        since = next(t for t, _, v, _, _, _ in r.trace if v < 10 * MPH)
        times = [next((t for t, _, v, _, _, _ in r.trace if t >= since and v < mph * MPH), 99.0) - since for mph in (5, 2, 0.05)]
        ends.append((times, r.min_gap, max(-a for t, _, _, _, a, _ in r.trace if t >= since), r.collided))
      (t0, g0, b0, _), (t1, g1, b1, hit) = ends
      parts = " -> ".join(f"{a:.1f}/{b - a:.1f}/{c - b:.1f}" for a, b, c in (t0, t1))
      print(f"{name:22s} 10-5/5-2/2-0 mph {parts} s, stands {g0:.1f} -> {g1:.1f} m behind, hardest {b0:.2f} -> {b1:.2f}")
      total = [total[0] + t0[-1], total[1] + t1[-1]]
      assert not hit and g1 > 4.0 and g1 > g0 - 1.5 and b1 < b0 + 0.15, name
    assert total[1] < total[0]
