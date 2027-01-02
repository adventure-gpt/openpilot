"""No swing of the wheel after the driver's own turn (WhiskersSoftStart)"""
import math
from itertools import pairwise
from typing import Any

from opendbc.car.honda.values import CAR as HONDA
from opendbc.car.car_helpers import interfaces
from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers.soft_start import FADE, HOLD, PARAM, RECENT, ROOM, SoftStart, SoftStartControl, needed
from openpilot.whiskers.tests import test_lane_guard
from openpilot.whiskers.tests.test_dm_off import sonata_cp

V = 5.5            # m/s, 12 mph as on 00000054
ASKED = -0.027     # 1/m, and what its model asked for
MOST = ROOM / V ** 2


def view(asked: float, bend: float = -0.005, v: float = V) -> Any:
  """A real modelV2: asks for one curvature, and draws a path with another"""
  msg = messaging.new_message('modelV2')
  model, times = msg.modelV2, ModelConstants.T_IDXS
  turned = [bend * v * t for t in times]
  model.position.t = times
  model.position.x = [v * t if abs(bend) < 1e-9 else math.sin(a) / bend for t, a in zip(times, turned, strict=True)]
  model.position.y = [0.0 if abs(bend) < 1e-9 else (1 - math.cos(a)) / bend for a in turned]
  model.action.desiredCurvature = asked
  return msg.as_reader().modelV2


def after_a_turn(soft: SoftStart, wait: float = 0.9, curvature: float = 0.15, v: float = V) -> SoftStart:
  for c, seconds in ((curvature, 2.0), (0.0, wait)):
    for _ in range(round(seconds / DT_CTRL)):
      assert soft.update(view_now, v, c, False, c) == c, "never touched while the driver steers"
  return soft


view_now = view(ASKED)


class TestSoftStart(OpenpilotTestCase):
  def asked(self, soft, model, seconds, v=V):
    wanted = model.action.desiredCurvature
    return [soft.update(model, v, 0.0, True, wanted) for _ in range(round(seconds / DT_CTRL))]

  def test_what_the_path_needs(self):
    for bend in (-0.03, -0.005, 0.005, 0.03):
      assert math.isclose(needed(view(0.0, bend), math.copysign(1, bend)), abs(bend), rel_tol=0.02)
      assert needed(view(0.0, bend), -math.copysign(1, bend)) == 0.0, "nothing to the other side"
    assert needed(messaging.new_message('modelV2').modelV2, 1.0) == math.inf, "an unknown path holds nothing back"

  def test_the_start_of_00000054(self):
    asked = self.asked(after_a_turn(SoftStart()), view_now, HOLD + FADE + 1)
    assert all(math.isclose(a, -MOST, abs_tol=1e-6) for a in asked[:round(HOLD / DT_CTRL) - 2]), asked[0]
    assert math.isclose(asked[-1], ASKED, abs_tol=1e-6), "and then everything is as before"
    assert max(abs(b - a) for a, b in pairwise(asked)) < 0.0003, "without a step at the end"

  def test_to_the_right_as_well(self):
    asked = self.asked(after_a_turn(SoftStart(), curvature=-0.15), view(-ASKED, 0.005), 1)
    assert math.isclose(asked[0], MOST, abs_tol=1e-6)

  def test_bends_and_turns_are_not_held_back(self):
    for bend in (0.025, 0.05, 0.1):
      for side in (1, -1):
        model = view(side * bend * 1.8, side * bend * 1.02)
        assert set(self.asked(after_a_turn(SoftStart()), model, 1)) == {model.action.desiredCurvature}

  def test_ordinary_requests_are_not_touched(self):
    for asked in (-0.012, -0.002, 0.0, 0.002, 0.012):
      model = view(asked)
      assert set(self.asked(after_a_turn(SoftStart()), model, 1)) == {model.action.desiredCurvature}

  def test_only_after_a_turn_by_hand(self):
    for soft in (SoftStart(), after_a_turn(SoftStart(), wait=RECENT + 0.1), after_a_turn(SoftStart(), curvature=0.02)):
      soft.update(view_now, V, 0.0, False, 0.0)
      assert set(self.asked(soft, view_now, 1)) == {view_now.action.desiredCurvature}
    fast = self.asked(after_a_turn(SoftStart()), view_now, 1, v=10.1)
    assert set(fast) == {view_now.action.desiredCurvature}, "not above 22 mph"

  def test_a_turn_by_openpilot_does_not_count(self):
    soft = SoftStart()
    for _ in range(200):
      soft.update(view_now, V, 0.15, True, 0.15)
    for _ in range(20):
      soft.update(view_now, V, 0.0, False, 0.0)
    assert set(self.asked(soft, view_now, 1)) == {view_now.action.desiredCurvature}

  def test_a_hand_in_between(self):
    soft = after_a_turn(SoftStart())
    self.asked(soft, view_now, 1)
    for _ in range(50):
      assert soft.update(view_now, V, 0.0, False, ASKED) == ASKED
    assert math.isclose(self.asked(soft, view_now, 0.5)[-1], -MOST, abs_tol=1e-6), "the time goes on counting"
    assert self.asked(soft, view_now, HOLD)[-1] == view_now.action.desiredCurvature


class TestSoftStartInControlsd(OpenpilotTestCase):
  def test_only_for_this_car_and_when_on(self):
    assert SoftStartControl(sonata_cp(), Params()).soft is not None, "on by default"
    honda = interfaces[HONDA.HONDA_CIVIC_2022].get_non_essential_params(HONDA.HONDA_CIVIC_2022)
    assert SoftStartControl(honda, Params()).soft is None
    Params().put_bool(PARAM, False, block=True)
    assert SoftStartControl(sonata_cp(), Params()).soft is None

  def test_a_failure_switches_it_off(self):
    control = SoftStartControl(sonata_cp(), Params())
    assert control.update({}, True, 0.0, ASKED) == ASKED and control.soft is None

  def drive(self, on: bool) -> list[float]:
    """The driver turns right with the signal on, lets go, and controlsd begins to steer"""
    Params().put_bool(PARAM, on, block=True)
    controls = test_lane_guard.TestInControlsd.controls(self, False, view_now)
    asked = []
    for i in range(700):
      turning = i < 200
      controls.sm['carState'] = car.CarState.new_message(vEgo=V, vCruise=60.0, steeringAngleDeg=-300.0 if turning else 0.0, steeringPressed=i < 250)
      controls.sm['selfdriveState'].active = controls.sm['selfdriveState'].enabled = i >= 250
      controls.sm.updated['modelV2'] = i % 5 == 0
      CC, _ = controls.state_control()
      asked.append(CC.actuators.curvature)
    return asked[250:]

  def test_controlsd(self):
    off, on = self.drive(False), self.drive(True)
    assert math.isclose(off[100], ASKED, abs_tol=1e-4), off[100]
    assert math.isclose(on[100], -MOST, abs_tol=1e-4), on[100]
    assert math.isclose(on[-1], ASKED, abs_tol=1e-4), "the same once the time is over"
