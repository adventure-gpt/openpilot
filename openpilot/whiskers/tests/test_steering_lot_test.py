"""The steps of steering torque on an empty lot: what it asks for, when it moves on, and that it ends at the first problem."""
from types import SimpleNamespace

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, HyundaiSafetyFlags
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.manager.process_config import gamepad, joystick, not_joystick
from openpilot.whiskers import steering_lot_test
from openpilot.whiskers.steering_lot_test import LEVELS, OUTPUT, PARAM, SPEED, SteeringLotTest
from openpilot.whiskers.steering_torque import TorqueLimit


def car_params(name=CAR.HYUNDAI_SONATA, longitudinal=True):
  CP = interfaces[name].get_non_essential_params(name)
  CP.openpilotLongitudinalControl = longitudinal
  return CP


class Lot:
  """A car whose motor gives what `motor` makes of the request, and a driver who signals as asked"""
  def __init__(self, faster=False, motor=lambda sent: OUTPUT * sent):
    self.saved = []
    self.test, self.motor, self.sent, self.requests = SteeringLotTest(faster, self.saved.append), motor, 0, []
    self.CS = SimpleNamespace(vEgo=SPEED, leftBlinker=False, rightBlinker=False, steeringPressed=False, steeringTorqueEps=0.0, steeringAngleDeg=0.0,
                              steerFaultTemporary=False, steerFaultPermanent=False)

  def step(self, side=0, active=True):
    self.CS.leftBlinker, self.CS.rightBlinker = side > 0, side < 0
    self.CS.steeringTorqueEps = self.motor(self.sent)
    request, self.accel = self.test.update(self.CS, active, self.sent)
    units = round(request * 384)
    assert abs(abs(units) - abs(self.sent)) <= 7 and units * self.sent >= 0
    self.sent = units
    self.requests.append(units)
    return units

  def side(self, side, seconds=5.0):
    return max(abs(self.step(side)) for _ in range(round(seconds * 100)))

  def series(self, most=30):
    for i in range(most):
      if self.test.end is not None:
        break
      self.side(1 if i % 2 == 0 else -1)
      self.side(0, 2.0)
    return self.test


