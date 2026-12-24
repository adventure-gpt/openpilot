"""Working the car's own cruise control: WhiskersPilot's side. panda's side is tested in opendbc's safety tests."""
import unittest
from types import SimpleNamespace

from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers.set_speed import FLAG, MIN_SET_SPEED, SETTLE, SetSpeed, allow, curve_speed, parked_check, presses_set_speed

ButtonType = car.CarState.ButtonEvent.Type
SafetyModel = car.CarParams.SafetyModel


def stock_cruise():
  CP = sonata()
  CP.openpilotLongitudinalControl, CP.pcmCruise = False, True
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


class TestSetting(OpenpilotTestCase):
  def test_off_by_default(self):
    for CP in (sonata(), stock_cruise()):
      before = CP.safetyConfigs[-1].safetyParam
      allow(CP, Params())
      self.assertEqual(CP.safetyConfigs[-1].safetyParam, before)
      self.assertFalse(presses_set_speed(CP))

  def test_only_with_the_cars_own_cruise(self):
    Params().put_bool("WhiskersSetSpeedButtons", True, block=True)
    for CP, works in ((sonata(), False), (stock_cruise(), True)):
      before = CP.safetyConfigs[-1].safetyParam
      allow(CP, Params())
      self.assertEqual(CP.safetyConfigs[-1].safetyParam, before | FLAG if works else before)
      self.assertEqual(presses_set_speed(CP), works)

  def test_steering_after_braking_does_nothing(self):
    """Held back until there are ten ordinary drives: even a stored "on" changes nothing"""
    Params().put_bool("WhiskersSteerWhileBraking", True, block=True)
    for CP in (sonata(), stock_cruise()):
      before = CP.safetyConfigs[-1].safetyParam
      allow(CP, Params())
      self.assertEqual(CP.safetyConfigs[-1].safetyParam, before)


class TestParkedCheck(unittest.TestCase):
  def test_parked_check(self):
    CP = stock_cruise()
    CP.safetyConfigs[-1].safetyParam |= FLAG

    def panda(**kwargs):
      return SimpleNamespace(**{"safetyModel": SafetyModel.hyundai, "safetyParam": FLAG, "safetyRxChecksInvalid": False, "safetyTxBlocked": 3} | kwargs)
    self.assertEqual(parked_check(CP, [panda()], 3), [])
    for wrong in ({"safetyModel": SafetyModel.noOutput}, {"safetyParam": 0}, {"safetyRxChecksInvalid": True}, {"safetyTxBlocked": 4}):
      self.assertEqual(len(parked_check(CP, [panda(**wrong)], 3)), 1, wrong)
    self.assertEqual(len(parked_check(sonata(), [panda()], 3)), 2)
    self.assertEqual(len(parked_check(CP, [], 3)), 1)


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
