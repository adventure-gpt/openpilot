"""Stopped and slow leads with WhiskersPilot longitudinal on the Sonata: no collision that braking could have avoided."""
import unittest
from concurrent.futures import ProcessPoolExecutor

from openpilot.common.parameterized import parameterized
from openpilot.tools.whiskers.lead_scenarios import MPH, Scenario, avoidable, compare_cards, load_card, print_scorecard, scenarios, scorecard, simulate, sonata


class TestLeadScenarios(unittest.TestCase):
  @parameterized.expand(scenarios(), ids=lambda s: s.name)
  def test_no_avoidable_collision(self, s):
    CP = sonata()
    r = simulate(s, CP)
    assert not (r.collided and avoidable(s, CP)), f"avoidable collision at {r.impact_mph:.0f} mph"

  def test_camera_only(self):
    """A Sonata whose radar doesn't report objects. The camera's errors cost distance, and a stopped car seen in good time is still no problem"""
    for s in [s for s in scenarios() if s.name.startswith(("stopped car ahead", "slow car ahead", "cut-in", "creeping"))]:
      for strong in (False, True):
        r = simulate(s, sonata(strong), points=False)
        assert not r.collided, (s.name, strong)
        assert r.min_gap < simulate(s, sonata(strong)).min_gap, s.name

  def test_scorecard_matches_the_reference(self):
    """A change to radard, the planner or the MPC that moves an impact speed has to be looked at, and saved with --save-reference."""
    with ProcessPoolExecutor(4) as pool:
      card = scorecard(pool.map)
    print_scorecard(card)
    changes = compare_cards(load_card(), card)
    assert not changes, "\n".join(f"{name}: {test} s: {before:.1f} -> {now:.1f} mph" for name, test, before, now in changes)

  def test_stopped_leads_are_really_exercised(self):
    """Most scenarios must be avoidable, or the test above would pass by excusing everything."""
    CP = sonata()
    assert sum(avoidable(s, CP) for s in scenarios()) >= 0.7 * len(scenarios())
    assert not avoidable(Scenario("", 45 * MPH, 40., [(0, 0)]), CP)

  def test_parked_car_is_hit_when_never_seen(self):
    """The simulation can fail: a lead that is never detected is a collision at speed."""
    r = simulate(Scenario("", 45 * MPH, 100., [(0, 0)], detect=0.))
    assert r.collided and r.impact_mph > 40

  def test_all_personalities_stop(self):
    for personality in (0, 1, 2):
      r = simulate(Scenario("", 45 * MPH, 200., [(0, 0)], detect=110., personality=personality))
      assert not r.collided and r.stopped_gap is not None and r.stopped_gap > 2


if __name__ == "__main__":
  unittest.main()
