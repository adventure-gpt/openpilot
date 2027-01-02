"""Stopped and slow leads with WhiskersPilot longitudinal on the Sonata: no collision that braking could have avoided."""
import unittest
from unittest.mock import patch

from openpilot.common.parameterized import parameterized
from openpilot.tools.whiskers.lead_scenarios import MPH, Scenario, avoidable, scenarios, simulate, sonata


class TestLeadScenarios(unittest.TestCase):
  @parameterized.expand(scenarios(), ids=lambda s: s.name)
  def test_no_avoidable_collision(self, s):
    CP = sonata()
    r = simulate(s, CP)
    assert not (r.collided and avoidable(s, CP)), f"avoidable collision at {r.impact_mph:.0f} mph"

  def test_camera_only(self):
    """A Sonata whose radar doesn't report objects. The camera's errors cost distance, and a stopped car seen in good time is still no problem.
    Where they cost next to nothing, More Room Behind Cars can end up a little farther away: it checks the camera's speed against the distance.
    Closer at Low Speed is for a car that the radar measures, so the distances are compared without it."""
    for s in [s for s in scenarios() if s.name.startswith(("stopped car ahead", "slow car ahead", "cut-in", "creeping"))]:
      for strong in (False, True):
        r = simulate(s, sonata(strong), points=False)
        assert not r.collided, (s.name, strong)
        assert not simulate(s, sonata(strong)).collided, (s.name, strong)
        with patch("openpilot.whiskers.close_follow.LESS", 0.0):
          assert r.min_gap < simulate(s, sonata(strong)).min_gap + 0.25, s.name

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
