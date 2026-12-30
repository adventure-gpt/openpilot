"""Keep Steering After Braking: the rule, the set speed, what is said, and the real selfdrived with it. panda's side is in opendbc's safety tests."""
import unittest
from unittest.mock import MagicMock, patch

from opendbc.car.hyundai.values import HyundaiSafetyFlags, allow_steer_after_braking, steers_after_braking
from opendbc.car.structs import car
from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.cruise import VCruiseHelper
from openpilot.selfdrive.selfdrived.events import AudibleAlert
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers.brake_pause import PARAM, REFUSED, BrakePause, SteeringRefused, allow
from openpilot.whiskers.steering_only import SteeringOnly

ButtonType = car.CarState.ButtonEvent.Type
SET, RESUME, CANCEL, MAIN = ButtonType.decelCruise, ButtonType.accelCruise, ButtonType.cancel, ButtonType.mainCruise
State = log.SelfdriveState.OpenpilotState


def with_option():
  CP = sonata()
  assert allow_steer_after_braking(CP)
  return CP


def cs(brake=False, button=None, pressed=False, v=20.0, a=0.0, gas=False) -> car.CarState:
  state = car.CarState(vEgo=v, aEgo=a, brakePressed=brake, gasPressed=gas, canValid=True, standstill=v == 0.0, gearShifter="drive")
  state.cruiseState.available = True
  if button is not None:
    state.buttonEvents = [car.CarState.ButtonEvent(type=button, pressed=pressed)]
  return state


class TestSetting(OpenpilotTestCase):
  def test_off_unless_chosen(self):
    CP = sonata()
    before = CP.safetyConfigs[-1].safetyParam
    self.assertFalse(allow(CP, Params()))
    self.assertEqual(CP.safetyConfigs[-1].safetyParam, before)
    Params().put_bool(PARAM, True, block=True)
    self.assertTrue(allow(CP, Params()))
    self.assertEqual(CP.safetyConfigs[-1].safetyParam, before | HyundaiSafetyFlags.STEER_AFTER_BRAKING)

  def test_only_with_openpilots_gas_and_brake(self):
    Params().put_bool(PARAM, True, block=True)
    CP = sonata()
    CP.openpilotLongitudinalControl, CP.pcmCruise = False, True
    self.assertFalse(allow(CP, Params()) or steers_after_braking(CP))


