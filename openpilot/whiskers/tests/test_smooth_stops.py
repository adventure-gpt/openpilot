"""Smoother Stops: what it changes, what it never changes, and what it costs in stopping distance, in the closed loop of lead_scenarios."""
import contextlib
import itertools
import unittest
from unittest import mock

import numpy as np

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from opendbc.car.structs import car
from openpilot.tools.whiskers.lead_scenarios import MPH, Messages, Scenario, simulate, sonata
from openpilot.whiskers.long_extras import LongExtras
from openpilot.selfdrive.controls.lib.longcontrol import LongControl, LongCtrlState
from openpilot.whiskers import smooth_stops
from openpilot.whiskers.smooth_stops import (HALT, HARD, HARD_TO_THE_END, ROLL_ROOM, ROLL_TIME, STANDS_FLICKER, STANDS_GOES, START_JERK, SmoothStops,
                                             lead_is_close)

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
    for kwargs in ({"planned": -HARD_TO_THE_END - 0.1}, {"fcw": True}, {"close": True}):
      s = SmoothStops()
      run(s, 3.0, -1.0, 100)
      self.assertEqual(run(s, 0.3, -1.0, **kwargs), -1.0, kwargs)
      self.assertEqual(run(s, 0.3, -1.0), -1.0, f"and for the rest of the stop: {kwargs}")
    s = SmoothStops()
    run(s, 3.0, -1.0, 100)
    self.assertEqual(run(s, 0.3, -HARD - 0.5), -HARD - 0.5)

  def test_a_firm_stop_ends_softly_too(self):
    """0000003d 1:21: the plan asked for up to 2.4 on the way to a sign, and so the car had no soft end and no limo stop"""
    s = SmoothStops(limo=True)
    for v, planned in ((3.2, -2.35), (2.6, -2.3), (2.1, -2.2)):
      self.assertEqual(run(s, v, planned, 20), planned, "as asked while it is hard")
    run(s, 1.2, -1.4, 30)
    self.assertFalse(s.off or s.urgent)
    self.assertGreater(run(s, 0.6, -1.2, 30), -0.9)
    s.update(0.4, -0.8, -0.8, False, False, stopping=True)
    self.assertTrue(s.rolls_in)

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


def last_meters(limo: bool, slope: float = 0.0, close: bool = False, plan: float = -0.6) -> tuple[float, float, float]:
  """The Sonata's own brakes as measured on 2026-12-30: rolling slowly it slows by half of what is asked, and told to stop it adds 0.6 m/s^2 within
  0.25 s. The speed is read 0.3 s late: 0.10 m/s when the body came to rest from 0.3 m/s^2. slope: m/s^2, downhill is positive.
  The hardest braking of the last 0.4 m/s, how far it goes from 1.5 m/s on, and how fast it still was when told"""
  control, smooth, v, seen, x, told, hardest, told_at = LongControl(sonata()), SmoothStops(limo=limo), 1.5, 1.5, 0.0, 0.0, 0.0, 0.0
  for _ in range(1500):
    seen += (v - seen) * DT_CTRL / 0.3
    state = car.CarState(vEgo=seen, aEgo=plan)
    wanted = float(control.update(True, state, plan, seen < 0.3, (-3.5, 2.0)))
    stopping = control.long_control_state == LongCtrlState.stopping
    out = smooth.update(seen, wanted, plan, False, close, stopping=stopping, pitch=-slope / 9.81)
    tell = (stopping or smooth.halting) and not smooth.rolls_in
    told_at = v if tell and told == 0.0 else told_at
    told = told + DT_CTRL if tell else 0.0
    braking = -out * float(np.interp(v, [0.0, 0.3, 1.0], [0.45, 0.45, 0.85])) + 0.6 * float(np.clip((told - 0.05) / 0.2, 0.0, 1.0)) - slope
    hardest = max(hardest, braking) if v < 0.4 else 0.0
    v, x = max(v - braking * DT_CTRL, 0.0), x + v * DT_CTRL
    if v == 0.0:
      break
  assert v == 0.0, "it never stops"
  return hardest, x, told_at


