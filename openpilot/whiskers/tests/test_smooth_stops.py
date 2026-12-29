"""Smoother Stops: what it changes, what it never changes, and what it costs in stopping distance, in the closed loop of lead_scenarios."""
import itertools
import unittest

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from opendbc.car.structs import car
from openpilot.tools.whiskers.lead_scenarios import MPH, Messages, Scenario, simulate, sonata
from openpilot.whiskers.long_extras import LongExtras
from openpilot.whiskers.smooth_stops import HARD, START_JERK, SmoothStops, lead_is_close

MAX_LONGER = 0.5  # m, what the softening may add to a stop, lag and all. The count inside SmoothStops is 0.25


def run(smooth: SmoothStops, v: float, wanted: float, frames: int = 1, planned: float | None = None, fcw: bool = False, close: bool = False) -> float:
  for _ in range(frames):
    out = smooth.update(v, wanted, wanted if planned is None else planned, fcw, close)
  return out


class TestSmoothStops(unittest.TestCase):
  def test_above_the_last_meters_nothing_changes(self):
    s = SmoothStops()
    for v in (30.0, 8.0, 2.0):
      for wanted in (-1.5, -0.3, 0.0):
        self.assertEqual(s.update(v, wanted, wanted, False, False), wanted)

  def test_lets_off_at_the_end(self):
    s = SmoothStops()
    run(s, 3.0, -0.8, 100)
    self.assertGreater(run(s, 0.4, -0.8), -0.8)
    self.assertLessEqual(run(s, 0.4, -0.8), 0.0)

  def test_never_more_braking_than_asked(self):
    s = SmoothStops()
    for k in range(300):
      v, wanted = max(2.0 - k * 0.01, 0.1), -0.2 - (k % 7) * 0.2
      self.assertGreaterEqual(s.update(v, wanted, wanted, False, False), wanted)

  def test_stays_out_of_emergencies(self):
    for kwargs in ({"planned": -HARD - 0.1}, {"fcw": True}, {"close": True}):
      s = SmoothStops()
      run(s, 3.0, -1.0, 100)
      self.assertEqual(run(s, 0.3, -1.0, **kwargs), -1.0, kwargs)
      self.assertEqual(run(s, 0.3, -1.0), -1.0, f"and for the rest of the stop: {kwargs}")
    s = SmoothStops()
    run(s, 3.0, -1.0, 100)
    self.assertEqual(run(s, 0.3, -HARD - 0.5), -HARD - 0.5)

  def test_next_stop_is_smooth_again(self):
    s = SmoothStops()
    run(s, 0.3, -1.0, fcw=True)
    run(s, 4.0, -0.8, 100)
    self.assertGreater(run(s, 0.4, -0.8, 30), -0.8)  # after a second the extra distance is used up, and it is as asked again

  def test_start_builds_up_gently_but_braking_is_at_once(self):
    s = SmoothStops()
    run(s, 0.0, -2.0, 100)
    outs = [s.update(0.5, 1.5, 1.5, False, False) for _ in range(100)]
    self.assertLessEqual(outs[0], START_JERK * DT_CTRL + 1e-9)
    self.assertLessEqual(max(b - a for a, b in itertools.pairwise(outs)), START_JERK * DT_CTRL + 1e-9)
    self.assertAlmostEqual(outs[-1], 1.5)
    self.assertEqual(run(s, 4.0, -1.5), -1.5)

  def test_no_second_lurch_when_standing(self):
    s = SmoothStops()
    run(s, 0.3, -0.4)
    outs = [s.update(0.0, -2.0, -2.0, False, False) for _ in range(200)]
    self.assertLess(max(a - b for a, b in itertools.pairwise(outs)), 0.02)
    self.assertEqual(outs[-1], -2.0)

  def test_close(self):
    self.assertTrue(lead_is_close(3.0, 0.0))
    self.assertTrue(lead_is_close(10.0, 5.0))
    self.assertFalse(lead_is_close(6.0, 0.5))
    self.assertFalse(lead_is_close(9.0, 3.2))  # the usual stop behind a car: within 3 s, and with 1 m/s^2 it stands 4 m away
    self.assertTrue(lead_is_close(6.0, 3.2))
    self.assertFalse(lead_is_close(6.0, -1.0))


def end_decel(trace) -> float:
  """The braking when the car came to a stop, m/s^2: in the last frame above a crawl, however the speed gets from there to nothing"""
  return next((-a for (_, _, v, _, a, _), (_, _, after, _, _, _) in itertools.pairwise(trace) if v > 0.05 >= after), 0.0)


