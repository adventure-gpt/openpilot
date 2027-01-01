"""The one-stop brake test: the real planner, the test, the real control loop and a simulated Sonata, with a driver at the buttons and pedals."""
import random
import time
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

import numpy as np

from opendbc.car.hyundai.values import CarControllerParams, HyundaiSafetyFlags, min_accel
from opendbc.car.interfaces import ACCEL_MAX, ACCEL_MIN
from opendbc.car.structs import car
from openpilot.cereal import custom, log, messaging
from openpilot.common.parameterized import parameterized
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.longcontrol import LongControl
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.system.manager.process_config import managed_processes
from openpilot.tools.longitudinal_maneuvers.maneuversd import MANEUVERS, STRONG_BRAKING_MANEUVERS
from openpilot.tools.whiskers.lead_scenarios import BRAKE_JERK, BRAKE_LAG, GAS_JERK, MPH, SUBSTEPS, Messages, sonata
from openpilot.whiskers import brake_test
from openpilot.whiskers.brake_test import ACCEL, RUNNING, BrakeTest
from openpilot.whiskers.brake_test_text import ENDED, NOT_NOW, UNAVAILABLE, VERDICTS, brake_test_text, verdict

ButtonType = car.CarState.ButtonEvent.Type
SET, RESUME, CANCEL = ButtonType.decelCruise, ButtonType.accelCruise, ButtonType.cancel
STEPS = list(custom.WhiskersBrakeTest.Step.schema.enumerants)
REASONS = list(custom.WhiskersBrakeTest.Reason.schema.enumerants)


def empty_road(model) -> None:
  """What the camera model says with nobody ahead: it always lists its leads, with no confidence in them"""
  for lead, t in zip(model.init('leadsV3', len(ModelConstants.LEAD_T_OFFSETS)), ModelConstants.LEAD_T_OFFSETS, strict=True):
    lead.probTime, lead.t = t, ModelConstants.LEAD_T_IDXS
    lead.x = lead.v = lead.a = [0.0] * len(ModelConstants.LEAD_T_IDXS)
  model.action.desiredAcceleration = 1.0  # it alone would speed up


