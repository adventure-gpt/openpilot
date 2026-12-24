"""The two settings that need a change in panda's safety code: the openpilot side. panda's side is tested in opendbc's safety tests."""
import unittest

from opendbc.car.hyundai.values import HyundaiSafetyFlags
from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.cruise import VCruiseHelper
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers.panda_options import MIN_SET_SPEED, SETTLE, BrakePause, SetSpeed, allow, curve_speed, presses_set_speed, steers_while_braking
from openpilot.whiskers.steering_only import SteeringOnly

ButtonType = car.CarState.ButtonEvent.Type


def stock_cruise():
  CP = sonata()
  CP.openpilotLongitudinalControl, CP.pcmCruise = False, True
  return CP


def steering_sonata():
  CP = sonata()
  CP.safetyConfigs[-1].safetyParam |= HyundaiSafetyFlags.STEER_WHILE_BRAKING.value
  return CP


def cs(brake=False, button=None, pressed=False, v=20.0, speed=25.0, enabled=True, gas=False) -> car.CarState:
  state = car.CarState(vEgo=v, brakePressed=brake, gasPressed=gas)
  state.cruiseState.available, state.cruiseState.enabled, state.cruiseState.speed = True, enabled, speed
  if button is not None:
    state.buttonEvents = [car.CarState.ButtonEvent(type=button, pressed=pressed)]
  return state


def bend(radius: float, v: float = 25.0) -> log.ModelDataV2:
  model = log.ModelDataV2()
  t = [0.0, 2.0, 4.0]
  model.velocity.t, model.velocity.x = t, [v] * 3
  model.orientationRate.z = [v / radius] * 3
  return model


class TestSettings(OpenpilotTestCase):
  def test_off_by_default(self):
    for CP in (sonata(), stock_cruise()):
      before = CP.safetyConfigs[-1].safetyParam
      allow(CP, Params())
      self.assertEqual(CP.safetyConfigs[-1].safetyParam, before)
      self.assertFalse(presses_set_speed(CP) or steers_while_braking(CP))

  def test_each_only_where_it_can_work(self):
    Params().put_bool("WhiskersSetSpeedButtons", True, block=True)
    Params().put_bool("WhiskersSteerWhileBraking", True, block=True)
    long, stock = sonata(), stock_cruise()
    allow(long, Params())
    allow(stock, Params())
    self.assertEqual((steers_while_braking(long), presses_set_speed(long)), (True, False))
    self.assertEqual((steers_while_braking(stock), presses_set_speed(stock)), (False, True))


class TestBrakePause(unittest.TestCase):
  def test_from_brake_to_set(self):
    pause = BrakePause(steering_sonata())
    self.assertFalse(pause.update(cs(), True))
    self.assertTrue(pause.update(cs(brake=True), True))
    self.assertTrue(pause.update(cs(), True), "letting go of the brake doesn't bring the speed back")
    self.assertTrue(pause.update(cs(button=ButtonType.decelCruise, pressed=True), True))
    self.assertFalse(pause.update(cs(button=ButtonType.decelCruise), True))

  def test_ends_when_openpilot_goes_off_and_needs_the_option(self):
    pause = BrakePause(steering_sonata())
    pause.update(cs(brake=True), True)
    self.assertFalse(pause.update(cs(), False))
    self.assertFalse(BrakePause(sonata()).update(cs(brake=True), True))

  def test_message(self):
    notice = SteeringOnly(steering_sonata())
    self.assertIsNone(notice.update(None, cs(), True, "", False))
    self.assertEqual(notice.update(None, cs(brake=True), True, "", False).alert_text_1, "Steering Only")
    self.assertIsNone(notice.update(None, cs(), False, "", False))
    self.assertIsNone(SteeringOnly(sonata()).update(None, cs(brake=True), True, "", False))

  def test_set_speed_after_braking(self):
    """Set takes the speed driven now, Resume keeps the one from before: neither adds a step, and neither speeds up by itself"""
    for button, expected in ((ButtonType.decelCruise, round(20.0 * CV.MS_TO_KPH)), (ButtonType.accelCruise, 100)):
      helper = VCruiseHelper(steering_sonata())
      helper.v_cruise_kph = 100
      for state in (cs(brake=True), cs(), cs(button=button, pressed=True), cs(button=button)):
        helper.update_v_cruise(state, True, True)
      self.assertEqual(helper.v_cruise_kph, expected, button)


class TestSetSpeed(unittest.TestCase):
  def settled(self, speed: float = 25.0) -> SetSpeed:
    s = SetSpeed(0.1)
    for _ in range(int(SETTLE / 0.1) + 2):
      s.update(cs(speed=speed), bend(5000.0))
    return s

  def test_down_for_a_curve_and_back(self):
    s = self.settled()
    target = s.update(cs(), bend(100.0))
    self.assertLess(target, 20.0)
    self.assertAlmostEqual(target, curve_speed(bend(100.0)))
    self.assertEqual(s.update(cs(speed=target), bend(5000.0)), 25.0)
    self.assertEqual(s.update(cs(speed=25.0), bend(5000.0)), 0.0)

  def test_never_above_the_drivers_speed(self):
    s = self.settled()
    for radius in (30.0, 100.0, 400.0, 5000.0):
      self.assertLessEqual(s.update(cs(speed=18.0), bend(radius)), 25.0)

  def test_the_cars_lowest_speed(self):
    self.assertEqual(self.settled().update(cs(), bend(10.0)), MIN_SET_SPEED)

  def test_the_drivers_press_wins(self):
    s = self.settled()
    s.update(cs(), bend(100.0))
    self.assertEqual(s.update(cs(button=ButtonType.accelCruise, pressed=True), bend(100.0)), 0.0)
    self.assertEqual(s.update(cs(), bend(5000.0)), 0.0, "and it forgets that it had lowered the speed")

  def test_hands_off(self):
    s = self.settled()
    for state in (cs(enabled=False), cs(speed=0.0)):
      self.assertEqual(s.update(state, bend(100.0)), 0.0)
    for state in (cs(gas=True), cs(brake=True)):
      self.assertEqual(self.settled().update(state, bend(100.0)), 0.0)
    self.assertEqual(self.settled().update(cs(), log.ModelDataV2()), 0.0)


if __name__ == "__main__":
  unittest.main()