def measured(limo_end: bool, plan: float, slope: float = 0.0, idle: float = 0.0) -> tuple[float, float, float, float]:
  """The same with the brakes as fitted to 17 stops of 2026-12-29 to 31: 0.15 s of delay and a lag of 0.35 s, from 4 m/s on. The hardest braking felt below
  1 mph, that when it comes to rest, how far it goes, and how long it rolls at under 1 mph. limo_end: before the letting off looked ahead.
  idle: m/s^2, the engine's push at walking pace, in place of the braking being weaker there. In 23 stops it was 0 to 0.5"""
  old = {"BRAKES_LATE": 0.0, "MOST_EXTRA": 0.25, "BACK": 3.0, "CARRY": ((0.0, 1.0), (0.0, 0.0))}
  with mock.patch.multiple(smooth_stops, **old) if limo_end else contextlib.nullcontext():
    smooth, v, seen, braking, x, told, hardest, rolls = SmoothStops(limo=True), 4.0, 4.0, plan, 0.0, 0.0, 0.0, 0.0
    late = [plan] * 16
    for _ in range(3000):
      seen += (v - seen) * 0.1
      stopping = v < 0.3
      late.append(-smooth.update(seen, -plan, -plan, False, False, stopping=stopping, a_ego=-braking))
      told = told + DT_CTRL if stopping and not smooth.rolls_in else 0.0
      comes = late[-16] - float(np.interp(v, [0.3, 0.6], [idle, 0.3 * idle])) if idle else late[-16] * float(np.interp(v, [0.0, 0.3, 1.0], [0.5, 0.5, 1.0]))
      goal = comes + 0.6 * float(np.clip((told - 0.05) / 0.2, 0.0, 1.0)) - slope
      braking += (goal - braking) * DT_CTRL / 0.35
      v, x = max(v - braking * DT_CTRL, 0.0), x + v * DT_CTRL
      hardest = max(hardest, braking) if v < 0.5 else 0.0
      rolls += DT_CTRL * (v < 0.5)
      if v == 0.0:
        return hardest, braking, x, rolls
  raise AssertionError("it never stops")


LETS_GO = ((0.3, 0.4, 0.5, 0.6, 0.8, 1.3, 1.6, 2.0), (1.0, 0.8, 0.67, 0.5, 0.33, 0.33, 0.25, 0.3))  # s since 0.5 m/s, share of the braking that is left


def lets_go(plan: float, offset: float = 0.0, carry: bool = True) -> tuple[float, float, float, float]:
  """From 2 m/s on with brakes that let go by themselves, as in 13 of 15 stops of 2026-12-31 to 2027-01-01, whatever was asked for and whatever the slope.
  offset: m/s^2 that the car slows more than asked. What it slows with at 0.5 m/s and at 0.16, the seconds from 0.5 to the limo stop's 0.07, and the meters"""
  with contextlib.nullcontext() if carry else mock.patch.object(smooth_stops, "CARRY", ((0.0, 1.0), (0.0, 0.0))):
    smooth, v, lag, x, slow = SmoothStops(limo=True), 2.0, plan, 0.0, 0.0
    late, at = [plan] * 16, {}
    for _ in range(1500):
      braking = (lag + offset) * float(np.interp(slow, *LETS_GO))
      late.append(-smooth.update(v, -plan, -plan, False, False, stopping=v < 0.28, a_ego=-braking))
      lag += (late[-16] - lag) * DT_CTRL / 0.35
      v, x, slow = v - braking * DT_CTRL, x + v * DT_CTRL, slow + DT_CTRL * (v < 0.5)
      for mark in (0.5, 0.16):
        if v < mark:
          at.setdefault(mark, braking)
      if v < smooth_stops.STANDS:
        return at[0.5], at[0.16], slow, x
  raise AssertionError("it never stops")


class TestArrives(unittest.TestCase):
  """00000054 4:24, a red light: it came to 1 mph with 0.5 m/s^2, the brakes let go, and it crawled for 2 s"""
  def test_fast_enough_not_to_crawl(self):
    for plan in (0.8, 1.0, 1.3, 1.6):
      (before, rested, crawled, x_before), (arrives, rest, rolls, x) = lets_go(plan, carry=False), lets_go(plan)
      print(f"plan {plan}: at 0.5 m/s {before:.2f} -> {arrives:.2f}, {crawled:.1f} -> {rolls:.1f} s from there, {x - x_before:+.2f} m, then {rest:.2f}")
      self.assertGreater(arrives, 0.7)
      self.assertLess(arrives, 0.95)
      self.assertLess(rolls, 1.0)
      self.assertLess(rest, max(0.65, rested + 0.01), "the driver's own foot: 0.67")
      self.assertLess(-0.5, x - x_before)
      self.assertLess(x, x_before + 0.01)
    self.assertGreater(lets_go(0.8, carry=False)[2], 1.3, "what this is for")

  def test_not_harder_where_the_car_slows_enough(self):
    """In some stops it slows with up to 0.5 more than asked, and then more would be the jolt"""
    for offset in (0.3, 0.5):
      for plan in (1.0, 1.3, 1.6):
        before, after = lets_go(plan, offset, carry=False), lets_go(plan, offset)
        self.assertLess(after[0], max(before[0] + 0.1, 1.05), (offset, plan))
        self.assertLess(after[1], max(before[1] + 0.1, 0.7), (offset, plan))

  def test_never_more_than_the_plan_and_only_with_the_limo_stop(self):
    for limo, plan, asked in ((True, 0.5, 0.5), (True, 1.2, 0.8), (False, 1.2, 0.55)):
      s = SmoothStops(limo=limo)
      run(s, 2.5, -plan, 50)
      for _ in range(40):
        out = s.update(0.7, -plan, -plan, False, False, a_ego=-0.5)
      self.assertAlmostEqual(-out, asked, delta=0.06, msg=f"{limo} {plan}")