class Drive:
  """A Sonata with WhiskersPilot and a driver. The road is flat and empty unless somebody puts a car on it."""

  def __init__(self, speed: float = 22 * MPH, engaged: bool = False, strong: bool = True, testing: bool = True, hardest: float = -9.0):
    """hardest: what the brakes are able or willing to do, m/s^2"""
    self.CP = sonata(strong=strong)
    self.planner = LongitudinalPlanner(self.CP, init_v=speed)
    self.control = LongControl(self.CP)
    self.test = BrakeTest(self.CP) if testing else None
    self.v, self.a, self.x, self.command, self.t = speed, 0.0, 0.0, 0.0, 0.0
    self.engaged, self.set_speed = engaged, max(speed, 25 * MPH)
    self.gas = self.brake = self.steering = self.soft_disabling = self.fault = self.stale = False
    self.blinker, self.angle = False, 0.0
    self.model_accel, self.model_stop = 1.0, False  # it alone would speed up
    self.other: float | None = None  # what something else in the planner asks for, such as a slowdown or hard braking
    self.lead: float | None = None  # m ahead, standing or not
    self.curvature = 0.0
    self.hardest = hardest
    self.pressed: list[int] = []
    self.held: list[int] = []  # pressed, and not let go of yet
    self.delay = deque([0.0] * max(1, round((self.CP.longitudinalActuatorDelay - BRAKE_LAG) / DT_CTRL)))
    self.log: list[SimpleNamespace] = []

  def press(self, button: int) -> None:
    self.pressed.append(button)

  def frame(self) -> SimpleNamespace:
    """A frame of the planner, and of the car until the next one"""
    states = []
    for i in range(SUBSTEPS):  # a press lasts a moment. Both of its events are in messages the planner's own carState skips
      events = [car.CarState.ButtonEvent(type=b, pressed=i == 0) for b in self.pressed] if i in (0, 2) else []
      events += [car.CarState.ButtonEvent(type=b, pressed=True) for b in self.held] if i == 0 else []
      states.append(car.CarState(vEgo=self.v, aEgo=self.a, buttonEvents=events, brakePressed=self.brake, gasPressed=self.gas,
                                 steeringPressed=self.steering, accFaulted=self.fault, leftBlinker=self.blinker,
                                 steeringAngleDeg=self.angle, standstill=self.v < 0.1, vCruise=self.set_speed * 3.6))
    if CANCEL in self.pressed or self.brake:
      self.engaged = False
    elif SET in self.pressed or RESUME in self.pressed:
      self.engaged = True
    self.pressed, self.held = [], []
    long_active = self.engaged and not self.gas

    radar, model = log.RadarState(), log.ModelDataV2()
    if self.lead is not None:
      radar.leadOne = log.RadarState.LeadData(present=True, dRel=self.lead, vLead=self.v, vLeadK=self.v, modelProb=0.99)
    empty_road(model)
    model.action.desiredAcceleration, model.action.shouldStop = self.model_accel, self.model_stop
    sm = Messages()
    sm.receive(radarState=radar, modelV2=model, carState=states[-1], carControl=car.CarControl(enabled=self.engaged, longActive=long_active),
               controlsState=log.ControlsState(longControlState=self.control.long_control_state, curvature=self.curvature, forceDecel=self.soft_disabling),
               selfdriveState=log.SelfdriveState(enabled=self.engaged), vehicleParameters=log.VehicleParameters())
    slowdowns = set(self.planner.slowdowns.sources)
    self.planner.update(sm)
    assert set(self.planner.slowdowns.sources) == slowdowns, "a slowdown failed, and is off without a word"
    if self.other is not None:
      self.planner.output_a_target = self.other
    asked = None
    if self.test is not None:
      asked = self.test.update(sm, states, not self.stale, brake_test.planner_slows(self.planner, model))
      if asked is not None:
        brake_test.take_over(self.planner, sm['carState'], asked, self.test.should_stop, self.test.step in ("brake", "done"))
        asked = float(self.planner.output_a_target)

    limits = min_accel(self.CP), CarControllerParams.ACCEL_MAX
    for _ in range(SUBSTEPS):
      wanted = float(np.clip(self.control.update(long_active, car.CarState(vEgo=self.v, aEgo=self.a), float(self.planner.output_a_target),
                                                 bool(self.planner.output_should_stop), limits), *limits))
      wanted = 1.5 if self.gas else -7.0 if self.brake else wanted if long_active else -0.2
      self.command += float(np.clip(wanted - self.command, -BRAKE_JERK * DT_CTRL, GAS_JERK * DT_CTRL))
      self.delay.append(max(self.command, self.hardest))
      self.a += (self.delay.popleft() - self.a) * DT_CTRL / BRAKE_LAG
      self.v += self.a * DT_CTRL
      if self.v <= 0.0:
        self.v, self.a = 0.0, max(self.a, 0.0)
      self.x += self.v * DT_CTRL
    self.t += DT_MDL
    f = SimpleNamespace(t=self.t, v=self.v, a=self.a, x=self.x, asked=asked, target=float(self.planner.output_a_target), active=long_active,
                        stop=bool(self.planner.output_should_stop),
                        step=self.test.step if self.test else "off", reason=self.test.reason if self.test else "none")
    self.log.append(f)
    return f

  def run(self, seconds: float) -> SimpleNamespace:
    for _ in range(round(seconds / DT_MDL)):
      f = self.frame()
    return f

  def until(self, *steps: str, seconds: float = 30.0) -> SimpleNamespace:
    for _ in range(round(seconds / DT_MDL)):
      f = self.frame()
      if f.step in steps:
        return f
    raise AssertionError(f"never got to {steps}, but {self.steps()}")

  def steps(self) -> list[str]:
    return [f.step for f, before in zip(self.log, [None, *self.log], strict=False) if before is None or f.step != before.step]

  @property
  def hardest_target(self) -> float:
    return min(f.target for f in self.log)


def pressed_set(speed: float = 22 * MPH, **kwargs) -> Drive:
  d = Drive(speed, **kwargs)
  d.run(1.0)
  d.press(SET)
  return d


