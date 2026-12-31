"""Angle steering against panda's real safety code and a pretend power steering and car"""
import json
import math
from itertools import pairwise
from types import SimpleNamespace

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, SPAS_CAPS, HyundaiSafetyFlags
from opendbc.car.structs import CarParams, car
from opendbc.car.vehicle_model import VehicleModel, calc_slip_factor
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.car_events import CarEvents
from openpilot.selfdrive.selfdrived.events import ET, EVENTS, EventName
from openpilot.whiskers.spas_drive import MAX_MPH, MODE, PARKED, PARKED_SILENCE, PASSED, PATH, ROLLING, Locked, SpasDrive, create, locked, spas11

SONATA = 44036
MPH = 0.44704
FREE = {"turned": 170.0, "maxHand": 300, "stat": [7]}
PARKED_OK = {"hand": {"won": True}, "letGoAfter": 0.02, "afterCancel": FREE, "steersAgain": True, "releases": [{}, {}], "messagesStopped": FREE}
ALL_OK = {"parked": PARKED_OK, "rollingRelease": {}, "cleanMph": 40}


def params_of_car():
  return interfaces[CAR.HYUNDAI_SONATA].get_params(CAR.HYUNDAI_SONATA, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)


class Eps:
  """Follows the handshake. again: whether it steers again after a cancel. most: m/s above which it leaves"""
  def __init__(self, again=True, most=1000.0, never=False, holds=False):
    self.stat, self.again, self.most, self.never, self.canceled = 1, again, most, never, False
    self.holds, self.silent = holds, 0  # holds: goes on in state 5 when the messages stop

  def step(self):
    self.silent += 1
    if self.silent > 20 and self.stat == 5 and not self.holds:
      self.stat, self.canceled = 7, True

  def hears(self, state, v):
    self.silent = 0
    if self.never or (self.canceled and not self.again) or (state in (3, 4, 5) and v > self.most):
      self.stat = 7 if self.canceled else 1
    elif state in (0, 1, 2):
      self.stat = 2
    elif state == 7:
      self.stat, self.canceled = 7, True
    elif self.stat in (2, 3, 4, 5):
      self.stat = state


class Car:
  def __init__(self, mode, cap=12, eps=None, v=0.0, passed=ALL_OK):
    self.CP = params_of_car()
    self.eps, self.saved, self.said, self.sent, self.refused = eps or Eps(), None, [], [], []
    self.angle, self.t, self.echo, self.hand, self.free = 0.0, 0, [], 0.0, 0.0
    parked = mode in (PARKED, PARKED_SILENCE)
    self.cs = SimpleNamespace(gearShifter="park" if parked else "drive", standstill=v == 0, vEgo=v, vEgoRaw=v, brakePressed=parked, parkingBrake=parked,
                              seatbeltUnlatched=False, doorOpen=False, steeringPressed=False, canValid=True, steerFaultTemporary=False,
                              steerFaultPermanent=False, steeringTorque=0.0, steeringAngleDeg=0.0)
    self.cc = SimpleNamespace(enabled=False, latActive=False, actuators=SimpleNamespace(curvature=0.0))
    self.vp = SimpleNamespace(stiffnessFactor=1.0, steerRatio=15.0, roll=0.0, angleOffsetDeg=0.0)
    self.panda = libsafety_py.libsafety
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, SONATA | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[cap])
    self.panda.init_tests()
    self.test = SpasDrive(self.CP, mode, cap, self.save, lambda one, two: self.said.append(one), passed, self.save_passed)

  def save(self, result):
    self.saved = json.loads(json.dumps(result))

  def save_passed(self, passed):
    self.passed = json.loads(json.dumps(passed))

  def engage(self, on=True):
    self.cc.enabled = self.cc.latActive = on

  def rx(self, address, data):
    self.panda.safety_rx_hook(libsafety_py.make_CANPacket(address, 0, data))
    return address, data, 0

  def step(self):
    self.t += 10000
    self.eps.step()
    self.panda.set_timer(self.t % 2**32)
    can, self.echo = self.echo, []
    self.cs.steeringAngleDeg, self.cs.steeringTorque = self.angle, self.hand
    self.cs.steeringPressed = abs(self.hand) > 150
    self.cs.standstill, self.cs.vEgoRaw = self.cs.vEgo < 0.05, self.cs.vEgo
    raw = round(self.angle * 10) & 0xFFFF
    can.append(self.rx(0x2B0, bytes([raw & 0xFF, raw >> 8, 0, 7, 0, 0])))
    can.append(self.rx(0x367, bytes([0, 0, 0, 0, 0x80 | (0 if self.cs.gearShifter == "park" else 5), 0, 0, 0])))
    can.append(self.rx(0x381, bytes([(self.eps.stat & 1) << 7, 0x30 | self.eps.stat >> 1, 0x40, 0, 0, 0, 0, 5])))
    self.rx(0x251, ((round(self.hand) + 1024) & 0x7FF).to_bytes(2, "little") + bytes(6))
    for side in (self.panda.safety_a.state, self.panda.safety_b.state):
      side.brake_pressed = self.cs.brakePressed
      side.vehicle_moving = not self.cs.standstill
      side.vehicle_speed.min = side.vehicle_speed.max = round(self.cs.vEgo * 1000)
    self.panda.set_controls_allowed(self.cc.enabled)
    steers = False
    for m in self.test.update(self.cs, self.cc, self.vp, can):
      passed = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
      self.echo.append((m.address, m.dat, 128 if passed else 192))
      state = m.dat[0] & 0xF
      if passed:
        self.sent.append((self.t, state, int.from_bytes(m.dat[1:3], "little", signed=True) / 10))
        self.eps.hears(state, self.cs.vEgo)
        steers = self.eps.stat == 5
      else:
        self.refused.append((self.t, state))
    if steers and abs(self.hand) < 150:
      self.angle += 0.3 * (self.sent[-1][2] - self.angle)
    self.angle += self.free if self.eps.stat != 5 else 0.0

  def run(self, seconds):
    for _ in range(round(seconds * 100)):
      self.step()
    return self

  def happened(self):
    return [e["what"] for e in self.saved["events"]]


