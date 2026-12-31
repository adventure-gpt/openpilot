"""TEST VERSION ONLY: without a test mode this version drives, and talks, as the version it is built on"""
from opendbc.car.hyundai.values import SPAS_CAPS
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import ET, EVENTS, EventName
from openpilot.whiskers import spas_drive, spas_steering
from openpilot.whiskers.spas_speed import LowSpeedTest
from openpilot.whiskers.tests.test_spas_steering import params_of_car


class TestNoTest(OpenpilotTestCase):
  def test_the_usual_steering(self):
    CP = params_of_car()
    before = CP.safetyConfigs[-1].safetyParam
    assert spas_drive.create(CP, Params()) is None and CP.safetyConfigs[-1].safetyParam == before
    assert isinstance(spas_steering.create(CP, Params()), spas_steering.SpasSteering) and CP.safetyConfigs[-1].safetyParam == before | 32 | SPAS_CAPS[90]

  def test_modes_only_when_set(self):
    for mode, cap, kind in ((7, 12, LowSpeedTest), (7, 45, spas_drive.Locked), (8, 45, spas_drive.Locked), (2, 12, spas_drive.Locked), (3, 12, spas_drive.Locked)):
      Params().put(spas_drive.MODE, mode, block=True)
      Params().put(spas_drive.MAX_MPH, cap, block=True)
      assert isinstance(spas_drive.create(params_of_car(), Params()), kind), (mode, cap)

  def test_words_of_a_steering_fault(self):
    for text, disable, permanent, no_entry in (("", "LKAS Fault: Restart the Car", "LKAS Fault: Restart the car to engage", "LKAS Fault: Restart the Car"),
                                               ("Test", "Nothing Steers: Steer Yourself", "Test", "Steering Not Available")):
      msg = messaging.new_message('alertDebug').alertDebug
      msg.alertText1 = text
      alerts = {et: EVENTS[EventName.steerUnavailable][et](None, None, {'alertDebug': msg}, False, 0, None) for et in (ET.IMMEDIATE_DISABLE, ET.PERMANENT, ET.NO_ENTRY)}
      assert disable in (alerts[ET.IMMEDIATE_DISABLE].alert_text_1, alerts[ET.IMMEDIATE_DISABLE].alert_text_2)
      assert alerts[ET.PERMANENT].alert_text_1 == permanent
      assert no_entry in (alerts[ET.NO_ENTRY].alert_text_1, alerts[ET.NO_ENTRY].alert_text_2)
