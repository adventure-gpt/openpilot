"""The text for Set or Resume with the foot on the brake: it has to be right for both buttons, as they give different speeds after braking."""
import unittest

from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.selfdrive.car.cruise import V_CRUISE_INITIAL, VCruiseHelper
from openpilot.selfdrive.selfdrived.events import ET, EVENTS

ButtonType = car.CarState.ButtonEvent.Type
SET_BEFORE = 64.0  # km/h, 40 mph


def speed_after(button) -> float:
  helper = VCruiseHelper(car.CarParams(pcmCruise=False))
  helper.v_cruise_kph = helper.v_cruise_kph_last = SET_BEFORE
  helper.initialize_v_cruise(car.CarState(vEgo=5 * CV.MPH_TO_MS, buttonEvents=[car.CarState.ButtonEvent(type=button, pressed=False)]), V_CRUISE_INITIAL)
  return helper.v_cruise_kph


class TestPressAgain(unittest.TestCase):
  def test_the_buttons_differ_after_braking(self):
    self.assertEqual(speed_after(ButtonType.accelCruise), SET_BEFORE)
    self.assertEqual(speed_after(ButtonType.decelCruise), V_CRUISE_INITIAL)

  def test_the_text_names_neither(self):
    alert = EVENTS[log.OnroadEvent.EventName.pedalPressed][ET.NO_ENTRY]
    def says(**pedals):
      made = alert(car.CarParams(), car.CarState(**pedals), None, False, 0, None)
      return made.alert_text_1 + " " + made.alert_text_2
    self.assertIn("Foot Off Brake, Press Again", says(brakePressed=True))
    self.assertNotIn(" Set", says(brakePressed=True))
    self.assertIn("Pedal Pressed", says(gasPressed=True))


if __name__ == "__main__":
  unittest.main()
