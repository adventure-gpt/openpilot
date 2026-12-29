"""Stay Between the Lines: pushes away from a line the car gets too close to, and does nothing without a line, for the driver, or in the middle."""
import math
import unittest
from collections import deque
from typing import Any

import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car.honda.values import CAR as HONDA
from opendbc.car.car_helpers import interfaces
from opendbc.car.structs import car
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers import lane_guard
from openpilot.whiskers.lane_guard import CAR, HALF_WIDTH, MAX_ACCEL, MAX_JERK, PARAM, STRAIGHT, LaneGuard, LaneGuardControl
from openpilot.whiskers.tests.test_dm_off import sonata_cp

X, T = np.array(ModelConstants.X_IDXS), np.array(ModelConstants.T_IDXS)
V = 15.0
LANE = 3.2
CURVE = 0.008


def picture(left=-LANE / 2, right=LANE / 2, probs=(0.95, 0.95), stds=(0.06, 0.06), edges=(-6.0, 6.0), edge_stds=(1.0, 1.0), drift=0.0,
            bend=0.0, v=V, changing=False, path=None):
  """A modelV2 message. left, right, edges: m from the camera, right positive. drift: m to the right that the path gets in 2 s, in the lane;
  path: the same as m for each of T. bend: curvature of the road, which the path follows."""
  model = log.ModelDataV2.new_message()
  ahead = v * T
  with np.errstate(invalid="ignore"):  # a drift of infinity is one of the bad inputs
    sideways = drift * T / 2 if path is None else path
    heading = bend * ahead + np.gradient(sideways, T) / v

  def line(y):
    return {"x": X.tolist(), "y": (y + bend * X ** 2 / 2).tolist(), "z": [1.2] * len(X), "t": [0.0] * len(X)}
  model.laneLines = [line(left - LANE), line(left), line(right), line(right + LANE)]
  model.laneLineProbs = [0.1, *probs, 0.1]
  model.laneLineStds = [0.5, *stds, 0.5]
  model.roadEdges = [line(edge) for edge in edges]
  model.roadEdgeStds = list(edge_stds)
  model.position = {"x": ahead.tolist(), "y": (sideways + bend * ahead ** 2 / 2).tolist(), "z": [0.0] * len(T), "t": T.tolist()}
  model.orientation = {"x": [0.0] * len(T), "y": [0.0] * len(T), "z": heading.tolist(), "t": T.tolist()}
  model.action.desiredCurvature = bend
  model.meta.laneChangeState = "laneChangeStarting" if changing else "off"
  return model


def after(seconds=4.0, guard=None, v=V, hands_off=True, **road) -> float:
  """The lateral acceleration it adds once it has seen this road for a while."""
  guard = guard or LaneGuard()
  model = picture(v=v, **road)
  for _ in range(round(seconds / DT_MDL)):
    curvature = guard.update(model, v, hands_off)
  assert math.isclose(curvature * max(v, lane_guard.SPEED[0]) ** 2, guard.accel, abs_tol=1e-9)
  return guard.accel


