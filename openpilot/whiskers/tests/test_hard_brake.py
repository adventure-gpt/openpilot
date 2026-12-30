"""Braking harder than 3.5 m/s^2: only when set up, only when needed, and never past the limit."""
import math
import random
import unittest
from types import SimpleNamespace

import numpy as np

from opendbc.car.hyundai.interface import CarInterface as Hyundai
from opendbc.car.hyundai.values import CAR, HyundaiSafetyFlags
from opendbc.car.honda.interface import CarInterface as Honda
from opendbc.car.honda.values import CAR as HONDA
from opendbc.car.interfaces import ACCEL_MIN
from openpilot.cereal import messaging
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.selfdrived.helpers import ExcessiveActuationCheck
from openpilot.tools.whiskers.lead_scenarios import MPH, Scenario, sonata, simulate
from openpilot.whiskers.hard_brake import (CONFIRM_FRAMES, MIN_LEAD_PROB, RESERVE, RESERVE_BEHIND, STOP_MARGIN, HardBrake, allow_hard_braking, braking_limit,
                                           can_brake_harder, required_decel)
from openpilot.whiskers.lead_braking import Seen

NO_LEAD: dict = {}


def lead(d_rel: float, v_lead: float = 0.0, a_lead: float = 0.0, prob: float = 0.99) -> dict:
  return {"present": True, "modelProb": prob, "dRel": d_rel, "vLead": v_lead, "aLeadK": a_lead}


def radar(one: dict = NO_LEAD, two: dict = NO_LEAD):
  message = messaging.new_message("radarState")
  message.radarState.leadOne, message.radarState.leadTwo = one, two
  return message.radarState


def closest(v, a, d, v_lead, a_lead, delay, decel) -> float:
  """The smallest gap when the car keeps its acceleration for the delay and then brakes at a constant rate."""
  dt, t, gap = 0.002, 0.0, d
  best = d
  while v > 0 and t < 60:
    accel = a if t < delay else -decel
    v, v_lead = max(v + accel * dt, 0.0), max(v_lead + min(a_lead, 0.0) * dt, 0.0)
    gap += (v_lead - v) * dt
    best, t = min(best, gap), t + dt
    if v <= v_lead and a_lead >= 0 and t > delay:
      break
  return best


class TestRequiredDecel(unittest.TestCase):
  def test_against_simulation(self):
    """Braking at the answer keeps the margin, and a little less doesn't"""
    rng, checked = random.Random(0), 0
    for _ in range(400):
      v, a, d = rng.uniform(5, 35), rng.uniform(-3.5, 1), rng.uniform(5, 150)
      v_lead, a_lead = rng.choice([0.0, rng.uniform(0, 30)]), rng.choice([0.0, rng.uniform(-8, 0)])
      delay = rng.uniform(0.1, 0.6)
      need = required_decel(v, a, d, v_lead, a_lead, delay)
      if not 0.5 < need < 12:
        continue
      checked += 1
      state = (v, a, d, v_lead, a_lead, delay)
      self.assertGreater(closest(*state, need), STOP_MARGIN - 0.15, (state, need))
      self.assertLess(closest(*state, need * 0.95), STOP_MARGIN, (state, need))
    self.assertGreater(checked, 150)

  def test_edges(self):
    self.assertEqual(0.0, required_decel(20, 0, 50, 25, 0, 0.5))  # pulling away
    self.assertEqual(0.0, required_decel(0.1, -3.0, 5, 0, 0, 0.5))  # already stopping
    self.assertEqual(math.inf, required_decel(20, 0, 5, 0, 0, 0.5))  # no room left at all
    self.assertEqual(required_decel(20, 0, 50, 10, 0, 0.5), required_decel(20, 0, 50, 10, 3.0, 0.5))  # never counts on the lead speeding up