class TestLateBrakes(unittest.TestCase):
  def test_softer_at_the_end_of_ordinary_stops(self):
    """0000003d 6:24: 1.0 asked for at 1 m/s, and the car still slowed down with 1.1 at walking pace"""
    for plan in (0.6, 1.0, 1.3, 1.6, 1.9):
      (before, rest_before, x_before, _), (after, rest, x, _) = measured(True, plan), measured(False, plan)
      print(f"plan {plan}: below 1 mph {before:.2f} -> {after:.2f}, at rest {rest_before:.2f} -> {rest:.2f} m/s^2, {x - x_before:+.2f} m")
      self.assertLessEqual(after, before + 0.01, "0.6 goes through as it is")
      if plan >= 1.0:
        self.assertLess(after, 0.9 * before)  # 0.8 without CARRY
      self.assertLess(rest, rest_before + 0.05)
      self.assertLess(x - x_before, 0.2)

  def test_it_stops_downhill_too(self):
    for slope in (0.1, 0.25, 0.4):
      (before, _, x_before, _), (after, _, x, _) = measured(True, 1.0, slope), measured(False, 1.0, slope)
      self.assertLessEqual(after, before + 0.01, slope)
      self.assertLess(x - x_before, MAX_LONGER, slope)  # 0.32 m at 4 % that the car's own hill compensation, which the recordings show, leaves out

  def test_it_does_not_crawl(self):
    """00000042 0:44: 2.1 s and 0.56 m at under 1.1 mph, and the car gained speed there with the brakes on"""
    for idle in (0.01, 0.2, 0.3, 0.4, 0.5):
      for plan in (0.8, 1.0, 1.3, 1.6):
        with mock.patch.object(smooth_stops, "LAZY_BUILD", 0.0):
          _, rest_before, x_before, before = measured(False, plan, idle=idle)
        _, rest, x, rolls = measured(False, plan, idle=idle)
        print(f"plan {plan}, idle push {idle}: {before:.1f} -> {rolls:.1f} s under 1 mph, at rest {rest_before:.2f} -> {rest:.2f}, {x - x_before:+.2f} m")
        self.assertLessEqual(rolls, before)
        self.assertLess(rolls, 2.5)
        self.assertLessEqual(x, x_before)
        self.assertLess(rest, max(rest_before + 0.05, 0.5))
        if before > 2.3:
          self.assertLess(rolls, 0.8 * before)

  def test_a_car_that_slows_down_gets_no_more(self):
    s = SmoothStops(limo=True)
    for k in range(200):
      s.update(max(0.59 - 0.35 * k * DT_CTRL, 0.0), -1.0, -1.0, False, False, stopping=True)
      self.assertEqual(s.more, 0.0, k)

  def test_the_brakes_do_not_come_back_as_it_stops(self):
    s = SmoothStops()
    v, last, outs = 2.5, -1.3, []
    while v > 0.1:
      last = s.update(v, -1.3, -1.3, False, False)
      outs.append(last)
      v += last * DT_CTRL
    self.assertTrue(s.enough)
    self.assertLess(max(a - b for a, b in itertools.pairwise(outs)), smooth_stops.BACK * DT_CTRL + 1e-9)


