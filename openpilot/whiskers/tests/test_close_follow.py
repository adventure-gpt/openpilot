"""Closer behind a moving car at low speed (WhiskersCloseFollow)"""
from itertools import pairwise
from types import SimpleNamespace

import numpy as np

from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.tools.whiskers.lead_scenarios import Messages, Scenario, simulate, sonata
from openpilot.whiskers import close_follow
from openpilot.whiskers.approach import LEAD_ROOM, PlannerApproach
from openpilot.whiskers.close_follow import LEAST, LESS, CloseFollow

Personality = log.LongitudinalPersonality
MPH = CV.MPH_TO_MS
USUAL = 1.45 + LEAD_ROOM


def car(distance=15.0, speed=6.0, accel=0.0, radar=True, present=True):
  return SimpleNamespace(present=present, dRel=distance, vLead=speed, aLeadK=accel, radar=radar)


NOBODY = car(present=False)


def after(rule: CloseFollow, seconds: float, v: float, *leads, usual=USUAL, slippery=False) -> float:
  for _ in range(round(seconds / DT_MDL)):
    less = rule.update(v, leads or (car(speed=v), NOBODY), usual, slippery)
  return less


class TestRule(OpenpilotTestCase):
  def rule(self, v=6.0) -> CloseFollow:
    rule = CloseFollow(True, DT_MDL)
    assert abs(after(rule, 10.0, v) - LESS) < 1e-9
    return rule

  def test_by_speed(self):
    less = [after(CloseFollow(True, DT_MDL), 30.0, mph * MPH) for mph in (5, 10, 15, 17, 20, 25, 29, 30, 45, 70)]
    assert np.allclose(less[:4], LESS) and less[4] > 0.75 * LESS and less[-3:] == [0.0] * 3
    assert all(a >= b for a, b in pairwise(less))
    gaps = [close_follow_gap(v) for v in np.arange(0.0, 40.0, 0.1)]
    assert np.diff(gaps).min() > 0.0, "never closer at a higher speed"

  def test_least(self):
    assert after(CloseFollow(True, DT_MDL), 20.0, 6.0, usual=1.25) == 1.25 - LEAST
    assert after(CloseFollow(True, DT_MDL), 20.0, 6.0, usual=0.8) == 0.0

  def test_off(self):
    assert after(CloseFollow(False, DT_MDL), 20.0, 6.0) == 0.0

  def test_usual_distance(self):
    for why, leads in (("closing in", (car(speed=4.0), NOBODY)), ("it brakes", (car(accel=-2.5), NOBODY)), ("only the camera", (car(radar=False), NOBODY)),
                       ("nobody", (NOBODY, NOBODY)), ("the one before it stands", (car(), car(distance=25.0, speed=0.0))),
                       ("bad data", (car(distance=float("nan")), NOBODY)), ("bad speed", (car(speed=float("nan")), NOBODY)),
                       ("too far", (car(distance=60.0), NOBODY))):
      assert after(CloseFollow(True, DT_MDL), 10.0, 6.0, *leads) == 0.0, why
      assert after(self.rule(), LESS / close_follow.LETS_GO + 0.1, 6.0, *leads) == 0.0, why
    assert after(self.rule(), 1.0, 6.0, slippery=True) == 0.0

  def test_standing_car(self):
    rule = CloseFollow(True, DT_MDL)
    for v in np.arange(10.0, 0.0, -0.05):
      assert rule.update(v, (car(distance=6.0 + v * 2, speed=0.0), NOBODY), USUAL) == 0.0, "never for a car that stood before it was followed"
    rule = self.rule()
    for v in np.arange(6.0, 0.0, -0.05):
      assert rule.update(v, (car(distance=6.0 + v, speed=max(v - 0.3, 0.0)), NOBODY), USUAL) == LESS, "and one that was followed is, until it stands"

  def test_not_at_once(self):
    for v in (2.0, 6.0, 9.0):
      rule, less = CloseFollow(True, DT_MDL), 0.0
      for _ in range(200):
        now = rule.update(v, (car(speed=v), NOBODY), USUAL)
        assert 0.0 <= (now - less) * v <= close_follow.CLOSES_UP * DT_MDL + 1e-9
        less = now