class TestOneStop(unittest.TestCase):
  def test_the_whole_test(self):
    """Set, 25 mph, three seconds, one stop at 6, and the car waits for the driver"""
    d = pressed_set()
    d.until("done")
    self.assertEqual(["ready", "speedUp", "hold", "brake", "done"], d.steps())
    start, first = next(f for f in d.log if f.step == "speedUp"), next(f for f in d.log if f.step == "brake")
    before = [f for f in d.log if start.t <= f.t < first.t]
    self.assertLess(first.t - start.t, 10.0)
    self.assertLess(max(f.v for f in d.log), 25.7 * MPH)
    self.assertGreaterEqual(min(f.target for f in before), -0.5)
    self.assertLessEqual(max(f.target for f in before), 2.0)
    for f in before[-60:]:  # held for three seconds
      self.assertAlmostEqual(f.v, 25 * MPH, delta=0.35)

    # one stop, asked for with exactly 6 until the last bit, as Stronger Emergency Braking does it
    stop = [f for f in d.log if f.step == "brake"]
    self.assertEqual({ACCEL, ACCEL_MIN}, {f.target for f in stop})
    self.assertEqual(sorted(f.target for f in stop), [f.target for f in stop])
    self.assertTrue(all(f.target == ACCEL for f in stop if f.v > 3.6))
    self.assertGreater(d.test.braked, 5.3)
    self.assertLess(d.test.braked, 6.2)
    self.assertLess(d.log[-1].x - start.x, brake_test.LEAD_CLEAR)

    # it stays there
    at = d.x
    d.run(20.0)
    self.assertEqual("done", d.test.step)
    self.assertAlmostEqual(d.x, at, delta=0.2)
    self.assertEqual(d.v, 0.0)
    self.assertTrue(d.log[-1].stop)
    d.v = 0.5  # and would brake again if it started to roll
    self.assertTrue(d.frame().stop)

  @parameterized.expand([(False,), (True,)])
  def test_back_to_normal_driving(self, full_stop):
    """With Complete Stop, Then Wait for You the car waits for the gas after this stop too, as BRAKING.md says. Without, Resume is enough."""
    Params().put_bool("WhiskersFullStop", full_stop, block=True)
    self.addCleanup(Params().remove, "WhiskersFullStop")
    d = pressed_set()
    d.until("done")
    d.run(2.0)
    d.press(RESUME)
    d.run(1.0)
    self.assertEqual("finished", d.test.step)
    released = d.t - 1.0
    if full_stop:
      d.run(5.0)
      self.assertEqual(d.v, 0.0)
      d.gas = True
      d.run(1.0)
      d.gas, released = False, d.t  # until the pedal is felt, the brakes hold the car
    d.run(25.0)
    self.assertEqual("off", d.test.step)
    after = [f for f in d.log if f.t > released]
    self.assertTrue(all(f.asked is None for f in after))
    self.assertAlmostEqual(d.v, 25 * MPH, delta=0.5)
    targets = np.array([f.target for f in after])
    self.assertGreaterEqual(targets.min(), -0.6)  # no brakes left over from the test
    self.assertLess(np.abs(np.diff(targets)).max(), 0.35)  # and it moves off as gently as any other time
    # pressing Set again is only the Set button now
    for _ in range(3):
      d.press(SET)
      d.run(12.0)
    self.assertGreater(min(f.target for f in d.log if f.t > d.t - 36.0), -1.0)
    self.assertEqual(1, d.steps().count("brake"))

  def test_from_a_higher_speed(self):
    d = pressed_set(30 * MPH)
    d.until("done")
    first = next(f for f in d.log if f.step == "brake")
    self.assertAlmostEqual(first.v, 25 * MPH, delta=0.35)
    self.assertGreaterEqual(min(f.target for f in d.log if f.t < first.t), -2.0)

  def test_already_engaged(self):
    d = pressed_set(24 * MPH, engaged=True)
    self.assertEqual("ready", d.test.step)
    d.until("done")

  def test_starts_when_the_button_is_let_go(self):
    d = Drive(engaged=True)
    d.held = [SET]
    d.run(1.0)
    self.assertEqual("ready", d.test.step)
    d.press(SET)
    self.assertEqual("speedUp", d.frame().step)

  def test_foot_still_on_the_gas(self):
    d = Drive()
    d.run(1.0)
    d.gas = True
    d.press(SET)
    f = d.run(1.5)
    self.assertEqual(("ready", "gas"), (f.step, f.reason))
    d.gas = False
    d.until("done")
    # or never let go
    d = Drive(20 * MPH)
    d.gas = True
    d.press(SET)
    d.run(3.0)
    d.v = 24 * MPH
    d.run(2.5)
    self.assertEqual(("ready", "notEngaged"), (d.test.step, d.test.reason))

  def test_the_car_brakes_less(self):
    """What the test is for: it says what the car did, not what was asked"""
    d = pressed_set(hardest=-4.0)
    d.until("done")
    self.assertAlmostEqual(d.test.braked, 4.0, delta=0.1)
    self.assertEqual(ACCEL, d.hardest_target)

  def test_the_car_does_not_brake(self):
    d = pressed_set(hardest=-0.3)
    f = d.until("ended")
    self.assertEqual("notStopped", f.reason)
    self.assertFalse(d.test.stopped)
    self.assertLess(d.test.braked, 0.4)
    self.assertLess(f.t - next(f for f in d.log if f.step == "brake").t, brake_test.BRAKE_TIME + 0.2)
    d.run(10.0)
    self.assertEqual(1, d.steps().count("brake"))