class TestHardBrake(unittest.TestCase):
  CP = sonata(strong=True)

  def run_law(self, *frames, limit=-6.0, v_ego=20.0, a_ego=0.0) -> list:
    law = HardBrake(self.CP, limit)
    return [law.update(v_ego, a_ego, frame) for frame in frames]

  def test_silent_while_the_usual_limit_is_enough(self):
    delay = self.CP.longitudinalActuatorDelay + DT_MDL
    for d in range(10, 200, 2):
      need = required_decel(20, 0, d, 0, 0, delay)
      out = self.run_law(*[radar(lead(d))] * CONFIRM_FRAMES)[-1]
      if need <= -ACCEL_MIN:
        self.assertIsNone(out, d)
      else:
        self.assertAlmostEqual(out, max(-need * RESERVE, -6.0))
        self.assertLess(out, ACCEL_MIN)

  def test_more_until_the_car_brakes_that_hard(self):
    """Only for a car that a sensor measures"""
    delay = self.CP.longitudinalActuatorDelay + DT_MDL
    measured = lead(55.0) | {"radar": True, "radarTrackId": 7}
    for a_ego, seen, reserve in ((0.0, measured, RESERVE_BEHIND), (-2.0, measured, RESERVE_BEHIND), (-5.5, measured, RESERVE), (0.0, lead(55.0), RESERVE)):
      need = required_decel(20.0, a_ego, 55.0, 0.0, 0.0, delay)
      out = self.run_law(*[radar(seen)] * CONFIRM_FRAMES, a_ego=a_ego)[-1]
      if need > -ACCEL_MIN:
        self.assertAlmostEqual(out, max(-need * reserve, -6.0), places=5)
      else:  # what calls for it stays the same
        self.assertIsNone(out)

  def test_off_by_default(self):
    for CP in (sonata(), Honda.get_non_essential_params(HONDA.HONDA_CIVIC_2022)):
      self.assertEqual(braking_limit(CP), ACCEL_MIN)
      law = HardBrake(CP, braking_limit(CP))
      self.assertFalse(law.enabled)
      self.assertEqual([None] * 20, [law.update(30.0, 0.0, radar(lead(15.0))) for _ in range(20)])

  def test_needs_every_recent_frame(self):
    close, far = radar(lead(30)), radar(lead(150))
    self.assertEqual([None] * (CONFIRM_FRAMES - 1), self.run_law(*[close] * (CONFIRM_FRAMES - 1)))
    self.assertIsNotNone(self.run_law(*[close] * CONFIRM_FRAMES)[-1])
    # one frame that says there is room, or no lead at all, starts the count over
    for gap in (far, radar()):
      self.assertEqual([None] * (2 * CONFIRM_FRAMES - 1), self.run_law(*[close] * (CONFIRM_FRAMES - 1), gap, *[close] * (CONFIRM_FRAMES - 1)))
    # the mildest frame decides how hard
    d = 48
    mild, harder = self.run_law(*[radar(lead(d))] * 4)[-1], self.run_law(*[radar(lead(d))] * 3, radar(lead(20)))[-1]
    self.assertEqual(mild, harder)

  def test_radar_alone_never_counts(self):
    self.assertEqual([None] * 10, self.run_law(*[radar(lead(30, prob=0.0))] * 10))
    self.assertEqual([None] * 10, self.run_law(*[radar(lead(30, prob=MIN_LEAD_PROB - 0.01))] * 10))

  def test_second_lead_counts(self):
    self.assertIsNotNone(self.run_law(*[radar(lead(80, 20.0), lead(35))] * CONFIRM_FRAMES)[-1])

  def test_braking_seen_in_the_speed(self):
    """The camera reports 0.5 m/s^2 while the nearest car's speed falls with 5: that counts, for that car only, and never less than the camera's"""
    def last(one, two, braking):
      CP = sonata()
      law = HardBrake(CP, -6.0)
      return [law.update(20.0, 0.0, radar(one, two), seen=Seen(braking)) for _ in range(CONFIRM_FRAMES)][-1]
    near = lead(30.0, 16.0, -0.5)
    assert last(near, NO_LEAD, 0.0) is None
    assert last(near, NO_LEAD, 5.0) < ACCEL_MIN
    assert last(NO_LEAD, near, 5.0) is None
    hard = lead(30.0, 16.0, -5.0)
    assert last(hard, NO_LEAD, 0.0) == last(hard, NO_LEAD, 3.0) == last(near, NO_LEAD, 5.0)

  def test_it_holds_on_until_we_are_as_slow(self):
    """Close behind a car that has braked hard the camera model says 15 m when it is 8, and the braking that would have been enough was eased off"""
    def asked(after: bool, present: bool = True, v: float = 9.0, v_lead: float = 2.5, sensor: bool = False) -> list[float | None]:
      brake = HardBrake(sonata(strong=True), braking_limit(sonata(strong=True)))
      for _ in range(CONFIRM_FRAMES):
        first = brake.update(14.0, -4.5, radar(lead(19.0, 5.0, -5.0)), seen=Seen(5.0, 0.0, 0.0, True))
      assert first is not None and first < -4.5
      ahead = radar({**lead(40.0, v_lead), "present": present, "radar": sensor})
      return [first, *(brake.update(v, -4.5, ahead, seen=Seen(0.0, 0.0, 0.0, after)) for _ in range(20))]
    held = asked(True)
    assert all(a is not None for a in held) and held[-1] < held[0] + 0.4
    assert asked(False)[1] is None, "we are as slow, or it is another car"
    assert asked(True, present=False)[1] is None
    assert asked(True, v_lead=7.0)[1] is None, "it drives on"
    assert asked(True, v=2.5)[1] is None, "the usual limit is enough from here"
    assert asked(True, sensor=True)[1] is None, "a sensor measures the distance, and it is enough"

  def test_it_never_begins_by_holding(self):
    brake = HardBrake(sonata(strong=True), braking_limit(sonata(strong=True)))
    assert all(brake.update(14.0, 0.0, radar(lead(40.0, 12.0, 0.0)), seen=Seen(3.0, 0.0, 0.0, True)) is None for _ in range(20))

  def test_at_least_what_it_takes(self):
    """The lead planner's gentle start isn't waited for, but a car just over the threshold for a moment is no reason for a jab, and nothing goes past 3.5"""
    def asked(braking: float, frames: int, planned: float = -0.5, gap: float = 34.0) -> list[float]:
      brake = HardBrake(sonata(strong=False), ACCEL_MIN)
      one = radar(lead(gap, 17.0, -0.5)).leadOne
      return [brake.least(19.8, -0.3, one, Seen(braking, 0.0, 0.0, braking > 0.0), planned) for _ in range(frames)]
    assert asked(4.5, 10)[-1] < -2.5
    assert min(np.diff([-0.5, *asked(4.5, 10)])) > -0.51, "not at one blow"
    assert min(asked(2.6, 6)) > -1.6
    assert asked(0.0, 10) == [-0.5] * 10
    assert asked(4.5, 10, planned=-3.4)[-1] <= -3.4
    assert min(asked(6.0, 30, gap=12.0)) == ACCEL_MIN

  def test_never_below_the_limit(self):
    for d in (3, 10, 30, 45):
      self.assertGreaterEqual(self.run_law(*[radar(lead(d))] * 10)[-1], -6.0)


