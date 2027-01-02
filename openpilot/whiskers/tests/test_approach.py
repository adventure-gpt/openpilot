"""One rule for stops, curves, cars ahead and clear road (approach.py), alone and inside the real planner and LongControl."""
import contextlib
import copy
import itertools
import math
import unittest
from unittest import mock
from dataclasses import replace

import numpy as np

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_T_FOLLOW
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner, get_cruise_accel
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.approach_check import Recording
from openpilot.tools.whiskers.lead_scenarios import MPH, Scenario, simulate, sonata
from openpilot.whiskers import approach, driving_mode
from openpilot.whiskers.approach import HARDEST, Approach, Bend, Line, PlannerApproach, Settings, World
from openpilot.whiskers.departures import WAITING, WaitingForGas

T = np.array(ModelConstants.T_IDXS)
ONLY = {name: Settings(**{other: other == name for other in Settings.PARAMS}) for name in Settings.PARAMS}


def plan_to_stop(v: float, distance: float) -> tuple[np.ndarray, np.ndarray]:
  """The model's plan: an even slowdown that stands after this many meters."""
  if v < 0.05 or distance < 0.05:
    return np.zeros(len(T)), np.zeros(len(T))
  a = v ** 2 / (2 * distance)
  t = np.minimum(T, v / a)
  return v * t - a * t ** 2 / 2, v - a * t


def world(v: float, **kwargs) -> World:
  return World(**{"v": v, "a_model": 0.0, "v_set": 20.0, "x": v * T, "speeds": np.full(len(T), v), "yaw_rates": np.zeros(len(T)), **kwargs})


def known(v: float, **kwargs) -> World:
  """The same where the map knows the road, and has nothing on it."""
  return world(v, **{"reach": 1000.0, **kwargs})


def bend(v: float, radius: float, distance: float, **kwargs) -> World:
  return world(v, yaw_rates=np.where(v * T >= distance, v / radius, 0.0), **kwargs)


class Car:
  """A car that follows what it is asked with the Sonata's lag."""

  def __init__(self, v: float, settings: Settings | None = None):
    self.rule, self.v, self.a, self.x, self.t = Approach(settings or Settings(), DT_MDL), v, 0.0, 0.0, 0.0
    self.asked: list[float] = []
    self.speeds: list[float] = []
    self.weak = 0.0  # m/s^2 that the brakes give less at walking pace

  def step(self, w: World, planned: float) -> float:
    w = replace(w, a=self.a) if w.a == 0.0 else w
    least = self.rule.floor(w)
    planned = planned if least is None else max(planned, least)
    out = self.rule.cap(w, planned)
    self.asked.append(out)
    goal = min(out, -0.3) if self.rule.hold else out
    if self.weak:
      goal += min(self.weak, max(-goal, 0.0)) * float(np.interp(self.v, [0.1, 0.5, 2.0, 3.5], [0.0, 1.0, 1.0, 0.0]))
    self.a += (goal - self.a) * DT_MDL / 0.4
    self.v = max(self.v + self.a * DT_MDL, 0.0)
    self.a = max(self.a, 0.0) if self.v == 0.0 else self.a
    self.x += self.v * DT_MDL
    self.t += DT_MDL
    return out


class TestStop(unittest.TestCase):
  def roll_through(self, settings: Settings, line: float = 60.0, slowest: float = 0.6) -> tuple[Car, float]:
    """The model plans the stop, but wants to go on again before the car stands. Returns the car and its lowest speed."""
    car, lowest, going = Car(12.0, settings), 12.0, False
    while car.t < 30.0:
      going = going or car.v < slowest
      x, speeds = plan_to_stop(car.v, line - car.x)
      w = world(car.v) if going else world(car.v, x=x, speeds=speeds)
      if going:
        w = world(car.v, x=np.cumsum(np.full(len(T), 0.5)), speeds=car.v + T)
      planned = 0.8 if going else -car.v ** 2 / (2 * max(line - car.x, 0.5))
      car.step(w, planned)
      lowest = min(lowest, car.v)
    return car, lowest

  def test_rolling_stop_becomes_a_complete_one(self):
    off, slowest = self.roll_through(Settings(stop=False, even=False))
    assert slowest > 0.1 and off.v > 5.0, "the car has to roll through without the setting, or this tests nothing"
    car, slowest = self.roll_through(ONLY["stop"])
    assert slowest == 0.0 and car.v == 0.0 and car.rule.hold
    assert abs(car.x - 60.0) < 3.0
    assert min(car.asked) >= -approach.HARDEST

  def test_a_plan_to_roll_through_is_a_stop(self):
    """As at a stop sign of the first drives: the plan never went below 1.6 m/s, and the car rolled through at 4 mph."""
    car = Car(7.5, ONLY["stop"])
    while car.t < 25.0:
      left = 40.0 - car.x
      x, speeds = plan_to_stop(car.v, left + 1.7)
      low = speeds < 1.7
      speeds = np.where(low, 1.7 + 0.8 * (T - T[low.argmax()]), speeds) if low.any() and left > 0.0 else speeds if left > 0.0 else car.v + 0.8 * T
      x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
      car.step(world(car.v, x=x, speeds=speeds), -0.6 if car.v > 1.7 and left > 0.0 else 0.6)
    assert car.v == 0.0 and car.rule.hold and abs(car.x - 40.0) < 4.0, car.x

  def test_creeping_up_to_the_line_doesnt_stop_short(self):
    """In the first row now, 14 m before the line: the car moves up to it first."""
    car = Car(1.0, ONLY["stop"])
    while car.t < 25.0:
      left = max(14.0 - car.x, 0.0)
      x, speeds = plan_to_stop(max(car.v, 0.05), left)
      car.step(world(car.v, x=x, speeds=speeds), float(np.clip(0.4 * (min(3.0, math.sqrt(1.2 * left)) - car.v), -1.0, 0.8)))
    assert car.v == 0.0 and car.rule.hold and 10.5 < car.x < 15.0, car.x

  def test_pulling_away_slowly_is_no_stop(self):
    for push in (0.3, 0.8):
      rule = Approach(ONLY["stop"], DT_MDL)
      rule.cap(world(3.0), 0.0)
      for v in np.arange(0.3, 6.0, push * DT_MDL):
        assert rule.cap(world(float(v), x=v * T + push * T ** 2 / 2, speeds=v + push * T), push) == push, v

  def test_only_the_gas_pedal_releases_it(self):
    car, _ = self.roll_through(ONLY["stop"])
    for _ in range(1200):
      assert car.step(world(0.0, x=T ** 2, speeds=2 * T), 1.5) < 0.0
    assert car.rule.hold and car.v == 0.0
    car.rule.reset(0.5, gas=True)
    assert not car.rule.hold
    # and the same line doesn't stop the car again as soon as the pedal is let go
    x, speeds = plan_to_stop(1.0, 1.0)
    for _ in range(20):
      car.rule.cap(world(1.0, x=x, speeds=speeds), 0.5)
    assert not car.rule.hold and car.rule.stop_at is None

  def test_never_held_while_rolling(self):
    """Holding above 0.3 m/s would clamp the brakes."""
    car = Car(8.0, ONLY["stop"])
    while car.t < 15.0:
      x, speeds = plan_to_stop(car.v, 30.0 - car.x)
      before = car.v
      car.step(world(car.v, x=x, speeds=speeds), -car.v ** 2 / (2 * max(30.0 - car.x, 0.5)))
      assert not car.rule.hold or before < approach.STANDING or before == 0.0
    assert car.rule.hold

  def test_stop_and_go_is_left_alone(self):
    """Behind a car the lead planner and the model go on by themselves."""
    rule = Approach(ONLY["stop"], DT_MDL)
    for v in [*np.linspace(8, 0, 100), *np.zeros(200)]:
      x, speeds = plan_to_stop(v, 4 * v)
      rule.cap(world(v, x=x, speeds=speeds, leads=((4 * v + 5.0, 0.0),)), -0.5 if v else 0.0)
      assert not rule.hold and rule.stop_at is None
    assert rule.cap(world(0.0, x=T, speeds=np.ones(len(T)), leads=((6.0, 1.0),)), 0.7) == 0.7

  def test_camera_loses_the_standing_car_for_a_moment(self):
    """It did on the first drives, for up to 1.4 s at a time. That is no stop of our own."""
    rule = Approach(ONLY["stop"], DT_MDL)
    still = {"x": np.zeros(len(T)), "speeds": np.zeros(len(T))}
    rule.cap(world(3.0), 0.0)
    for i in range(600):
      rule.cap(world(0.0, leads=((6.0, 0.0),) if i % 40 < 10 else (), **still), 0.0)
      assert not rule.hold and rule.stop_at is None, i
    for _ in range(100):  # gone for good, and the model still wants to stand: now it is the first row
      rule.cap(world(0.0, **still), 0.0)
    assert rule.hold

  def test_far_behind_a_standing_car_is_a_queue(self):
    """It stopped 11 to 24 m behind the car ahead and stood until the gas pedal. Unless the map has a line between them, or that car only crosses"""
    def stand(gap: float, lines: tuple = (), seen_from: int = 0) -> Approach:
      rule = Approach(ONLY["stop"], DT_MDL)
      for i, v in enumerate([*np.linspace(8, 0, 100), *np.zeros(40)]):
        x, speeds = plan_to_stop(v, 2 * v)
        rule.cap(world(v, x=x, speeds=speeds, leads=((2 * v + gap, 0.0),) if i >= seen_from else (), lines=lines), -0.5 if v else 0.0)
      return rule
    for gap in (11.0, 16.0, 24.0):
      rule = stand(gap)
      assert not rule.hold, gap
      for i in range(60):  # it drives off, and ours goes with it as soon as the model wants to
        ahead = gap + 0.75 * (i * DT_MDL) ** 2
        wants = 0.4 if i > 20 else 0.0
        out = rule.cap(world(0.0, x=T * wants, speeds=np.ones(len(T)) * wants, leads=((ahead, 1.5 * i * DT_MDL),)), wants)
        assert not rule.hold
      assert out > 0.3, (gap, out)
    rule = Approach(ONLY["stop"], DT_MDL)
    for i, v in enumerate([*np.linspace(8, 0, 100), *np.zeros(100)]):  # the measured distance jumps back and forth as ours comes to a stop
      x, speeds = plan_to_stop(v, 2 * v)
      gap = 12.5 if i in (92, 93) or i > 96 else 18.0
      rule.cap(world(v, x=x, speeds=speeds, leads=((2 * v + gap, 0.0),)), -0.5 if v else 0.0)
    assert not rule.hold
    assert stand(30.0).hold
    assert stand(16.0, lines=(Line(6.0),)).hold
    assert stand(16.0, seen_from=95).hold

  def test_second_in_line_stops_again_at_the_line(self):
    rule = Approach(ONLY["stop"], DT_MDL)
    for v in [*np.linspace(5, 0, 100), *np.zeros(40)]:
      x, speeds = plan_to_stop(v, 2 * v)
      rule.cap(world(v, x=x, speeds=speeds, leads=((2 * v + 5.0, 0.0),)), -0.5 if v else 0.0)
    assert not rule.hold
    # the car ahead goes, this one moves up, and stands in the first row
    for v in [*np.linspace(0, 2, 40), *np.linspace(2, 0, 40), *np.zeros(20)]:
      x, speeds = plan_to_stop(v, 2 * v)
      rule.cap(world(v, x=x, speeds=speeds), -0.3)
    assert rule.hold

  def test_second_at_a_stop_sign_moves_up_to_the_line(self):
    """The plan of a car that sets off is slowest where the car is. That isn't the line, also with the map's sign up to 15 m too far, or 6 m too near"""
    for off, before in ((0.0, 0.0), (0.0, 3.0), (8.0, 0.0), (15.0, 0.0), (-6.0, 0.0)):  # before: m that the car ahead stands before the line
      with self.subTest(off=off, before=before):
        car, line, back, lead = Car(5.0, ONLY["stop"]), 25.0, 25.0 - before - 4.7, 0.0  # back: the bumper of the car ahead
        while car.t < 30.0:
          lead = min(max(car.t - 12.0, 0.0), 10.0)
          back += lead * DT_MDL
          gap = back - car.x
          if car.t < 12.0:
            x, speeds = plan_to_stop(car.v, max(gap - 6.0, 0.0))
            planned = -car.v ** 2 / (2 * max(gap - 6.0, 0.5))
          else:
            x, speeds, planned = car.v * T + T ** 2 / 2, car.v + T, min(2.0, 0.6 * (gap - 6.0))
          car.step(world(car.v, x=x, speeds=speeds, leads=((gap, lead),), lead_accels=(0.0,), lines=(Line(line + off - car.x),), reach=1000.0), planned)
          assert car.t < 12.1 or car.asked[-1] <= approach.UP_GAS
        assert car.v == 0.0 and car.rule.hold, car.v
        assert line - 7.0 + min(off, 0.0) < car.x < line, car.x
        assert min(car.asked[int(13 / DT_MDL):]) > -1.7, min(car.asked[int(13 / DT_MDL):])

  def test_third_at_a_stop_sign(self):
    """It moves up behind the car ahead, which stands once more, and isn't held there"""
    car, back, lead, stood = Car(5.0, ONLY["stop"]), 14.0, 0.0, False
    while car.t < 45.0:
      moves = 12.0 < car.t < 16.0 or car.t > 25.0
      lead = 1.5 if moves and car.t < 16.0 else min(max(car.t - 25.0, 0.0), 10.0) if moves else 0.0
      back += lead * DT_MDL
      gap = back - car.x
      left = max(gap - 6.0, 0.0)
      x, speeds = (car.v * T + T ** 2 / 2, car.v + T) if moves else plan_to_stop(car.v, left)
      planned = float(np.clip(0.6 * left - car.v, -2.0, 2.0))
      car.step(world(car.v, x=x, speeds=speeds, leads=((gap, lead),), lead_accels=(0.0,), lines=(Line(25.0 - car.x),), reach=1000.0), planned)
      stood = stood or (20.0 < car.t < 25.0 and car.v < 0.1)
      assert car.t > 25.0 or not car.rule.hold, car.t
    assert stood and car.v == 0.0 and car.rule.hold and 18.0 < car.x < 25.0, car.x

  def test_it_moves_up_late(self):
    """The model stays for another 20 s after the car ahead has gone. The line is the same then"""
    car = Car(5.0, ONLY["stop"])
    while car.t < 50.0:
      goes = car.t > 32.0
      gap = 20.3 - car.x + max(car.t - 12.0, 0.0) ** 2
      x, speeds = (car.v * T + T ** 2 / 2, car.v + T) if goes else plan_to_stop(car.v, 14.3 - car.x)
      planned = 2.0 if goes else 0.2 if car.t > 12.0 else -car.v ** 2 / (2 * max(14.3 - car.x, 0.5))
      stays = 12.0 < car.t < 32.0
      if stays:  # openpilot's own "stand still"
        car.v = car.a = 0.0
      leads = ((gap, 2 * max(car.t - 12.0, 0.0)),) if gap < 60.0 else ()
      car.step(world(car.v, x=x, speeds=speeds, leads=leads, lead_accels=(0.0,) * len(leads), lines=(Line(25.0 - car.x),), reach=1000.0), planned)
      assert not (stays and car.rule.hold)
    assert car.v == 0.0 and car.rule.hold and 19.0 < car.x < 25.0, car.x
    assert min(car.asked[int(33 / DT_MDL):]) > -1.7

  def test_far_behind_a_car_at_a_light(self):
    """The model stops 20 m behind the car ahead. That is a queue if the map's light is past that car, and a stop of our own if it is before it"""
    for lines, held in (((Line(66.0, "signal"),), False), ((Line(46.0, "signal"),), True)):
      with self.subTest(lines=lines):
        car = Car(8.0, ONLY["stop"])
        while car.t < 25.0:
          goes = car.t > 20.0
          x, speeds = (car.v * T + T ** 2 / 2, car.v + T) if goes else plan_to_stop(car.v, 30.0 - car.x)
          leads = ((50.0 - car.x + max(car.t - 18.0, 0.0) ** 2, 2 * max(car.t - 18.0, 0.0)),)
          there = tuple(replace(line, distance=line.distance - car.x) for line in lines)
          car.step(world(car.v, x=x, speeds=speeds, leads=leads, lead_accels=(0.0,), lines=there, reach=1000.0),
                   1.0 if goes else -car.v ** 2 / (2 * max(30.0 - car.x, 0.5)))
        assert car.rule.hold == held and (car.v > 1.0) != held, (car.v, car.x)

  def test_no_stop_of_its_own_far_behind_a_queue_at_a_light(self):
    """0e 24:30, simulated: it stopped 34 m behind a car that stood at a red light, and still stood there when that one was 280 m away"""
    for light, own in ((75.0, False), (46.0, True)):  # past the car ahead, or before it
      with self.subTest(light=light):
        car = Car(8.0, ONLY["stop"])
        while car.t < 30.0:
          goes = car.t > 24.0  # the car ahead sets off at 22 s
          gap = 64.0 - car.x + max(car.t - 22.0, 0.0) ** 2
          x, speeds = (car.v * T + T ** 2 / 2, car.v + T) if goes else plan_to_stop(car.v, 30.0 - car.x)
          car.step(world(car.v, x=x, speeds=speeds, leads=((gap, 2 * max(car.t - 22.0, 0.0)),), lead_accels=(0.0,),
                         lines=(Line(light - car.x, "signal"),), reach=1000.0),
                   1.0 if goes else -car.v ** 2 / (2 * max(30.0 - car.x, 0.5)))
          if gap < 42.0 and not own:  # while ours still rolls, the model alone decides how far it goes
            assert car.rule.stop_at is None, (car.v, car.x)
        assert car.rule.hold == own and (car.v > 1.0) != own, (car.v, car.x)

  def test_moving_up_ends_with_the_gas_pedal(self):
    rule = Approach(ONLY["stop"], DT_MDL)
    rule.cap(world(3.0), 0.0)
    w = world(0.0, x=T, speeds=np.ones(len(T)), leads=((8.0, 0.0),), lines=(Line(13.0),), reach=1000.0)
    assert rule.cap(w, 2.0) <= approach.UP_GAS and rule.up_to is not None
    rule.reset(0.5, gas=True)
    assert rule.up_to is None
    assert rule.cap(replace(w, v=0.5, leads=((9.0, 2.0),)), 2.0) >= approach.GO_GENTLY and rule.up_to is None

  def test_light_turns_green_on_the_way(self):
    car = Car(12.0, ONLY["stop"])
    for _ in range(40):
      x, speeds = plan_to_stop(car.v, 40.0 - car.x)
      car.step(world(car.v, x=x, speeds=speeds), -1.0)
    assert car.rule.stop_at is not None
    for _ in range(50):
      car.step(world(car.v), 0.5)
    assert car.rule.stop_at is None and car.asked[-1] == 0.5 and car.v > 5.0

  def test_hesitating_at_a_green_light(self):
    """The model slows down to 5 mph although the camera sees green. Nothing is added to that, unless it plans to stand or something else is there"""
    signal, sign = Line(40.0, "signal", sure=False), Line(40.0, "stopSign")

    def drive(slowest=2.3, lines=(signal,), **kwargs):
      car = Car(12.0, Settings(floor=False, calm=False, coast=False))
      for _ in range(60):
        x = 12.0 * T * 0.6
        left = 40.0 - car.x
        speeds = np.interp(x, [0.0, max(left, 1.0)], [car.v, slowest])
        car.step(known(car.v, x=x, speeds=speeds, lines=tuple(replace(line, distance=line.distance - car.x) for line in lines), **kwargs), -0.4)
      return min(car.asked)

    without = drive()
    self.assertLess(without, -0.8)
    self.assertEqual(drive(green=lambda distance: True), -0.4)
    for other in ({"slowest": 0.5}, {"turn": 45.0}, {"busy": True}, {"lines": (sign,)}, {"lines": ()}):
      with self.subTest(**other):
        self.assertAlmostEqual(drive(green=lambda distance: True, **other), drive(**other))

  def from_a_bend_to_a_light(self, **kwargs) -> Car:
    """0000004a 8:36: 30 mph, 130 m before a light. The model plans 17 mph for a bend on the way, and as the car comes closer less and less, and to stand"""
    car = Car(13.4, Settings(floor=False, calm=False, coast=False))
    while car.t < 40.0 and not car.rule.hold:
      left = 130.0 - car.x
      if left > 40.0:
        slowest = float(np.interp(left, (60.0, 85.0), (1.5, 6.0)))
        x = np.linspace(0.0, left, len(T))
        speeds = np.sqrt(np.interp(x, [0.0, left], [car.v ** 2, min(slowest, car.v) ** 2]))
      else:
        x, speeds = plan_to_stop(car.v, max(left, 0.1))
      car.step(known(car.v, x=x, speeds=speeds, lines=(Line(left + 15.0, "signal", sure=False),), **kwargs),
               -0.3 if left > 40.0 else -car.v ** 2 / (2 * max(left, 0.5)))
    return car

  @staticmethod
  def let_go(car: Car) -> float:
    """m/s^2 that the braking becomes less and then more again"""
    asked = -np.array(car.asked[:np.argmax(np.array(car.asked) < -1.2) + 1])
    return float((np.minimum(np.maximum.accumulate(asked), np.maximum.accumulate(asked[::-1])[::-1]) - asked).max())

  def test_no_letting_go_before_a_red_light(self):
    red, without = self.from_a_bend_to_a_light(red=lambda distance: True), self.from_a_bend_to_a_light()
    self.assertGreater(self.let_go(without), 0.2)
    self.assertLess(self.let_go(red), 0.1)
    self.assertLessEqual(-min(red.asked), -min(without.asked) + 0.05)
    for car in (red, without):
      self.assertTrue(car.rule.hold)
      self.assertAlmostEqual(car.x, 130.0, delta=3.0)

  def test_a_red_light_alone_starts_no_early_braking(self):
    """Only braking that is already there goes on. A light that it comes to without a bend is braked for later and firmly, as before"""
    def asked(**kwargs) -> list[float]:
      car = Car(13.0, ONLY["stop"])
      while car.t < 30.0 and not car.rule.hold:
        left = 90.0 - car.x
        x, speeds = plan_to_stop(car.v, max(left, 0.1))
        car.step(known(car.v, x=x, speeds=speeds, lines=(Line(left, "signal", sure=False),), **kwargs), 0.0)
      return car.asked
    self.assertEqual(asked(red=lambda distance: True), asked())

  def test_what_goes_on_ends_with_the_red_light(self):
    rule = Approach(Settings(), DT_MDL)
    w = known(11.0, lines=(Line(80.0, "signal", sure=False),), red=lambda distance: True)
    for change, goes_on in (({}, True), ({"red": lambda distance: False}, False), ({"leads": ((60.0, 5.0),)}, False)):
      rule.kept = 0.6
      self.assertEqual(rule._go_on(replace(w, **change), 0.75, 80.0) == 0.6, goes_on, change)
      self.assertEqual(rule.kept > 0.0, goes_on, change)
    rule.kept = 0.6
    self.assertEqual(rule._go_on(w, 0.5, 80.0), 0.5, "never more than it takes")
    rule._go_on(w, 0.2, 80.0)
    self.assertEqual(rule.kept, 0.0, "the slowdown is over")

  def test_one_frame_starts_no_stop(self):
    rule = Approach(Settings(), DT_MDL)
    x, speeds = plan_to_stop(12.0, 30.0)
    for i in range(200):
      out = rule.cap(world(12.0, x=x, speeds=speeds) if i % 5 == 0 else world(12.0), 0.2)
      assert out == 0.2 and rule.stop_at is None

  def test_stop_sign_on_the_map_makes_a_slow_roll_a_stop(self):
    speeds = np.maximum(10.0 - 1.5 * T, 3.0)
    x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
    where = float(x[speeds.argmin()])
    for signs, expected in (((), False), ((Line(where + 100.0),), False), ((Line(where + 2.0),), True), ((Line(where + 2.0, sure=False),), True)):
      rule = Approach(ONLY["stop"], DT_MDL)
      for _ in range(10):
        rule.cap(world(10.0, x=x, speeds=speeds, lines=signs), -0.5)
      assert (rule.stop_at is not None) == expected, signs

  def test_parked_when_engaged(self):
    """Engaging at a standstill isn't a stop that was made: the car may go."""
    rule = Approach(Settings(), DT_MDL)
    for _ in range(100):
      rule.cap(world(0.0, x=np.zeros(len(T)), speeds=np.zeros(len(T))), 0.0)
    assert not rule.hold