class TestSteeringLotTest(OpenpilotTestCase):
  def test_all_steps(self):
    for faster in (False, True):
      lot = Lot(faster)
      test = lot.series()
      assert test.end == "done" and [p["torque"] for p in test.passed] == [409] * faster + list(LEVELS)
      assert [p["faster"] for p in test.passed] == ([False, True] if faster else [False]) + [False] * 4
      assert max(lot.requests) == 512 and min(lot.requests) == -512
      rises = [abs(b) - abs(a) for a, b in zip(lot.requests, lot.requests[1:], strict=False)]
      assert max(rises) == (4 if faster else 3) and min(rises) >= -7
      assert lot.saved[-1]["end"] == "done" and lot.saved[-1]["passed"] == test.passed
      lot.side(0)
      assert lot.side(1) == 0 and lot.accel == steering_lot_test.STOP_ACCEL

  def test_starts_low_and_moves_on_only_after_both_sides(self):
    lot = Lot()
    assert lot.side(0) == 0
    assert lot.side(1) == 409 and lot.side(1) == 0  # the signal has to go off first
    lot.side(0, 1.0)
    assert lot.side(1) == 0 and lot.test.step[0] == 409  # that side is done
    lot.side(0, 1.0)
    assert lot.side(-1) == 409 and lot.test.step[0] == 432

  def test_a_fault_ends_it(self):
    for fault in ("steerFaultTemporary", "steerFaultPermanent"):
      lot = Lot()
      for side in (1, 0, -1, 0):
        lot.side(side)
      lot.side(1, 1.0)
      setattr(lot.CS, fault, True)
      lot.sent = 0  # the car controller drops it with the request
      assert lot.side(1) == 0 and lot.test.end == "fault" and lot.saved[-1]["at"] == 432
      setattr(lot.CS, fault, False)
      assert lot.series().end == "fault" and lot.side(-1) == 0

  def test_a_fault_without_torque_is_not_ours(self):
    lot = Lot()
    lot.side(0, 3.0)
    lot.CS.steerFaultTemporary = True  # as standing still with the engine starting
    lot.side(0, 1.0)
    assert lot.test.end is None

  def test_output_that_drops_ends_it_at_once(self):
    lot = Lot(motor=lambda sent: OUTPUT * sent if abs(sent) < 440 else 0.0)
    assert lot.series().end == "collapsed" and [p["torque"] for p in lot.test.passed] == [409, 432]

  def test_output_that_no_longer_rises_ends_it_after_a_second_try(self):
    limited = lambda sent: OUTPUT * max(min(sent, 415), -415)  # noqa: E731
    lot = Lot(motor=limited)
    assert lot.series().end == "notFollowing" and [p["torque"] for p in lot.test.passed] == [409, 432] and lot.test.repeated
    assert max(lot.requests) == 456
    lot.side(0)
    assert lot.side(1) == 0

  def test_one_odd_reading_is_driven_again(self):
    lot = Lot()
    for side in (1, 0, -1, 0, 1, 0, -1, 0):
      lot.side(side)
    lot.motor = lambda sent: OUTPUT * sent * 0.85
    for side in (1, 0, -1, 0):
      lot.side(side)
    assert lot.test.repeated and lot.test.step[0] == 456
    lot.motor = lambda sent: OUTPUT * sent
    assert lot.series().end == "done"

  def test_the_driver_and_the_speed_take_the_torque_away(self):
    for change in ({"steeringPressed": True}, {"vEgo": 4.5}, {"vEgo": 0.5}):
      lot = Lot()
      assert lot.side(1, 2.0) == 409
      for name, value in change.items():
        setattr(lot.CS, name, value)
      lot.side(1, 1.0)
      assert lot.sent == 0 and not lot.test.sides, change

  def test_nothing_while_not_engaged(self):
    lot = Lot()
    lot.CS.leftBlinker = True
    assert all(lot.test.update(lot.CS, False, 0)[0] == 0 for _ in range(500))

  def test_other_signal_goes_through_zero(self):
    lot = Lot()
    lot.side(1, 1.0)
    before = len(lot.requests)
    lot.side(-1, 1.0)
    assert 0 in lot.requests[before:] and lot.sent < 0  # step() checks the size of each change

  def test_speed(self):
    lot = Lot()
    for v, sign in ((0.0, 1), (SPEED, 0), (6.0, -1)):
      lot.CS.vEgo = v
      lot.step()
      assert (lot.accel > 0) - (lot.accel < 0) == sign and -1.5 <= lot.accel <= 0.8

  def test_text(self):
    lot = Lot()
    assert "Press Set" in lot.test.text(lot.CS, False)[1] and "signal left" in lot.test.text(lot.CS, True)[1]
    lot.series()
    assert lot.test.text(lot.CS, True) == ("Lot Test Done", "Brake, then switch the car off. Highest that passed: 512.")

  def test_only_with_the_setting_and_on_this_car(self):
    params = Params()
    assert not params.get_bool(PARAM)
    CP = car_params()
    assert not steering_lot_test.allow(CP, params) and not steering_lot_test.running(CP)
    params.put_bool(PARAM, True, block=True)
    for other in (car_params(CAR.HYUNDAI_SONATA_LF), car_params(CAR.HYUNDAI_IONIQ_5), car_params(longitudinal=False)):
      assert not steering_lot_test.allow(other, params) and not steering_lot_test.running(other)
    assert steering_lot_test.allow(CP, params) and steering_lot_test.running(CP.as_reader())
    assert CP.safetyConfigs[-1].safetyParam & HyundaiSafetyFlags.STEERING_LOT_TEST

  def test_the_driving_model_never_gets_the_steps(self):
    params = Params()
    params.put_bool(PARAM, True, block=True)
    usual, CP = car_params(), car_params()
    steering_lot_test.allow(CP, params)
    assert TorqueLimit(CP).at(2.0) == 1.0
    for cp, lot in ((usual, False), (CP, True)):
      reader = cp.as_reader()
      assert joystick(True, params, reader) == lot and not_joystick(True, params, reader) != lot and not gamepad(True, params, reader)

  def test_over_when_the_car_is_switched_off(self):
    from openpilot.common.params import ParamKeyFlag
    for flag in (ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION, ParamKeyFlag.CLEAR_ON_MANAGER_START):
      params = Params()
      params.put_bool(PARAM, True, block=True)
      params.clear_all(flag)
      assert not params.get_bool(PARAM)