def stops() -> list[Scenario]:
  out = [Scenario(f"traffic stops at {d} m/s^2 from {mph} mph", mph * MPH, 34., [(0, mph * MPH), (5, mph * MPH), (5 + mph * MPH / d, 0)], duration=45.)
         for mph in (10, 25, 45) for d in (1.0, 2.0, 3.0)]
  out += [Scenario(f"stopped car seen early, {mph} mph", mph * MPH, 220., [(0, 0)], detect=200., duration=45.) for mph in (15, 30, 45)]
  out += [Scenario("creeping", 10 * MPH, 8., [(0, 10 * MPH), (4, 10 * MPH), (7, 0), (14, 0), (18, 10 * MPH)], duration=35.),
          Scenario("stopped car revealed 40 m ahead", 45 * MPH, 40., [(0, 0)])]
  return out


class TestClosedLoop(unittest.TestCase):
  def test_longer_by_little_and_softer(self):
    """The real planner and LongControl against the plant of lead_scenarios, with the delays fitted to public Sonata drives"""
    softer = total = 0
    for points in (True, False):
      for s in stops():
        without = simulate(s, sonata(), points=points)
        with_it = simulate(s, sonata(), points=points, smooth=SmoothStops())
        longer = without.min_gap - with_it.min_gap
        print(f"{s.name:45s} points {points!s:5s} closest {without.min_gap:5.2f} -> {with_it.min_gap:5.2f} m, at the stop " +
              f"{end_decel(without.trace):.2f} -> {end_decel(with_it.trace):.2f} m/s^2, impact {without.impact_mph:.1f} -> {with_it.impact_mph:.1f}")
        self.assertLess(longer, MAX_LONGER, s.name)
        self.assertLess(with_it.impact_mph - without.impact_mph, 0.3, s.name)
        if not without.collided and end_decel(without.trace) > 0.5:
          total += 1
          softer += end_decel(with_it.trace) < end_decel(without.trace) - 0.05
    print(f"softer at the stop in {softer} of {total} stops that ended above 0.5 m/s^2")
    self.assertGreaterEqual(softer, total // 2)


class TestController(OpenpilotTestCase):
  """What controlsd does with it"""

  def sm(self, d: float = 6.0, v_rel: float = 0.0, a_target: float = -0.8) -> Messages:
    sm = Messages()
    state = log.RadarState()
    state.leadOne.present, state.leadOne.dRel, state.leadOne.vRel = True, d, v_rel
    sm.receive(radarState=state, longitudinalPlan=log.LongitudinalPlan(aTarget=a_target), selfdriveState=log.SelfdriveState())
    return sm

  def test_off(self):
    Params().put_bool("WhiskersSmoothStops", False, block=True)
    extras = LongExtras(sonata(), Params())
    self.assertEqual(extras.services, [])
    self.assertEqual(extras.accel(None, None, -0.8, True), -0.8)
    hud = car.CarControl.HUDControl.new_message()
    before = hud.to_dict()
    extras.hud(None, hud)
    self.assertEqual(hud.to_dict(), before)

  def test_on(self):
    Params().put_bool("WhiskersSmoothStops", True, block=True)
    extras = LongExtras(sonata(), Params())
    self.assertEqual(extras.services, ["radarState"])
    CS = car.CarState(vEgo=0.4)
    self.assertGreater(extras.accel(self.sm(), CS, -0.8, True), -0.8)
    self.assertEqual(extras.accel(self.sm(d=3.0), CS, -0.8, True), -0.8)
    self.assertEqual(extras.accel(self.sm(), CS, -0.8, False), -0.8)

  def test_stale_radar_changes_nothing(self):
    Params().put_bool("WhiskersSmoothStops", True, block=True)
    extras = LongExtras(sonata(), Params())
    for key in ("alive", "valid"):
      sm = self.sm()
      getattr(sm, key)['radarState'] = False
      self.assertEqual(extras.accel(sm, car.CarState(vEgo=0.4), -0.8, True), -0.8, key)

  def test_a_failure_switches_it_off(self):
    Params().put_bool("WhiskersSmoothStops", True, block=True)
    extras = LongExtras(sonata(), Params())
    self.assertEqual(extras.accel({}, car.CarState(), -0.8, True), -0.8)
    self.assertIsNone(extras.smooth)

  def test_needs_openpilot_longitudinal(self):
    Params().put_bool("WhiskersSmoothStops", True, block=True)
    CP = sonata()
    CP.openpilotLongitudinalControl = False
    self.assertIsNone(LongExtras(CP, Params()).smooth)


if __name__ == "__main__":
  unittest.main()
