"""The steps of steering torque in a parking space: what it asks for, when it moves on, and that it ends at the first problem."""
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, HyundaiSafetyFlags
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.manager.process_config import gamepad, joystick, not_joystick
from openpilot.whiskers import steering_lot_test
from openpilot.whiskers.steering_lot_test import LEVELS, OUTPUT, PARAM, ROLL_SPEED, SteeringLotTest
from openpilot.whiskers.steering_torque import TorqueLimit


def car_params(name=CAR.HYUNDAI_SONATA, longitudinal=True):
  CP = interfaces[name].get_non_essential_params(name)
  CP.openpilotLongitudinalControl = longitudinal
  return CP


def works(sent):
  return OUTPUT * sent


class Space:
  """A car in a parking space whose motor gives what `motor` makes of the request, and a driver with a foot on the brake"""
  def __init__(self, motor=works, turns=0.02, lag=0.05):
    self.saved, self.requests = [], []
    self.lag = lag
    self.test, self.motor, self.turns, self.sent, self.active, self.light = SteeringLotTest(self.saved.append), motor, turns, 0, True, False
    self.CS = SimpleNamespace(vEgo=0.0, standstill=True, brakePressed=True, gasPressed=False, steeringPressed=False, steeringTorque=20.0,
                              steeringTorqueEps=0.0, steeringAngleDeg=0.0, steerFaultTemporary=False, steerFaultPermanent=False)

  def step(self):
    CS = self.CS
    CS.steeringTorqueEps = self.motor(self.sent)
    CS.steeringAngleDeg += (self.turns * self.sent - CS.steeringAngleDeg) * self.lag
    request, self.accel, self.steer = self.test.update(CS, self.active, self.sent, self.light)
    units = round(request * 384)
    assert self.steer or units == 0
    if self.steer:  # panda's limits, and through zero to the other side
      assert -7 <= abs(units) - abs(self.sent) <= 3 and units * self.sent >= 0
    self.sent = units
    self.requests.append(units)
    return units

  def wait(self, seconds):
    return [self.step() for _ in range(round(seconds * 100))]

  def until(self, condition, seconds=40.0):
    for _ in range(round(seconds * 100)):
      self.step()
      if condition(self):
        return
    raise AssertionError("never happened")

  def level(self, torque):
    self.until(lambda s: abs(s.sent) == torque)

  def set_again(self, brake=True):
    self.active, self.CS.brakePressed = False, brake
    self.wait(1.0)
    self.active = True
    self.step()

  def roll(self):
    self.CS.standstill, self.CS.vEgo = False, ROLL_SPEED

  def finish(self, seconds=100.0):
    for _ in range(round(seconds * 100)):
      if self.test.end is not None or self.test.stopped is not None:
        break
      self.step()
    return self.test

  def passed(self, mode="standing"):
    return [p["torque"] for p in self.test.series[mode].passed]