class TestSlower(unittest.TestCase):
  def drive(self, settings: Settings) -> Car:
    """As on the first drives: the plan shows the stop early, the request comes late."""
    car = Car(16.0, settings)
    while car.v > 1.0 and car.t < 40.0:
      left = 150.0 - car.x
      x, speeds = plan_to_stop(car.v, left)
      even = car.v ** 2 / (2 * max(left, 0.5))
      car.step(world(car.v, x=x, speeds=speeds), -even if left < 40.0 else -0.15)
    return car

  def test_earlier_and_softer(self):
    before, after = self.drive(Settings(even=False, stop=False)), self.drive(ONLY["even"])
    assert min(before.asked) < -2.3
    assert min(after.asked) > -1.6
    assert np.abs(np.diff(after.asked)).max() <= approach.JERK_ON * DT_MDL + 1e-6

  def test_hard_braking_of_the_plan_is_not_drawn_out(self):
    """What the planner brakes for more than this wants ends when the planner says so."""
    rule = Approach(ONLY["even"], DT_MDL)
    x, speeds = plan_to_stop(15.0, 120.0)
    w = world(15.0, x=x, speeds=speeds)
    for planned in [-0.1] * 40 + [-3.5] * 20:
      assert rule.cap(w, planned) >= min(planned, -approach.HARDEST)
    assert -1.2 < rule.cap(w, -0.1) < -0.6

  def test_one_frame_without_does_not_let_go(self):
    rule = Approach(ONLY["even"], DT_MDL)
    x, speeds = plan_to_stop(15.0, 120.0)
    asked = [rule.cap(world(15.0) if i % 12 == 11 else world(15.0, x=x, speeds=speeds), 0.0) for i in range(200)]
    assert max(asked[60:]) < -0.85 and np.abs(np.diff(asked[60:])).max() < 0.03

  def test_curve(self):
    for v, radius in ((18.0, 80.0), (16.0, 60.0), (13.0, 30.0)):
      car = Car(v, ONLY["curve"])
      while car.x < 100.0:
        car.step(bend(car.v, radius, max(100.0 - car.x, 0.0)), 0.0)
      assert car.v ** 2 / radius < 2.3 < v ** 2 / radius, (v, radius)
      assert min(car.asked) >= -approach.CURVE_HARDEST.max() - 1e-6

  def test_gas_eases_off_in_a_bend(self):
    """In a turn of 25 m the model wants 1 m/s^2 of gas: the car takes up speed to what the turn allows and stays there. It never brakes away what it has just
    gained, as it did on the drives of 2026-12-29, and on the straight after the turn it has all the gas back within a second"""
    car = Car(5.0, ONLY["curve"])
    for _ in range(200):
      car.step(bend(car.v, 25.0, 0.0), 1.0)
    assert min(car.asked) >= 0.0, min(car.asked)
    assert 1.8 < car.v ** 2 / 25.0 < 2.6, car.v
    assert max(car.asked[:10]) == 1.0, "slow enough for all of it"
    for _ in range(20):
      car.step(bend(car.v, 1e6, 0.0), 1.0)
    assert car.asked[-1] == 1.0

  def test_no_brakes_on_the_way_out_of_a_bend(self):
    """The model pulls out of the bend and the car is 2 mph faster than the rule would like: it coasts. Clearly too fast, or with a model that doesn't
    pull out, it brakes as before"""
    def hardest(v: float, model: float) -> float:
      rule = Approach(ONLY["curve"], DT_MDL)
      ends = np.where(v * T < 15.0, v / 25.0, 0.0)
      return min(rule.cap(replace(world(v, yaw_rates=ends), a_model=model), model) for _ in range(20))
    assert hardest(7.9, 0.5) >= 0.0
    assert hardest(7.9, -0.1) < -0.4
    assert hardest(10.5, 0.5) < -0.8

  def test_gentle_bends_and_straights_are_left_alone(self):
    for radius in (400.0, 1000.0, 1e6):
      rule = Approach(Settings(floor=False), DT_MDL)
      for _ in range(100):
        assert rule.cap(bend(16.0, radius, 40.0), 0.3) == 0.3, radius

  def test_a_wide_bend_that_is_not_banked(self):
    """More sideways in wide bends is for their bank. Where the car is, the bank is measured"""
    def speeds(radius: float, roll: float, **kwargs) -> np.ndarray:
      return Approach._curve_speeds(world(27.0, yaw_rates=np.full(len(T), 27.0 / radius), roll=roll, **kwargs))
    here, ahead = T <= 1.0, T >= 3.0
    flat, banked = speeds(300.0, 0.0), speeds(300.0, 0.06)
    assert flat[here].max() ** 2 / 300.0 < 1.95 and banked[here].min() ** 2 / 300.0 > 2.3
    np.testing.assert_allclose(flat[ahead], banked[ahead])  # not known yet
    assert (flat[ahead] > speeds(300.0, 0.0, slippery=True)[ahead] + 1.0).all()
    np.testing.assert_allclose(speeds(100.0, 0.0), speeds(100.0, 0.0, slippery=True))

  def test_only_ever_slower(self):
    rng = np.random.default_rng(0)
    rule = Approach(Settings(), DT_MDL)
    for _ in range(4000):
      v = float(rng.uniform(0, 35))
      w = world(v, speeds=rng.uniform(-1, 35, len(T)), x=np.sort(rng.uniform(-2, 300, len(T))), yaw_rates=rng.normal(0, 0.3, len(T)),
                roll=float(rng.normal(0, 0.1)), leads=((float(rng.uniform(0, 150)), float(rng.uniform(-3, 35))),) if rng.random() < 0.5 else ())
      planned = float(rng.uniform(-3.5, 2.0))
      out = rule.cap(w, planned)
      assert math.isfinite(out) and out <= planned and out >= min(planned, -approach.HARDEST) - 1e-6
      least = rule.floor(w)
      assert least is None or 0.0 <= least <= approach.FLOOR_PUSH

  def test_a_car_that_stands_far_ahead_in_town(self):
    """Drive 00000035, 1:49: at 20 mph it braked from 84 m on for a car at a stop sign, and the driver pressed the gas five times"""
    def begins(v: float, speed: float = 0.0, **kwargs) -> float:
      rule = Approach(ONLY["lead"], DT_MDL)
      for distance in np.arange(150.0, 5.0, -v * DT_MDL):
        if rule.cap(world(v, leads=((distance, speed),), lead_accels=(0.0,), **kwargs), 0.0) < -0.3:
          return distance / v
      return 0.0
    town = begins(9.0)
    assert 4.0 < town < 6.0, town
    assert begins(9.0, slippery=True) > town + 2.0
    assert begins(9.0, speed=2.5) > town                     # one that still rolls: as before
    assert begins(17.0) > 7.5, "and on fast roads: there the camera takes it for a car that drives"