class TestDoesNotStart(unittest.TestCase):
  def test_speed(self):
    for mph, reason in ((10, "tooSlow"), (18, "tooSlow"), (32, "tooFast"), (45, "tooFast"), (70, "tooFast")):
      d = pressed_set(mph * MPH)
      f = d.run(0.5)
      self.assertEqual(("ready", reason), (f.step, f.reason))
      d.run(20.0)  # goes on as an ordinary drive
      self.assertEqual(["ready"], d.steps())
      self.assertEqual("none", d.test.reason)
      self.assertTrue(all(f.asked is None for f in d.log))

  def test_other_buttons(self):
    for button in (RESUME, CANCEL, ButtonType.gapAdjustCruise, ButtonType.mainCruise):
      d = Drive(24 * MPH)
      d.press(button)
      d.run(15.0)
      self.assertEqual(["ready"], d.steps())

  def test_never_engages(self):
    d = Drive(24 * MPH)
    with mock.patch.object(Drive, "engaged", property(lambda self: False, lambda self, value: None), create=True):
      d.press(SET)
      d.run(6.0)
      self.assertEqual(("ready", "notEngaged"), (d.test.step, d.test.reason))
    d.engaged = True  # much later, by itself: that isn't an answer to Set anymore
    d.v = 24 * MPH
    d.run(10.0)
    self.assertEqual(["ready"], d.steps())

  def test_conditions(self):
    for reason, change in (("carAhead", {"lead": 60.0}), ("curve", {"curvature": 0.02}), ("curve", {"curvature": -0.02}),
                           ("handingBack", {"soft_disabling": True}),
                           ("handingBack", {"stale": True}), ("curve", {"angle": -30.0}), ("signal", {"blinker": True})):
      d = pressed_set()
      vars(d).update(change)
      d.run(0.5)
      self.assertEqual(("ready", reason), (d.test.step, d.test.reason))
      self.assertTrue(all(f.asked is None for f in d.log))
    d = pressed_set()
    d.lead = 150.0  # far enough
    d.until("done")

  def test_without_stronger_braking(self):
    """It says so, does nothing, and leaves the limit where it is"""
    d = pressed_set(strong=False)
    d.run(20.0)
    self.assertEqual((["unavailable"], "strongBrakingOff"), (d.steps(), d.test.reason))
    self.assertTrue(all(f.asked is None for f in d.log))
    self.assertGreaterEqual(d.hardest_target, ACCEL_MIN)
    self.assertFalse(d.CP.safetyConfigs[-1].safetyParam & HyundaiSafetyFlags.STRONG_BRAKING)

  def test_without_the_gas_and_brake(self):
    CP = sonata(strong=True)
    CP.openpilotLongitudinalControl = False
    self.assertEqual(("unavailable", "noSpeedControl"), (BrakeTest(CP).step, BrakeTest(CP).reason))