class TestSteeringLotTest(OpenpilotTestCase):
  def test_all_steps_standing_by_itself_in_a_minute(self):
    space = Space()
    assert space.finish().end == "done" and space.passed() == list(LEVELS)
    assert len(space.requests) < 6000 and space.test.torque_seconds < 50
    assert max(space.requests) == 512 and min(space.requests) == -512
    sides = [r for r in space.requests if r]
    assert sides[0] > 0  # left first
    result = space.saved[-1]
    assert result["end"] == "done" and result["standing"]["passed"][-1]["torque"] == 512 and result["mode"] == "standing"
    first = result["standing"]["passed"][0]
    assert abs(first["left"]["output"] - 15.3) < 0.1 and first["left"]["turned"] > 5 and first["right"]["turned"] > 5 and first["moved"]
    assert first["left"]["hand"] == 0.2
    space.wait(3.0)
    assert space.sent == 0 and space.accel == steering_lot_test.STOP_ACCEL

  def test_a_wheel_that_does_not_move_still_counts(self):
    space = Space(turns=0.0)
    assert space.finish().end == "done" and not any(p["moved"] for p in space.test.series["standing"].passed)

  def test_nothing_while_not_engaged(self):
    space = Space()
    space.active = False
    assert not any(space.wait(5.0)) and not space.steer

  def test_a_fault_ends_it_for_good(self):
    for name in ("steerFaultTemporary", "steerFaultPermanent", "light"):
      space = Space()
      space.level(432)
      setattr(space if name == "light" else space.CS, name, True)
      assert space.step() == 0 and not space.steer and space.test.end == ("warningLight" if name == "light" else "fault")
      assert space.saved[-1]["at"] == 432 and space.saved[-1]["last"]["side"] == "left" and space.passed() == [409]
      setattr(space if name == "light" else space.CS, name, False)
      space.set_again()
      assert not any(space.wait(5.0)) and not space.steer

  def test_a_fault_before_any_torque_is_not_ours(self):
    space = Space()
    space.active = False
    space.CS.steerFaultTemporary = space.light = True  # as while the engine starts
    space.wait(1.0)
    space.light = False
    space.active = True
    assert not any(space.wait(3.0)) and space.test.end is None
    space.CS.steerFaultTemporary = False
    assert space.finish().end == "done"

  def test_the_warning_light_in_the_message(self):
    packer = CANPacker("hyundai_can_generated")
    for lamp in range(4):
      addr, dat, bus = packer.make_can_msg("MDPS11", 0, {"CF_Mdps_WLmp": lamp, "CF_Mdps_SErr": 0})
      assert addr == 897
      assert steering_lot_test.warning_light([SimpleNamespace(address=addr, dat=dat, src=bus)]) == (lamp != 0)
    assert not steering_lot_test.warning_light([SimpleNamespace(address=897, dat=b"\x80\0\0\0", src=0), SimpleNamespace(address=593, dat=b"\x03", src=0)])

  def test_the_driver_takes_the_torque_away_at_once(self):
    for change, reason in (({"steeringPressed": True}, None), ({"brakePressed": False}, "foot"), ({"gasPressed": True}, "gas"), ({"vEgo": 0.4}, "moved")):
      space = Space()
      space.level(432)
      before = vars(space.CS).copy()
      vars(space.CS).update(change)
      assert space.step() == 0 and not space.steer and space.test.stopped == reason, change
      assert not any(space.wait(1.0)) and space.accel == steering_lot_test.STOP_ACCEL
      vars(space.CS).update({name: before[name] for name in change})
      if reason is not None:  # the brake alone doesn't bring it back: that takes Set
        assert not any(space.wait(3.0)) and not space.steer
        space.set_again()
      assert space.finish().end == "done" and space.passed() == list(LEVELS), change

  def test_a_car_that_creeps_away_slowly(self):
    space = Space()
    space.CS.standstill, space.CS.vEgo = False, 0.2
    space.CS.brakePressed = True
    space.test.mode, space.test.was_active = "standing", True
    space.wait(1.7)
    assert space.test.stopped == "moved"

  def test_speed_that_wanders_while_standing_is_no_distance(self):
    space = Space()
    space.CS.vEgo = 0.05
    assert space.finish().end == "done"

  def test_a_hand_that_holds_the_torque_back(self):
    space = Space()
    for _ in range(4000):  # the driver's hand limits the torque below the step's level
      request, _, _ = space.test.update(space.CS, True, max(min(space.sent, 300), -300))
      space.sent = round(request * 384)
      if space.test.end:
        break
    assert space.test.end == "notReached"

  def test_output_that_drops_ends_it_at_once(self):
    space = Space(motor=lambda sent: OUTPUT * sent if abs(sent) < 440 else 0.0)
    assert space.finish().end == "collapsed" and space.passed() == [409, 432]
    assert space.sent == 0 and not space.steer

  def test_output_that_no_longer_rises_ends_it_after_a_second_try(self):
    space = Space(motor=lambda sent: OUTPUT * max(min(sent, 415), -415))
    assert space.finish().end == "notFollowing" and space.passed() == [409, 432] and space.test.now.repeated
    assert max(space.requests) == 456

  def test_one_odd_reading_is_done_again(self):
    space = Space()
    space.level(456)
    space.motor = lambda sent: OUTPUT * sent * 0.85
    space.until(lambda s: s.test.now.repeated)
    space.motor = works
    assert space.finish().end == "done"

  def test_another_scale_while_standing(self):
    space = Space(motor=lambda sent: OUTPUT * sent * 0.5)
    assert space.finish().end == "done"

  def test_a_motor_that_does_nothing_standing_is_tried_rolling(self):
    space = Space(motor=lambda sent: 0.0)
    assert space.finish(5.0).stopped == "ignored" and space.test.end is None and not space.steer
    assert "foot off the brake" in space.test.text(space.CS, True)[1]
    space.set_again()  # standing again changes nothing
    space.wait(0.1)
    assert space.test.stopped == "ignored" and not space.steer
    space.motor = works
    rolls = 0
    while space.test.end is None and rolls < 10:
      space.CS.standstill, space.CS.vEgo = True, 0.0
      space.set_again(brake=False)
      assert space.test.text(space.CS, False)[1].startswith("Brake, drive back") == (space.test.mode == "rolling")
      space.wait(0.5)
      assert space.sent == 0 and space.accel > 0
      space.roll()
      space.finish(30.0)
      assert space.test.distance <= 5.01 and space.accel <= (steering_lot_test.STOP_ACCEL if space.test.end is None else 0.0)
      rolls += 1
    assert space.test.end == "done" and space.passed("rolling") == list(LEVELS) and space.passed() == [] and 4 < rolls < 8
    assert space.saved[-1]["standing"]["ignored"] and not space.saved[-1]["rolling"]["ignored"]

  def test_rolling_too_fast_or_not_at_all(self):
    for v in (0.0, 1.5):
      space = Space()
      space.CS.brakePressed, space.CS.standstill, space.CS.vEgo = False, v == 0, v
      assert not any(space.wait(2.0)) and (space.accel > 0) == (v == 0)
      assert v == 0 or space.accel < 0
      space.roll()
      space.level(409)
      space.CS.vEgo = 1.0
      space.wait(1.0)
      assert space.sent == 0

  def test_a_motor_that_does_nothing_at_all(self):
    space = Space(motor=lambda sent: 0.0)
    space.CS.brakePressed = False
    space.roll()
    assert space.finish().end == "ignored" and not space.steer

  def test_a_wheel_that_turns_far(self):
    space = Space(turns=5.0)  # it would go to 2000 degrees, and gets to the limit before the torque is there
    assert space.finish().end == "wheelAtLimit" and abs(space.CS.steeringAngleDeg) < 330
    space = Space(turns=0.75, lag=0.01)  # this one gets there while the torque is held
    assert space.finish().end == "done" and space.saved[-1]["standing"]["passed"][-1]["left"]["angle"] >= 200

  def test_the_motor_gets_a_rest(self):
    space = Space()
    space.test.torque_seconds = 89.0
    assert space.finish().end == "torqueTime"

  def test_text(self):
    space = Space()
    assert "foot on the brake" in space.test.text(space.CS, False)[1]
    space.level(409)
    assert space.test.text(space.CS, True)[0] == "Steering Test 409: Left"
    space.finish()
    assert space.test.text(space.CS, True) == ("Steering Test Done", "Shift to Park, switch the car off. Passed: 512 standing")
    for end in ("fault", "warningLight", "ignored", "collapsed", "notFollowing", "notReached", "wheelAtLimit", "torqueTime"):
      space.test.end = end
      assert space.test.text(space.CS, True)[0].startswith("Steering Test Over")
    space.test.end = None
    for stopped in ("foot", "moved", "gas", "distance", "ignored"):
      space.test.stopped = stopped
      assert all(space.test.text(space.CS, True))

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
