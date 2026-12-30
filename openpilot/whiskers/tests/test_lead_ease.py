import unittest
from unittest.mock import patch
from types import SimpleNamespace

from openpilot.common.realtime import DT_MDL
from openpilot.tools.whiskers.lead_scenarios import MPH, Scenario, simulate, sonata
from openpilot.whiskers import lead_ease
from openpilot.whiskers.lead_ease import SURE_SOON, CutIn, LeadEase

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


def cut_in(planned: float, frames: int = 40, after: bool = False, v: float = 27.0, other: dict | None = None, **lead) -> float:
  rule = CutIn(DT_MDL)
  car = {"present": True, "modelProb": 0.97, "dRel": 26.0, "vLead": 28.0, "aLeadK": 0.0}
  leads = [SimpleNamespace(**(car | lead)), SimpleNamespace(**(car | (other or {"present": False})))]
  return [rule.update(v, leads, after, planned) for _ in range(frames)][-1]


class TestCutIn(unittest.TestCase):
  def test_room_is_made_gently(self):
    assert abs(cut_in(-1.8) + 0.7) < 0.01
    assert -1.3 < cut_in(-1.8, dRel=20.0) < -0.8
    for planned in (0.5, 0.0, -0.5):
      assert cut_in(planned) == planned, planned

  def test_the_planner_decides(self):
    for what in ({"vLead": 26.0}, {"aLeadK": -1.0}, {"dRel": 15.0}, {"modelProb": 0.6}, {"after": True}, {"v": 10.0, "vLead": 11.0, "dRel": 10.0},
                 {"frames": 2},
                 {"other": {"vLead": 24.0}}, {"dRel": float("nan")}, {"vLead": float("nan")}):
      assert cut_in(-1.8, **what) == -1.8, what

  def test_in_the_closed_loop(self):
    """The real radard, planner and LongControl. A cut-in that drives on is felt less, and one that then brakes is no closer to a crash"""
    print()
    fast = 61 * MPH
    for name, gap, lead, brakes in (("2 mph faster, 26 m", 26., [(0, 63)], False), ("as fast, 26 m", 26., [(0, 61)], False),
                                    ("2 mph faster, 20 m", 20., [(0, 63)], False), ("brakes with 3 after 2 s", 26., [(0, 63), (2, 63), (8, 23)], True),
                                    ("brakes with 5 after 1 s", 26., [(0, 63), (1, 63), (6.6, 0)], True),
                                    ("brakes with 5 after 3 s", 26., [(0, 63), (3, 63), (8.6, 0)], True)):
      for points in (True, False):
        got = []
        for on in (False, True):
          with patch.object(lead_ease, "CUT_IN_FRAMES", lead_ease.CUT_IN_FRAMES if on else 10 ** 9):
            got.append(simulate(Scenario(name, fast, gap, [(t, v * MPH) for t, v in lead], duration=20.), sonata(), points=points))
        r0, r1 = got
        lost = [(fast - min(v for _, _, v, _, _, _ in r.trace)) / MPH for r in got]
        print(f"{name:26s} {'radar' if points else 'camera'} brakes {-r0.max_brake:.2f} -> {-r1.max_brake:.2f}, loses {lost[0]:.1f} -> {lost[1]:.1f} mph, " +
              f"least gap {r0.min_gap:.1f} -> {r1.min_gap:.1f} m, hit {r0.impact_mph:.0f} -> {r1.impact_mph:.0f} mph")
        if brakes:
          assert r1.impact_mph <= r0.impact_mph + 1.0 and r1.min_gap > r0.min_gap - 1.5, name
        else:
          assert not r1.collided and -r1.max_brake < -r0.max_brake + 0.05, name