class TestSomethingElseWantsToStop(unittest.TestCase):
  """Until it brakes, the test never drives past what the planner or the model would slow down for"""

  CASES = {"the model slows": {"model_accel": -1.5}, "the model stops": {"model_stop": True}, "a slowdown": {"other": -1.2},
           "hard braking": {"other": -5.0}}

  def test_not_started(self):
    for name, change in self.CASES.items():
      with self.subTest(name):
        d = pressed_set(engaged=True)
        vars(d).update(change)
        f = d.run(0.5)
        self.assertEqual(("ready", "wouldSlow", None), (f.step, f.reason, f.asked))
        self.assertNotIn("speedUp", d.steps())

  def test_ends_the_approach(self):
    for step in ("speedUp", "hold"):
      for name, change in self.CASES.items():
        with self.subTest(step=step, case=name):
          d = pressed_set()
          d.until(step)
          vars(d).update(change)
          f = d.frame()
          self.assertEqual(("ready", "wouldSlow", None), (f.step, f.reason, f.asked))
          if "other" in change:
            self.assertEqual(change["other"], f.target)  # the planner's own, in the same frame
          if "model_accel" in change:
            self.assertLess(d.run(0.5).target, -1.0)
          if "model_stop" in change:
            self.assertTrue(f.stop)
          d.run(5.0)
          self.assertNotIn("brake", d.steps())

  def test_a_low_set_speed_is_not_a_reason(self):
    d = pressed_set(22 * MPH)
    d.set_speed = 20 * MPH
    d.until("done")
    self.assertNotIn("wouldSlow", [f.reason for f in d.log])
    d = pressed_set(30 * MPH, engaged=True)
    d.set_speed = 15 * MPH
    d.until("done")

  def test_the_lower_of_the_two_while_it_brakes(self):
    d = pressed_set()
    d.until("brake")
    d.run(0.3)
    d.other = -6.4
    self.assertEqual(-6.4, d.frame().target)
    d.other = -1.0
    f = d.frame()
    self.assertEqual(("brake", ACCEL), (f.step, f.target))

  def test_the_model_saying_stop_does_not_soften_its_stop(self):
    d = pressed_set()
    d.until("brake")
    d.model_stop = True  # as it may, seeing the car slow down
    d.until("done")
    self.assertGreater(d.test.braked, 5.3)


class TestTakingOver(unittest.TestCase):
  def test_the_driver_ends_it_at_every_step(self):
    for step in ("speedUp", "hold", "brake"):
      for reason, change, button in (("gas", {"gas": True}, None), ("brake", {"brake": True}, None), ("cancel", {}, CANCEL),
                                     ("button", {}, RESUME), ("button", {}, ButtonType.gapAdjustCruise), ("button", {}, SET),
                                     ("steering", {"steering": True}, None), ("fault", {"fault": True}, None),
                                     ("disengaged", {"engaged": False}, None)):
        with self.subTest(step=step, reason=reason):
          d = pressed_set()
          d.until(step)
          if step == "brake":
            d.run(0.7)
          vars(d).update(change)
          if button is not None:
            d.press(button)
          f = d.run(0.4) if reason == "steering" else d.frame()  # steering has to be held a moment
          self.assertEqual(("ended", reason), (f.step, f.reason))
          self.assertIsNone(f.asked)  # in the same frame
          d.run(0.6)
          d.gas = d.brake = d.steering = d.fault = False
          d.engaged, d.v, d.a = True, 24 * MPH, 0.0
          braked = d.steps().count("brake")
          for _ in range(3):  # not again on this drive, whatever is pressed
            d.press(SET)
            d.run(9.0)
          self.assertEqual(("off", braked), (d.test.step, d.steps().count("brake")))
          self.assertTrue(all(f.asked is None for f in d.log[-540:]))

  def test_a_short_touch_of_the_wheel(self):
    d = pressed_set()
    d.until("hold")
    d.steering = True
    d.run(0.2)
    d.steering = False
    d.until("done")

  def test_one_click_in_one_frame(self):
    """The press that starts it must not end it, however short the click"""
    d = Drive(24 * MPH, engaged=True)
    d.run(1.0)
    d.press(SET)
    self.assertIn(d.frame().step, ("speedUp", "hold"))  # which one depends on how much the planner sped up in that second
    d.until("done")

  def test_conditions_that_change_before_it_brakes(self):
    for step in ("speedUp", "hold"):
      for reason, change in (("carAhead", {"lead": 80.0}), ("curve", {"curvature": 0.02}), ("signal", {"blinker": True}),
                             ("handingBack", {"soft_disabling": True})):
        d = pressed_set()
        d.until(step)
        vars(d).update(change)
        f = d.frame()
        self.assertEqual(("ready", reason, None), (f.step, f.reason, f.asked))
        vars(d).update(lead=None, curvature=0.0, soft_disabling=False, blinker=False, v=24 * MPH)
        d.run(5.0)
        self.assertNotIn("brake", d.steps())
        d.press(SET)
        d.until("done")

  def test_speed_never_steady(self):
    d = pressed_set()
    d.until("speedUp")
    for _ in range(round((brake_test.APPROACH_TIME + 0.5) / DT_MDL)):
      d.v = 23 * MPH  # such as up a steep hill
      d.frame()
    self.assertEqual(("ready", "speedNotReached"), (d.test.step, d.test.reason))

  def test_once_it_brakes_it_finishes(self):
    """Letting go of the brakes halfway would surprise the driver more than the rest of the stop"""
    d = pressed_set()
    d.until("brake")
    d.lead, d.curvature, d.soft_disabling = 50.0, 0.02, True
    d.until("done")
    self.assertGreater(d.test.braked, 5.3)

  def test_ways_to_go_on(self):
    for way in (RESUME, SET, CANCEL, "gas", "brake"):
      d = pressed_set()
      d.until("done")
      d.run(1.0)
      if isinstance(way, str):
        setattr(d, way, True)
      else:
        d.press(way)
      f = d.frame()
      self.assertEqual(("finished", None), (f.step, f.asked), way)
      self.assertGreater(d.test.braked, 5.3)

  def test_anything_can_happen(self):
    """Random drivers and roads: it never brakes without three steady seconds and a Set, never twice, and never against the driver"""
    rng, stops = random.Random(0), 0
    for _ in range(60):
      d = Drive(rng.uniform(15, 35) * MPH, engaged=rng.random() < 0.5)
      last_set, calm = -1e9, 0
      for _ in range(rng.randrange(200, 700)):
        if rng.random() < (0.002 if d.test.step in RUNNING else 0.03):
          d.press(button := rng.choice([SET, SET, SET, RESUME, CANCEL]))
          last_set = d.t if button == SET else last_set
        d.gas = d.gas != (rng.random() < (0.3 if d.gas else 0.004))
        d.brake = d.brake != (rng.random() < (0.3 if d.brake else 0.003))
        d.steering = rng.random() < 0.02
        d.lead = rng.uniform(5, 200) if rng.random() < 0.002 else None if rng.random() < 0.2 else d.lead
        v, driver = d.v, d.gas or d.brake or CANCEL in d.pressed
        before, touched = d.test.step, bool(d.pressed)
        f = d.frame()
        if touched and before in RUNNING:
          self.assertEqual("ended", f.step)
        calm = calm + 1 if abs(v - 25 * MPH) < 0.3 and f.asked is not None else 0
        if driver or not f.active:
          self.assertIsNone(f.asked)
          self.assertGreaterEqual(f.target, ACCEL_MIN)
        if f.asked is not None:
          self.assertTrue(ACCEL <= f.asked <= ACCEL_MAX)
          self.assertIn(f.step, (*RUNNING, "done"))
        if f.step == "brake" and before != "brake":
          self.assertEqual("hold", before)
          self.assertGreater(calm, 60)
          self.assertLess(d.t - last_set, brake_test.ENGAGE_TIME + brake_test.APPROACH_TIME + 1.0)
          stops += 1
        elif f.step not in ("brake", "done"):
          self.assertGreaterEqual(f.target, ACCEL_MIN)
      self.assertLessEqual(d.steps().count("brake"), 1)
    self.assertGreater(stops, 5)