class TestMap(unittest.TestCase):
  """What the map adds: stops that the model misses, bends as they are, and doubt about what neither knows"""

  def approach(self, line: Line, v: float = 15.0, start: float = 300.0, gas_at: float | None = None, seconds: float = 45.0, gas_for: float = 0.5) -> Car:
    """The model sees nothing at all, as before the sign that it drove past at 39 mph"""
    car = Car(v, ONLY["stop"])
    while car.t < seconds:
      ahead = replace(line, distance=start - car.x)
      if gas_at is not None and gas_at <= car.t < gas_at + gas_for:
        car.rule.reset(car.v, True, (ahead,))
        car.x, car.t = car.x + car.v * DT_MDL, car.t + DT_MDL
        continue
      car.step(world(car.v, lines=(ahead,), reach=500.0), 0.0 if car.v > 14.0 else 0.4)
    return car

  def test_a_stop_sign_that_the_model_never_sees(self):
    for v in (9.0, 15.0, 20.0, 27.0):
      car = self.approach(Line(0.0), v)
      assert car.v == 0.0 and car.rule.hold and 294.0 < car.x <= 300.0, (v, car.x)
      assert min(car.asked) > -1.9, (v, min(car.asked))

  def test_the_gas_pedal_waves_it_through(self):
    car = self.approach(Line(0.0), gas_at=17.0, gas_for=1.2)
    assert car.x > 400.0 and not car.rule.hold

  def test_a_tap_does_not_wave_a_sign_on_the_map_through(self):
    car = self.approach(Line(0.0), gas_at=17.0, gas_for=0.4)
    assert car.rule.hold and 294.0 < car.x <= 300.0, car.x

  def test_the_gas_pedal_long_before_a_sign_does_not(self):
    """On 2026-12-29 half a second of gas 765 m before a stop sign waved it through, and the car rolled over the line."""
    for start in (250.0, 765.0):
      car = self.approach(Line(0.0), start=start, gas_at=3.0, seconds=90.0)
      assert car.v == 0.0 and car.rule.hold and start - 6.0 < car.x <= start, (start, car.x)

  def test_the_road_ends(self):
    """No sign is known, but the car has to turn: slow, and no stop of its own"""
    car, slowest = Car(15.0, ONLY["stop"]), 15.0
    while car.x < 300.0:
      car.step(world(car.v, lines=(Line(300.0 - car.x, sure=False, ends=True),), reach=300.0 - car.x), 0.0)
      slowest = min(slowest, car.v)
    assert 3.0 < car.v < 6.5 and slowest > 3.0 and min(car.asked) > -1.9, (car.v, min(car.asked))

  def test_a_crossing_that_may_have_a_sign_only_lifts(self):
    car = Car(15.0, ONLY["stop"])
    while car.x < 320.0:
      car.step(world(car.v, lines=(Line(300.0 - car.x, sure=False),), reach=500.0), 0.0)
    assert min(car.asked) == -approach.LIFT and car.v > 11.0

  def test_lights_and_yields_never_brake_alone(self):
    for kind in ("signal", "yield", "railroad"):
      rule = Approach(Settings(), DT_MDL)
      for distance in np.arange(200.0, -10.0, -0.75):
        assert rule.cap(world(15.0, lines=(Line(float(distance), kind),), reach=500.0), 0.0) == 0.0, (kind, distance)

  def test_rolling_on_at_a_yield_is_no_stop(self):
    """The model planned 6 mph at a yield where the driver went on at 19. That counted as a stop, as it does at a light."""
    for kind, planned, stops in (("yield", 2.7, False), ("signal", 2.7, True), ("yield", 1.0, True)):
      speeds = np.maximum(8.0 - 1.2 * T, planned)
      x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
      rule = Approach(ONLY["stop"], DT_MDL)
      for _ in range(20):
        rule.cap(known(8.0, x=x, speeds=speeds, lines=(Line(float(x[speeds.argmin()]), kind, False),)), 0.0)
      assert (rule.stop_at is not None) == stops, (kind, planned)

  def test_a_sign_that_is_told_too_late_is_no_full_braking(self):
    rule = Approach(ONLY["stop"], DT_MDL)
    for distance in np.arange(25.0, -10.0, -0.75):
      assert rule.cap(world(15.0, lines=(Line(float(distance)),), reach=500.0), 0.0) == 0.0, distance

  def test_an_imagined_stop(self):
    """The plan shows a stop 90 m ahead for two seconds. The map knows the road and nothing on it."""
    x, speeds = plan_to_stop(15.0, 90.0)
    known = world(15.0, a_model=-0.5, x=x, speeds=speeds, reach=1000.0)
    for w, expected in ((known, True), (replace(known, reach=0.0), False), (replace(known, reach=60.0), False), (replace(known, hint=0.5), False),
                        (replace(known, lines=(Line(85.0, "signal"),)), False), (replace(known, bends=(Bend(70.0, 100.0, 12.0),)), False),
                        (replace(known, bends=(Bend(-40.0, 100.0, 93.0),)), True)):
      rule, asked = Approach(Settings(), DT_MDL), []
      for _ in range(40):
        rule.floor(w)
        least = rule.calm(w)
        asked.append(rule.cap(w, w.a_model if least is None else max(w.a_model, least)))
      assert (min(asked[:30]) > -0.4) == expected, (w.reach, w.lines, w.bends, min(asked))

  def test_the_model_gets_its_way(self):
    """At once when it asks for more or sees something near, and after two seconds in any case"""
    x, speeds = plan_to_stop(15.0, 110.0)
    far = world(15.0, a_model=-0.5, x=x, speeds=speeds, reach=1000.0)
    rule = Approach(Settings(), DT_MDL)
    least = [rule.calm(far) for _ in range(60)]
    assert least[0] == approach.CALM_LIFT and least[-1] == -0.5
    x, speeds = plan_to_stop(15.0, 60.0)
    for w in (replace(far, a_model=-1.2), replace(far, x=x, speeds=speeds, a_model=-0.8)):
      least = Approach(Settings(), DT_MDL).calm(w)
      assert least is not None and abs(least - w.a_model) < 1e-6
    assert Approach(Settings(calm=False), DT_MDL).calm(far) is None

  def test_bends_as_they_are(self):
    """2.5 m/s^2 by the map's radius and 1.6 by the model's is a bend of 2.0. The map alone never brakes, and the model alone needs a clear one."""
    v = 16.0
    def asked(model: float, on_map: float | None, reach: float = 800.0) -> float:
      bends = () if on_map is None else (Bend(50.0, 90.0, v ** 2 / on_map),)
      rule = Approach(ONLY["curve"], DT_MDL)
      return min(rule.cap(bend(v, v ** 2 / model, 50.0, bends=bends, reach=reach), 0.0) for _ in range(20))
    assert asked(1.9, 3.4) < -0.3 and asked(1.9, None, 0.0) < -0.3
    assert asked(1.6, 1.7) == 0.0 and asked(0.2, 4.0) == 0.0 and asked(1.8, None) == 0.0

  def test_no_push_toward_what_the_map_knows(self):
    """From any speed, at every distance: where Keep Up Speed still pushes, the car can stop or slow down for it gently"""
    for thing, slow, name in ((lambda d: {"lines": (Line(d),)}, 0.0, "sign"), (lambda d: {"bends": (Bend(d, d + 40.0, 40.0),)}, 9.2, "bend")):
      for v in (10.0, 14.0, 18.0):
        for distance in range(20, 400, 20):
          rule = Approach(Settings(), DT_MDL)
          least = [rule.floor(world(v, **thing(float(distance)), reach=600.0)) for _ in range(60)][-1]
          if least:
            assert (v ** 2 - slow ** 2) / (2 * distance) < 0.6, (name, v, distance)

  def learned(self, lamp=None, seconds: float = 45.0, at: float = 300.0, others: tuple = (), **stop) -> Car:
    """The same with messages: a stop sign that is on no map, and a light there that the camera sees. lamp: by the m that the car has driven"""
    planner, sm = PlannerApproach(sonata(), DT_MDL), Recording()
    car, frame = Car(15.0, ONLY["stop"]), 0
    planner.rule = car.rule  # not from the settings on this computer, that another test may have left off
    while car.t < seconds and car.x < at + 60.0:
      sm.updated = dict.fromkeys(sm.updated, False)
      messages = []
      if frame % 20 == 0:
        m = messaging.new_message('whiskersMapInfo', valid=True)
        m.whiskersMapInfo.reach = 1000.0
        m.whiskersMapInfo.stops = [{"kind": "stopSign", "facesUs": True, "basis": "learned"} | stop | {"distance": at - car.x},
                                   *({"kind": "stopSign", "facesUs": True, "distance": other - car.x} for other in others)]
        messages.append(m)
      seen = lamp(car.x) if lamp is not None else None
      if frame % 5 == 0 and seen is not None:
        m = messaging.new_message('whiskersRoadSigns', valid=True)
        m.whiskersRoadSigns.looking = True
        m.whiskersRoadSigns.stops = [{"id": 4, "kind": "signal", "distance": at + 10.0 - car.x, "camera": True, "strong": True, "lamp": seen,
                                      "action": "stop" if seen == "red" else "nothing"}]
        messages.append(m)
      sm.update([m.as_reader() for m in messages])
      lines, bends, reach, _ = planner._map(sm, car.v)
      car.step(world(car.v, lines=lines, bends=bends, reach=reach), 0.0 if car.v > 14.0 else 0.4)
      frame += 1
    return car

  def test_a_learned_stop_at_a_green_light(self):
    stops = self.learned()
    assert stops.v == 0.0 and stops.rule.hold and 294.0 < stops.x <= 300.0
    for seen_from in (150.0, 220.0, 250.0, 275.0):  # before it brakes, while it does, and with the stop already made up its mind about
      car = self.learned(lambda x, seen_from=seen_from: "green" if x > seen_from else None)
      assert car.x > 340.0 and not car.rule.hold, (seen_from, car.x, car.v)
      assert max(np.diff(car.asked)) <= approach.JERK_OFF * DT_MDL + 0.01, "softly"
    assert min(self.learned(lambda x: "green").asked) == 0.0
    assert self.learned(lambda x: "green" if x > 250.0 else None, others=(500.0,)).x > 340.0, "with another sign farther on"

  def test_a_learned_stop_at_another_light(self):
    """The brakes are never let go in front of a red light, and what can't be read changes nothing"""
    stops = self.learned()
    for lamp in (lambda x: "red", lambda x: "other", lambda x: "yellow", lambda x: "red" if x < 260.0 else "other", lambda x: "green" if x < 180.0 else "red"):
      assert self.learned(lamp).asked == stops.asked

  def test_a_sign_on_the_map_at_a_green_light(self):
    for basis in ("mapped", "published"):
      assert self.learned(lambda x: "green", basis=basis).asked == self.learned(basis=basis).asked == self.learned().asked

  def test_stopped_there_once(self):
    slow = self.learned(facesUs=False)
    assert min(slow.asked) < -1.0 and slow.x > 340.0, "slows down as where the road ends"
    assert slow.asked == self.learned(facesUs=False, roadEnds=True).asked == self.learned(facesUs=False, roadEnds=True, basis="expected").asked
    assert min(self.learned(lambda x: "green", facesUs=False).asked) == 0.0
    assert self.learned(lambda x: "green", facesUs=False, roadEnds=True).asked == slow.asked, "it still has to turn"

  def test_map_messages_count_down(self):
    planner, sm = PlannerApproach(sonata(), DT_MDL), Recording()
    m = messaging.new_message('whiskersMapInfo', valid=True)
    info = m.whiskersMapInfo
    info.stops = [{"distance": 100.0, "kind": "stopSign", "facesUs": True}, {"distance": 200.0, "kind": "stopSign", "facesUs": False, "roadEnds": True}]
    info.curves = [{"start": 50.0, "end": 80.0, "radius": 40.0}]
    info.reach, info.speedLimit = 300.0, 15.0
    sm.update([m.as_reader()])
    planner._map(sm, 10.0)
    sm.update([])
    for _ in range(19):
      lines, bends, reach, limit = planner._map(sm, 10.0)
    assert [(line.kind, line.sure, line.ends) for line in lines] == [("stopSign", True, False), ("stopSign", False, True)]
    assert abs(lines[0].distance - 90.0) < 0.6 and abs(bends[0].start - 40.0) < 0.6 and abs(reach - 290.0) < 0.6 and limit == 15.0
    for _ in range(round(approach.MAP_STALE / DT_MDL) + 1):
      told = planner._map(sm, 10.0)
    assert told == approach.NO_MAP

  def test_a_sign_stays_while_the_car_brakes_for_it(self):
    """No GPS for a while: the sign that the car brakes for already is still there. Nothing else of the map is"""
    planner, sm = PlannerApproach(sonata(), DT_MDL), Recording()
    m = messaging.new_message('whiskersMapInfo', valid=True)
    m.whiskersMapInfo.stops = [{"distance": 60.0, "kind": "stopSign", "facesUs": True}, {"distance": 200.0, "kind": "stopSign", "facesUs": True}]
    m.whiskersMapInfo.reach = 300.0
    sm.update([m.as_reader()])
    seen = []
    for _ in range(round(9.0 / DT_MDL)):
      lines, _, reach, _ = planner._map(sm, 5.0)
      sm.update([])
      planner.rule.sign, planner.rule.demands["sign"].active = next(iter(lines), None), bool(lines)
      seen.append(([round(line.distance) for line in lines], reach > 0.0))
    at = [seen[round(t / DT_MDL)] for t in (2.6, 4.0, 7.6, 8.6)]
    assert at == [([47, 187], True), ([40], False), ([22], False), ([], False)], at