class TestSpasDrive(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_only_with_a_mode(self):
    CP = params_of_car()
    before = CP.safetyConfigs[-1].safetyParam
    assert create(CP, Params()) is None and CP.safetyConfigs[-1].safetyParam == before
    for mode, cap, there in ((9, 12, False), (PATH, 60, False), (PATH, 12, False), (ROLLING, 25, False), (PARKED, 12, True),
                             (5, 12, True), (6, 12, True), (7, 12, True), (7, 45, False), (8, 45, False), (8, 12, False)):
      CP = params_of_car()
      Params().put(MODE, mode, block=True)
      Params().put(MAX_MPH, cap, block=True)
      Params().put(PASSED, ALL_OK, block=True)
      assert isinstance(create(CP, Params()), SpasDrive if there else Locked)
      assert CP.safetyConfigs[-1].safetyParam == (before | 32 | SPAS_CAPS[cap] if there else before)

  def test_locked_until_the_step_before(self):
    assert not locked(PARKED, 12, {}) and not locked(PARKED_SILENCE, 12, {})
    rolled = {"parked": PARKED_OK, "rollingRelease": {}}
    for mode, cap, passed, missing in ((ROLLING, 12, {"parked": PARKED_OK}, []), (PATH, 12, {"parked": PARKED_OK}, ["rolling"]),
                                       (ROLLING, 25, {"parked": PARKED_OK}, ["slowerFirst"]), (ROLLING, 25, rolled | {"cleanMph": 5}, []),
                                       (PATH, 45, rolled | {"cleanMph": 10}, ["slowerFirst"]), (PATH, 45, rolled | {"cleanMph": 15}, []),
                                       (PATH, 90, rolled | {"cleanMph": 25}, ["slowerFirst"]), (PATH, 90, rolled | {"cleanMph": 30}, []),
                                       (ROLLING, 12, ALL_OK | {"left": {}}, ["lookAtWhyItLeft"])):
      assert locked(mode, cap, passed) == missing, (mode, cap, passed)
    for name in PARKED_OK:
      assert len(locked(ROLLING, 12, {"parked": {k: v for k, v in PARKED_OK.items() if k != name}})) == 1, name
    CP = params_of_car()
    before = CP.safetyConfigs[-1].safetyParam
    Params().remove(PASSED)
    Params().put(MODE, ROLLING, block=True)
    said = []
    test = create(CP, Params(), lambda one, two: said.append(one))
    assert isinstance(test, Locked) and test.take_over and not test.owns and CP.safetyConfigs[-1].safetyParam == before
    assert test.update(None, None, None, []) == test.lost_control(None) == [] and said == ["Test Locked"]
    assert locked(PATH, 12, ALL_OK | {"rollingRelease": {"travel": -26.6}}) == ["releaseTooFar"]

  def events_of(self, frames):
    """(nothing steers, m/s, hand) per frame, as card gives it to selfdrived. The kinds of steering events in each frame"""
    events, before, kinds = CarEvents(params_of_car()), car.CarState.new_message(), []
    for fault, v, hand in frames:
      CS = car.CarState.new_message(vEgo=v, standstill=v == 0, steeringPressed=hand, canValid=True, gearShifter="drive", steerFaultPermanent=fault)
      now = events.update(CS, before, car.CarControl.new_message())
      kinds.append({t for t in (ET.IMMEDIATE_DISABLE, ET.NO_ENTRY) if EventName.steerUnavailable in now.names and t in EVENTS[EventName.steerUnavailable]})
      before = CS
    return kinds

  def test_nothing_steers_never_stays_engaged(self):
    ends = {ET.IMMEDIATE_DISABLE, ET.NO_ENTRY}
    assert not any(self.events_of([(False, 3.0, False)] * 5))
    # locked, from the first frame on
    assert all(k == ends for k in self.events_of([(True, 0.0, False)] * 300 + [(True, 3.0, False)] * 300))
    # the driver's hand, with the module's own say
    car_ = Car(PATH, 25, v=9.0)
    car_.engage()
    car_.run(2)
    car_.hand = 200.0
    frames = []
    for _ in range(100):
      car_.step()
      frames.append((car_.test.take_over, 9.0, True))
    assert self.events_of(frames)[-1] == ends and self.events_of(frames)[5] == ends
    car_.engage(False)
    car_.step()
    assert not car_.test.take_over                      # Set works again

  def test_after_the_parked_test_nothing_can_be_engaged(self):
    for car_ in (self.parked(PARKED), self.parked(PARKED, holds=False), self.parked(PARKED, Eps(never=True)), self.parked(PARKED_SILENCE)):
      assert car_.test.end is not None and car_.test.take_over
      car_.cs.gearShifter, car_.cs.brakePressed, car_.cs.parkingBrake, car_.cs.vEgo = "drive", False, False, 5.0
      car_.run(5)
      car_.engage()
      car_.run(1)
      assert car_.test.take_over and car_.test.owns

  def test_only_the_planned_release_counts(self):
    for eps, brake in ((Eps(never=True), False), (Eps(), True)):
      car = Car(ROLLING, 12, eps=eps, v=5 * MPH, passed={"parked": PARKED_OK})
      car.engage()
      car.run(2)
      car.cs.brakePressed = brake
      car.run(4)
      assert car.test.planned and "rollingRelease" not in car.passed and car.test.releases, brake

  def test_drives_off_after_a_stop(self):
    car = Car(PATH, 25, v=3.0)
    car.engage()
    car.run(2)
    for change in (-0.01, 0.01):
      for _ in range(400):
        car.cs.vEgo = min(3.0, max(0.0, car.cs.vEgo + change))
        car.cc.latActive = car.cs.vEgo > 0.3            # as controlsd
        car.step()
    assert car.test.state == "steer" and car.happened() == ["ask", "steers"] and not car.refused

  def test_set_speed_below_the_cap(self):
    for cap in (12, 25, 45):
      car = Car(PATH, cap, v=(cap - 2) * MPH)
      assert abs(car.test.max_set_kph / 3.6 - car.cs.vEgo) < 0.01
      car.engage()
      car.run(3)
      assert car.test.state == "steer" and "Steering Ends: Too Fast" not in car.said
      car.cs.vEgo = (cap - 1) * MPH
      car.run(0.5)
      assert car.test.state == "steer" and "Steering Ends: Too Fast" in car.said
    assert Car(PATH, 90).test.max_set_kph is None and Car(PARKED).test.max_set_kph is None

  def test_panda_has_the_same_car(self):
    CP = params_of_car()
    assert abs(calc_slip_factor(VehicleModel(CP)) + 0.0009086035572501771) < 1e-8 and abs(CP.steerRatio - 15.2605) < 1e-4 and abs(CP.wheelbase - 2.84) < 1e-5

  def test_the_message_that_worked(self):
    # 2026-12-31, sent to the car in the angle test: the same as spas_test.py's crcFF
    assert spas11(2, -6.0, 300).dat[:5] == bytes([2, 0xC4, 0xFF, 0x10, 300 & 0xFF]) and len(spas11(2, -6.0, 300).dat) == 7

  def test_path_at_every_speed(self):
    for mph in (2, 5, 10, 20, 35, 50, 70, 85):
      for sign in (-1, 1):
        car = Car(PATH, 90, v=mph * MPH)
        car.engage()
        car.run(1.5)
        assert car.test.state == "steer" and car.test.owns
        curvature = sign * min(0.12, 2.0 / max(car.cs.vEgo, 1) ** 2)
        for i in range(500):                            # as controlsd does, not faster than 2.5 m/s^3 sideways
          car.cc.actuators.curvature = curvature * min(1.0, i / 250)
          car.step()
        want = math.degrees(car.test.VM.get_steer_from_curvature(-curvature, car.cs.vEgo, 0))
        assert abs(car.angle - want) < 0.5 and not car.refused, (mph, car.angle, want, car.refused[:3])
        assert car.happened() == ["ask", "steers"]

  def test_path_that_jumps_is_never_refused_by_panda(self):
    for mph in (3, 8, 20, 45, 80):
      car = Car(PATH, 90, v=mph * MPH)
      car.engage()
      car.run(1.5)
      for i in range(2000):
        car.cc.actuators.curvature = 0.2 * (1 if i // 150 % 2 else -1)
        car.cs.vEgo += 0.01 * (1 if i // 400 % 2 else -1)
        car.cs.vEgo = max(car.cs.vEgo, 0.5)
        car.step()
      assert not car.refused, (mph, car.refused[:3], len(car.refused))

  def test_hand_wins_until_engaged_again(self):
    car = Car(PATH, 25, v=9.0)
    car.engage()
    car.run(2)
    assert car.test.state == "steer"
    car.hand = 200.0
    car.step()
    n = len(car.sent)
    car.run(0.5)
    assert {s for _, s, _ in car.sent[n:]} == {7} and car.test.state == "cancel" and car.eps.stat == 7
    car.hand = 0.0
    car.run(5)
    assert car.test.owns and car.test.take_over and car.happened().count("ask") == 1  # no torque either
    car.engage(False)
    car.step()
    assert not car.test.take_over
    car.run(1)
    car.engage()
    car.run(1.5)
    assert car.test.state == "steer" and not car.test.take_over and not car.refused

  def test_no_third_try_if_it_never_steers_again(self):
    car = Car(PATH, 25, eps=Eps(again=False), v=9.0)
    for _ in range(6):
      car.engage()
      car.run(3)
      car.hand = 200.0
      car.run(1)
      car.hand = 0.0
      car.engage(False)
      car.run(2)
    assert car.happened().count("refusedAfter0") == 2 and car.test.state == "off"
    car.engage()
    car.run(4)
    assert car.test.owns and car.test.take_over       # nothing steers, and the driver is told

  def test_starts_only_where_it_is_straight(self):
    car = Car(PATH, 25, v=9.0)
    car.cc.actuators.curvature = 0.02
    car.engage()
    car.run(3)
    assert not car.sent and not car.test.owns           # the usual torque goes on
    car.cc.actuators.curvature = 0.0
    car.run(1)
    assert car.test.state == "steer"

  def test_set_in_a_bend_after_an_end_is_refused_at_once(self):
    for curvature, hand, refused in ((0.02, 0.0, True), (0.0, 170.0, True), (0.0, 0.0, False)):
      car_ = Car(PATH, 25, v=9.0)
      car_.engage()
      car_.run(2)
      car_.engage(False)
      car_.run(2)
      car_.cc.actuators.curvature, car_.hand = curvature, hand
      car_.engage()
      car_.run(0.25)
      assert car_.test.take_over == refused, (curvature, hand)
      if not refused:
        car_.run(1)
        assert car_.test.state == "steer"

  def test_set_while_it_stands_after_an_end(self):
    car_ = Car(PATH, 25, v=3.0)
    car_.engage()
    car_.run(2)
    car_.engage(False)
    car_.cs.vEgo = 0.0
    car_.run(2)
    car_.engage()
    car_.cc.latActive = False
    car_.run(5)
    assert not car_.test.take_over
    for _ in range(300):
      car_.cs.vEgo += 0.01
      car_.cc.latActive = car_.cs.vEgo > 0.3
      car_.step()
    assert car_.test.state == "steer" and not car_.test.take_over

  def test_controls_that_do_not_answer(self):
    car = Car(PATH, 25, v=9.0)
    car.engage()
    car.run(2)
    states = [m.dat[0] & 0xF for _ in range(300) for m in car.test.lost_control(car.cs)]
    assert set(states) == {7} and 49 <= len(states) <= 52 and car.test.take_over

  def test_first_release_is_planned(self):
    car = Car(ROLLING, 12, v=5 * MPH, passed={"parked": PARKED_OK})
    car.engage()
    car.run(8)
    assert max(a for _, s, a in car.sent if s == 5) <= 3.1 and car.test.take_over and not car.refused
    assert 2.0 < car.passed["rollingRelease"]["from"] < 3.5 and car.passed["rollingRelease"]["mph"] == 5.0
    car.engage(False)
    car.run(1)
    car.engage()
    car.run(12)
    assert max(a for _, s, a in car.sent if s == 5) > 9.5 and car.test.state == "steer" and car.passed["cleanMph"] == 5

  def test_near_the_cap_the_wheel_goes_straight(self):
    car = Car(ROLLING, 12, v=9 * MPH)
    car.engage()
    car.run(4)
    assert car.angle > 9
    for _ in range(300):
      car.cs.vEgo = min(car.cs.vEgo + 0.005, 5.3)
      car.step()
    release = next(e for e in car.saved["events"] if e["what"] == "cancel")
    assert abs(release["angle"]) < 1.0 and not car.refused

  def test_everything_that_ends_it_cancels(self):
    for change in ({"brakePressed": True}, {"canValid": False}, {"steerFaultTemporary": True}, {"vEgo": 13.0}):
      car = Car(PATH, 25, v=9.0)
      car.engage()
      car.run(2)
      n = len(car.sent)
      vars(car.cs).update(change)
      car.run(2)
      assert {s for _, s, _ in car.sent[n:]} == {7} and len(car.sent) - n >= 49 and car.test.state == "off", change
    car = Car(PATH, 25, v=9.0)
    car.engage()
    car.run(2)
    car.engage(False)
    n = len(car.sent)
    car.run(2)
    assert {s for _, s, _ in car.sent[n:]} == {7} and len(car.sent) - n >= 49 and not car.refused

  def test_power_steering_leaves_at_speed(self):
    car = Car(PATH, 90, eps=Eps(most=4.5), v=3.0)
    car.engage()
    car.run(2)
    assert car.test.state == "steer"
    car.cs.vEgo = 5.0
    car.run(0.2)
    assert car.passed["left"]["mph"] == 11.2 and car.test.take_over and car.test.state == "cancel" and "epsLeft" in car.happened()
    event = next(e for e in car.saved["events"] if e["what"] == "epsLeft")
    assert event["mph"] == 11.2
    car.run(10)
    assert car.happened().count("ask") == 1

  def test_wheel_that_does_not_follow(self):
    car = Car(PATH, 25, v=3.0)
    car.engage()
    car.run(2)
    car.hand = 149.0
    car.angle = 40.0
    car.eps.holds = True
    car.eps.hears = lambda state, v: None               # stays at 5, turns nothing
    for _ in range(100):
      car.angle = 40.0
      car.step()
    assert {"notFollowing", "pandaRefused"} & set(car.happened()) and car.test.take_over

  def test_holds_while_it_stands(self):
    car = Car(PATH, 25, v=3.0)
    car.engage()
    car.run(2)
    car.cc.actuators.curvature = 0.05
    car.run(3)
    angle = car.angle
    car.cs.vEgo, car.cc.latActive, car.cc.actuators.curvature = 0.0, False, 0.0
    car.run(5)
    assert car.test.state == "steer" and abs(car.angle - angle) < 0.5 and not car.refused

  def test_nothing_before_it_is_engaged(self):
    for mode in (PATH, ROLLING):
      car = Car(mode, 90, v=5.0).run(10)
      assert not car.sent and not car.refused and not car.test.owns

  def test_rolling(self):
    for mph in (3, 5, 10, 20, 25):
      car = Car(ROLLING, 45, v=mph * MPH)
      car.engage()
      car.run(20)
      angles = [a for _, s, a in car.sent if s == 5]
      size = min(10.0, math.degrees(car.test.VM_limits.get_steer_from_curvature(0.5 / car.cs.vEgo ** 2, car.cs.vEgo, 0.0)))
      assert abs(max(angles) - size) < 0.2 and abs(min(angles) + size) < 0.2 and not car.refused
      assert max(abs(b - a) for a, b in pairwise(angles)) <= 0.5
      assert "Steering by Angle" in car.said

  def parked(self, mode, eps=None, holds=True):
    car = Car(mode, eps=eps)
    for _ in range(12000):
      active = [s for s in car.said[-1:] if "Active" in s]
      car.hand = 170.0 if holds and active and "HOLD" in active[0] else 0.0
      car.free = 0.2 if active and "TURN" in active[0] else 0.0
      if "TURN" not in "".join(active) and car.eps.stat != 5:
        car.free = 0.0
      car.step()
      if car.test.end is not None and car.test.state == "off":
        break
    return car

  def test_parked(self):
    car = self.parked(PARKED)
    p = car.saved["parked"]
    assert car.saved["end"] == "done" and not car.refused, car.saved
    assert p["steers"] and p["hand"]["won"] and p["steersAgain"] and p["afterCancel"]["turned"] > 50 and p["messagesStopped"]["stat"] == [5, 7]
    assert [round(r["from"]) for r in p["releases"]] == [5, -5] and not locked(ROLLING, 12, car.passed), (car.passed, locked(ROLLING, 12, car.passed))
    assert max(abs(a) for _, s, a in car.sent if s == 5) < 200
    times = [t for t, _, _ in car.sent]
    assert max(b - a for a, b in pairwise(times)) >= 7.9e6      # the messages did stop
    assert car.sent[-1][1] == 7

  def test_parked_that_holds_the_wheel_when_messages_stop(self):
    car = self.parked(PARKED, Eps(holds=True))
    assert car.saved["end"] == "done" and locked(ROLLING, 12, car.passed) == ["freeWhenMessagesStop"]

  def test_refused_by_panda(self):
    car = Car(PATH, 25, v=9.0)
    car.engage()
    car.run(2)
    car.panda = SimpleNamespace(**{n: getattr(car.panda, n) for n in ("safety_rx_hook", "set_timer", "safety_a", "safety_b", "set_controls_allowed")},
                                safety_tx_hook=lambda m: False)
    car.run(0.2)
    assert "pandaRefused" in car.happened() and car.passed["left"]["why"] == "pandaRefused" and car.test.take_over

  def test_nothing_without_valid_parameters(self):
    car = Car(PATH, 25, v=9.0)
    vp, car.vp = car.vp, None
    car.engage()
    car.run(3)
    assert not car.sent and not car.test.owns
    car.vp = vp
    car.run(1)
    assert car.test.state == "steer"
    car.vp = None
    car.run(0.1)
    assert car.test.state == "cancel"

  def test_parked_without_a_second_time(self):
    car = self.parked(PARKED, Eps(again=False))
    assert car.saved["end"] == "done" and car.saved["parked"]["steersAgain"] is False and "messagesStopped" not in car.saved["parked"]
    car = self.parked(PARKED_SILENCE)
    assert car.saved["end"] == "done" and "messagesStopped" in car.saved["parked"]

  def test_parked_that_goes_wrong(self):
    assert self.parked(PARKED, holds=False).saved["end"] == "noHand"
    assert self.parked(PARKED, Eps(never=True)).saved["end"] == "refused"

  def test_parked_conditions(self):
    for change in ({"gearShifter": "drive"}, {"brakePressed": False}, {"parkingBrake": False}, {"seatbeltUnlatched": True}, {"doorOpen": True}, {"vEgo": 0.5},
                   {"steerFaultPermanent": True}):
      car = Car(PARKED)
      vars(car.cs).update(change)
      car.run(10)
      assert not car.sent and car.saved["missing"] and car.said[-1] == "Test Waits For", change
      car = Car(PARKED).run(8)
      assert car.test.state == "steer"
      n = len(car.sent)
      vars(car.cs).update(change)
      car.run(3)
      assert car.saved["end"] == "interrupted" and {s for _, s, _ in car.sent[n:]} == {7}, change