class TestOrdinaryDriving(unittest.TestCase):
  def test_waiting_changes_nothing(self):
    """Turned on but not started, the planner's plan is the same to the last bit, also behind a car and with every button but Set"""
    def drive(testing: bool) -> list:
      d = Drive(28 * MPH, engaged=True, testing=testing)
      rng = random.Random(1)
      for i in range(1200):
        if i % 100 == 0:
          d.press(rng.choice([RESUME, ButtonType.gapAdjustCruise]))
        d.gas = 300 < i < 330
        d.lead = 60 - i * 0.03 if i > 400 else None
        d.frame()
      return [(f.v, f.a, f.x, f.target, f.stop) for f in d.log]
    self.assertEqual(drive(False), drive(True))

  def test_off_by_default(self):
    self.assertIsNone(brake_test.create(sonata(strong=True), Params()))

  def test_the_maneuver_mode_is_as_it_was(self):
    self.assertEqual((7, 5), (len(MANEUVERS), len(STRONG_BRAKING_MANEUVERS)))
    self.assertTrue(all(m.READY_TIME == 3.0 and m.ready_time == 0.0 for m in (*MANEUVERS, *STRONG_BRAKING_MANEUVERS)))


class TestText(unittest.TestCase):
  def test_every_step_and_reason(self):
    self.assertEqual(set(UNAVAILABLE) | set(NOT_NOW) | set(ENDED) | {"none"}, set(REASONS))
    seen = set()
    for step in STEPS:
      reasons = {"unavailable": UNAVAILABLE, "ready": ["none", *NOT_NOW], "ended": ENDED}.get(step, ["none"])
      for reason in reasons if step != "off" else ():
        for metric in (False, True):
          state = custom.WhiskersBrakeTest(step=step, reason=reason, braked=5.84, countdown=2.4)
          title, text, urgent, sound = brake_test_text(state, metric)
          self.assertTrue("Brake" in title or title.startswith("Done"), (step, reason))
          self.assertTrue(text, (step, reason))
          self.assertNotIn("{", title + text)
          self.assertLessEqual(len(title), 32, title)
          self.assertLessEqual(len(text), 42, text)
          self.assertEqual(urgent, step in ("hold", "brake") or reason == "fault")
          self.assertEqual(sound, step == "hold" or reason == "fault")
          self.assertFalse(metric and "mph" in title + text)
          seen.add((title, text))
    self.assertGreater(len(seen), 25)

  def test_the_words_that_matter(self):
    def text(**state):
      return brake_test_text(custom.WhiskersBrakeTest(**state), False)
    self.assertEqual("Empty road? Press Set at 20 to 30 mph", text(step="ready")[1])
    self.assertEqual("Brake Test: Going to 25 mph", text(step="speedUp")[0])
    self.assertEqual(["3", "3", "1", "1"], [text(step="hold", countdown=c)[0][-1] for c in (3.0, 2.05, 0.9, 0.0)])
    self.assertEqual("Done: 5.8 m/s². Press Gas", text(step="done", braked=5.84)[0])
    self.assertIn("keep Stronger Braking on", text(step="done", braked=5.84)[1])
    self.assertIn("Not over 4", text(step="finished", braked=3.9)[1])
    self.assertIn("Stronger Braking", text(step="unavailable", reason="strongBrakingOff")[1])

  def test_verdict(self):
    for braked, stopped, fault, expected in ((5.9, True, False, "yes"), (4.5, True, False, "yes"), (4.4, True, False, "no"), (3.0, True, False, "no"),
                                             (2.0, True, False, "weak"), (0.2, False, False, "unfinished"), (5.0, False, False, "yes"),
                                             (6.0, True, True, "fault")):
      self.assertEqual(expected, verdict(braked, stopped, fault), (braked, stopped, fault))
      self.assertIn("Stronger" if expected in ("yes", "no", "fault") else "", VERDICTS[expected][1])