class TestStopSign(unittest.TestCase):
  """The stop sign of 2026-12-29: from 20 mph the car began 58 m before it and took 13 s, half of them below 10 mph. The light of that drive was right."""

  def stop(self, kind: str | None, v: float = 9.0, line: float = 90.0, sure: bool = False, seen: float = 60.0,
           as_before: bool = False) -> Car:
    """Up to a line that the map may know. The model plans the stop from this far, and brakes for it by itself only at the end, as it did there.
    as_before: evenly, as at a light"""
    car = Car(v, Settings())
    even_only = {"SIGN_LATER": 0.0, "SIGN_BEFORE": 0.0, "SIGN_STEADY": 1.0,
                 **dict.fromkeys(("SIGN_END", "SIGN_END_SOON"), ((0.0, 0.1), (HARDEST, HARDEST)))} if as_before else {}
    with mock.patch.multiple(approach, **even_only) if even_only else contextlib.nullcontext():
      while car.t < 40.0 and not (car.v == 0.0 and car.rule.hold):
        left = line - car.x
        x, speeds = plan_to_stop(car.v, max(left, 0.0)) if left < seen else (car.v * T, np.full(len(T), car.v))
        lines = (Line(left, kind, sure, not sure and kind == "stopSign"),) if kind else ()
        even = car.v ** 2 / (2 * max(left, 0.5))
        car.step(world(car.v, x=x, speeds=speeds, lines=lines, reach=400.0 if kind else 0.0), float(np.interp(left, [15.0, 30.0], [-even, 0.0])))
        car.speeds = [*getattr(car, "speeds", []), car.v]
    assert car.v == 0.0 and car.rule.hold, (kind, v, car.v)
    return car

  @staticmethod
  def braking(car: Car) -> tuple[float, float]:
    """s from the first braking to standing, and s of it below 10 mph"""
    begun = next(i for i, a in enumerate(car.asked) if a < -0.1)
    return (len(car.asked) - begun) * DT_MDL, sum(v < 10 * MPH for v in car.speeds) * DT_MDL

  def test_it_does_not_creep_up_to_a_sign(self):
    before, after = self.stop("stopSign", as_before=True), self.stop("stopSign")
    (long_before, slow_before), (long, slow) = self.braking(before), self.braking(after)
    assert long < long_before - 0.5 and slow < 0.85 * slow_before, (long_before, slow_before, long, slow)
    assert abs(after.x - 90.0) < 2.5 and abs(before.x - 90.0) < 2.5, "and it stands at the same place"
    assert min(after.asked) > -2.0

  def test_the_braking_only_grows(self):
    """Never brakes, lets up and brakes again."""
    for sure in (False, True):
      car = self.stop("stopSign", sure=sure)
      hardest = int(np.argmin(car.asked))
      assert np.diff(car.asked[:hardest]).max() < 0.03, sure

  def test_no_jolt_in_the_last_meters(self):
    """At 4 mph the model's place jumped from 2.5 m to half a meter ahead, and back. That asked for a jolt."""
    asked = {}
    for kind in ("stopSign", "signal"):
      rule = Approach(ONLY["stop"], DT_MDL)
      for i in range(40):
        left = 2.5 if i < 30 else 0.5
        x, speeds = plan_to_stop(1.8, left)
        a = rule.cap(world(1.8, x=x, speeds=speeds, lines=(Line(left, kind, False, kind == "stopSign"),)), 0.0)
      asked[kind] = a
    assert all(-2.15 < a <= -approach.LAST_METERS for a in asked.values()), f"without a limit {-approach.HARDEST}: {asked}"

  def test_the_end_counts_on_brakes_that_are_late(self):
    """0e 16:13: at 3 mph the car still slowed down with 2.1 m/s^2, and ended with 1.4. What it brakes with now decides how soon it eases off"""
    def asked(a: float) -> float:
      rule = Approach(ONLY["stop"], DT_MDL)
      for _ in range(40):
        x, speeds = plan_to_stop(1.4, 0.5)
        out = rule.cap(world(1.4, a=a, x=x, speeds=speeds, lines=(Line(0.5, "stopSign", False, True),)), 0.0)
      return -out
    gently, hard = asked(-0.5), asked(-2.1)
    assert approach.LAST_METERS <= hard < 1.4 < gently, (gently, hard)

  def test_a_stop_from_12_mph_begins_sooner(self):
    """0f 4:05: the brakes are late, and with only two seconds left 1.9 m/s^2 came too late as well. It became 2.0, and a jolt at the end"""
    def begins(v: float, left: float) -> float:
      rule = Approach(ONLY["stop"], DT_MDL)
      for frame in range(30, -1, -1):
        away = left + frame * v * DT_MDL
        x, speeds = plan_to_stop(v, away)
        a = rule.cap(world(v, x=x, speeds=speeds, lines=(Line(away),), firm=1.9), 0.0)
      return a
    now = begins(5.2, 12.0), begins(11.0, 45.0)
    with mock.patch.object(approach, "FIRM_SLOWLY", ((4.0, 8.0), (9.0, 9.0))):
      before = begins(5.2, 12.0), begins(11.0, 45.0)
    assert now[0] < before[0] - 0.3 and now[0] > -1.6, (now, before)
    assert now[1] == before[1] < 0.0, "from more than 16 mph as before"

  def roll_on(self, more: float, kind: str = "stopSign", line: float = 91.0, on: bool = True, crosses=None, weak: float = 0.0, **kwargs) -> Car:
    """The model stops at 90 m, and the camera shows room for that much more. crosses: m before that place, from where on a car stands that many m ahead.
    weak: m/s^2 that the brakes give less at walking pace"""
    car = Car(9.0, Settings(line=on))
    car.weak, car.speeds = weak, []
    while car.t < 40.0 and not (car.v == 0.0 and car.rule.hold):
      left = max(90.0 - car.x, 0.0)
      x, speeds = plan_to_stop(car.v, left) if left < 60.0 else (car.v * T, np.full(len(T), car.v))
      model = -min(car.v ** 2 / (2 * max(left, 0.5)), 1.5) if left < 25.0 else 0.0
      w = world(car.v, x=x, speeds=speeds, a_model=model, lines=(Line(line - car.x, kind, False),), reach=400.0, farther=lambda *_: more,
                leads=((90.0 + crosses[1] - car.x, 0.0),) if crosses and left < crosses[0] else (), **kwargs)
      least = car.rule.wait(w)
      car.speeds.append(car.v)
      car.step(w, model if least is None else max(model, least))
    assert car.v == 0.0 and car.rule.hold, "it has to stand, not creep"
    return car

  def test_stands_closer_where_the_camera_shows_room(self):
    before = self.roll_on(0.0)
    for more in (0.5, 1.0, 1.5):
      for line in (84.0, 91.0, 97.0):
        after = self.roll_on(more, line=line)
        assert self.roll_on(0.0, line=line).x - 0.1 < after.x < 90.0 + more + 0.1, (more, line, before.x, after.x)
        assert line < 90.0 or after.x > self.roll_on(0.0, line=line).x + 0.7, "this model stops 1.4 m short of its own place otherwise"
        assert min(after.asked) > min(before.asked) - 0.1, "not harder for it"

  def test_as_before_without_room_or_setting(self):
    assert self.roll_on(0.0).asked == self.roll_on(0.2).asked == self.roll_on(1.5, on=False).asked
    assert self.roll_on(1.5, "signal").asked == self.roll_on(0.0, "signal").asked, "a road without a line is no reason at a light"
    assert self.to_light(2.5, on=False).asked == self.to_light(None).asked
    rule = Approach(Settings(), DT_MDL)
    for lines, leads in (((Line(5.0, "stopSign", False), Line(6.0, "signal", False)), ()), ((Line(5.0, "stopSign", False),), ((6.5, 0.0),)), ((), ())):
      rule.stop_at, rule.known_from = 1.0, 30.0
      assert rule._roll_on(world(1.5, lines=lines, leads=leads, farther=lambda *_: 1.0)) is None
    rule.stands_at, rule.stop_at, line = None, 3.0, (Line(5.0, "stopSign", False),)
    assert rule._roll_on(world(1.5, lines=line, farther=lambda *_: 0.0)) is None
    assert rule._roll_on(world(1.5, lines=line, farther=lambda *_: 1.0)) is not None, "the road there came into sight only now"
    rule.stands_at, rule.room, rule.stop_at, there = None, 0.0, 1.0, world(1.5, lines=(Line(5.0, "stopSign", False),), farther=lambda *_: 1.0)
    assert abs(rule._roll_on(there) - 2.0) < 0.01
    rule.stands_at, rule.room, rule.known_from = None, 0.0, 3.6
    assert rule._roll_on(there) is None, "0c 2:21, a stop that it settled on just before"

  def test_a_car_across_the_road_does_not_take_the_room_back(self):
    """0000004f 1:28: a car on the crossing road, 19 m ahead, and the brakes clamped half a meter early"""
    alone = self.roll_on(1.0)
    crossing = self.roll_on(1.0, crosses=(3.0, 14.5))
    assert abs(crossing.x - alone.x) < 0.05 and crossing.asked == alone.asked, (alone.x, crossing.x)
    rule, line = Approach(Settings(), DT_MDL), (Line(5.0, "stopSign", False),)
    for distance, goes_on in ((6.5, False), (8.0, False), (9.5, True), (19.5, True)):
      rule.stands_at, rule.room, rule.stop_at, rule.known_from = None, 0.0, 2.5, 30.0
      assert (rule._roll_on(world(2.5, lines=line, leads=((distance, 0.0),), farther=lambda *_: 1.0)) is not None) == goes_on, distance

  def test_uses_more_room(self):
    """With the sign as well: 2 m, which took a sooner start and quicker release than 1 m"""
    one, two, before = self.roll_on(1.0), self.roll_on(2.0), self.roll_on(0.0)
    assert one.x + 0.4 < two.x < 92.1, (one.x, two.x)
    assert min(two.asked) > min(before.asked) - 0.1, "not harder for it"

  def test_weak_brakes_at_the_end_are_no_jolt(self):
    """00000054 3:24: at 3.5 mph the brakes gave 0.2 of the 0.8 m/s^2 that were asked for. It was made up for in the last meter, with up to 2.5"""
    def end(car: Car) -> list[float]:
      return [-a for a, v in zip(car.asked, car.speeds, strict=True) if v < 1.8]
    usual = self.roll_on(1.5)
    for weak in (0.3, 0.5):
      car = self.roll_on(1.5, weak=weak)
      asked = end(car)
      assert max(asked) < 1.7, (weak, max(asked))
      assert max(b - a for a, b in zip(asked, asked[6:], strict=False)) < 0.5, "the request doesn't shoot up within 0.3 s"
      assert abs(car.x - usual.x) < 0.9, (weak, usual.x, car.x)
    none = {"ROLL_SHORT_SPEEDS": ((0.0, 1.0), (0.0, 0.0)), "ROLL_END": ((0.0, 3.0), (HARDEST, HARDEST))}
    with mock.patch.multiple(approach, **none):
      before = max(end(self.roll_on(1.5, weak=0.5)))
    assert before > max(asked) + 0.2, ("what this is for", before, max(asked))

  def test_what_the_brakes_give_less(self):
    """Counted only if it goes on, not while they are still building up"""
    def missing(asked: list[float], has: float) -> float:
      rule = Approach(Settings(), DT_MDL)
      for a in asked:
        rule.last = a
        rule._feel(world(1.5, a=-has))
      return rule.roll_short
    assert missing([0.8] * 30, 0.2) > 0.4
    assert missing([0.8] * 30, 0.75) == 0.0
    assert missing([0.0] * 20 + [1.5] * 7, 0.0) == 0.0, "the brakes need that long"
    assert missing([2.5] * 60, 0.0) <= approach.SHORT_MOST
    assert missing([0.3] * 30, 0.0) == 0.0

  def test_arrives_with_enough_not_to_crawl(self):
    """00000054 4:24: 0.45 to 0.5 asked for from 1.5 mph on, and then the brakes let go by themselves, see CARRY in smooth_stops.py"""
    def end(car: Car) -> list[float]:
      return [-a for a, v in zip(car.asked, car.speeds, strict=True) if 0.3 < v < 0.9]
    for more in (1.0, 1.5, 2.5):
      car = self.roll_on(more)
      with mock.patch.object(approach, "ROLL_IN_SHORT", -99.0):
        before = self.roll_on(more)
      print(f"{more} m of room: {min(end(before)):.2f} -> {min(end(car)):.2f} m/s^2 at the least, {car.x - before.x:+.2f} m")
      assert min(end(car)) >= approach.LAST_METERS - 0.01, (more, min(end(car)))
      assert max(end(car)) < 1.2, "and no jolt"
      assert -0.45 < car.x - before.x < 0.05, (more, before.x, car.x)

  def test_slow_and_still_far_from_the_sign(self):
    """0000000c 7:19: at 4 mph with 6 m to go and a car 39 m ahead, room for 1 m more made it stand 1.2 m earlier"""
    def asks(more: float) -> float:
      rule = Approach(ONLY["stop"] if more == 0.0 else Settings(even=False, curve=False, lead=False), DT_MDL)
      x, speeds = plan_to_stop(1.9, 6.0)
      for _ in range(3 * 8):
        w = world(1.9, x=x, speeds=speeds, lines=(Line(7.0),), leads=((39.0, 0.0),), farther=lambda *_: more)
        rule.stop_at, rule.by_sign, rule.known_from = 6.0, True, 30.0
        a = rule._stop(w, 0.0)
      return a
    assert asks(1.0) <= asks(0.0) + 1e-6, (asks(1.0), asks(0.0))

  def test_more_room_comes_into_sight(self):
    rule, line = Approach(Settings(), DT_MDL), (Line(7.0, "stopSign", False),)
    rule.stop_at, rule.known_from = 4.0, 30.0
    assert rule._roll_on(world(5.0, lines=line, farther=lambda *_: 1.0)) is None, "too little to begin this early"
    assert abs(rule._roll_on(world(2.9, lines=line, farther=lambda *_: 1.0)) - 5.0) < 0.01
    assert abs(rule._roll_on(world(2.9, lines=line, farther=lambda *_: 2.0)) - 6.0) < 0.01
    assert abs(rule._roll_on(world(2.9, lines=line, farther=lambda *_: 1.0)) - 6.0) < 0.01, "and it stays"
    rule.stop_at = 1.5
    assert abs(rule._roll_on(world(2.0, lines=line, farther=lambda *_: 9.0)) - 6.0) < 0.01, "too late for a change"

  def to_light(self, more: float | None, sees: float = 8.0, flicker: float = -1.0, gone: float = -1.0, on: bool = True) -> Car:
    """A red light. The model stops at 90 m, and from that far before it on the camera sees a line with room for that much more.
    flicker: m before it, from where the map has a yield sign instead. gone: and from where the line isn't seen any more"""
    car = Car(9.0, Settings(line=on))
    while car.t < 40.0 and not (car.v == 0.0 and car.rule.hold):
      left = max(90.0 - car.x, 0.0)
      x, speeds = plan_to_stop(car.v, left) if left < 60.0 else (car.v * T, np.full(len(T), car.v))
      model = -min(car.v ** 2 / (2 * max(left, 0.5)), 1.5) if left < 25.0 else 0.0
      seen = more is not None and gone < left < sees
      w = world(car.v, x=x, speeds=speeds, a_model=model, lines=(Line(95.0 - car.x, "yield" if left < flicker else "signal", False),), reach=400.0,
                to_light=lambda stop, room=90.0 + (more or 0.0) - car.x, seen=seen: max(room, stop) if seen else None)
      least = car.rule.wait(w)
      car.step(w, model if least is None else max(model, least))
    assert car.v == 0.0 and car.rule.hold, "it has to stand, not creep"
    return car

  def test_up_to_the_line_of_a_light(self):
    """00000040 2:43 and 0000004a 8:54: openpilot stood 5.6 and 5.1 m before the line of a red light, camera to paint, the driver does at 2 to 4.4"""
    before = self.to_light(None)
    for more in (0.8, 1.5, 2.5):
      for sees in (5.0, 8.0, 12.0):
        after = self.to_light(more, sees)
        assert before.x + 0.5 * more < after.x < 90.0 + more + 0.1, (more, sees, before.x, after.x)
        assert min(after.asked) > min(before.asked) - 0.15, "not harder for it"

  def test_a_light_that_the_map_loses(self):
    assert abs(self.to_light(2.0, flicker=3.3).x - self.to_light(2.0).x) < 0.1

  def test_a_line_that_was_none(self):
    assert self.to_light(2.5, gone=4.0).x < 90.2, "back to the model's place"

  def test_the_model_overrules_the_line(self):
    """What it asks for at a light beyond what its own place takes is for something else. And none of it is held back where it may see a car"""
    def least(v: float, at: float, model: float, hint: float = 0.0) -> float:
      rule = Approach(ONLY["stop"], DT_MDL)
      rule.stop_at, rule.stands_at, rule.to_paint, rule.waits = at, at + 2.5, True, model
      rule.asked["stop"] = 0.6
      for _ in range(60):
        least = rule.wait(world(v, a_model=model, hint=hint, lines=(Line(at + 4.0, "signal", False),)))
      return least
    assert least(3.0, 4.0, -3.5) == -3.5, "its place takes 1.1"
    assert least(1.5, 0.5, -3.0) > -1.0, "0000004a 8:54: its place is right ahead, the line isn't"
    assert least(1.5, 0.5, -3.0, hint=0.5) == -3.0

  def test_a_light_is_no_reason_to_creep(self):
    """0e 17:40: 6.4 s below 10 mph up to a red light on the map, where the driver takes 2.7"""
    before, after = self.stop("signal", as_before=True), self.stop("signal")
    assert self.braking(after)[1] < 0.85 * self.braking(before)[1]
    for v in (9.0, 13.0, 16.0):
      assert abs(self.stop("signal", v).x - 90.0) < 2.5, v

  def test_everything_else_as_before(self):
    for kind in ("yield", None):
      for v in (9.0, 10.5, 16.0):
        before, after = self.stop(kind, v, as_before=True), self.stop(kind, v)
        assert before.asked == after.asked and before.x == after.x, (kind, v)

  def test_every_speed_and_every_distance(self):
    for v in (4.0, 7.0, 9.0, 12.0, 16.0, 20.0, 25.0):
      for seen in (0.6, 1.0, 1.6, 2.1):  # the stop is first planned when stopping evenly takes this much
        for sure in (False, True):
          first = v ** 2 / (2 * seen)
          car = self.stop("stopSign", v, max(first, 5.0) + 30.0, sure, first)
          assert abs(car.x - max(first, 5.0) - 30.0) < 4.0, (v, seen, sure, car.x - max(first, 5.0) - 30.0)
          assert min(car.asked) >= -HARDEST

  def test_the_gas_pedal_still_waves_it_through(self):
    x, speeds = plan_to_stop(9.0, 25.0)
    rule = Approach(Settings(), DT_MDL)
    rule.reset(9.0, True, (Line(25.0, "stopSign", False, True),))
    for _ in range(5):
      assert rule.cap(world(9.0, x=x, speeds=speeds, lines=(Line(25.0, "stopSign", False, True),)), 0.2) == 0.2


