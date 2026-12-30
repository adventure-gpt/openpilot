"""More steering torque at low speed: the setting, the limit that the steering controller uses, and that nothing changes without it."""
from opendbc.car.car_helpers import interfaces
from opendbc.car.honda.values import CAR as HONDA
from opendbc.car.hyundai.values import CAR as HYUNDAI, HyundaiSafetyFlags
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.latcontrol_torque import LatControlTorque
from openpilot.whiskers import steering_torque
from openpilot.whiskers.steering_torque import PARAM, RATE_PARAM, TorqueLimit


def car_params(name=HYUNDAI.HYUNDAI_SONATA):
  return interfaces[name].get_non_essential_params(name)


class TestSteeringTorque(OpenpilotTestCase):
  def test_only_with_the_setting(self):
    CP = car_params()
    assert not steering_torque.allow(CP, Params())
    assert not CP.safetyConfigs[-1].safetyParam & HyundaiSafetyFlags.LOW_SPEED_TORQUE and not TorqueLimit(CP).raised
    assert TorqueLimit(CP).at(5.0) == 1.0

  def test_only_on_this_car(self):
    Params().put_bool(PARAM, True, block=True)
    for name in (HYUNDAI.HYUNDAI_SONATA_LF, HYUNDAI.HYUNDAI_IONIQ_5, HYUNDAI.KIA_NIRO_EV, HONDA.HONDA_CIVIC):
      CP = car_params(name)
      before = [c.safetyParam for c in CP.safetyConfigs]
      assert not steering_torque.allow(CP, Params()), name
      assert [c.safetyParam for c in CP.safetyConfigs] == before and TorqueLimit(CP).at(5.0) == 1.0, name

  def test_the_faster_rise_has_its_own_switch(self):
    more, faster = HyundaiSafetyFlags.LOW_SPEED_TORQUE, HyundaiSafetyFlags.LOW_SPEED_TORQUE_RATE
    for torque, rate in ((False, False), (False, True), (True, False), (True, True)):
      Params().put_bool(PARAM, torque, block=True)
      Params().put_bool(RATE_PARAM, rate, block=True)
      CP = car_params()
      assert steering_torque.allow(CP, Params()) == torque
      assert CP.safetyConfigs[-1].safetyParam & (more | faster) == more * torque + faster * rate
      assert TorqueLimit(CP).raised == torque
    other = car_params(HYUNDAI.HYUNDAI_SONATA_LF)
    before = other.safetyConfigs[-1].safetyParam
    steering_torque.allow(other, Params())
    assert other.safetyConfigs[-1].safetyParam == before

  def test_the_limit(self):
    Params().put_bool(PARAM, True, block=True)
    CP = car_params()
    assert steering_torque.allow(CP, Params())
    limit = TorqueLimit(CP)
    assert limit.raised
    self.assertAlmostEqual(limit.at(4.0), 409 / 384)
    self.assertAlmostEqual(limit.at(18.0), 1.0)
    assert limit.at(30.0) == 1.0 < limit.at(16.0) < limit.at(4.0)

  def _most(self, CP, v: float) -> float:
    """What the steering controller asks for in a turn that needs more than there is."""
    CI = interfaces[CP.carFingerprint](CP)
    controller, VM = LatControlTorque(CP.as_reader(), CI, DT_CTRL), VehicleModel(CP)
    CS = messaging.new_message('carState').carState
    CS.vEgo = CS.vEgoRaw = v
    params = log.VehicleParameters.new_message()
    most = 0.0
    for _ in range(300):
      torque, _, _ = controller.update(True, CS, VM, params, False, 4.0 / v ** 2, False, 0.2)
      most = max(most, abs(torque))
    return most

  def test_the_controller_uses_it(self):
    usual = car_params()
    self.assertAlmostEqual(self._most(usual, 6.0), 1.0, places=3)
    Params().put_bool(PARAM, True, block=True)
    more = car_params()
    steering_torque.allow(more, Params())
    self.assertAlmostEqual(self._most(more, 6.0), 409 / 384, places=3)
    self.assertAlmostEqual(self._most(more, 25.0), 1.0, places=3)