class TestSelfdrived(OpenpilotTestCase):
  def alerts(self, state: dict | None, engaged: bool = True, fcw: bool = False):
    from openpilot.selfdrive.selfdrived.events import ET
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
    sd = SelfdriveD(CP=sonata(strong=True))
    sd.initialized, sd.startup_event = True, None
    if state is not None:
      sd.sm.data['whiskersBrakeTest'] = custom.WhiskersBrakeTest(**state)
      sd.sm.alive['whiskersBrakeTest'] = True
    if fcw:
      model = log.ModelDataV2()
      model.meta.hardBrakePredicted = True
      sd.sm.data['modelV2'] = model
    sd.update_events(car.CarState(canValid=True))
    types = [ET.PERMANENT, ET.WARNING] if engaged else [ET.PERMANENT]
    alerts = sd.events.create_alerts(types, [sd.CP, car.CarState(), sd.sm, False, 0, 0])
    return alerts, [a for a in alerts if "Brake Test" in a.alert_text_1]

  def test_the_step_is_on_the_screen(self):
    from openpilot.selfdrive.selfdrived.events import AlertStatus, AudibleAlert
    for engaged in (False, True):
      ready = self.alerts({"step": "ready"}, engaged)[1]
      assert ready and all(a.alert_text_1 == "Brake Test Ready" for a in ready)
    hold = max(self.alerts({"step": "hold", "countdown": 2.0})[1], key=lambda a: a.priority)
    assert hold.alert_text_1 == "Brake Test: Hard Stop in 2" and hold.audible_alert == AudibleAlert.prompt and hold.alert_status == AlertStatus.userPrompt
    assert self.alerts({"step": "finished", "braked": 5.8})[1][0].alert_text_1 == "Brake Test Done: 5.8 m/s²"
    # nothing when it is over, and nothing on any other drive
    assert not self.alerts({"step": "off"})[1] and not self.alerts(None)[1]

  def test_no_collision_warning_for_its_own_stop(self):
    def warns(state):
      return any(a.alert_text_1 == "BRAKE!" for a in self.alerts(state, fcw=True)[0])
    assert not warns({"step": "brake"})
    for state in (None, {"step": "ready"}, {"step": "speedUp"}, {"step": "hold"}, {"step": "done"}, {"step": "ended"}, {"step": "off"}):
      assert warns(state), state

  def test_the_maneuver_mode_keeps_its_alert(self):
    from openpilot.selfdrive.selfdrived.events import ET, EVENTS, EventName
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
    sd = SelfdriveD(CP=sonata())
    alert = EVENTS[EventName.longitudinalManeuver][ET.PERMANENT](sd.CP, None, sd.sm, False, 0, 0)
    assert (alert.alert_text_1, alert.alert_text_2) == ("Longitudinal Maneuver Mode", "Ensure road ahead is clear")