class TestLimoStop(unittest.TestCase):
  def test_no_grab(self):
    before, x_before, _ = last_meters(False)
    after, x, told_at = last_meters(True)
    print(f"braking felt at the end {before:.2f} -> {after:.2f} m/s^2, {x - x_before:.2f} m further")
    self.assertGreater(before, 0.75)
    self.assertLess(after, 0.35)  # 0.29 without CARRY: this model of the brakes, older than LETS_GO, arrives a little faster with it
    self.assertLess(told_at, 0.1)
    self.assertLess(x - x_before, 0.3)

  def test_it_still_stops_downhill(self):
    """where the light braking hardly slows the car it is told after a third of a meter, and still doesn't stop harder than before"""
    for slope in (0.05, 0.1, 0.15, 0.2, 0.25):
      before, x_before, _ = last_meters(False, slope=slope)
      after, x, _ = last_meters(True, slope=slope)
      print(f"downhill {slope:.2f}: {before:.2f} -> {after:.2f} m/s^2, {x - x_before:.2f} m further")
      self.assertLess(after, before)
      self.assertLess(x - x_before, ROLL_ROOM + 0.1)

  def test_uphill_it_is_told_at_once(self):
    """or it could roll back between standing and being held"""
    for pitch, waits in ((0.0, True), (0.03, True), (0.06, False)):
      s = SmoothStops(limo=True)
      s.update(0.28, -0.45, -0.45, False, False, stopping=True, pitch=pitch)
      self.assertEqual(s.rolls_in, waits, pitch)

  def test_the_controllers_own_ramp_is_no_emergency(self):
    s = SmoothStops(limo=True)
    for k in range(190):
      out = s.update(0.15, max(-0.45 - k * DT_CTRL, -2.01), -0.45, False, False, stopping=True)
      self.assertTrue(s.rolls_in, k)
      self.assertGreater(out, -0.5 - smooth_stops.LAZY_MOST)  # this car doesn't slow down at all

  def test_told_at_once_when_it_matters(self):
    self.assertAlmostEqual(last_meters(True, close=True)[2], last_meters(False, close=True)[2])
    for urgent in ({"fcw": True}, {"close": True}, {"planned": -HARD_TO_THE_END - 0.1}):
      s = SmoothStops(limo=True)
      s.update(0.28, -0.5, urgent.get("planned", -0.5), urgent.get("fcw", False), urgent.get("close", False), stopping=True)
      self.assertFalse(s.rolls_in, urgent)
      s.update(0.28, -0.5, -0.5, False, False, stopping=True)
      self.assertFalse(s.rolls_in, f"and for the rest of the stop: {urgent}")

  def test_not_for_long_and_only_once(self):
    s = SmoothStops(limo=True)
    for limit, v in ((ROLL_TIME, 0.1), (ROLL_ROOM / 0.4, 0.4)):
      s.update(1.0, -0.5, -0.5, False, False)
      frames = 0
      while frames < 1000:
        s.update(v, -0.5, -0.5, False, False, stopping=True)
        if not s.rolls_in:
          break
        frames += 1
      self.assertAlmostEqual(frames * DT_CTRL, limit, delta=0.05)
      s.update(v, -0.5, -0.5, False, False, stopping=True)
      self.assertFalse(s.rolls_in)

  def test_a_flicker_of_the_plan_lets_nothing_go(self):
    """0000021, 38:08: off for 0.3 s at 0.19 m/s, with up to +0.05 asked"""
    s = SmoothStops(limo=True)
    run_in = [s.update(0.28, -0.45, -0.45, False, False, stopping=True) for _ in range(20)]
    for _ in range(30):
      self.assertLess(s.update(0.19, 0.05, 0.05, False, False), -0.4)
      self.assertTrue(s.halting and s.rolls_in)
    for _ in range(60):
      out = s.update(0.19, 0.05, 0.05, False, False)
    self.assertFalse(s.halting, "not for longer than a flicker")
    self.assertGreater(out, run_in[-1])

  def stand(self, close: bool) -> tuple[SmoothStops, LongControl]:
    """Longer than HALT, with the brakes clamped"""
    s, control = SmoothStops(limo=True), LongControl(sonata())
    for _ in range(int((HALT + 2.0) / DT_CTRL)):
      self.hold(s, control, True, 0.0, close)
    self.assertLess(s.out, -1.9)
    return s, control

  def hold(self, s: SmoothStops, control: LongControl, stop: bool, planned: float, close: bool = False, lead_goes: bool = False) -> float:
    CS = car.CarState(vEgo=0.0, aEgo=0.0, standstill=True)
    wanted = control.update(True, CS, planned, stop, (-3.5, 2.0))
    return s.update(0.0, wanted, planned, False, close, stopping=control.long_control_state == LongCtrlState.stopping, lead_goes=lead_goes)

  def test_a_flicker_while_it_stands_lets_nothing_go(self):
    """0000000d, 15:52 to 16:16: six times in 25 s behind a standing car the brakes let go and came back within 2 s"""
    for close, lead_goes in itertools.product((False, True), repeat=2):
      s, control = self.stand(close)
      for _ in range(3):
        outs = [self.hold(s, control, False, 0.1, close, lead_goes) for _ in range(10)]
        outs += [self.hold(s, control, True, 0.0, close, lead_goes) for _ in range(300)]
        self.assertLess(max(outs), -1.9, (close, lead_goes))
        self.assertTrue(s.halting)

  def test_a_start_from_a_stand_is_not_held(self):
    for close in (False, True):
      s, control = self.stand(close)
      self.assertGreaterEqual(self.hold(s, control, False, STANDS_GOES + 0.05, close, True), 0.0, "a plan that means it goes at once")
      s, control = self.stand(close)
      outs = [self.hold(s, control, False, 0.1, close, True) for _ in range(30)]
      self.assertLessEqual(sum(out < 0.0 for out in outs) * DT_CTRL, STANDS_FLICKER + 0.01)

  def test_driving_off_is_never_held(self):
    for goes in ({"planned": 0.3}, {"lead_goes": True}):
      s = SmoothStops(limo=True)
      for _ in range(20):
        s.update(0.05, -0.45, -0.45, False, False, stopping=True)
      s.update(0.05, 0.3, goes.get("planned", 0.1), False, False, lead_goes=goes.get("lead_goes", False))
      self.assertFalse(s.halting, goes)
    s = SmoothStops(limo=True)
    for _ in range(500):
      s.update(0.0, -0.45, -0.45, False, False, stopping=True)
    for _ in range(round(STANDS_FLICKER / DT_CTRL) + 1):  # no longer than a flicker
      s.update(0.0, 0.05, 0.05, False, False)
    self.assertFalse(s.halting, "it has stood for long: this is the start")

  def test_gaining_speed_on_a_slope(self):
    s = SmoothStops(limo=True)
    for v in (0.28, 0.2, 0.22):
      s.update(v, -0.45, -0.45, False, False, stopping=True)
      self.assertTrue(s.rolls_in)
    s.update(0.24, -0.45, -0.45, False, False, stopping=True)
    self.assertFalse(s.rolls_in)

  def test_off(self):
    s = SmoothStops()
    s.update(0.28, -0.45, -0.45, False, False, stopping=True)
    self.assertFalse(s.halting or s.rolls_in)

  def test_only_to_stop(self):
    s = SmoothStops(limo=True)
    s.update(0.28, -0.5, -0.5, False, False)
    self.assertFalse(s.rolls_in)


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
        with_it = simulate(s, sonata(), points=points, smooth=SmoothStops(limo=True))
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
    Params().put_bool("WhiskersDashDistance", False, block=True)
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
    CS = car.CarState(vEgo=0.3, aEgo=-0.8)
    self.assertGreater(extras.accel(self.sm(), CS, -0.8, True), -0.8)
    self.assertEqual(extras.accel(self.sm(d=3.0), CS, -0.8, True), -0.8)
    self.assertEqual(extras.accel(self.sm(), CS, -0.8, False), -0.8)

  def test_the_car_is_told_once_it_stands(self):
    Params().put_bool("WhiskersSmoothStops", True, block=True)
    for on in (True, False):
      Params().put_bool("WhiskersLimoStop", on, block=True)
      extras = LongExtras(sonata(), Params())
      self.assertEqual(extras.limo, on)
      extras.accel(self.sm(), car.CarState(vEgo=0.28), -0.45, True, True)
      self.assertEqual(extras.stop_state(LongCtrlState.stopping), LongCtrlState.pid if on else LongCtrlState.stopping)
      extras.accel(self.sm(), car.CarState(vEgo=0.05), -0.45, True, True)
      self.assertEqual(extras.stop_state(LongCtrlState.stopping), LongCtrlState.stopping)
      extras.accel(self.sm(a_target=0.05), car.CarState(vEgo=0.05), 0.05, True, False)
      self.assertEqual(extras.stop_state(LongCtrlState.pid), LongCtrlState.stopping if on else LongCtrlState.pid)
      extras.accel(self.sm(), car.CarState(vEgo=0.28), -0.45, False, False)  # the driver takes over
      self.assertEqual(extras.stop_state(LongCtrlState.off), LongCtrlState.off)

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
