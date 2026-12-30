import unittest
from types import SimpleNamespace

import numpy as np

from openpilot.cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc
from openpilot.whiskers.lead_braking import FRAMES, HARDEST, NOTHING, Followed, LeadBraking, Seen, Shrinking, SourcesBraking


def lead(gap: float, speed: float, prob: float = 0.99, present: bool = True):
  return SimpleNamespace(present=present, modelProb=prob, dRel=gap, vLead=speed)


def follow(braking: float, seconds: float = 2.0, v: float = 20.0, gap: float = 37.0, noise: float = 0.0, seed: int = 0) -> list[float]:
  """What it says from the moment on that the car ahead begins to brake, after two seconds at our speed"""
  rng, rule, said, speed = np.random.default_rng(seed), LeadBraking(DT_MDL), [], v
  for k in range(int((2.0 + seconds) / DT_MDL)):
    if k * DT_MDL >= 2.0:
      speed = max(speed - braking * DT_MDL, 0.0)
    gap += (speed - v) * DT_MDL
    out = rule.update(lead(gap, speed + noise * rng.standard_normal()), v)
    if k * DT_MDL >= 2.0:
      said.append(out)
  return said


class TestShrinking(unittest.TestCase):
  @staticmethod
  def said(v: float, true: float, camera: float, gap: float = 110.0, seconds: float = 1.5, noise: float = 0.0, radar: bool = False) -> list[float]:
    rng, rule, out = np.random.default_rng(0), Shrinking(DT_MDL), []
    for _ in range(int(seconds / DT_MDL)):
      gap += (true - v) * DT_MDL
      out.append(rule.update(SimpleNamespace(present=True, radar=radar, modelProb=0.8, dRel=gap + noise * rng.standard_normal(), vLead=camera), v))
    return out

  def test_a_standing_car_that_looks_like_a_moving_one(self):
    out = self.said(24.5, 0.0, 17.0)
    first = next(k for k, x in enumerate(out) if x > 0.0) * DT_MDL
    assert first < 0.9 and abs(out[-1] - 14.0) < 0.1, (first, out[-1])

  def test_only_then(self):
    for what in ({"v": 24.5, "true": 0.0, "camera": 23.0}, {"v": 24.5, "true": 15.0, "camera": 17.0}, {"v": 15.0, "true": 0.0, "camera": 9.0},
                 {"v": 24.5, "true": 0.0, "camera": 17.0, "radar": True}, {"v": 24.5, "true": 0.0, "camera": 17.0, "noise": 4.0},
                 {"v": 24.5, "true": 0.0, "camera": 3.0}):
      assert max(self.said(**what)) == 0.0, what

  def test_it_fades(self):
    rule, gap = Shrinking(DT_MDL), 110.0
    for _ in range(25):
      gap -= 24.5 * DT_MDL
      rule.update(SimpleNamespace(present=True, radar=False, modelProb=0.8, dRel=gap, vLead=17.0), 24.5)
    before = rule.slower
    after = rule.update(SimpleNamespace(present=True, radar=False, modelProb=0.8, dRel=gap + 10.0, vLead=17.0), 24.5)
    assert before - 0.5 < after < before
    assert rule.update(SimpleNamespace(present=False, radar=False, modelProb=0.0, dRel=0.0, vLead=0.0), 24.5) == 0.0