class TestLaneGuard(unittest.TestCase):
  def test_nothing_in_the_middle(self):
    for bend in (0.0, 0.008, -0.008):
      self.assertAlmostEqual(after(bend=bend), 0.0, places=3, msg=f"{bend}")
    for off in (0.1, -0.1):  # a model that isn't quite in the middle is left alone
      self.assertEqual(after(left=-LANE / 2 + off, right=LANE / 2 + off), 0.0)

  def test_away_from_the_line_that_is_too_close(self):
    for bend in (0.001, CURVE, -CURVE):
      right = after(left=-1.95, right=1.25, bend=bend)
      left = after(left=-1.25, right=1.95, bend=-bend)
      self.assertLess(right, -0.1, "away from the white line is to the left")
      self.assertAlmostEqual(left, -right, places=5, msg="the yellow line counts as much as the white one")
      self.assertGreater(abs(after(left=-2.3, right=0.9, bend=bend)), abs(right), "over the line it pushes harder")

  def test_weaker_on_a_straight_road(self):
    """There the model may have a reason to leave the middle: somebody on the shoulder."""
    over = {"left": -2.8, "right": 0.4}
    self.assertAlmostEqual(after(bend=CURVE, **over), -MAX_ACCEL, places=5)
    self.assertAlmostEqual(after(**over), -MAX_ACCEL * STRAIGHT, places=5)
    self.assertAlmostEqual(after(bend=0.0005, **over), -MAX_ACCEL * STRAIGHT, places=5)

  def test_not_while_there_is_room(self):
    """The model plans its way back to the line for as long as it is pushed. That alone must not carry the car across the lane."""
    self.assertEqual(after(left=-1.6, right=2.0, drift=1.2, bend=CURVE), 0.0)  # 1.07 m of room on the right, and a path that uses it up
    self.assertLess(after(left=-2.1, right=1.45, drift=1.2, bend=CURVE), -0.2)  # 52 cm

  def test_acts_before_the_line_is_reached(self):
    self.assertLess(after(drift=0.7, bend=CURVE), -0.05)  # in the middle now, at the white line in two seconds
    self.assertGreater(after(drift=-0.7, bend=CURVE), 0.05)
    self.assertLess(after(drift=0.85), -0.05)  # over it, on a straight road
    self.assertGreater(after(drift=-0.85), 0.05)

  def test_room_to_go_around_something_on_a_straight_road(self):
    """A parked car or a cyclist: the model moves over and back, and says nothing about why."""
    around = np.interp(T, (0, 1.0, 2.5, 4.0, 6.0, 10.0), (0, 0.15, 0.55, 0.55, 0.0, 0.0))
    self.assertEqual(after(path=-around, guard=LaneGuard(room=True)), 0.0, "12 cm from the line, and left alone")
    self.assertGreater(after(path=-around), 0.03, "without the setting it holds the car in the lane, as on the first drives")
    self.assertLess(after(path=around, guard=LaneGuard(room=True)), -0.03, "not toward the edge, where they are")
    self.assertGreater(after(path=-around, bend=CURVE, guard=LaneGuard(room=True)), 0.03, "in a bend this is cutting it")
    self.assertGreater(after(path=-around * 1.6, guard=LaneGuard(room=True)), 0.03, "not over the line")
    near = {"left": -1.95, "right": 1.25}
    straight, bent = (after(guard=LaneGuard(room=True), bend=bend, **near) for bend in (0.0, 0.0005))
    self.assertAlmostEqual(straight, bent, places=2, msg="the white line's margin is the same on every road")

  def test_the_margin_changes_gradually_into_and_out_of_a_bend(self):
    guard, seen = LaneGuard(room=True), []
    for bend in np.concatenate((np.zeros(80), np.linspace(0, CURVE, 40), np.full(60, CURVE), np.linspace(CURVE, 0, 40), np.zeros(80))):
      guard.update(picture(left=-1.3, right=1.9, bend=float(bend)), V, True)
      seen.append((guard.straight, guard.accel))
    straight, accel = np.array(seen).T
    self.assertEqual((straight[79], straight[150], straight[-1]), (1.0, 0.0, 1.0))
    self.assertLess(np.abs(np.diff(straight)).max(), 0.11)
    self.assertEqual(accel[79], 0.0)
    self.assertGreater(accel[150], 0.1)
    self.assertLessEqual(np.abs(np.diff(accel)).max(), MAX_JERK * DT_MDL + 1e-9)
    self.assertEqual(np.count_nonzero(np.diff(accel > 0.02)), 2, "it comes and goes once")

  def test_lines_that_are_not_clear_do_nothing(self):
    near = {"left": -2.2, "right": 1.0}
    self.assertEqual(after(probs=(0.4, 0.4), **near), 0.0)
    self.assertEqual(after(probs=(0.0, 0.0), **near), 0.0)
    self.assertEqual(after(stds=(0.5, 0.5), **near), 0.0)
    self.assertEqual(after(probs=(0.95, 0.3), **near), 0.0, "a line on the left says nothing about where the one on the right is")
    self.assertLess(abs(after(probs=(0.65, 0.65), **near)), abs(after(**near)), "half sure is half as much")

  def test_one_clear_line_is_enough(self):
    self.assertLess(after(left=-2.4, right=0.8, probs=(0.0, 0.95), bend=CURVE), -0.3)
    self.assertGreater(after(left=-0.8, right=2.4, probs=(0.95, 0.0), bend=CURVE), 0.3)

  def test_wide_shoulder(self):
    # the edge of the pavement is 3 m farther: the white line counts
    self.assertLess(after(left=-2.4, right=0.8, edges=(-6.0, 3.8), edge_stds=(1.0, 0.1), bend=CURVE), -0.3)

  def test_edge_where_there_is_no_line(self):
    self.assertLess(after(left=-2.4, right=1.0, probs=(0.95, 0.0), edges=(-6.0, 1.0), edge_stds=(1.0, 0.1)), -0.1)
    self.assertEqual(after(left=-2.4, right=1.0, probs=(0.95, 0.0), edges=(-6.0, 1.0), edge_stds=(1.0, 0.6)), 0.0, "an edge it isn't sure of")
    self.assertEqual(after(probs=(0.0, 0.0), edges=(-2.0, 2.0), edge_stds=(0.1, 0.1)), 0.0)

  def test_waits_until_a_line_has_been_there(self):
    guard = LaneGuard()
    after(3.0, guard)
    model = picture(left=-2.4, right=0.8)  # the lines are somewhere else at once: these are other lines
    guard.update(model, V, True)
    self.assertEqual((guard.lines[0].trust, guard.lines[1].trust), (0.0, 0.0))
    self.assertEqual(guard.accel, 0.0)

  def test_flickering_line(self):
    guard, seen = LaneGuard(), []
    for i in range(200):
      guard.update(picture(left=-2.4, right=0.8, probs=(0.95, 0.95) if i // 4 % 2 else (0.1, 0.1)), V, True)
      seen.append(guard.accel)
    self.assertLess(max(map(abs, seen)), 0.25, "a line that comes and goes never counts in full")

  def test_two_lines_that_are_not_a_lane(self):
    self.assertEqual(after(left=-1.0, right=1.0), 0.0)   # 2 m: one of them is something else
    self.assertEqual(after(left=-4.8, right=0.8), 0.0)   # 5.6 m: a fork, or the lane next to an exit

  def test_narrow_lane(self):
    self.assertAlmostEqual(after(left=-1.2, right=1.2), 0.0, places=6)  # 27 cm on each side, less than the margin, and still calm
    self.assertLess(after(left=-1.4, right=1.0), 0.0)
    self.assertGreater(after(left=-1.0, right=1.4), 0.0)

  def test_bounds(self):
    rng = np.random.default_rng(0)
    guard, last = LaneGuard(), 0.0
    for i in range(3000):
      if i % 25 == 0:
        place, prob, drift, v = rng.uniform(-1.5, 1.5), rng.uniform(0.3, 1.0, 2), rng.uniform(-3, 3), rng.uniform(5, 35)
        model = picture(left=-1.6 - place, right=1.6 - place, probs=prob.tolist(), drift=drift, v=v)
      hands_off = i % 400 > 20
      guard.update(model, v, hands_off)
      self.assertLessEqual(abs(guard.accel), MAX_ACCEL + 1e-9)
      self.assertLessEqual(abs(guard.accel - last), MAX_JERK * DT_MDL * (1 if hands_off else 4) + 1e-9)
      last = guard.accel

  def test_the_driver_is_first(self):
    guard = LaneGuard()
    road = {"left": -2.4, "right": 0.8, "bend": CURVE}
    pushed = after(4.0, guard, **road)
    self.assertLess(pushed, -0.3)
    after(0.25, guard, hands_off=False, **road)
    self.assertEqual(guard.accel, 0.0, "gone a quarter of a second after the driver takes the wheel")
    after(0.9, guard, **road)
    self.assertEqual(guard.accel, 0.0, "and it doesn't come back at once")
    self.assertLess(after(3.0, guard, **road), -0.3)

  def test_slow_or_sharp(self):
    road = {"left": -2.4, "right": 0.8}
    self.assertEqual(after(v=4.0, **road), 0.0)
    self.assertEqual(after(v=6.0, bend=0.05, **road), 0.0, "a turn at a junction")
    self.assertLess(after(v=9.0, bend=CURVE, **road), -0.3)

  def test_bad_input(self):
    road = {"left": -2.4, "right": 0.8, "bend": CURVE}
    for bad in (math.nan, math.inf, -math.inf):
      guard = LaneGuard()
      after(2.0, guard, **road)
      self.assertEqual(guard.update(picture(**road), bad, True), 0.0)
      self.assertLess(after(4.0, guard, **road), -0.3, "it recovers")
      for change in ({"right": bad}, {"drift": bad}, {"left": bad, "right": bad}):
        for _ in range(30):
          self.assertTrue(math.isfinite(guard.update(picture(**(road | change)), V, True)), f"{change}")
      self.assertLess(after(5.0, guard, **road), -0.3)
    self.assertEqual(LaneGuard().update(log.ModelDataV2.new_message(), V, True), 0.0)

  def test_off(self):
    self.assertEqual(LaneGuard(on=False).update(picture(left=-2.4, right=0.8), V, True), 0.0)

  def closed_loop(self, stiff: float, wants: float, start: float, v=V, bend=CURVE, on=True, width=LANE, delay=0.35, seconds=40.0,
                  reads=1.0) -> np.ndarray:
    """Where the car goes, in m to the right of the middle, with a model that always plans its way back to its own favorite place in the lane and a
    car that answers late. reads: how much of the room to the white line the model reports."""
    guard, noise = LaneGuard(on), np.random.default_rng(1)
    place, speed, accel, asked = start, 0.0, 0.0, deque([0.0] * round(delay / DT_MDL))
    places = []
    for _ in range(round(seconds / DT_MDL)):
      off = place - wants
      plan = (off + (speed + stiff * off) * T) * np.exp(-stiff * T) - off
      room = (width / 2 - place - HALF_WIDTH) * reads
      model = picture(left=-width / 2 - place + noise.normal(0, 0.01), right=HALF_WIDTH + room + noise.normal(0, 0.01), v=v, path=plan, bend=bend)
      asked.append(-stiff ** 2 * off - 2 * stiff * speed + guard.update(model, v, True) * v ** 2)
      accel += (asked.popleft() - accel) * DT_MDL / (0.1 + DT_MDL)
      speed += accel * DT_MDL
      place += speed * DT_MDL
      places.append(place)
    return np.array(places)

  def test_stays_calm_in_a_closed_loop(self):
    """A model that wants to drive with a wheel on the white line."""
    line = LANE / 2 - HALF_WIDTH
    for v, stiff, delay in ((9.0, 0.6, 0.35), (15.0, 0.6, 0.35), (15.0, 0.8, 0.35), (15.0, 0.6, 0.45), (25.0, 0.8, 0.35)):
      case = f"{v} m/s, stiffness {stiff}, delay {delay}"
      alone = self.closed_loop(stiff, line, 0.0, v, on=False, delay=delay)
      self.assertAlmostEqual(line - alone[-200:].mean(), 0.0, places=2)
      guarded = self.closed_loop(stiff, line, 0.0, v, delay=delay)
      self.assertGreater(line - guarded[-200:].mean(), 0.1, case)
      self.assertLess(np.ptp(guarded[-200:]), 0.06, f"it swings: {case}")

  def test_never_past_the_middle(self):
    """From 70 cm over the white line, as in the worst recorded curve, back into a lane of 3.55 m: to the inside, and not across it."""
    for stiff in (0.4, 0.6, 0.8):
      for wants in (0.6, 1.0, 1.5):
        places = self.closed_loop(stiff, wants, start=3.55 / 2 - HALF_WIDTH + 0.7, width=3.55, seconds=20.0)
        self.assertGreater(places.min(), -0.1, f"stiffness {stiff}, wants {wants}")

class SM(dict):
  def __init__(self, **messages):
    super().__init__(messages)
    self.alive = dict.fromkeys(messages, True)
    self.valid = dict.fromkeys(messages, True)
    self.updated = dict.fromkeys(messages, True)

  def all_checks(self, services=None) -> bool:
    return True


class TestInControlsd(OpenpilotTestCase):
  ROAD = {"left": -2.4, "right": 0.8, "bend": CURVE}

  def guard(self, on: bool | None = True, CP=None) -> LaneGuardControl:
    if on is not None:
      Params().put_bool(PARAM, on, block=True)
    return LaneGuardControl(CP or sonata_cp(), Params())

  def messages(self, **state) -> SM:
    return SM(carState=car.CarState.new_message(**({"vEgo": V} | state)), modelV2=picture(**self.ROAD))

  def test_only_for_this_car_and_when_on(self):
    assert self.guard(None).guard is not None, "on by default"
    assert self.guard(False).guard is None
    honda = interfaces[HONDA.HONDA_CIVIC_2022].get_non_essential_params(HONDA.HONDA_CIVIC_2022)
    assert self.guard(True, honda).guard is None
    assert sonata_cp().carFingerprint == CAR

  def steer(self, control, sm, seconds=4.0, active=True) -> float:
    for i in range(round(seconds / DT_CTRL)):
      sm.updated['modelV2'] = i % 5 == 0
      added = control.update(sm, active)
    return added * V ** 2

  def test_room_only_when_chosen(self):
    self.assertEqual(self.guard().guard.straight_margin, (0.45, 0.45), "off by default: as it was driven")
    Params().put_bool("WhiskersLaneGuardRoom", True, block=True)
    self.assertEqual(self.guard().guard.straight_margin, (0.10, 0.45))

  def test_every_picture_once(self):
    control, sm = self.guard(), self.messages()
    self.steer(control, sm, 1.5)
    guard = control.guard
    assert guard is not None
    before = guard.accel
    sm.updated['modelV2'] = False
    added = {control.update(sm, True) for _ in range(20)}
    assert control.guard is guard and guard.accel == before and len(added) == 1, "it holds what it adds between two pictures"

  def test_when_it_steps_back(self):
    assert self.steer(self.guard(), self.messages()) < -0.3
    for state in ({"steeringPressed": True}, {"leftBlinker": True}, {"rightBlinker": True}):
      assert self.steer(self.guard(), self.messages(**state)) == 0.0, state
    sm = self.messages()
    sm['modelV2'] = picture(changing=True, **self.ROAD)
    assert self.steer(self.guard(), sm) == 0.0
    control = self.guard()
    self.steer(control, self.messages())
    assert self.steer(control, self.messages(), active=False) == 0.0
    assert abs(self.steer(control, self.messages(), 0.5)) == 0.0, "it starts from nothing after it was off"

  def test_failure_leaves_the_model(self):
    control, sm = self.guard(), self.messages()
    self.steer(control, sm)
    del sm['modelV2']
    assert control.update(sm, True) == 0.0 and control.guard is None
    control.send(None)

  def controls(self, on: bool, sm_model):
    from openpilot.selfdrive.controls.controlsd import Controls
    params = Params()
    params.put_bool(PARAM, on, block=True)
    params.put_bool("WhiskersLearnedSteering", False, block=True)
    params.put("CarParams", sonata_cp().to_bytes(), block=True)
    controls = Controls()
    sm: Any = SM(carState=car.CarState.new_message(vEgo=V, vCruise=60.0),
                 vehicleParameters=log.VehicleParameters.new_message(steerRatio=15.0, stiffnessFactor=1.0),
                 lateralTorqueParameters=log.LateralTorqueParameters.new_message(), longitudinalPlan=log.LongitudinalPlan.new_message(),
                 modelV2=sm_model, selfdriveState=log.SelfdriveState.new_message(enabled=True, active=True),
                 onroadEvents=messaging.new_message('onroadEvents', 0).onroadEvents, lateralManeuverPlan=log.LateralManeuverPlan.new_message(),
                 lateralDelay=log.LateralDelay.new_message(), whiskersLaneChange=custom.WhiskersLaneChange.new_message(),
                 whiskersAttention=custom.WhiskersAttention.new_message())
    controls.sm = sm
    controls.sm.valid['lateralManeuverPlan'] = False
    return controls

  def drive(self, controls, seconds=4.0) -> list[float]:
    asked = []
    for i in range(round(seconds / DT_CTRL)):
      controls.sm.updated['modelV2'] = i % 5 == 0
      CC, _ = controls.state_control()
      asked.append(CC.actuators.curvature)
    return asked

  def test_controlsd(self):
    road = self.ROAD | {"bend": 0.004}
    off, on = self.drive(self.controls(False, picture(**road))), self.drive(self.controls(True, picture(**road)))
    assert math.isclose(off[-1], 0.004, abs_tol=1e-6), "off: what the model asks for, and nothing else"
    assert on[-1] * V ** 2 < off[-1] * V ** 2 - 0.3, "on: away from the white line"
    expected, step = [0.0], 0.0
    for asked in on:  # upstream's own limits come after it
      step, _ = clip_curvature(V, expected[-1], asked, 0.0)
      assert math.isclose(step, asked, abs_tol=1e-9)
      expected.append(asked)

  def test_maneuver_tests_are_left_alone(self):
    controls = self.controls(True, picture(**self.ROAD))
    controls.sm.valid['lateralManeuverPlan'] = True
    controls.sm['lateralManeuverPlan'] = log.LateralManeuverPlan.new_message(desiredCurvature=0.002)
    assert math.isclose(self.drive(controls)[-1], 0.002, abs_tol=1e-6)

  def test_log(self):
    sent = []

    class PM:
      def send(self, name, msg):
        sent.append((name, msg.as_reader()))
    control, sm = self.guard(), self.messages()
    for i in range(400):
      sm.updated['modelV2'] = i % 5 == 0
      control.update(sm, True)
      control.send(PM())
    assert len(sent) == 80 and {name for name, _ in sent} == {'whiskersLaneGuard'}, "with every picture, not with every step"
    state = sent[-1][1].whiskersLaneGuard
    assert state.ready and state.accel < -0.3 and state.right.trust == 1.0 and not state.right.edge
    assert math.isclose(state.right.gap, 0.8 - HALF_WIDTH, abs_tol=1e-3) and math.isclose(state.left.gap, 2.4 - HALF_WIDTH, abs_tol=1e-3)


if __name__ == "__main__":
  unittest.main()