class TestRule(unittest.TestCase):
  def after(self, *states) -> BrakePause:
    pause = BrakePause(with_option())
    for state in states:
      pause.update(state, True)
    return pause

  def test_from_the_brake_to_set_or_resume(self):
    for button in (SET, RESUME):
      self.assertTrue(self.after(cs(), cs(brake=True)).paused)
      self.assertTrue(self.after(cs(brake=True), cs(), cs(button=button, pressed=True)).paused, "letting go of the brake doesn't bring the speed back")
      pause = self.after(cs(brake=True), cs(), cs(button=button, pressed=True), cs(button=button))
      self.assertFalse(pause.paused)
      self.assertEqual(pause.resumed_by, button)
      pause.update(cs(), True)
      self.assertIsNone(pause.resumed_by)

  def test_set_while_rolling_on_the_brake_doesnt_count(self):
    self.assertTrue(self.after(cs(brake=True), cs(brake=True, button=SET), cs(brake=True), cs()).paused)

  def test_set_while_standing_on_the_brake(self):
    pressed = [cs(brake=True, v=0.0), cs(brake=True, v=0.0, button=SET), cs(brake=True, v=0.0)]
    self.assertTrue(self.after(*pressed).paused)
    self.assertFalse(self.after(*pressed, cs(v=0.0)).paused)
    self.assertTrue(self.after(*pressed, cs(brake=True, v=1.0), cs(v=1.0)).paused, "not if it rolled in between: panda has forgotten it, too")

  def test_engaging_with_the_foot_on_the_brake_is_no_brake_press(self):
    pause = BrakePause(with_option())
    pause.update(cs(brake=True, v=0.0), False)
    self.assertFalse(pause.update(cs(brake=True, v=0.0), True))
    self.assertFalse(pause.update(cs(v=0.0), True))

  def test_needs_the_option_and_openpilot(self):
    pause = self.after(cs(brake=True))
    self.assertFalse(pause.update(cs(), False))
    self.assertFalse(pause.update(cs(), True))
    self.assertFalse(BrakePause(sonata()).update(cs(brake=True), True))

  def test_refused(self):
    refused = SteeringRefused()
    self.assertFalse(any(refused.update(True, 7 + i // 10) for i in range(1000)), "a few now and then")
    self.assertFalse(refused.update(False, 5000))
    answers = [refused.update(True, 5000 + i) for i in range(100)]
    self.assertEqual(answers.index(True), REFUSED + 1)


class TestSetSpeed(unittest.TestCase):
  def test_as_an_engagement_sets_it(self):
    for button, initial, expected in ((SET, 40, round(20.0 * CV.MS_TO_KPH)), (SET, 105, 105), (RESUME, 105, 100)):
      helper = VCruiseHelper(with_option())
      helper.v_cruise_kph, helper.initial_speed = 100, initial
      for state in (cs(brake=True), cs(), cs(button=button, pressed=True), *[cs()] * 70, cs(button=button)):
        helper.update_v_cruise(state, True, True)
        self.assertTrue(helper.v_cruise_kph == 100 or state.buttonEvents)
      self.assertEqual(helper.v_cruise_kph, expected, (button, initial))
      helper.update_v_cruise(cs(button=button, pressed=True), True, True)
      helper.update_v_cruise(cs(button=button), True, True)
      self.assertEqual(helper.v_cruise_kph, expected + (1 if button == RESUME else -1), "and the next press is a step again")

  def test_looks_like_engaging_again_to_the_speed_limit(self):
    helper = VCruiseHelper(with_option())
    helper.v_cruise_kph = 100
    seen = []
    for state in (cs(), cs(brake=True), cs(), cs(button=SET, pressed=True), cs(button=SET), cs()):
      seen.append((helper.has_speed_control(True), helper.v_cruise_kph))  # card asks before the buttons
      helper.update_v_cruise(state, True, True)
    self.assertEqual(seen, [(True, 100), (True, 100), (False, 100), (False, 100), (False, 100), (True, 72)], "the new speed comes with it, not before or after")
    self.assertFalse(helper.has_speed_control(False))

  def test_without_the_option(self):
    helper = VCruiseHelper(sonata())
    helper.v_cruise_kph = 100
    for state in (cs(brake=True), cs(), cs(button=SET, pressed=True), cs(button=SET)):
      helper.update_v_cruise(state, True, True)
    self.assertEqual(helper.v_cruise_kph, 99)


class TestSaid(unittest.TestCase):
  def test_sounds(self):
    said = SteeringOnly()
    self.assertIsNone(said.update(False, True))
    self.assertEqual((said.update(True, True).alert_text_1, said.update(True, True).audible_alert), ("Speed Control Off", AudibleAlert.disengage))
    back = [said.update(True, False) for _ in range(300)]
    self.assertEqual({alert.alert_text_1 for alert in back}, {"Steering Only"})
    self.assertEqual((back[0].audible_alert, back[-1].audible_alert), (AudibleAlert.engage, AudibleAlert.none))
    self.assertEqual(said.update(True, True).audible_alert, AudibleAlert.none, "the second time is quiet")
    said.update(False, False)
    self.assertEqual(said.update(True, True).audible_alert, AudibleAlert.disengage)


class TestSelfdrived(OpenpilotTestCase):
  """The real selfdrived, with only the events that these inputs cause"""

  def start(self, CP):
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
    sd = SelfdriveD(CP=CP)
    sd.initialized, sd.pm = True, MagicMock()
    sd.state_machine.state, sd.enabled, sd.active = State.enabled, True, True
    sd.startup_cruise_checked = True
    self.sd = sd
    self.pandas(False, 0)
    return sd

  def pandas(self, allowed: bool, blocked: int) -> None:
    msg = messaging.new_message('pandaStates', 1)
    config = self.sd.CP.safetyConfigs[0]
    msg.pandaStates[0] = {"controlsAllowed": allowed, "safetyTxBlocked": blocked, "safetyModel": config.safetyModel, "safetyParam": config.safetyParam}
    self.sd.sm.data['pandaStates'] = msg.as_reader().pandaStates

  def drive(self, state, seconds: float = DT_CTRL) -> set[str]:
    """Returns the events that came up"""
    names = set()
    for _ in range(max(round(seconds / DT_CTRL), 1)):
      CS = state.as_reader()
      self.sd.sm.update = lambda _timeout: None
      self.sd.sm.frame += 1
      with patch.object(messaging, "recv_one", return_value=MagicMock(carState=CS)):
        self.sd.data_sample()
      self.sd.update_events(CS)
      # this machine has no other processes, cameras or models
      only = {n for n in self.sd.events.names if n in self.watched}
      self.sd.events.events = [n for n in self.sd.events.names if n in only]
      self.sd.enabled, self.sd.active = self.sd.state_machine.update(self.sd.events)
      self.sd.update_alerts(CS)
      self.sd.CS_prev = CS
      names |= only
    return {self.name[n] for n in names}

  def setUp(self):
    super().setUp()
    from openpilot.selfdrive.selfdrived.events import EventName
    watched = ("pedalPressed", "gasPressedOverride", "buttonCancel", "preEnableStandstill")
    self.name = {getattr(EventName, n): n for n in watched}
    self.watched = set(self.name)

  def test_brake_and_set(self):
    sd = self.start(with_option())
    self.assertEqual(self.drive(cs()), set())
    for _ in range(30):  # every press adds a moment in which panda and WhiskersPilot differ, and that may not add up
      self.assertEqual(self.drive(cs(brake=True, a=-2.0), 0.5), {"gasPressedOverride"})
      self.assertTrue(sd.enabled and sd.active)
      self.drive(cs(), 3.0)
      self.assertEqual(sd.mismatch_counter, 0)
      self.assertEqual(sd.state_machine.state, State.overriding)
      self.drive(cs(button=SET, pressed=True))
      self.drive(cs(button=SET))
      self.assertEqual(self.drive(cs(), 0.15), set())
      self.assertEqual(sd.state_machine.state, State.enabled)
      self.assertLess(sd.mismatch_counter, 50)
    self.drive(cs(), 3.0)
    self.assertGreater(sd.mismatch_counter, 200, "a real difference still counts")

  def test_what_ends_it(self):
    for name, state in (("cancel", cs(button=CANCEL, pressed=True)), ("main", cs(button=MAIN, pressed=True)), ("hard braking", cs(brake=True, a=-5.0))):
      sd = self.start(with_option())
      self.drive(cs(brake=True, a=-2.0), 0.2)
      self.drive(cs(), 0.2)
      self.assertTrue(sd.enabled)
      self.drive(state)
      self.assertFalse(sd.enabled, name)

  def test_a_corner_by_hand_ends_it(self):
    for angle, seconds, on in ((-60.0, 0.6, False), (-60.0, 0.3, True), (20.0, 3.0, True)):
      sd = self.start(with_option())
      turn = cs(v=6.0)
      turn.steeringPressed, turn.steeringAngleDeg = True, angle
      self.drive(turn, 2.0)
      self.assertTrue(sd.enabled, "before the brake a hand on the wheel changes nothing")
      self.drive(cs(brake=True, a=-2.0), 0.2)
      self.drive(turn, seconds)
      self.assertEqual(sd.enabled, on, (angle, seconds))

  def test_without_the_option_the_brake_ends_it_all(self):
    sd = self.start(sonata())
    self.assertEqual(self.drive(cs(brake=True)), {"pedalPressed"})
    self.assertFalse(sd.enabled)

  def test_panda_refuses(self):
    from openpilot.selfdrive.selfdrived.events import EventName
    self.watched.add(EventName.controlsMismatch)
    self.name[EventName.controlsMismatch] = "controlsMismatch"
    sd = self.start(with_option())
    self.drive(cs(brake=True), 0.2)
    self.assertNotIn("controlsMismatch", self.drive(cs(), 2.0))
    for i in range(12):
      self.pandas(False, 10 * i)
      self.drive(cs(), 0.1)
    self.assertFalse(sd.enabled)


if __name__ == "__main__":
  unittest.main()