class TestLeadBraking(unittest.TestCase):
  def test_hard_braking_within_a_second(self):
    for braking in (4.0, 6.0):
      said = follow(braking)
      first = next(k for k, a in enumerate(said) if a > 0.0) * DT_MDL
      assert first < 0.7, (braking, first)
      assert abs(said[FRAMES + 2] - braking) < 0.2

  def test_easy_braking_is_the_cameras(self):
    for braking in (0.0, 1.0, 2.0):
      assert max(follow(braking)) == 0.0, braking

  def test_a_noisy_speed_is_no_braking(self):
    for seed in range(20):
      assert max(follow(0.0, seconds=20.0, noise=0.25, seed=seed)) == 0.0, seed

  def test_not_for_another_car_or_a_guess(self):
    rule = LeadBraking(DT_MDL)
    for k in range(FRAMES):
      rule.update(lead(37.0, 20.0 - 4.0 * k * DT_MDL), 20.0)
    assert rule.active
    for other in (lead(20.0, 17.0), lead(37.0, 12.0), lead(37.0, 17.0, prob=0.6), lead(0.0, 0.0, present=False), lead(float("nan"), 17.0)):
      rule = LeadBraking(DT_MDL)
      for k in range(FRAMES):
        rule.update(lead(37.0, 20.0 - 4.0 * k * DT_MDL), 20.0)
      assert rule.update(other, 20.0) == 0.0 and not rule.active, other

  def test_far_away_or_faster_or_nearly_standing(self):
    for v, gap, speed in ((20.0, 60.0, 19.0), (15.0, 30.0, 22.0), (3.0, 6.0, 5.0)):
      rule = LeadBraking(DT_MDL)
      assert max(rule.update(lead(gap, speed - 4.0 * k * DT_MDL), v) for k in range(FRAMES + 4)) == 0.0, v

  def test_never_more_than_a_car_can(self):
    rule = LeadBraking(DT_MDL)
    assert max(rule.update(lead(37.0, 25.0 - 15.0 * k * DT_MDL), 24.0) for k in range(FRAMES + 4)) == HARDEST

  def test_the_cars_own_camera_is_late(self):
    """Its list still says 20 m/s while the driving model sees that car lose speed: that counts, but not for another car, and not without the list"""
    def said(gap, radar):
      rule, out = SourcesBraking(DT_MDL), NOTHING
      for k in range(FRAMES):
        model = log.ModelDataV2.new_message()
        model.velocity.x = [20.0]
        view = model.init("leadsV3", 1)[0]
        view.prob, view.x, view.v = 0.99, [38.52], [20.0 - 4.0 * k * DT_MDL]
        lead_one = log.RadarState.LeadData.new_message(present=True, radar=radar, modelProb=0.99, dRel=gap, vLead=20.0)
        out = rule.update(lead_one, model, 20.0)
      return out
    braking, slower, *_ = said(37.0, True)
    self.assertAlmostEqual(braking, 4.0, delta=0.1)
    self.assertAlmostEqual(slower, 3.0, delta=0.1)
    assert said(37.0, False) == said(20.0, True) == NOTHING
    assert SourcesBraking(DT_MDL).update(log.RadarState.LeadData.new_message(), log.ModelDataV2.new_message(), 20.0) == NOTHING

  def test_a_view_that_puts_itself_right_is_no_braking(self):
    """Drive 00000021, 40:55: the view fell from 19.5 to 16.6 m/s in 0.4 s, on a car that the sensor had at 17.5 all along"""
    def most(views, falls: float = 0.0, late: bool = False, says: float = 0.0) -> float:
      rule, out = SourcesBraking(DT_MDL, late=late), []
      for k, speed in enumerate([20.2] * 8 + views):
        model = log.ModelDataV2.new_message()
        model.velocity.x = [17.6]
        view = model.init("leadsV3", 1)[0]
        view.prob, view.x, view.v = 1.0, [41.0], [speed]
        measured = 17.55 - falls * max(k - 14, 0) * DT_MDL
        lead_one = log.RadarState.LeadData.new_message(present=True, radar=True, modelProb=1.0, dRel=37.5, vLead=measured, aLeadK=says)
        out.append(rule.update(lead_one, model, 17.6).braking)
      return max(out)
    recorded = [19.5, 19.4, 18.8, 18.4, 18.1, 17.8, 17.7, 16.8, 16.7, 17.0, 17.1, 17.0, 17.1, 17.3, 16.8, 17.4, 17.3, 17.0]
    assert most(recorded, says=-0.5) == 0.0
    assert most(recorded, says=-1.5) > 2.5, "the radar sees it brake, too"
    assert most(recorded, late=True) > 2.5, "the list of the car's own camera is late: the view has to do"
    assert most([19.5 - 0.2 * k for k in range(40)], falls=4.0) > 3.0, "it really brakes"

  def test_a_car_that_brakes_hard_does_not_drive_off(self):
    """Close behind it the camera model said for two seconds that it was 16 m away and gained speed, while it stood 3 m ahead (simulated, 45 mph)"""
    rule, v, gap, speed = Followed(DT_MDL), 18.0, 30.0, 12.0
    for k in range(60):
      v, speed, gap = max(v - 5.0 * DT_MDL, 0.0), max(speed - 6.0 * DT_MDL, 0.0), gap + (speed - v) * DT_MDL
      says = lead(max(gap, 16.0), speed if k < 40 else 0.3 * (k - 40))
      seen = rule.update(says, 6.0 if k < 35 else 0.0, says.vLead, v)
      assert seen.after and abs(says.dRel - seen.nearer - gap) < 5.0, (k, seen, gap)
    assert seen.nearer > 3.0 and says.vLead - seen.slower < 2.1
    assert rule.update(lead(45.0, 15.0), 0.0, 15.0, v) == NOTHING, "another car"
    assert not rule.update(lead(0.0, 0.0, present=False), 0.0, 0.0, v).after

  def test_it_ends_when_we_are_as_slow(self):
    rule = Followed(DT_MDL)
    assert rule.update(lead(20.0, 8.0), 4.0, 8.0, 12.0).after
    assert rule.update(lead(20.0, 8.0), 0.0, 8.0, 7.5) == NOTHING

  def test_the_planner_counts_on_it(self):
    """The camera says 0.5 m/s^2 while the car ahead brakes with 4: with the braking from its speed the planner asks for more, without it nothing changes"""
    asked = {}
    for braking in (0.0, 4.0):
      mpc = LongitudinalMpc()
      radar = log.RadarState.new_message()
      radar.leadOne = {"present": True, "dRel": 30.0, "vLead": 16.0, "vLeadK": 16.0, "aLeadK": -0.5, "aLeadTau": 0.3, "modelProb": 0.4}
      for _ in range(10):
        mpc.set_weights(True, personality=log.LongitudinalPersonality.standard)
        mpc.set_cur_state(20.0, 0.0)
        mpc.update(None, radar, seen=Seen(braking))
      asked[braking] = float(mpc.a_solution[1])
    assert asked[4.0] < asked[0.0] - 0.2, asked


if __name__ == "__main__":
  unittest.main()