class TestLeadStops(unittest.TestCase):
  """Cars that stop ahead. On 2026-12-29 the braking for them began weak and ended hardest, with 2.6 m/s^2 at 6 mph"""

  def follow(self, brakes: float, v: float = 15.0, gap: float = 35.0, until: float = 0.0, told: bool = True) -> tuple[list[tuple[float, float]], float]:
    """Behind a car that slows down, with a plan that only begins to stop when that car stands. The own (speed, braking) of every frame, and the last gap"""
    car, lead, x, frames = Car(v, ONLY["lead"]), v, gap, []
    while car.t < 40.0 and (car.v > 0.05 or car.t < 1.0):
      slowing = car.t > 1.0 and lead > until
      lead = max(lead - brakes * DT_MDL, until) if slowing else lead
      x += lead * DT_MDL
      w = world(car.v, leads=((x - car.x, lead),), lead_accels=(-brakes if slowing and told else 0.0,), a=car.a)
      car.step(w, -min(car.v ** 2 / (2 * max(x - car.x - 4.0, 0.3)), 3.5) if lead < 0.5 else 0.0)
      frames.append((car.v, -car.a))
    return frames, x - car.x

  def test_firm_first_and_gentle_at_the_end(self):
    for v, brakes in itertools.product((9.0, 13.0, 17.0), (1.0, 1.5, 2.0)):
      frames, gap = self.follow(brakes, v, gap=6.0 + 1.8 * v)
      fast = max(a for speed, a in frames if speed > 4.0)
      slow = max(a for speed, a in frames if speed < 1.5)
      assert frames[-1][0] <= 0.05 and 3.0 < gap < 12.0, (v, brakes, gap)
      assert slow < 0.75 * fast and slow < 1.5, (v, brakes, fast, slow)
      assert fast < approach.LEAD_STOP_HARDEST, (v, brakes, fast)

  def test_it_counts_on_the_car_ahead_to_go_on_braking(self):
    """Told of its braking it begins earlier than from the speed alone"""
    told, untold = (next(k for k, (_, a) in enumerate(self.follow(1.5, told=t)[0]) if a > 0.8) for t in (True, False))
    assert told < untold - 0.4 / DT_MDL, (told, untold)

  def test_it_begins_later_than_even(self):
    """Drive 0000001a, "a little too cautious": 4.6 s behind a car that slowed down it already braked with 0.7 to 1.1 m/s^2"""
    rule, firm = Approach(ONLY["lead"], DT_MDL), approach.LEAD_FIRM
    later, rule.known_for = rule._behind_later, 10.0
    def behind(v: float, headway: float = 3.5):
      return world(v, leads=((headway * v, v - 3.0),))
    for v in (9.0, 15.0, 21.0):
      asked = [later(behind(v), need) for need in np.arange(0.0, 3.0, 0.05)]
      assert all(b >= a for a, b in itertools.pairwise(asked)) and min(asked) >= 0.0, v
      assert later(behind(v), 0.8) < 0.5 and later(behind(v), 0.5) == 0.0, v
      for need in (firm, 2.0, approach.LEAD_STOP_HARDEST):  # where it is needed nothing is held back
        assert later(behind(v), need) == need, (v, need)
    for need in (0.3, 0.8, 1.4):
      assert later(behind(5.0), need) == need == later(behind(25.0), need)  # nor at the end, nor on a fast road
      for v in (9.0, 15.0, 21.0):  # nor close behind it: it may brake hard next
        assert later(behind(v, 2.3), need) == need, (v, need)

  def test_a_faster_car_that_cuts_in(self):
    """Drive 0000001d, 11:41: from 36 to 26 m in 1.5 s, as the camera goes over to a car that is 2 mph faster, and 1.8 m/s^2 for it"""
    def need(v=27.3, says=28.3, start=36.5, **kwargs) -> float:
      rule = Approach(Settings(), DT_MDL)
      return max(rule._lead(world(v, leads=((start - 0.33 * k, says),), lead_accels=(0.0,), **kwargs)) for k in range(32))
    assert need() == 0.0
    assert need(says=26.5) > 1.0, "slower than ours: the distance counts, too"
    assert need(says=26.5, measured=True) < 0.5, "the radar measures the speed"
    assert need(start=80.0, v=30.0, says=30.5) >= 0.0
    far = Approach(Settings(), DT_MDL)
    assert max(far._lead(world(30.0, leads=((90.0 - 0.9 * k, 30.5),), lead_accels=(0.0,))) for k in range(40)) > 0.5, "far away the camera can be wrong"

  def test_a_car_that_was_only_just_seen_is_braked_for_at_once(self):
    """The camera takes a standing car for one that drives, at first. Its distance jumps, and that is no other car"""
    def asked(followed: float, jumps: float = 4.0, other: bool = False) -> float:
      rule = Approach(ONLY["even"], DT_MDL)
      x, speeds = plan_to_stop(20.0, 230.0)
      frames = round((followed + 1.0) / DT_MDL)
      for k in range(frames):
        distance = 90.0 - k * 0.2 + jumps * (k % 2) - (40.0 if other and k < frames - 20 else 0.0)
        rule.cap(world(20.0, x=x, speeds=speeds, leads=((distance, 14.0),)), 0.0)
      return rule.asked["even"]
    at_once, later = asked(0.5), asked(5.0)
    assert at_once > 0.7 and later < 0.5, (at_once, later)
    assert asked(5.0, jumps=0.0) == later
    assert asked(5.0, other=True) == at_once  # the car in front has left the lane, and there is another one

  def test_it_ends_a_stop_behind_a_standing_car(self):
    """Drive 0000001a: with the car ahead standing, the last 2 mph took 2.4 and 3.4 s"""
    def asked(v: float, distance: float = 6.0, lead: float = 0.0, plan: float = -0.2, settings: Settings = ONLY["lead"]) -> float:
      rule = Approach(settings, DT_MDL)
      return [-rule.cap(world(v, leads=((distance, lead),), lead_accels=(0.0,)), plan) for _ in range(40)][-1]
    assert asked(0.8) >= approach.FINISH
    assert asked(0.8, distance=9.0) < approach.FINISH    # there is room to pull up
    assert asked(0.8, plan=0.3) <= 0.0                   # and it does
    assert asked(0.8, lead=0.6) < approach.FINISH        # that car rolls on
    assert asked(0.8, settings=ONLY["stop"]) == 0.2

  def test_a_steady_car_ahead_is_no_stop(self):
    rule = Approach(ONLY["lead"], DT_MDL)
    for _ in range(50):
      assert rule._lead_stops(world(15.0, leads=((40.0, 14.0),), lead_accels=(-0.3,))) == 0.0

  def test_almost_as_fast_is_no_reason_to_brake(self):
    """0.7 m/s^2 for 0.5 m/s, and pulling again after: 2026-12-29 at 48 mph, 34 m behind"""
    for slower, most in ((0.3, 0.15), (0.5, 0.2), (1.0, 0.4), (2.5, 0.7)):
      rule = Approach(ONLY["lead"], DT_MDL)
      asked = [rule._lead(world(21.5, follow=1.45, leads=((34.0, 21.5 - slower),))) for _ in range(20)]
      assert 0.0 < max(asked) <= most, (slower, asked[-1])

  def test_one_noisy_frame_is_no_stop(self):
    rule = Approach(ONLY["lead"], DT_MDL)
    for k in range(50):
      assert rule._lead_stops(world(15.0, leads=((25.0, 13.0),), lead_accels=(-4.0 if k % 5 == 0 else 0.0,))) == 0.0

  def test_no_early_braking_behind_a_car_that_drives_away(self):
    """The queue at S 1390 of drive 0000000d: the model planned to stand behind the car ahead some time, which was still faster than ours"""
    def asked(speed: float, brakes: float = 0.4, v: float = 7.0, stands: float = 24.0, distance: float = 25.0) -> float:
      x, speeds = plan_to_stop(v, stands)
      rule = Approach(ONLY["even"], DT_MDL)
      for _ in range(100):  # long enough to know that car
        rule.cap(world(v, x=x, speeds=speeds, leads=((distance, speed),), lead_accels=(-brakes,)), -0.15)
      return rule.asked["even"]
    evenly = asked(5.0)
    assert evenly > 0.8
    assert asked(8.0) == 0.0
    assert 0.0 < asked(7.2) < evenly            # no step in between
    assert asked(8.0, brakes=2.0) == evenly     # it is slower than ours soon
    ours = asked(5.0, distance=45.0)
    assert asked(8.0, distance=45.0) == ours    # our own stop, well before that car, whatever that one does...
    assert ours > evenly                        # ...and it is not begun later, as one behind a car is

  def test_no_pulling_up_to_a_car_that_is_too_close(self):
    def pulls(distance: float, lead: float, settings: Settings) -> float:
      rule = Approach(settings, DT_MDL)
      return [rule.cap(world(15.0, leads=((distance, lead),), lead_accels=(0.0,)), 0.5) for _ in range(40)][-1]
    assert pulls(24.0, 15.0, ONLY["lead"]) < 0.05
    assert pulls(24.0, 17.0, ONLY["lead"]) == 0.5  # that one drives away
    assert pulls(45.0, 15.0, ONLY["lead"]) == 0.5
    assert pulls(24.0, 15.0, ONLY["stop"]) == 0.5

  def test_pulling_eases_off_and_comes_back_without_a_jolt(self):
    rule = Approach(ONLY["lead"], DT_MDL)
    out = [rule.cap(world(15.0, leads=((24.0 if 20 <= k < 60 else 45.0, 15.0),), lead_accels=(0.0,)), 0.5) for k in range(100)]
    assert min(out) < 0.05 and out[0] == out[-1] == 0.5
    assert max(abs(b - a) for a, b in itertools.pairwise(out)) <= approach.CROWD_JERK * DT_MDL + 1e-6


class TestMissingSign(unittest.TestCase):
  """Signs that the map lacks, as at 2:57 and 16:13 of drive 0000000e: the model comes down to 3 to 5 mph on a straight road and drives on. And the light
  braking of the model long before a sign, for which the driver took the gas pedal three times that day"""

  LOW = 1.7  # m/s

  def drive(self, turns: float = 0.0, turns_after: float = 1e3, start: float = 9.0, lines: tuple = (), firm: float = 1.5, off: float = 0.0,
            bends: tuple = ()):
    """turns: radians/s that the plan turns with, from turns_after m before the slowest place on. Returns the car, and (m to the line, m/s) of each frame"""
    car, path, line = Car(start, ONLY["stop"]), [], 110.0
    while car.t < 45.0 and car.x < line + 20.0 and not car.rule.hold:
      left = line - car.x
      if 0.0 < left < 65.0 and car.v > self.LOW:
        need = (car.v ** 2 - self.LOW ** 2) / (2 * max(left, 0.5))
        speeds = np.maximum(car.v - need * T, self.LOW)
        after = T - 2 * left / (car.v + self.LOW)
        speeds, model = np.where(after > 0.0, self.LOW + 1.2 * np.maximum(after, 0.0), speeds), -need
      else:
        speeds, model = car.v + (1.2 * T if left <= 0.0 else 0.0 * T), 1.2 if left <= 0.0 or car.v < self.LOW else 0.0
      x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
      w = replace(known(car.v, x=x, speeds=speeds, yaw_rates=np.where(x > left - turns_after, turns, 0.0)), a_model=model, firm=firm,
                  lines=tuple(replace(sign, distance=left + off) for sign in lines),
                  bends=tuple(replace(b, start=left + b.start, end=left + b.end) for b in bends))
      least = car.rule.wait(w)
      car.step(w, max(model, least) if least is not None else model)
      path.append((left, car.v))
    return car, path

  def test_a_complete_stop(self):
    for start in (9.0, 11.0, 14.0):
      car, _ = self.drive(start=start)
      assert car.rule.hold and car.v < approach.STANDING and abs(car.x - 110.0) < 2.0, (start, car.v, car.x)

  def test_a_rolling_plan_does_not_take_the_line_along(self):
    """0c 1:08, a stop sign that the map only expects as the road ends there. The plan never stood, and its slowest place moved from 96 to 112 m while the
    car came closer: it stopped 10 to 14 m behind where the driver slowed down, in the cross street"""
    for lines in ((), (Line(0.0, "stopSign", False, True),)):
      for start in (7.0, 9.0):
        for away in (0.0, 0.25, 0.4):  # m that the place moves for each that the car drives within 30 m
          car = Car(start, ONLY["stop"])
          while car.t < 45.0 and car.x < 140.0 and not car.rule.hold:
            place = 110.0 + away * max(car.x - 80.0, 0.0) - car.x
            speeds, model = np.full(len(T), car.v), 0.0
            if 0.0 < place < 45.0 and car.v > self.LOW:
              model = -(car.v ** 2 - self.LOW ** 2) / (2 * max(place, 0.5))
              after = T - 2 * place / (car.v + self.LOW)
              speeds = np.where(after > 0.0, self.LOW + 1.2 * np.maximum(after, 0.0), np.maximum(car.v + model * T, self.LOW))
            x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
            car.step(replace(known(car.v, x=x, speeds=speeds), a_model=model, lines=tuple(replace(sign, distance=110.0 - car.x) for sign in lines)), model)
          # where the map has nothing at all it may go on by ROLL_AWAY_BARE, and no farther: test_out_of_a_lot
          assert car.rule.hold and 105.0 < car.x < (114.0 if lines else 112.0 + approach.ROLL_AWAY_BARE), (lines, start, away, car.x)

  def test_out_of_a_lot(self):
    """0x3a 2:52, the exit of a parking lot, nothing on the map: the first guess was 9 m short, the model's place moved on to where the driver stood, and ours
    stayed. With a line of the map there it does stay, also with a sign that the map only expects"""
    x, place = (0.0, 12.0, 20.0, 25.0, 33.0, 38.0, 42.0, 60.0), (35.0, 39.0, 46.0, 48.0, 50.0, 53.0, 55.0, 55.0)  # m, as recorded, he stood at 54.9
    for lines, least, most in (((), 53.0, 57.0), ((Line(0.0, "stopSign", False, True),), 34.0, 50.0)):
      car = Car(8.2, ONLY["stop"])
      while car.t < 45.0 and car.x < 80.0 and not car.rule.hold:
        left, low = float(np.interp(car.x, x, place)) - car.x, 2.2 if car.x < 18.0 else 0.7 if car.x < 21.5 else 1.3  # m/s: once under 1.0, then only rolling
        speeds, model = np.full(len(T), car.v), 0.0
        if left > 0.0 and car.v > low:
          model = -(car.v ** 2 - low ** 2) / (2 * max(left, 0.5))
          after = T - 2 * left / (car.v + low)
          speeds = np.where(after > 0.0, low + 1.2 * np.maximum(after, 0.0), np.maximum(car.v + model * T, low))
        at = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
        car.step(replace(known(car.v, x=at, speeds=speeds), a_model=model, lines=tuple(replace(sign, distance=46.0 - car.x) for sign in lines)), model)
      assert car.rule.hold and least < car.x < most, (lines, car.x)
      assert lines or min(car.asked) > -1.6, min(car.asked)

  def test_the_push_leaves_the_model_its_braking(self):
    """0x3a 6:11: close under the set speed a push of 0.01 m/s^2 took the place of the 0.46 that the model braked with. And none in a bend"""
    def asked(v: float, model: float, sideways: float = 0.0) -> float:
      rule = Approach(ONLY["floor"], DT_MDL)
      w = replace(known(v, a_model=model, x=v * T, speeds=np.full(len(T), v), yaw_rates=np.full(len(T), sideways / v)), v_set=18.0, reach=1000.0)
      least = [rule.floor(w) for _ in range(100)][-1]
      return model if least is None else max(model, least)
    assert asked(17.6, -0.4) < -0.3 and asked(18.0, -0.1) == -0.1
    assert asked(16.6, 0.0) > 0.35 and asked(15.0, 0.0, 1.8) == 0.0

  def test_the_push_goes_gently(self):
    """0x3a 8:23: 0.5 m/s^2 of gas was gone in one frame because the plan got a little slower. A car ahead, a stop or a braking model still ends it at once"""
    v = 14.0
    clear = replace(known(v, a_model=-0.1, x=v * T, speeds=np.full(len(T), v), yaw_rates=np.zeros(len(T))), v_set=18.0, reach=1000.0)
    slower = replace(clear, speeds=np.linspace(v, 0.8 * v, len(T)))
    def after(w: World) -> list[float]:
      rule = Approach(ONLY["floor"], DT_MDL)
      pushed = [rule.floor(clear) for _ in range(100)][-1]
      assert pushed is not None and pushed > 0.3
      return [pushed] + [w.a_model if (least := rule.floor(w)) is None else least for _ in range(20)]
    for w in (slower, replace(clear, hint=0.5)):
      asked = after(w)
      assert max(-np.diff(asked)) < 0.05 and asked[-1] == w.a_model, asked
    for w in (replace(clear, busy=True), replace(clear, leads=((20.0, v - 3.0),)), replace(clear, a_model=-0.8), replace(clear, turn=50.0)):
      assert after(w)[1] == w.a_model

  def test_a_first_guess_from_afar_does_not_stay(self):
    """0c 2:14: from 50 m away the plan's slowest place was 9 m short. Held to that the car stood 12 m before the driver's place, and once more at the line"""
    for start in (7.0, 9.0):
      car = Car(start, ONLY["stop"])
      while car.t < 45.0 and car.x < 140.0 and not car.rule.hold:
        place = (110.0 if car.x > 62.0 else 101.0) - car.x
        speeds, model = np.full(len(T), car.v), 0.0
        if 0.0 < place < 55.0 and car.v > self.LOW:
          model = -(car.v ** 2 - self.LOW ** 2) / (2 * max(place, 0.5))
          after = T - 2 * place / (car.v + self.LOW)
          speeds = np.where(after > 0.0, self.LOW + 1.2 * np.maximum(after, 0.0), np.maximum(car.v + model * T, self.LOW))
        x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
        car.step(replace(known(car.v, x=x, speeds=speeds), a_model=model), model)
      assert car.rule.hold and 106.0 < car.x < 113.0, (start, car.x)

  def test_a_turn_is_none(self):
    car, path = self.drive(turns=0.4, turns_after=5.0)
    assert not car.rule.hold and min(v for _, v in path) > 1.0

  def test_no_stop_for_a_tight_bend_of_the_map(self):
    """As at 00000007, 27:03 (radius 26 m) and 0000000e, 2:20 (16 m): the plan rolls straight on for a while, and it is a corner. A wide bend is no reason"""
    for b, stops in ((Bend(-29.0, 25.0, 26.0), False), (Bend(9.0, 29.0, 16.0), False), (Bend(-59.0, 169.0, 72.0), True), (Bend(20.0, 40.0, 16.0), True)):
      for start in (7.0, 9.0, 11.0):
        car, path = self.drive(start=start, bends=(b,))
        assert car.rule.hold == stops and (stops or min(v for _, v in path) > 1.0), (b, start)

  def test_a_sign_in_a_tight_bend(self):
    """Also one that the car is past already by the map, as at 0000000c, 2:21"""
    for off in (-3.0, 0.0, 3.0):
      car, _ = self.drive(lines=(Line(0.0),), off=off, bends=(Bend(5.0, 25.0, 12.0),))
      assert car.rule.hold and 105.0 < car.x < 111.5, (off, car.x)

  def test_a_model_that_stands_in_a_tight_bend(self):
    """As at 00000007, 1:47, where the map has nothing either: that stop stays complete"""
    for start in (7.0, 11.0):
      car = Car(start, ONLY["stop"])
      while car.t < 40.0 and car.x < 90.0 and not car.rule.hold:
        left = 80.0 - car.x
        x, speeds = plan_to_stop(car.v, max(left, 0.3))
        car.step(known(car.v, x=x, speeds=speeds, bends=(Bend(left - 20.0, left + 5.0, 33.0),)), -car.v ** 2 / (2 * max(left, 0.5)) if left < 40.0 else 0.0)
      assert car.rule.hold and abs(car.x - 80.0) < 3.0, (start, car.x)

  def test_a_bend_takes_no_more_than_its_speed(self):
    """3 mph planned in a corner of 16 m: braking evenly is for the 10 mph it is driven with, unless a sign, a car or the turn signal is a reason"""
    speeds = 8.0 - 6.5 * (np.minimum(T, 5.0) / 5.0) ** 2  # braking harder toward the corner
    x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
    w = known(8.0, x=x, speeds=speeds, bends=(Bend(25.0, 45.0, 16.0),))
    plain = Approach._planned(replace(w, bends=()))[0]
    assert Approach._planned(w)[0] < 0.9 * plain
    for reason in ({"lines": (Line(24.0),)}, {"leads": ((30.0, 2.0),)}, {"busy": True}, {"bends": (Bend(25.0, 45.0, 60.0),)}):
      assert Approach._planned(replace(w, **reason))[0] == plain, reason

  def test_no_stop_where_the_road_bends_after_all(self):
    rule = Approach(ONLY["stop"], DT_MDL)
    speeds = np.where(T < 5.25, 8.0 - 1.2 * T, 1.7 + 1.2 * (T - 5.25))
    x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
    for _ in range(approach.STRAIGHT_FRAMES):
      rule.cap(known(8.0, x=x, speeds=speeds), 0.0)
    assert rule.stop_at is not None and rule.unmapped
    for _ in range(approach.BENT_FRAMES):
      rule.cap(known(8.0, x=x, speeds=speeds, yaw_rates=np.full(len(T), 0.1)), 0.0)
    assert rule.stop_at is None

  def test_a_light_that_the_map_lacks_is_no_sign(self):
    """The model plans to stand there by itself: braking as before, nothing held back, and off again when it turns green"""
    car = Car(14.0, ONLY["stop"])
    while car.x < 75.0:
      left = 100.0 - car.x
      x, speeds = plan_to_stop(car.v, left)
      w = replace(known(car.v, x=x, speeds=speeds), a_model=-car.v ** 2 / (2 * left))
      assert car.rule.wait(w) is None and not car.rule.unmapped
      car.step(w, w.a_model)
    assert car.rule.stop_at is not None
    for _ in range(approach.GIVE_UP_FRAMES + 30):  # it lets go of the brakes within about a second
      out = car.step(replace(known(car.v, speeds=car.v + T), a_model=1.0), 1.0)
    assert out == 1.0 and car.rule.stop_at is None

  def test_going_on_after_waiting(self):
    """It looked like a sign and was none, such as a light that turned green: the car goes as soon as the model does"""
    rule = Approach(ONLY["stop"], DT_MDL)
    speeds = np.where(T < 5.25, 8.0 - 1.2 * T, 1.7 + 1.2 * (T - 5.25))
    x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
    w = replace(known(8.0, x=x, speeds=speeds), a_model=-1.1)
    for _ in range(approach.STRAIGHT_FRAMES + 4):
      rule.cap(replace(w, a=-rule.last), -1.1)
      rule.wait(w)
    assert rule.unmapped
    w = replace(known(8.0, speeds=8.0 + T), a_model=1.0)
    outs = []
    for _ in range(approach.GIVE_UP_FRAMES + 30):
      assert rule.wait(w) is None
      outs.append(rule.cap(w, 1.0))
    assert outs[-1] == 1.0 and rule.stop_at is None

  def test_not_early_and_not_at_a_crawl(self):
    for lines in ((), (Line(0.0),)):
      car, path = self.drive(lines=lines)
      assert next(v for left, v in path if left < 25.0) > 6.2, "12 mph with 25 m left was too slow"
      # 4.2 until 2026-12-29: that meant 1.7 to 2.2 m/s^2 at 5 to 7 mph with the real model
      assert car.rule.hold and sum(v < 4.47 for _, v in path) * DT_MDL < 4.5 and min(car.asked) > -1.9

  def test_lets_go_toward_the_end(self):
    """As the driver does: hardest before the last few mph, less than 1.0 m/s^2 in the last second, and no second bite"""
    for lines in ((), (Line(0.0),)):
      for start in (9.0, 11.0, 14.0):
        car, path = self.drive(start=start, lines=lines)
        speeds = np.array([v for _, v in path])
        felt = -np.diff(speeds) / DT_MDL
        assert car.rule.hold and speeds[int(felt.argmax())] > 3.0 and felt[-20:].max() < 1.0, (start, len(lines))
        slow = felt[speeds[:-1] < 4.47]
        assert (slow - np.minimum.accumulate(slow)).max() < 0.15, (start, len(lines))

  def test_a_line_that_the_model_puts_too_far_away(self):
    """2 and 3 m too far until 8 m before it: the place may only come nearer slowly at the end, but it has to"""
    for sign, too_far, start in itertools.product((True, False), (0.0, 2.0, 3.0), (9.0, 13.0)):
      car = Car(start, ONLY["stop"])
      while car.t < 40.0 and car.x < 90.0 and not car.rule.hold:
        left = 80.0 - car.x
        x, speeds = plan_to_stop(car.v, max(left + (too_far if left > 8.0 else 0.0), 0.3))
        w = known(car.v, x=x, speeds=speeds, a=car.a, lines=(Line(left),) if sign else ())
        car.step(w, -car.v ** 2 / (2 * max(left, 0.5)) if left < 40.0 else 0.0)
      assert car.rule.hold and 76.0 < car.x < 80.3, (sign, too_far, start, car.x)

  def test_a_sign_that_the_map_has_too_far_away(self):
    """8 m too far, as tried at 0e 16:13: the place that stays put on the road wins, and nothing else changes"""
    for off, start in itertools.product((0.0, 8.0, 12.0), (9.0, 11.0)):
      car, _ = self.drive(start=start, lines=(Line(off),), off=off)
      assert car.rule.hold and 105.0 < car.x < 111.0, (off, start, car.x)

  def test_missing_braking_is_asked_for_early(self):
    rule = Approach(ONLY["stop"], DT_MDL)
    for has, short in ((1.5, 0.0), (1.1, 0.4), (0.2, approach.SHORT_MOST)):
      rule.asks.clear()
      rule.short = 0.0
      for _ in range(60):
        rule.last = 1.5
        rule._feel(world(9.0, a=-has))
      assert abs(rule.short - short) < 0.05, (has, rule.short)
    for asked, has, short in ((1.0, 0.55, 0.45), (1.0, 1.0, 0.0), (0.7, 0.2, 0.0)):  # 0000004a 5:24, at 9 mph
      rule.asks.clear()
      rule.short = 0.0
      for _ in range(60):
        rule.last = asked
        rule._feel(world(4.0, a=-has))
      assert abs(rule.short - short) < 0.05, (asked, has, rule.short)

  def test_firm_begins_later_than_gentle(self):
    speeds = [next(v for left, v in self.drive(lines=(Line(0.0),), firm=firm)[1] if left < 20.0) for firm in (1.2, 1.5, 1.9)]
    assert speeds == sorted(speeds) and speeds[-1] > speeds[0] + 0.3, speeds

  def test_the_model_gets_its_way_for_something_nearer(self):
    """Hard braking, a plan that slows down before the sign, or a car ahead: nothing is held back"""
    rule = Approach(ONLY["stop"], DT_MDL)
    x, speeds = plan_to_stop(9.0, 50.0)
    w = replace(known(9.0, x=x, speeds=speeds), a_model=-1.1, lines=(Line(50.0),), firm=1.5)
    for _ in range(10):
      rule.cap(w, -1.1)
    held = [rule.wait(w) for _ in range(10)][-1]  # it lets go of the brakes gradually
    assert held is not None and held > -1.0
    assert rule.wait(replace(w, a_model=-2.0)) == -2.0
    x, speeds = plan_to_stop(9.0, 25.0)
    assert rule.wait(replace(w, x=x, speeds=speeds)) is None
    assert rule.wait(replace(w, leads=((60.0, 9.0),))) is None


