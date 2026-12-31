"""TEST VERSION ONLY: without a test mode this version drives, and talks, as the version it is built on"""
import time

from opendbc.can import CANPacker
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import SPAS_CAPS
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.pandad import can_list_to_can_capnp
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
    Locked = spas_drive.Locked
    for mode, cap, kind in ((7, 12, LowSpeedTest), (7, 45, Locked), (8, 45, Locked), (2, 12, Locked), (3, 12, Locked)):
      Params().put(spas_drive.MODE, mode, block=True)
      Params().put(spas_drive.MAX_MPH, cap, block=True)
      assert isinstance(spas_drive.create(params_of_car(), Params()), kind), (mode, cap)

  def test_words_of_a_steering_fault(self):
    for text, disable, permanent, no_entry in (("", "LKAS Fault: Restart the Car", "LKAS Fault: Restart the car to engage", "LKAS Fault: Restart the Car"),
                                               ("Test", "Nothing Steers: Steer Yourself", "Test", "Steering Not Available")):
      msg = messaging.new_message('alertDebug').alertDebug
      msg.alertText1 = text
      kinds = EVENTS[EventName.steerUnavailable]
      alerts = {et: kinds[et](None, None, {'alertDebug': msg}, False, 0, None) for et in (ET.IMMEDIATE_DISABLE, ET.PERMANENT, ET.NO_ENTRY)}
      assert disable in (alerts[ET.IMMEDIATE_DISABLE].alert_text_1, alerts[ET.IMMEDIATE_DISABLE].alert_text_2)
      assert alerts[ET.PERMANENT].alert_text_1 == permanent
      assert no_entry in (alerts[ET.NO_ENTRY].alert_text_1, alerts[ET.NO_ENTRY].alert_text_2)

  def test_the_real_card(self):
    """Engaged at 45 mph. Only with the test's mode the set speed is capped, and openpilot's own steering stays away"""
    from openpilot.selfdrive.car.card import Car
    packer = CANPacker("hyundai_can_generated")
    for mode in (None, 7):
      if mode is not None:
        Params().put(spas_drive.MODE, mode, block=True)
      CP = params_of_car()
      interface = interfaces[CP.carFingerprint]
      card = Car(CI=interface(CP), RI=interface.RadarInterface(CP))
      assert (card.spas_test is None) == (mode is None) and isinstance(card.spas, LowSpeedTest if mode else spas_steering.SpasSteering)
      card.initialized_prev = True     # no radar to switch off here
      pm = messaging.PubMaster(['can', 'carControl'])
      for _ in range(50):
        wheels = packer.make_can_msg("WHL_SPD11", 0, {f"WHL_SPD_{w}": 72.0 for w in ("FL", "FR", "RL", "RR")})
        pm.send('can', can_list_to_can_capnp([wheels, (0x366, bytes.fromhex("11a60c110e4801"), 0)]))
        cc = messaging.new_message('carControl', valid=True)
        cc.carControl.enabled = cc.carControl.latActive = cc.carControl.longActive = True
        pm.send('carControl', cc)
        time.sleep(0.005)
        CS, RD = card.state_update()
        card.state_publish(CS, RD)
        card.controls_update(CS, card.sm['carControl'])
      assert (CS.vCruise <= 19) == (mode is not None), (mode, CS.vCruise)
      assert card.CC_prev.latActive == (mode is None), mode