def close_follow_gap(v: float) -> float:
  return (USUAL - LESS * np.interp(v, close_follow.SPEED, (1.0, 0.0))) * v


class TestPlanner(OpenpilotTestCase):
  def drive(self, scenario: Scenario, on: bool, points: bool = True):
    Params().put_bool("WhiskersCloseFollow", on, block=True)
    return simulate(scenario, sonata(strong=True), points=points)

  def steady(self, mph: float, on: bool, points: bool = True, personality=1) -> float:
    s = Scenario("steady", (mph + 5) * MPH, 50.0, [(0, mph * MPH)], duration=40.0, personality=personality)
    return float(np.mean([row[1] for row in self.drive(s, on, points).trace[-40:]]))

  def test_setting(self):
    strong = sonata(strong=True)
    assert LongitudinalPlanner(strong).close_follow.enabled, "on by default"
    assert not LongitudinalPlanner(sonata()).close_follow.enabled, "only with Stronger Emergency Braking"
    Params().put_bool("WhiskersCloseFollow", False, block=True)
    assert not LongitudinalPlanner(strong).close_follow.enabled
    Params().remove("WhiskersCloseFollow")
    strong.openpilotLongitudinalControl = False
    assert not LongitudinalPlanner(strong).close_follow.enabled

  def test_closer_at_low_speed(self):
    for mph, closer in ((10, 2.6), (20, 4.3)):
      before, now = (self.steady(mph, on) for on in (False, True))
      assert abs(before - now - closer) < 0.5, (mph, before, now)

  def test_every_driving_mode(self):
    for personality in (Personality.aggressive, Personality.relaxed):
      assert 3.0 < self.steady(20, False, personality=personality) - self.steady(20, True, personality=personality) < 5.0

  def test_same_on_faster_roads_and_by_camera(self):
    for mph, points in ((31, True), (45, True), (20, False)):
      assert self.steady(mph, False, points) == self.steady(mph, True, points), (mph, points)

  def test_same_behind_a_standing_car(self):
    for mph in (20, 30):
      s = Scenario("standing", mph * MPH, 150.0, [(0, 0)], detect=90.0)
      assert self.drive(s, False).trace == self.drive(s, True).trace, mph

  def test_stops_behind_a_car(self):
    for mph, brakes in ((10, 1.5), (15, 1.5), (20, 2.0), (15, 9.0), (20, 9.0)):
      v = mph * MPH
      s = Scenario("stops", v, 6 + USUAL * v, [(0, v), (15, v), (15 + v / brakes, 0)], duration=40.0)
      before, now = self.drive(s, False), self.drive(s, True)
      assert not now.collided and now.min_gap > 3.5, (mph, brakes, now.min_gap)
      assert abs(now.stopped_gap - before.stopped_gap) < 1.0, "it stands where it stood before"
      if brakes < 3.0:
        assert now.max_brake > -2.5 and now.max_brake > before.max_brake - 0.7, (mph, brakes, before.max_brake, now.max_brake)

  def test_reserve_for_a_stop(self):
    """The reserve of More Room Behind Cars shrinks with the distance, only for a car that the radar measures"""
    planner = PlannerApproach(sonata(), DT_MDL)
    sm = Messages()
    sm.receive(selfdriveState=log.SelfdriveState(personality=1))
    spares = []
    for radar in (True, False):
      state = log.RadarState()
      state.leadOne.present, state.leadOne.radar, state.leadOne.dRel = True, radar, 12.0
      sm.receive(radarState=state)
      spares.append([planner._look(sm, 20.0, 1.45 - closer, closer).spare for closer in (0.0, 0.3, 0.6)])
    assert np.allclose(spares, [[0.8, 0.5, 0.3], [0.8, 0.8, 0.8]]), spares