class TestReview(unittest.TestCase):
  """What a review of the later braking at signs found, 2026-12-29"""

  def to_the_sign(self, start: float = 13.4, grip: float = 9.0, firm: float = 1.5, rule: Approach | None = None, ahead=None, slowest: float = 1.4) -> Car:
    """A certain sign at 180 m, where the model rolls on at slowest m/s, or doesn't see it (0). grip: the most the tires give"""
    car, line = Car(start, ONLY["stop"]), 180.0
    car.rule = rule or car.rule
    while car.t < 60.0 and car.x < line + 40.0 and not car.rule.hold:
      left, x, speeds, model = line - car.x, car.v * T, np.full(len(T), car.v), 0.0
      if slowest and left < 65.0:
        rolls = left > 0.0 and car.v > slowest
        need = (car.v ** 2 - slowest ** 2) / (2 * max(left, 0.5)) if rolls else 0.0
        until = 2 * max(left, 0.0) / (car.v + slowest) if rolls else 0.0
        speeds, model = np.where(until > T, car.v - need * T, (slowest if rolls else car.v) + 1.2 * (T - until)), -need if rolls else 1.2
        x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
      leads = ahead(car, left) if ahead is not None else ()
      w = world(car.v, x=x, speeds=speeds, a_model=model, firm=firm, lines=(Line(left),), reach=1000.0, leads=leads, lead_accels=(0.0,) * len(leads))
      least = car.rule.wait(replace(w, a=car.a))
      before = car.v
      car.step(w, max(model, least) if least is not None else model)
      if car.a < -grip:
        car.a, car.v = -grip, max(before - grip * DT_MDL, 0.0)
    return car

  def test_a_car_that_crosses_takes_no_stop_away(self):
    for seconds in (0.1, 0.7, 1.4):
      began: list[float] = []

      def crossing(car, left, seconds=seconds, began=began):
        if car.v < 0.8 and car.t > 2.0 and not began:
          began.append(car.t)
        return ((8.0, 2.0),) if began and car.t - began[0] < seconds else ()

      car = self.to_the_sign(ahead=crossing)
      assert began and car.rule.hold and abs(car.x - 180.0) < 3.0, (seconds, car.x)

  def test_the_car_ahead_in_the_queue_still_counts(self):
    """It stands at the line, and the place behind it is no stop of ours"""
    rule = Approach(ONLY["stop"], DT_MDL)
    x, speeds = plan_to_stop(6.0, 25.0)
    for _ in range(30):
      rule.cap(world(6.0, x=x, speeds=speeds, lines=(Line(25.0),), reach=1000.0), -0.7)
    assert rule.stop_at is not None and rule.by_sign
    rule.cap(world(6.0, x=x, speeds=speeds, lines=(Line(25.0),), reach=1000.0, leads=((20.0, 0.0),), lead_accels=(0.0,)), -0.7)
    assert rule.stop_at is None

  def test_a_certain_sign_farther_on_is_not_this_one(self):
    """At a crossing that only should have a sign, the model rolls at 5.6 mph, and the next certain sign is 300 m on"""
    rule = Approach(ONLY["stop"], DT_MDL)
    speeds = np.where(T < 5.0, 10.0 - 1.4 * T, 3.0 + 1.2 * (T - 5.0))
    x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
    where = float(x[speeds.argmin()])
    for _ in range(30):
      rule.cap(world(10.0, x=x, speeds=speeds, lines=(Line(where, sure=False), Line(where + 300.0)), reach=1000.0), -1.4)
    assert rule.stop_at is not None and rule.stop_at < where + 5.0

  def test_firm_stands_before_the_line_too(self):
    for kind in driving_mode.STOPPING:
      for start in (11.2, 13.4, 15.6):
        for slowest in (0.0, 1.4):
          car = self.to_the_sign(start, firm=kind.firm, slowest=slowest)
          assert car.rule.hold and 176.0 < car.x < 180.5, (kind, start, slowest, car.x)

  def test_snow(self):
    """Gentle holds the line with 1.3 m/s^2 of grip, as with the wipers on near freezing. After a stop that slid the next one begins earlier"""
    car = self.to_the_sign(grip=1.3, firm=driving_mode.STOPPING[0].firm, slowest=0.0)
    assert car.rule.hold and car.x < 180.0, car.x
    slid = self.to_the_sign(grip=1.3, firm=1.65, slowest=0.0)
    assert slid.x > 180.0 and slid.rule.grip < 1.5
    slid.rule.reset(0.0, True, (Line(0.0),))
    assert slid.rule.grip < 1.5, "the driver's gas pedal is no reason to forget it"
    rule = Approach(ONLY["stop"], DT_MDL)
    rule.grip = slid.rule.grip
    assert self.to_the_sign(grip=1.3, firm=1.65, slowest=0.0, rule=rule).x < 180.0

  def test_a_dry_road_is_no_snow(self):
    for start in (9.0, 13.4, 17.0):
      assert self.to_the_sign(start, firm=1.6).rule.grip == math.inf
    rule = Approach(ONLY["stop"], DT_MDL)
    for _ in range(60):
      rule.cap(world(10.0, a=2.0), 0.0)
    assert rule.grip == math.inf, "speeding up, as downhill, is no braking that falls short"
    for _ in range(60):
      rule.cap(world(10.0, a=-1.66), -2.19)
    assert rule.grip == math.inf, "the most that the brakes fell short on the dry drives of 2026-12-29"

  # 0000004c on 2027-01-01, 20 per second from 2:37.56 and 1:23.9 on: what the plan asked for, and how much the car slowed down
  BUILDING_UP = (((0.0, 0.62, 1.2, 1.5, 1.72, 1.85, 2.04, 2.24, 2.15, 2.1), (0.0, 0.0, 0.05, 0.1, 0.19, 0.29, 0.75, 1.18, 1.37, 1.51)),
                 ((1.17, 1.55, 1.74, 1.94, 2.11, 2.34, 2.5, 2.5, 2.5, 2.5, 2.5), (0.87, 0.99, 0.96, 1.06, 1.23, 1.19, 1.19, 1.26, 1.3, 1.38, 1.65)))

  @staticmethod
  def brake(rule: Approach, asked, has, every: float) -> None:
    at = np.arange(0.0, (len(asked) - 1) * every, DT_MDL)
    times = np.arange(len(asked)) * every
    for ask, slows in zip(np.interp(at, times, asked), np.interp(at, times, has), strict=True):
      rule._feel(world(8.0, a=-slows))
      rule.last = ask

  def test_brakes_that_still_build_up_are_no_snow(self):
    for (asked, has), every in zip(self.BUILDING_UP, (0.4, 0.25), strict=True):
      rule = Approach(ONLY["stop"], DT_MDL)
      self.brake(rule, asked, has, every)
      assert rule.grip == math.inf, rule.grip

  def test_snow_is_forgotten(self):
    for proven, seconds, forgotten in ((False, 60.0, False), (True, 0.1, True), (False, approach.GRIP_FOR + 1.0, True)):
      rule = Approach(ONLY["stop"], DT_MDL)
      self.brake(rule, (2.0,) * 9, (1.2,) * 9, 0.25)
      assert rule.grip == 1.2
      for _ in range(round(seconds / DT_MDL)):
        rule.grips(proven)
      assert (rule.grip == math.inf) == forgotten, (proven, seconds)