class TestSetup(unittest.TestCase):
  def test_who_can(self):
    CP = sonata()
    self.assertTrue(can_brake_harder(CP))
    allow_hard_braking(CP)
    self.assertTrue(CP.safetyConfigs[-1].safetyParam & HyundaiSafetyFlags.STRONG_BRAKING)
    self.assertEqual(braking_limit(CP), -6.0)
    # what other processes read from the CarParams param
    self.assertEqual(braking_limit(CP.as_reader()), -6.0)

    fingerprint = {i: {} for i in range(8)}
    stock_scc = Hyundai.get_params(CAR.HYUNDAI_SONATA, fingerprint, [], alpha_long=False, is_release=False, docs=False)
    can_fd = Hyundai.get_params(CAR.HYUNDAI_IONIQ_5, fingerprint, [], alpha_long=True, is_release=False, docs=False)
    honda = Honda.get_params(HONDA.HONDA_CIVIC_2022, fingerprint, [], alpha_long=True, is_release=False, docs=False)
    for CP in (stock_scc, can_fd, honda):
      before = CP.safetyConfigs[-1].safetyParam
      allow_hard_braking(CP)
      self.assertEqual(before, CP.safetyConfigs[-1].safetyParam)
      self.assertEqual(braking_limit(CP), ACCEL_MIN)

  def test_excessive_actuation(self):
    def fires(limit, accel, aeb=False):
      check = ExcessiveActuationCheck(limit)
      CS = SimpleNamespace(aEgo=accel, vEgo=20.0, steeringPressed=False, stockAeb=aeb)
      pose = SimpleNamespace(acceleration=SimpleNamespace(x=accel), angular_velocity=SimpleNamespace(yaw=0.0))
      sm = {'carControl': SimpleNamespace(longActive=True, latActive=False), 'vehicleParameters': SimpleNamespace(roll=0.0, valid=True),
            'controlsState': SimpleNamespace(curvature=0.0)}
      return any(check.update(sm, CS, pose) is not None for _ in range(300))

    self.assertFalse(fires(ACCEL_MIN, -6.9))
    self.assertTrue(fires(ACCEL_MIN, -7.1))  # as upstream
    self.assertFalse(fires(-6.0, -7.5))
    self.assertTrue(fires(-6.0, -9.6))
    for limit in (ACCEL_MIN, -6.0):
      self.assertFalse(fires(limit, -10.0, aeb=True))  # the car's own emergency braking
      self.assertTrue(fires(limit, 4.1))


class TestDrive(unittest.TestCase):
  """The real planner and control loop against a simulated Sonata"""

  def test_ordinary_drives_are_identical(self):
    for s in (Scenario("stopped", 45 * MPH, 200., [(0, 0)], detect=110.), Scenario("traffic", 45 * MPH, 45., [(0, 45 * MPH), (4, 45 * MPH), (12, 0.)]),
              Scenario("following", 30.0, 60., [(0, 30.), (5, 30.), (10, 22.), (20, 30.)])):
      usual, strong = simulate(s, sonata()), simulate(s, sonata(strong=True))
      self.assertFalse(strong.hard_braking)
      np.testing.assert_array_equal(usual.trace, strong.trace)

  def test_stops_where_the_usual_limit_does_not(self):
    s = Scenario("revealed", 45 * MPH, 65., [(0, 0)])
    usual, strong = simulate(s, sonata()), simulate(s, sonata(strong=True))
    self.assertTrue(usual.collided)
    self.assertFalse(strong.collided)
    self.assertTrue(strong.hard_braking)
    self.assertGreater(strong.min_gap, 1.0)
    self.assertGreaterEqual(strong.max_brake, -6.0)


if __name__ == "__main__":
  unittest.main()