class TestPlannerd(OpenpilotTestCase):
  """The real process, with real messages"""

  SERVICES = ['carControl', 'carState', 'controlsState', 'radarState', 'modelV2', 'selfdriveState', 'vehicleParameters']

  def drive(self, turned_on: bool, seconds: float = 16.0) -> tuple[list, list, Params]:
    params = Params()
    params.put("CarParams", sonata(strong=True).to_bytes(), block=True)
    params.put_bool("WhiskersBrakeTest", turned_on, block=True)
    pm = messaging.PubMaster(self.SERVICES)
    planned, tested = [], []
    managed_processes['plannerd'].start()
    try:
      assert pm.wait_for_readers_to_update('modelV2', 20)
      # only now: a new publisher drops the readers that were there before it, and on a busy computer the first plan was gone
      plans, tests = messaging.sub_sock('longitudinalPlan', timeout=20000), messaging.sub_sock('whiskersBrakeTest')
      time.sleep(0.5)
      v, frame = 22 * MPH, 0
      while frame < seconds / DT_MDL:
        for i in range(SUBSTEPS):
          at = frame * SUBSTEPS + i
          for name in ('carState', 'carControl', 'controlsState', 'selfdriveState'):
            msg = messaging.new_message(name, valid=True)
            if name == 'carState':
              msg.carState = car.CarState(vEgo=v, aEgo=0.0, vCruise=40.0, standstill=v < 0.1, canValid=True,
                                          buttonEvents=[car.CarState.ButtonEvent(type=SET, pressed=at == 101)] if at in (101, 112) else [])
            elif name == 'carControl':
              msg.carControl.longActive = msg.carControl.enabled = at > 113
            pm.send(name, msg)
        for name in ('radarState', 'vehicleParameters', 'modelV2'):
          msg = messaging.new_message(name, valid=True)
          if name == 'modelV2':
            empty_road(msg.modelV2)
          pm.send(name, msg)
        planned.append(messaging.recv_one(plans).longitudinalPlan)
        tested += [m.whiskersBrakeTest for m in messaging.drain_sock(tests)]
        v = max(v + float(np.clip(planned[-1].aTarget, -6.5, 2.0)) * DT_MDL, 0.0)
        frame += 1
    finally:
      managed_processes['plannerd'].stop()
    return planned, tested, params

  def test_turned_on(self):
    planned, tested, params = self.drive(True)
    steps = [str(t.step) for t in tested]
    assert [s for s, before in zip(steps, [None, *steps], strict=False) if s != before] == ["ready", "speedUp", "hold", "brake", "done"], steps
    assert min(p.aTarget for p in planned) == ACCEL
    assert planned[-1].shouldStop and planned[-1].aTarget < 0
    # used up, so a plannerd that starts over wouldn't do it again
    assert not params.get_bool("WhiskersBrakeTest")
    result = params.get("WhiskersBrakeTestResult")
    assert result["asked"] == 6.0 and result["stopped"] and not result["fault"]

  def test_consumed_as_it_starts(self):
    """A plannerd that dies on the way can't leave the test on for the next one"""
    _, tested, params = self.drive(True, seconds=1.8)
    assert str(tested[-1].step) in ("speedUp", "hold") and not params.get_bool("WhiskersBrakeTest")
    assert brake_test.create(sonata(strong=True), params) is None

  def test_it_fails_quietly(self):
    params = Params()
    params.put_bool("WhiskersBrakeTest", True, block=True)
    one_stop = brake_test.create(sonata(strong=True), params)
    with mock.patch.object(one_stop.test, "update", side_effect=ValueError) as update, mock.patch.object(brake_test, "planner_slows", return_value=False):
      for _ in range(3):
        one_stop.update(mock.MagicMock(), None)  # the planner is never touched
    assert update.call_count == 1

  def test_turned_off(self):
    planned, tested, params = self.drive(False)
    assert not tested and min(p.aTarget for p in planned) > -1.0
    assert params.get("WhiskersBrakeTestResult") is None


if __name__ == "__main__":
  unittest.main()