class TestFixedPlace(unittest.TestCase):
  """0000000e, 16:13: a sign on no map after a bend, behind a car that goes on through. The model rolled at 5 mph, and so did the car"""

  def drive(self, slowest: float = 2.2, bend: float = 0.0, moving: float = 0.0, ahead=None, tap: tuple[float, float] | None = None) -> Car:
    """The line is at 120 m. bend: 1/m around it. moving: m/s, the place moves along, as in traffic. tap: m before the line, s"""
    car, tapped = Car(13.0, ONLY["stop"]), 0.0
    while car.t < 45.0 and car.x < 170.0 and not car.rule.hold:
      left = 120.0 + moving * car.t - car.x
      rolls, speeds, model = 0.0 < left < 60.0 and car.v > slowest, np.minimum(car.v + 1.2 * T, 13.0), 1.2 if car.v < 13.0 else 0.0
      if rolls:
        need, until = (car.v ** 2 - slowest ** 2) / (2 * max(left, 0.5)), 2 * left / (car.v + slowest)
        speeds, model = np.where(until > T, car.v - need * T, np.minimum(slowest + 1.2 * (T - until), 13.0)), -need
      x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
      yaw = np.where(np.abs(x - left) < 12.0, bend * speeds, np.where(x < left - 12.0, speeds / 120.0, 0.0))
      leads = ahead(car, left) if ahead is not None else ()
      w = world(car.v, x=x, speeds=speeds, yaw_rates=yaw, a_model=model, reach=1000.0, leads=leads, lead_accels=(0.0,) * len(leads))
      if tap is not None and left < tap[0] and tapped < tap[1]:
        tapped += DT_MDL
        car.rule.reset(car.v, True, ())
        car.v += 1.0 * DT_MDL
        car.x += car.v * DT_MDL
        car.t += DT_MDL
        continue
      least = car.rule.wait(replace(w, a=car.a))
      car.step(w, max(model, least) if least is not None else model)
    return car

  def test_it_stands_before_the_line(self):
    for slowest in (1.6, 2.0, 2.4):
      car = self.drive(slowest)
      assert car.rule.hold and 115.0 < car.x < 120.5, (slowest, car.x)

  def test_behind_a_car_that_goes_on(self):
    car = self.drive(ahead=lambda car, left: ((max(left + 5.0, 22.0), 7.0),) if left > 4.0 else ())
    assert car.rule.hold and 115.0 < car.x < 120.5, car.x

  def test_not_in_a_corner(self):
    """0000000e, 2:20: a right angle by a house, taken at 10 mph"""
    for slowest in (1.8, 2.4):
      assert not self.drive(slowest, bend=1 / 10.0).rule.hold, slowest

  def test_not_in_traffic(self):
    assert not self.drive(moving=3.0, ahead=lambda car, left: ((max(left, 1.0) + 5.0, 3.0),)).rule.hold

  def test_a_tap_only_moves_it_up(self):
    """0000000e, 17:11: 0.4 s of the gas pedal at 3 mph, and the car went on over the line"""
    car = self.drive(tap=(4.0, 0.4))
    assert car.rule.hold and car.x < 121.0, car.x
    assert not self.drive(tap=(12.0, 1.3)).rule.hold, "a real press is the driver's word"
    assert not self.drive(tap=(4.0, 1.6)).rule.hold, "slow and near as well"

  def tapped(self, v: float, at: float, seconds: float, lines: tuple = (), by_sign: bool = False) -> Approach:
    rule = Approach(ONLY["stop"], DT_MDL)
    rule.stop_at, rule.by_sign, rule.unmapped, rule.moved = at, by_sign, not by_sign, True
    for _ in range(round(seconds / DT_MDL)):
      rule.reset(v, True, lines)
    return rule

  def test_at_speed_any_press_ends_a_stop_that_no_map_knows(self):
    for v, at in ((17.9, 60.0), (8.0, 20.0), (3.5, 5.0), (2.5, 12.0)):
      assert self.tapped(v, at, 0.1).stop_at is None, (v, at)
    assert self.tapped(2.0, 5.0, 0.4).stop_at is not None
    # 0000003a, 2:58: 1.2 s of gas from 5 mph to creep, 8 m before the place where he stood then
    assert self.tapped(2.3, 9.0, 1.2).stop_at is not None
    assert self.tapped(2.3, 9.0, 1.6).stop_at is None, "he drives on"
    assert self.tapped(4.2, 9.0, 1.2, (Line(9.0),), by_sign=True).stop_at is None, "faster, a second is a real press"

  def test_no_gas_toward_the_stop_after_a_tap(self):
    """0000003a, 2:59: the model wanted 0.5 m/s^2 at 5 mph with 7 m left"""
    rule = self.tapped(2.2, 8.0, 1.2)
    assert rule.cap(known(2.2), 0.5) <= 0.0 and rule.stop_at is not None
    assert self.tapped(0.8, 8.0, 1.2).cap(known(0.8), 0.5) == 0.5, "slow and far from it, it may roll up"
    rule = self.tapped(2.2, 8.0, 1.6)
    assert rule.cap(known(2.2), 0.5) == 0.5, "he drives on"

  def test_a_sign_on_the_map_stays_after_a_tap(self):
    for v, at in ((15.0, 60.0), (8.0, 20.0), (2.0, 5.0)):
      sign = (Line(at + 2.0),)
      rule = self.tapped(v, at, 0.4, sign, by_sign=True)
      assert rule.stop_at is not None and rule.dismissed <= 0.0, (v, at)
      assert self.tapped(v, at, 1.6 if v < approach.TAP_SPEED else 1.2, sign, by_sign=True).stop_at is None, "a real press"
    learned = (replace(Line(22.0), learned=True),)
    assert self.tapped(8.0, 20.0, 0.1, learned, by_sign=True).stop_at is None

  def test_before_the_stop_is_settled(self):
    """The car slows down for a sign on the map that the model doesn't see yet. A tap only pauses that, a real press ends it for this sign"""
    for seconds, stays in ((0.3, True), (1.3, False)):
      rule = Approach(ONLY["stop"], DT_MDL)
      for _ in range(12):
        rule.cap(known(14.0, lines=(Line(62.0),)), 0.0)
      assert rule.demands["sign"].active
      for _ in range(round(seconds / DT_MDL)):
        rule.reset(14.0, True, (Line(60.0),))
      assert (rule.dismissed <= 0.0) == stays, (seconds, rule.dismissed)


class TestMovingUp(unittest.TestCase):
  """On 2026-12-29 a second of gas at a stop sign, to move up and look, ended in 1.65 m/s^2 and the brake pedal."""

  def off(self, kind: str) -> list[tuple[float, float]]:
    rule, out = Approach(ONLY["stop"], DT_MDL), []
    lines = (Line(3.0, kind, True),)
    rule.reset(1.0, True, lines)
    v = 1.3
    for _ in range(200):
      out.append((v, rule.cap(known(v), 1.6)))
      v += out[-1][1] * DT_MDL
    return out

  def test_gently_at_a_sign(self):
    pulls = self.off("stopSign")
    assert max(a for v, a in pulls if v < approach.GO_GENTLY_BELOW) == approach.GO_GENTLY
    assert pulls[-1][1] == 1.6

  def test_as_ever_at_a_light(self):
    assert min(a for _, a in self.off("trafficLight")) == 1.6

  def test_pulling_off_behind_a_car_is_no_stop(self):
    """In a jam the car ahead drove off, ours began to roll, and with the plan's slowest place being where it was it stood until the driver pressed the gas"""
    def off(lines: tuple = ()) -> Car:
      car, lead, speed = Car(0.0, ONLY["stop"]), 8.0, 0.0
      car.rule.moved = True
      while car.t < 15.0 and not car.rule.hold:
        speed = min(speed + 1.0 * DT_MDL, 13.0) if car.t > 2.0 else 0.0
        lead += speed * DT_MDL
        # as the model planned it in the simulator: 0.1 at 0.26 m/s, 0.7 at 0.93, 2.3 at 2.4
        speeds = np.minimum(np.interp(car.v, [0.0, 0.26, 0.93, 2.4], [0.0, 0.1, 0.6, 2.3]) + 1.2 * T, 13.0) if car.t > 3.5 else np.zeros(len(T))
        x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
        car.step(known(car.v, x=x, speeds=speeds, lines=lines, leads=((lead - car.x, speed),), lead_accels=(0.0,)), 0.7 if car.t > 3.5 else -0.2)
      return car
    assert not (car := off()).rule.hold and car.x > 30.0, car.x

  def test_braked_a_little_too_much(self):
    """65 mph, 35 m behind a car that brakes to 10 mph in 5 s: down to 0.03 m/s with the planner still braking lightly, and then it stood for good"""
    rule, v, distance = Approach(ONLY["stop"], DT_MDL), 4.3, 7.2
    for i in range(80):  # the same car has been ahead all along: from 28 m at 65 mph to 7.2 m at 4.3 m/s
      before = float(np.interp(i, [0, 79], [29.0, 4.4]))
      speeds = np.maximum(before - 3.5 * T, 2.0)
      x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
      rule.cap(known(before, x=x, speeds=speeds, leads=((float(np.interp(i, [0, 79], [28.0, 7.2])), max(before - 5.0, 4.4)),), lead_accels=(-3.0,)), -3.5)
    out = []
    for i in range(140):
      t = i * DT_MDL
      planned = float(np.interp(t, [0.0, 0.6, 1.4, 1.6, 2.0, 3.0], [-2.7, -1.3, -0.2, -0.04, 0.2, 0.4]))
      v = float(np.interp(t, [0.0, 0.6, 1.4, 1.6], [4.3, 1.95, 0.23, 0.0]))
      distance += (4.4 - v) * DT_MDL
      speeds = np.interp(v, [0.0, 0.9, 1.4, 4.3], [0.0, 0.0, 0.4, 2.3]) + 1.2 * np.maximum(T - v / 2.0, 0.0)
      x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
      out.append((planned, rule.cap(known(v, x=x, speeds=speeds, leads=((distance, 4.4),), lead_accels=(0.0,)), planned)))
      if distance > 24.0:
        break
    assert not rule.hold and rule.stop_at is None and out[-1][0] == out[-1][1] > 0.3, out[-1]

    # the brakes have let go, it rolls at last, and the distance to the car ahead jumps, as it did in the simulator. Then that car is far ahead
    def rolls(planned=0.5, lines=(), leads=lambda i: ((16.6 + 0.2 * i, 3.9),)) -> Approach:
      after = copy.deepcopy(rule)
      for i in range(60):
        v = 0.012 * i
        speeds = 0.2 * v + 1.2 * np.maximum(T - 0.3, 0.0)
        x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
        after.cap(known(v, x=x, speeds=speeds, leads=leads(i), lead_accels=(0.0,) * len(leads(i)), lines=lines), planned)
      return after
    assert not (after := rolls()).hold and after.stop_at is None
    assert rolls(planned=0.0).hold, "the model doesn't want to go any more"
    assert rolls(lines=(Line(0.5),)).hold, "a line of the map counts"

  def test_the_car_ahead_drives_over_the_line(self):
    """In a row at a sign that no map has: the car ahead goes, ours moves up to the line behind it, and there it stands until the driver presses the gas"""
    def wants(v: float, left: float) -> float:
      return float(np.clip((min(math.sqrt(1.6 * max(left, 0.0)), 3.0) - v) / 0.5, -2.0, 1.0))
    for line in (1.5, 2.0, 3.0, 4.5, 6.0, 8.0):
      for pull in (0.8, 2.0):
        car, lead, speed = Car(0.0, ONLY["stop"]), 6.0, 0.0
        car.rule.moved = True
        while car.t < 16.0 and not (car.rule.hold and car.v < 0.05):
          speed = min(speed + pull * DT_MDL, 13.0) if car.t > 4.0 else 0.0
          lead += speed * DT_MDL
          goes = lead - 6.0 > 2.0  # when the car ahead has gone so far the model wants to go as well, up to the line
          v, x, speeds, places = car.v, 0.0, [car.v], [0.0]
          for step in np.diff(T):  # its plan
            for _ in range(round(step / 0.02) or 1):
              v = max(v + wants(v, line - car.x - x) * 0.02, 0.0) if goes else 0.0
              x += v * 0.02
            speeds.append(v)
            places.append(x)
          leads = ((lead - car.x, speed),)
          car.step(known(car.v, x=np.array(places), speeds=np.array(speeds), leads=leads, lead_accels=(0.0,)), wants(car.v, line - car.x) if goes else -0.2)
        assert car.rule.hold and car.x < line + 0.5, (line, pull, car.x, car.t)

  def test_it_stays_standing_at_a_crossing(self):
    """0000000e, 4:25: engaged again while standing, with cross traffic. The model asked for 0.03 to 0.15 m/s^2, and could ask for more"""
    def asked(planned: float, ahead=lambda t: (), lines: tuple = (), waited: float = 0.0) -> float:
      rule = Approach(ONLY["stop"], DT_MDL)
      for _ in range(round(waited / DT_MDL)):
        rule.cap(known(0.0, x=np.zeros(len(T)), speeds=np.zeros(len(T)), leads=((9.0, 0.0),), lead_accels=(0.0,)), 0.0)
      speeds = 0.02 + np.minimum(1.2 * T, 9.0)
      x = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
      for i in range(100):
        leads = ahead(i * DT_MDL)
        out = rule.cap(known(0.25, x=x, speeds=speeds, lines=lines, leads=leads, lead_accels=(0.0,) * len(leads)), planned)
      return out
    for planned in (0.05, 0.15, 0.7):
      assert asked(planned) < -0.3, planned
      assert asked(planned, lambda t: ((30.0 + 5.0 * t, 5.0),)) < -0.3, "a car far beyond the crossing"
      assert asked(planned, lambda t: ((12.0 + 6.0 * (int(t) % 2), 1.5),)) < -0.3, "cars that cross the road, a second each"
      assert asked(planned, lambda t: ((14.0, 0.0),)) < -0.3, "one that stands on the other side"
      assert asked(planned, lambda t: ((12.0, 2.0),), (Line(5.0),)) < -0.3, "a stop sign on the map before it"
    assert asked(0.7, lambda t: ((10.0 + 2.0 * t, 2.0),), waited=3.5) == 0.7, "behind a car that drives on the model goes"
    assert asked(0.25, lambda t: ((10.0 + 2.0 * t, 2.0),), waited=3.5) < -0.3, "not for a faint wish"
    assert asked(0.7, lambda t: (), waited=3.5) < -0.3 and asked(0.1, lambda t: ((10.0 + 2.0 * t, 2.0),), waited=3.5) < -0.3

  def test_hard_braking_for_traffic_makes_no_line(self):
    """65 mph behind a car that brakes to 10 mph with 5 m/s^2 and rolls on: the plan's slowest place stayed where it was, as at a sign on no map"""
    def behind(planned: float) -> float | None:
      rule, x, v = Approach(ONLY["stop"], DT_MDL), 0.0, 13.0
      while x < 30.0:
        left = 40.0 - x
        speeds = np.where(T < 2 * left / (v + 2.5), v - (v ** 2 - 2.5 ** 2) / (2 * left) * T, 2.5 + 0.5 * T)
        points = np.concatenate(([0.0], np.cumsum(np.diff(T) * (speeds[1:] + speeds[:-1]) / 2)))
        rule.cap(known(v, x=points, speeds=np.maximum(speeds, 2.5), leads=((left - 1.0, 4.5),), lead_accels=(-4.0,)), planned)
        x += v * DT_MDL
        v = max(v - 3.0 * DT_MDL, 5.0)
      return rule.stop_at
    assert behind(-3.5) is None
    assert behind(-1.5) is not None, "a sign on no map behind a car that goes on"


class TestCoast(unittest.TestCase):
  def test_down_to_the_set_speed(self):
    for fast, most in ((0.9, 0.2), (2.2, 0.4), (6.0, 0.51)):
      a = v = 0.0
      v, lowest, below = 15.0 + fast, 0.0, 0.0
      for _ in range(800):
        a = get_cruise_accel(15.0, v, a, a, DT_MDL, too_fast=approach.COAST)
        v, lowest = v + a * DT_MDL, min(lowest, a)
        below = min(below, v - 15.0)
      assert -most <= lowest < 0.0 and abs(v - 15.0) < 0.3 and below > -0.2, (fast, lowest, v, below)

  def test_an_unresponsive_driver_is_not_coasted(self):
    planner, sm = LongitudinalPlanner(sonata()), Recording()
    for service in ('carState', 'controlsState', 'modelV2', 'radarState', 'selfdriveState', 'vehicleParameters'):
      m = messaging.new_message(service, valid=True)
      if service == 'carState':
        m.carState.vEgo, m.carState.vCruise = 5.0, 54.0
      elif service == 'controlsState':
        m.controlsState.longControlState, m.controlsState.forceDecel = 'pid', True
      elif service == 'modelV2':
        m.modelV2.position.t = T.tolist()
        m.modelV2.position.x, m.modelV2.velocity.x, m.modelV2.acceleration.x = (5.0 * T).tolist(), [5.0] * len(T), [0.0] * len(T)
        m.modelV2.init('leadsV3', 3)
      sm.update([m.as_reader()])
    for _ in range(60):
      planner.update(sm)
    assert planner.a_cruise < -1.1


class TestFloor(unittest.TestCase):
  def least(self, w: World, frames: int = 100) -> float | None:
    rule = Approach(Settings(), DT_MDL)
    out = None
    for _ in range(frames):
      out = rule.floor(w)
      rule.cap(w, 0.0)
    return out

  def test_clear_road(self):
    assert self.least(known(15.0)) is not None
    little, much = self.least(known(18.0)), self.least(known(15.0))
    assert 0.0 < little <= approach.FLOOR_PUSH[1][0] < much <= approach.FLOOR_PUSH[1][1], "more only where much is missing"
    assert self.least(known(20.0)) is None, "at the set speed there is nothing to do"
    assert self.least(known(15.0), 20) is None, "the road has to be clear for a while"
    assert self.least(known(15.0, leads=((80.0, 15.0),))) is not None, "a car that is far ahead and no slower"

  def test_a_model_that_asks_for_a_touch_less(self):
    """0f 6:05, 44 mph set on an open road: the model asked for -0.05 to -0.1 all the time, and the car stayed 1 to 1.5 mph under it"""
    assert self.least(known(19.6, a_model=-0.05)) > 0.05, "0.9 mph under it"
    assert self.least(known(19.92, a_model=-0.05)) is None, "0.2 mph is nothing to push for"
    braking = self.least(known(19.6, a_model=-0.45))
    assert braking is None or braking < -0.3, "what it really brakes for stays"

  def test_far_under_the_set_speed(self):
    """The car ahead has turned off, 45 mph is set and the road is empty: the model alone stayed at 17 mph"""
    most = approach.FLOOR_PUSH[1][1] + approach.FLOOR_MORE[1][1]
    assert abs(self.least(known(10.0)) - most) < 1e-6
    assert self.least(known(24.0, v_set=34.0)) == approach.FLOOR_PUSH[1][1], "as before on fast roads"
    assert self.least(known(7.4)) is not None and self.least(known(6.4)) is None
    assert self.least(known(7.4, v_set=11.0)) is None, "a slow road"
    for reason in ({"lines": (Line(60.0),)}, {"turn": 150.0}, {"bends": (Bend(30.0, 60.0, 15.0),)}, {"a_model": -0.7}, {"leads": ((15.0, 7.4),)}):
      assert self.least(known(7.4, **reason)) is None, reason
    car, speeds = Car(7.2, Settings()), []
    for _ in range(400):
      car.step(known(car.v, a_model=0.1), 0.1)
      speeds.append(car.v)
    assert speeds[-1] > 18.0 and np.abs(np.diff(car.asked)).max() <= approach.FLOOR_JERK * 2 * DT_MDL + 1e-6, "in 20 s, and evenly"

  def test_the_car_ahead_has_turned_off(self):
    """It slowed ours to 12 mph, and then the road is empty: one in six crept on at that speed for 8 s (simulated)"""
    def after(lead_v: float, followed: float = 4.0, seconds: float = 3.0, **kwargs) -> float | None:
      rule, out = Approach(Settings(), DT_MDL), None
      for n in range(round((followed + seconds) / DT_MDL)):
        w = known(5.4, leads=((15.0, lead_v),)) if n < followed / DT_MDL else known(5.4, **kwargs)
        out = rule.floor(w)
        rule.cap(w, 0.0)
      return out
    assert after(5.0) > 0.9
    assert after(5.0, seconds=1.0) is None, "the road has to be clear for a while all the same"
    assert after(0.5) is None, "a car that stands: the camera may have lost it"
    assert after(5.0, followed=1.0) is None, "one that only crossed"
    assert after(5.0, seconds=approach.FLOOR_LEFT + 2.0) is None, "long gone, and the push has faded"
    assert after(5.0, v_set=10.0) is None, "a slow road"
    for reason in ({"lines": (Line(60.0),)}, {"turn": 150.0}, {"bends": (Bend(20.0, 50.0, 10.0),)}, {"a_model": -0.7}, {"hint": 0.4}, {"busy": True}):
      assert after(5.0, **reason) is None, reason

  def test_the_gap_does_not_grow(self):
    """3 s behind traffic that drives on, the model content: with 4 s here the gap grew every time that traffic slowed down for a moment"""
    for v in (15.0, 28.0):
      assert self.least(known(v, v_set=v + 3.0, leads=((3.0 * v, v),))) is not None
      assert self.least(known(v, v_set=v + 3.0, leads=((2.2 * v, v),))) is None, "near enough"
      assert self.least(known(v, v_set=v + 3.0, leads=((3.0 * v, v - 1.0),))) is None, "a slower one is caught up with anyway"

  def test_a_model_that_objects_ends_in_a_steady_speed(self):
    """The model wants 13 m/s here and brakes more the faster it goes. The car settles in between and doesn't surge."""
    car = Car(13.0, Settings())
    speeds = []
    for _ in range(1200):
      a_model = 0.12 * (13.0 - car.v)
      car.step(known(car.v, a_model=a_model), a_model)
      speeds.append(car.v)
    assert 14.0 < speeds[-1] < 17.5
    assert np.ptp(speeds[-400:]) < 0.1 and np.abs(np.diff(car.asked[-400:])).max() < 0.02

  def test_at_once_after_the_gas_pedal(self):
    """After a light, with 40 mph set, he pressed the gas four times: each time the car waited before it helped again."""
    def first(gas: bool, **kwargs) -> int | None:
      rule = Approach(Settings(), DT_MDL)
      for _ in range(20):
        rule.reset(15.0, gas)
      for i in range(100):
        if rule.floor(known(15.0, **kwargs)) is not None:
          return i
        rule.cap(known(15.0, **kwargs), 0.0)
      return None
    assert first(True) <= 1 < 20 < first(False)
    for reason in ({"lines": (Line(100.0),)}, {"leads": ((33.0, 15.0),)}, {"bends": (Bend(40.0, 90.0, 30.0),)}, {"a_model": -0.7}):
      assert first(True, **reason) is None, "the gas pedal is no reason to speed up toward something"

  def test_any_reason_keeps_it_off(self):
    slower = np.maximum(15.0 - 0.5 * T, 0.0)
    for name, reason in {"car ahead": {"leads": ((33.0, 15.0),)}, "slower car": {"leads": ((90.0, 13.0),)}, "a hint of one": {"hint": 0.3},
                         "driver": {"busy": True}, "turn": {"turn": 150.0}, "stop line": {"lines": (Line(120.0),)},
                         "light": {"lines": (Line(100.0, "signal"),)}, "bend on the map": {"bends": (Bend(60.0, 90.0, 30.0),)},
                         "model brakes": {"a_model": -0.7}, "model objects": {"a_model": -0.55},
                         "model plans less": {"speeds": slower},
                         "no set speed": {"v_set": math.inf}}.items():
      assert self.least(replace(known(15.0), **reason)) is None, name
    assert self.least(known(approach.FLOOR_SPEED - 0.1, v_set=14.0)) is None, "slow"
    assert self.least(known(15.0, reach=0.0)) is None, "no map: a stop sign that the model hasn't seen yet would be sped up to"
    assert self.least(known(15.0, reach=100.0)) is None and self.least(known(15.0, reach=200.0)) is not None, "the map ends soon"
    assert self.least(bend(15.0, 90.0, 40.0, reach=1000.0)) is None, "curve"


class TestPlanner(OpenpilotTestCase):  # with settings of its own: tests that run at the same time change these
  def setUp(self):
    self.params = Params()
    for param in Settings.PARAMS.values():
      self.params.remove(param)
    self.addCleanup(lambda: [self.params.remove(param) for param in Settings.PARAMS.values()])

  def turn(self, on: bool) -> None:
    for param in Settings.PARAMS.values():
      self.params.put_bool(param, on, block=True)

  def test_off_is_out_of_the_way(self):
    self.turn(False)
    planner = PlannerApproach(sonata(), DT_MDL)
    assert not planner.enabled and planner.lead_room == 0.0 and planner.cap(1.2) == 1.2 and not planner.hold

  def test_defaults(self):
    settings = PlannerApproach(sonata(), DT_MDL).settings
    assert all(getattr(settings, name) for name in Settings.PARAMS)

  def test_other_cars_are_left_alone(self):
    CP = sonata()
    CP.brand = "toyota"
    assert not PlannerApproach(CP, DT_MDL).enabled
    CP = sonata()
    CP.openpilotLongitudinalControl = False
    assert not PlannerApproach(CP, DT_MDL).enabled

  def test_failure_leaves_the_plan(self):
    planner = PlannerApproach(sonata(), DT_MDL)
    assert planner.floor({}, 20.0, 1.45, 0.3, False) == 0.3
    assert not planner.enabled and planner.cap(-0.4) == -0.4

  def test_it_stays_on(self):
    """Any error turns it off for the drive, without a sound. So a drive past every kind of thing has to leave it on."""
    planner, sm = PlannerApproach(sonata(), DT_MDL), Recording()
    for frame in range(1200):
      distance = 300.0 - 0.7 * (frame % 600)
      v = 14.0 if frame < 900 else 0.0
      m, CS, info = messaging.new_message('modelV2'), messaging.new_message('carState'), messaging.new_message('whiskersMapInfo', valid=frame % 400 < 300)
      m.modelV2.velocity.x, m.modelV2.position.x = [v] * len(T), (v * T).tolist()
      m.modelV2.orientationRate.z = [0.1 if frame % 300 > 200 else 0.0] * len(T)
      CS.carState.vEgo = v
      info.whiskersMapInfo.reach = 1000.0
      info.whiskersMapInfo.stops = [{"distance": distance, "kind": ("stopSign", "signal", "yield", "railroad")[frame // 600 % 4], "facesUs": frame % 2 == 0}]
      info.whiskersMapInfo.curves = [{"start": distance, "end": distance + 60.0, "radius": 50.0}]
      sm.update([x.as_reader() for x in ([m, CS, info] if frame % 20 == 0 else [m, CS])])
      if frame % 500 > 480:
        planner.reset(sm)
      else:
        asked = planner.cap(planner.floor(sm, 20.0, 1.45, -0.4 if frame % 100 > 50 else 0.2, False))
        assert planner.enabled and math.isfinite(asked), frame
      planner.fill(messaging.new_message('whiskersSpeedPlan').whiskersSpeedPlan.approach)

  def test_one_broken_plan(self):
    """One frame of the model that isn't a number doesn't let the brakes off."""
    planner, sm, asked = PlannerApproach(sonata(), DT_MDL), Recording(), 0.0
    for frame in range(60):
      m = messaging.new_message('modelV2')
      slowing = np.maximum(12.0 - 1.5 * T, 0.0)
      m.modelV2.velocity.x = slowing.tolist()
      where = np.concatenate(([0.0], np.cumsum(np.diff(T) * (slowing[1:] + slowing[:-1]) / 2)))
      m.modelV2.position.x = [float('nan')] * len(T) if frame == 40 else where.tolist()
      m.modelV2.orientationRate.z = [0.0] * len(T)
      CS = messaging.new_message('carState')
      CS.carState.vEgo = 12.0
      sm.update([m.as_reader(), CS.as_reader()])
      before, asked = asked, planner.cap(planner.floor(sm, 20.0, 1.45, -0.1, False))
      assert planner.enabled and -HARDEST <= asked <= before + 0.01, (frame, before, asked)
    assert asked < -1.0, "still braking for the stop"

  def test_the_map_doesnt_know_for_a_moment(self):
    """After a bad GPS fix the map says so for a second or more. A sign that was 60 m ahead is still there"""
    planner, sm, left = PlannerApproach(sonata(), DT_MDL), Recording(), 60.0
    for frame in range(100):
      m, CS = messaging.new_message('modelV2'), messaging.new_message('carState')
      CS.carState.vEgo = 10.0
      messages = [m, CS]
      if frame % 20 == 0:
        info = messaging.new_message('whiskersMapInfo', valid=frame == 0)
        if frame == 0:
          info.whiskersMapInfo.reach, info.whiskersMapInfo.stops = 1000.0, [{"distance": left, "kind": "stopSign", "facesUs": True}]
        messages.append(info)
      sm.update([x.as_reader() for x in messages])
      lines = planner._map(sm, 10.0)[0]
      if frame * DT_MDL < approach.MAP_STALE - 0.1:
        assert len(lines) == 1 and abs(lines[0].distance - (left - 10.0 * DT_MDL * frame)) < 1.0, frame
    assert not lines, "and after a while it is gone"

  def test_gentle_when_slippery(self):
    """Wipers near freezing. Not in the rain, and not on a cold dry day"""
    for wipers, degrees, slippery in (("off", -5.0, False), ("low", 9.0, False), ("low", 1.0, True)):
      planner, sm = PlannerApproach(sonata(), DT_MDL), Recording()
      m, CS, state = messaging.new_message('modelV2'), messaging.new_message('carState'), messaging.new_message('whiskersCarState')
      state.whiskersCarState.wipers, state.whiskersCarState.outsideTempValid, state.whiskersCarState.outsideTemp = wipers, True, degrees
      sm.update([x.as_reader() for x in (m, CS, state)])
      assert (planner._look(sm, 20.0, 1.45).firm == driving_mode.STOPPING[0].firm) == slippery, (wipers, degrees)

  def test_freezing_and_nothing_known_about_the_road(self):
    """Snow that lies there with the wipers off. As before until the car has braked as hard as that, then as on any road"""
    def firm(planner, sm, degrees: float, slowing: float = 0.0, seconds: float = DT_MDL, v: float = 10.0) -> float:
      for _ in range(round(seconds / DT_MDL)):
        m, CS, state = messaging.new_message('modelV2'), messaging.new_message('carState'), messaging.new_message('whiskersCarState')
        CS.carState.vEgo, CS.carState.aEgo = v, -slowing
        state.whiskersCarState.wipers, state.whiskersCarState.outsideTempValid, state.whiskersCarState.outsideTemp = "off", True, degrees
        sm.update([x.as_reader() for x in (m, CS, state)])
        world = planner._look(sm, 20.0, 1.45)
      return world.firm
    planner, sm = PlannerApproach(sonata(), DT_MDL), Recording()
    usual = firm(planner, sm, 5.0)
    assert usual > approach.UNPROVEN
    assert firm(planner, sm, -0.6) == approach.UNPROVEN
    assert firm(planner, sm, -0.6, slowing=1.0, seconds=3.0) == approach.UNPROVEN, "too little to show anything"
    assert firm(planner, sm, -0.6, slowing=6.0, seconds=3.0) == approach.UNPROVEN, "wheels that lock"
    assert firm(planner, sm, -0.6, slowing=1.7, seconds=0.3) == approach.UNPROVEN
    assert firm(planner, sm, -0.6) == approach.UNPROVEN
    assert firm(planner, sm, -0.6, slowing=1.7, seconds=0.7) == usual
    assert firm(planner, sm, -0.6, seconds=60.0) == usual
    assert firm(planner, sm, -0.6, seconds=approach.PROVEN_FOR) == approach.UNPROVEN, "that was a while ago"

  def test_the_first_stop_on_unknown_snow(self):
    """With 1.3 m/s^2 of grip, less than snow that has been driven on gives"""
    for start in (11.2, 13.4, 17.9):
      assert TestReview().to_the_sign(start, grip=1.3, firm=approach.UNPROVEN, slowest=0.0).x < 180.0, start

  def test_easing_off_is_not_undone(self):
    """The planner lowers the model's request for a sharp curve or for the steering's limit. Keep Up Speed leaves it there."""
    self.turn(True)
    for eased in (False, True):
      planner = PlannerApproach(sonata(), DT_MDL)
      with mock.patch.object(planner, "_look", side_effect=lambda *_: known(15.0)):
        for _ in range(100):
          asked = planner.floor(None, 20.0, 1.45, -0.3, eased)
          planner.cap(asked)
      assert (asked == -0.3) == eased, (eased, asked)

  def test_stopped_car_is_approached_softer(self):
    """The whole chain: radard, planner, LongControl, and the Sonata's brakes. The camera only, as in the operator's car."""
    s = Scenario("", 45 * MPH, 200.0, [(0, 0)], detect=110.0)
    self.turn(False)
    before = simulate(s, points=False)
    self.turn(True)
    after = simulate(s, points=False)
    assert not after.collided and after.max_brake > before.max_brake and after.min_ttc > before.min_ttc
    assert after.stopped_gap is not None and 2.0 < after.stopped_gap < 12.0

  def test_steady_gap_is_larger(self):
    s = Scenario("", 20.0, 45.0, [(0, 18.0)], duration=60.0)
    self.turn(False)
    before = simulate(s).trace[-1][1]
    self.turn(True)
    after = simulate(s).trace[-1][1]
    assert abs(after - before - approach.LEAD_ROOM * 18.0) < 2.0, (before, after)

  def test_message(self):
    planner = LongitudinalPlanner(sonata())
    planner.approach.rule.holding = True
    msg = messaging.new_message('whiskersSpeedPlan')
    planner.approach.fill(msg.whiskersSpeedPlan.approach)
    assert log.Event.from_bytes(msg.to_bytes()).__enter__().whiskersSpeedPlan.approach.holding
    assert get_T_FOLLOW(log.LongitudinalPersonality.standard) == 1.45


class TestNotice(unittest.TestCase):
  def test_press_the_gas(self):
    sm = messaging.SubMaster(['whiskersSpeedPlan'])
    CS = messaging.new_message('carState').carState
    msg = messaging.new_message('whiskersSpeedPlan', valid=True)
    notice = WaitingForGas()
    for i, holding in enumerate((False, True)):
      msg.whiskersSpeedPlan.approach.holding = holding
      sm.update_msgs(1.0 + i, [msg.as_reader()])
      sm.alive['whiskersSpeedPlan'] = True
      assert notice.update(sm, CS, True, "", False) == (WAITING if holding else None)
    CS.gasPressed = True
    assert notice.update(sm, CS, True, "", False) is None


if __name__ == "__main__":
  unittest.main()
