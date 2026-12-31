"""Angle steering that is always on, against panda's real safety code and a pretend power steering and car"""
import json
import math
from types import SimpleNamespace

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, SPAS_CAPS, HyundaiSafetyFlags
from opendbc.car.structs import CarParams
from opendbc.car.vehicle_model import VehicleModel, calc_slip_factor
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.spas_steering import ON, SpasSteering, create

SONATA = 44036
MPH = 0.44704


def params_of_car(name=CAR.HYUNDAI_SONATA):
  return interfaces[name].get_params(name, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)


class Eps:
  """again: whether 3 makes it ready after a cancel, 0 never does. most: m/s above which it takes no angle. torque: whether it takes torque after a cancel"""
  def __init__(self, again=True, most=1000.0, never=False, torque=True):
    self.stat, self.again, self.most, self.never, self.torque = 1, again, most, never, torque

  def hears(self, state, v):
    if state == 7:
      self.stat = 7 if self.stat != 1 else 1
    elif self.stat == 7:
      self.stat = 3 if state == 3 and self.again and v <= self.most else 7
    elif self.never or v > self.most:
      self.stat = 1
    elif state in (0, 1, 2):
      self.stat = 2
    elif self.stat in (2, 3, 4, 5):
      self.stat = state


class Car:
  """hears: km/h in 0x366. "speed": the car's own, which lags as the recorded one, None: the message is missing"""
  def __init__(self, eps=None, v=0.0, hears=0):
    self.hears = hears
    self.eps, self.saved, self.sent, self.refused = eps or Eps(), None, [], []
    self.angle, self.t, self.echo, self.hand, self.torque = 0.0, 0, [], 0.0, 0
    self.paused = self.always_go = False
    self.cs = SimpleNamespace(standstill=v == 0, vEgo=v, vEgoRaw=v, brakePressed=False, gasPressed=False, steeringPressed=False, canValid=True,
                              steerFaultTemporary=False, steerFaultPermanent=False, steeringTorque=0.0, steeringAngleDeg=0.0,
                              leftBlinker=False, rightBlinker=False)
    self.cc = SimpleNamespace(enabled=False, latActive=False, actuators=SimpleNamespace(curvature=0.0))
    self.vp = SimpleNamespace(stiffnessFactor=1.0, steerRatio=15.0, roll=0.0, angleOffsetDeg=0.0)
    self.panda = libsafety_py.libsafety
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, SONATA | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[90])
    self.panda.init_tests()
    self.spas = SpasSteering(params_of_car(), lambda result: setattr(self, "saved", json.loads(json.dumps(result))))

  def engage(self, on=True):
    self.cc.enabled = self.cc.latActive = on
    return self

  def begin(self, v):
    """steers by angle from walking pace on, then v m/s"""
    self.cs.vEgo = 1.0
    self.engage().run(1.5)
    assert self.spas.state == "steer"
    self.cs.vEgo = v
    return self

  def rx(self, address, data):
    self.panda.safety_rx_hook(libsafety_py.make_CANPacket(address, 0, data))
    return address, data, 0

  def step(self):
    self.t += 10000
    self.panda.set_timer(self.t % 2**32)
    can, self.echo = self.echo, []
    self.cs.steeringAngleDeg, self.cs.steeringTorque = self.angle, self.hand
    self.cs.steeringPressed = abs(self.hand) > 150
    self.cs.standstill, self.cs.vEgoRaw = self.cs.vEgo < 0.05, self.cs.vEgo
    raw = round(self.angle * 10) & 0xFFFF
    can.append(self.rx(0x2B0, bytes([raw & 0xFF, raw >> 8, 0, 7, 0, 0])))
    can.append(self.rx(0x367, bytes([0, 0, 0, 0, 0x85, 0, 0, 0])))
    can.append(self.rx(0x381, bytes([(self.eps.stat & 1) << 7, 0x30 | self.eps.stat >> 1, 0x40, 0, 0, 0, 0, 5])))
    if self.hears is not None:
      kph = (0 if self.cs.vEgo < 0.6 else round(self.cs.vEgo * 3.6)) if self.hears == "speed" else self.hears
      can.append((0x366, bytes([0, 0, 0, 0, 0, kph, 0]), 0))  # 7 bytes, as recorded
    self.rx(0x251, ((round(self.hand) + 1024) & 0x7FF).to_bytes(2, "little") + bytes(6))
    for side in (self.panda.safety_a.state, self.panda.safety_b.state):
      side.brake_pressed = self.cs.brakePressed
      side.vehicle_moving = not self.cs.standstill
      side.vehicle_speed.min = side.vehicle_speed.max = round(self.cs.vEgo * 1000)
    self.panda.set_controls_allowed(self.cc.enabled and not self.paused)
    taken = self.torque > 2 and (self.eps.stat == 1 or self.eps.torque)
    steers = False
    if self.always_go:
      self.spas.turning = 1 if self.spas.path(self.cs, self.cc.actuators.curvature, self.vp) > 0 else -1
    for m in self.spas.update(self.cs, self.cc, self.vp, can, taken, self.paused):
      passed = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
      self.echo.append((m.address, m.dat, 128 if passed else 192))
      state = m.dat[0] & 0xF
      if passed:
        self.sent.append((self.t, state, int.from_bytes(m.dat[1:3], "little", signed=True) / 10))
        self.eps.hears(state, self.cs.vEgo)
        steers = self.eps.stat == 5
      else:
        self.refused.append((self.t, state))
    self.torque = self.torque + 1 if self.cc.latActive and not self.spas.owns else 0  # steps for which the usual torque has steered
    if steers and abs(self.hand) < 150:
      self.angle += 0.3 * (self.sent[-1][2] - self.angle)

  def run(self, seconds):
    for _ in range(round(seconds * 100)):
      self.step()
    return self

  def stops(self, seconds, every=6):
    """hears more than 0 for a moment, now and then: as if it had driven and stopped again"""
    for _ in range(round(seconds / every)):
      hears, self.hears = self.hears, 5
      self.run(0.1)
      self.hears = hears
      self.run(every - 0.1)
    return self

  def happened(self):
    return [e["what"] for e in self.saved["events"]]


class TestSpasSteering(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_on_by_default_and_every_time(self):
    for _ in range(3):
      CP = params_of_car()
      before = CP.safetyConfigs[-1].safetyParam
      assert create(CP, Params()) is not None and CP.safetyConfigs[-1].safetyParam == before | 32 | SPAS_CAPS[90]
    Params().put(ON, False, block=True)
    CP = params_of_car()
    assert create(CP, Params()) is None and CP.safetyConfigs[-1].safetyParam == before

  def test_only_this_car(self):
    CP = params_of_car(CAR.HYUNDAI_ELANTRA_2021)
    before = CP.safetyConfigs[-1].safetyParam
    assert create(CP, Params()) is None and CP.safetyConfigs[-1].safetyParam == before

  def test_panda_has_the_same_car(self):
    CP = params_of_car()
    assert abs(calc_slip_factor(VehicleModel(CP)) + 0.0009086035572501771) < 1e-8 and abs(CP.steerRatio - 15.2605) < 1e-4 and abs(CP.wheelbase - 2.84) < 1e-5

  def test_every_speed(self):
    for mph in (2, 5, 10, 20, 35, 50, 70, 85):
      for sign in (-1, 1):
        car = Car().begin(mph * MPH).run(0.1)
        car.always_go = True
        assert car.spas.state == "steer" and car.spas.owns
        curvature = sign * min(0.12, 2.0 / max(car.cs.vEgo, 1) ** 2)
        for i in range(500):
          car.cc.actuators.curvature = curvature * min(1.0, i / 250)
          car.step()
        want = math.degrees(car.spas.VM.get_steer_from_curvature(-curvature, car.cs.vEgo, 0))
        assert abs(car.angle - want) < 0.5 and not car.refused and car.happened() == ["ask", "steers"], (mph, car.angle, want)

  def test_path_that_jumps_is_never_refused_by_panda(self):
    for mph in (3, 8, 20, 45, 80):
      car = Car().begin(mph * MPH)
      car.always_go = True
      for i in range(2000):
        car.cc.actuators.curvature = 0.2 * (1 if i // 150 % 2 else -1)
        car.cs.vEgo = max(car.cs.vEgo + 0.01 * (1 if i // 400 % 2 else -1), 0.5)
        car.step()
      assert not car.refused, (mph, car.refused[:3])

  def test_hand_torque_then_angle_again_and_again(self):
    car = Car(v=3.0).engage().run(1.5)
    for n in range(1, 13):
      car.hand = 200.0
      car.step()
      assert car.spas.state == "cancel"
      car.run(1)
      assert car.spas.state == "off" and not car.spas.owns and car.torque > 80 and not car.spas.take_over
      car.hand = 0.0
      car.run(1.5)
      assert car.spas.state == "steer" and car.happened().count("steers") == n + 1 and not car.refused
    assert car.spas.refused == 0

  def test_brake_and_off_and_set_again(self):
    car = Car(v=3.0).engage().run(1.5)
    for _ in range(3):
      car.cs.brakePressed = True
      car.cc.enabled = False                            # steering goes on by torque while braking
      car.run(1)
      assert car.spas.state == "off" and car.torque > 80
      car.cs.brakePressed = False
      car.engage(False).run(1)
      car.engage().run(1.5)
      assert car.spas.state == "steer" and not car.refused

  def test_only_steering_after_braking_is_by_torque(self):
    # Keep Steering After Braking: enabled and latActive are back when the brake is let go, panda takes angles only after Set
    car = Car(v=3.0).engage().run(1.5)
    for v in (2.0, 1.0, 3.0):
      car.cs.brakePressed, car.paused, car.cc.latActive = True, True, False
      car.run(1)
      car.cs.vEgo, car.cs.brakePressed, car.cc.latActive = v, False, True
      car.run(6)
      assert car.spas.state == "off" and car.torque > 500 and not car.refused
      car.paused = False
      car.run(1)
      car.cs.vEgo = 20.0
      car.run(1)
      assert car.spas.state == "steer" and car.spas.max_speed == math.inf

  def test_not_started_by_the_gas_pedal(self):
    # creeping at a light: a tap of the gas is no reason to steer by angle
    car = Car(v=1.0)
    car.cs.gasPressed = True
    assert not car.engage().run(5).sent
    car.cs.gasPressed = False
    car.run(1)
    assert car.spas.state == "steer"

  def test_panda_keeps_refusing(self):
    car = Car(v=3.0)
    car.panda = SimpleNamespace(**{k: getattr(car.panda, k) for k in ("safety_rx_hook", "set_timer", "safety_a", "safety_b", "set_controls_allowed")},
                                safety_tx_hook=lambda m: (m[0].data[0] & 0xF) in (0, 1, 2, 7))
    car.engage().stops(60)
    assert car.happened().count("ask") == 3 and car.torque > 3000

  def test_dropping_out_at_speed(self):
    # not asked again before it is slow. Once can be a bump: any speed again after a minute. The second time it stays slower
    car = Car().begin(20.0)
    for n in (1, 2):
      car.run(0.5)
      car.eps.stat = 1
      car.run(0.2)
      assert not car.spas.dropped and car.happened().count("epsLeft") == n  # the road is straight
      car.hears = 72
      car.run(70)
      assert car.spas.state == "off" and car.happened().count("ask") == n
      car.hears = 0
      car.cs.vEgo = 3.0
      car.run(1)
      assert car.spas.state == "steer"
      car.cs.vEgo = 20.0
      car.run(0.05)
      assert (car.spas.state == "steer") == (n == 1)

  def test_never_asked_at_speed(self):
    for mph in (8, 15, 30, 55, 80):
      car = Car(v=mph * MPH, hears="speed").engage().run(120)
      assert not car.sent and not car.refused and car.torque > 11900, mph
    car = Car(v=30 * MPH).engage()
    for i in range(60000):                              # ten minutes between 15 and 80 mph
      car.cs.vEgo = (47.5 + 32.5 * math.sin(i / 3000)) * MPH
      car.step()
    assert not car.sent and not car.refused and car.torque == 60000

  def test_begun_slowly_it_goes_on(self):
    car = Car(v=1 * MPH, hears="speed").engage().run(1.5)
    for _ in range(3000):
      car.cs.vEgo = min(car.cs.vEgo + 0.01, 60 * MPH)
      car.step()
    assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and car.cs.vEgo > 25
    car.hand = 200.0
    car.run(1)
    car.hand = 0.0
    car.run(120)
    assert car.spas.state == "off" and car.happened().count("ask") == 1
    car.cs.vEgo = 2 * MPH
    car.run(10)
    assert car.spas.state == "off" and car.happened().count("ask") == 1
    car.cs.vEgo = 0.0
    car.run(1)
    assert car.spas.state == "steer"

  def test_asked_only_while_the_power_steering_hears_0(self):
    for v in (0.0, 0.4, 1.0, 3.0):
      for hears in (1, 2, 3, 12, 255, None):
        car = Car(v=v, hears=hears).engage().run(20)
        assert not car.sent and not car.refused, (v, hears)
      car = Car(v=v).engage().run(0.5)      # hands are off for less than a second
      car.hears = None
      assert not car.run(5).sent, v         # what it heard is old

  def test_begun_while_standing_it_drives_off(self):
    for angle in (0.0, -20.0, 24.0):
      car = Car(Eps(most=0.6), hears="speed")
      car.angle = angle
      car.cc.enabled = True                 # openpilot's own steering is off while the car stands
      car.run(30)
      assert car.spas.state == "steer" and abs(car.angle - angle) < 0.1 and not car.refused and not car.spas.take_over, angle
      e = car.saved["events"][0]
      assert (e["what"], e["heardKph"], e["refusedBefore"], e["mph"]) == ("ask", 0, 0, 0.0)
      car.eps.most = 1000.0
      for _ in range(1500):
        car.cs.vEgo = min(car.cs.vEgo + 0.01, 13.0)
        car.cc.latActive = car.cs.vEgo > 0.3
        car.step()
      assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and abs(car.angle) < 0.5 and not car.refused, angle

  def test_begins_only_with_the_wheel_near_the_middle(self):
    for angle in (26.0, -40.0, 200.0):
      car = Car(hears="speed")
      car.angle = angle
      car.cc.enabled = True
      assert not car.run(10).sent, angle

  def test_a_tight_turn_waits_for_the_gas(self):
    # held: 0 not at all, 0.7 a tap, 3 as he starts
    for v in (1.0, 2.5, 4.0):
      for sign in (-1, 1):
        for held in (0, 0.7, 3):
          car = Car(hears="speed")
          car.cc.enabled = True
          car.run(2)
          car.cs.vEgo, car.cc.latActive, car.cc.actuators.curvature = v, True, sign * 0.12
          car.cs.gasPressed = held > 0
          car.cs.leftBlinker, car.cs.rightBlinker = sign < 0, sign > 0  # curvature is positive to the right
          most = 0.0
          for i in range(500):
            car.cs.gasPressed = i < held * 100
            car.step()
            if i < 150:
              most = max(most, abs(car.angle))
          assert most < 91 and not car.refused, (v, held, most)
          if held == 3:
            assert car.spas.state == "steer" and abs(car.angle) > 250, (v, car.angle)
          else:
            assert car.spas.state == "off" and "turnWithoutGo" in car.happened() and abs(car.angle) < 91 and car.torque > 300, (v, held)

  def test_the_go_ends_with_a_stop_or_the_brake(self):
    for change in ("stop", "brake"):
      car = Car(v=3.0).engage().run(1.5)
      car.cs.gasPressed = True
      car.run(2)
      car.cs.gasPressed = False
      car.run(1)
      assert car.spas.go_left
      if change == "stop":
        car.cs.vEgo = 0.0
      else:
        car.cs.brakePressed = True
      car.run(0.1)
      assert not car.spas.go_left

  def test_a_tight_turn_needs_the_signal_and_a_recent_gas(self):
    for what in ("good", "old gas", "other side", "no signal", "goes out"):
      car = Car(v=3.0).engage().run(1.5)
      car.cs.gasPressed = True
      car.run(2)
      car.cs.gasPressed = False
      car.run(12 if what == "old gas" else 5)
      car.cs.leftBlinker, car.cs.rightBlinker = what == "other side", what in ("good", "old gas", "goes out")
      car.cc.actuators.curvature = 0.12       # to the right
      for _ in range(600):
        if what == "goes out" and abs(car.angle) > 120:
          car.cs.rightBlinker = False
        car.step()
      if what in ("good", "goes out"):
        assert car.spas.state == "steer" and car.angle < -250, (what, car.angle)
        car.cc.actuators.curvature = 0.0
        car.run(4)
        car.cs.rightBlinker = False
        car.run(3)
        car.cc.actuators.curvature = 0.12     # the next one needs its own
        car.run(3)
      assert car.spas.state == "off" and "turnWithoutGo" in car.happened() and abs(car.angle) < 91 and not car.refused, (what, car.angle)

  def test_gas_for_speeding_up_is_no_go_for_a_turn(self):
    for hold in (2, 12):
      car = Car(v=3.0).engage().run(1.5)
      car.cs.rightBlinker = True
      for i in range(4000):                   # gas, up to 40 mph, slowed by openpilot to 10 mph
        car.cs.gasPressed = i < hold * 100
        car.cs.vEgo = min(3.0 + i * 0.015, 40 * MPH, max(10 * MPH, 40 * MPH - (i - 1500) * 0.03))
        car.step()
        if i == (hold * 100 if hold == 12 else 700):
          assert not car.spas.go_left
      assert car.spas.state == "steer" and not car.spas.go_left
      car.cc.actuators.curvature = 0.12
      car.run(3)
      assert car.spas.state == "off" and car.happened()[-2:] != ["ask", "steers"] and "turnWithoutGo" in car.happened() and abs(car.angle) < 91

  def test_a_paused_signal_ends_it(self):
    car = Car(v=3.0).engage().run(1.5)        # Pause Steering on Signal takes latActive away
    car.cs.rightBlinker, car.cc.latActive = True, False
    car.run(3)
    assert car.spas.state == "off" and not car.refused

  def test_standing_it_needs_an_engaged_car_without_foot_or_hand(self):
    for change in ("off", "brake", "gas", "hand", "paused"):
      car = Car(hears="speed")
      car.cc.enabled = change != "off"
      car.cs.brakePressed, car.cs.gasPressed, car.paused = change == "brake", change == "gas", change == "paused"
      car.hand = 200.0 if change == "hand" else 0.0
      assert not car.run(10).sent, change

  def test_refused_while_standing(self):
    car = Car(Eps(never=True), hears="speed")
    car.cc.enabled = True
    car.run(120)
    assert car.happened().count("ask") == 1   # once at a stop
    for _ in range(4):
      car.cs.vEgo = 2.0
      car.run(1)
      car.cs.vEgo = 0.0
      car.run(20)
    assert car.happened().count("ask") == 3 and [e["refusedBefore"] for e in car.saved["events"] if e["what"] == "ask"] == [0, 1, 2]
    car.cs.vEgo, car.cc.latActive = 10.0, True
    car.run(5)
    assert car.torque == 500 and not car.spas.take_over

  def test_never_again_after_a_cancel(self):
    # the power steering doesn't take 3 at Stat 7: torque for the rest of the drive, and only a few tries
    for v in (2.0, 3.3):
      car = Car(Eps(again=False), v=v).engage().run(1.5)
      car.hand = 200.0
      car.run(0.5)
      car.hand = 0.0
      car.stops(60)
      assert "refusedAfter3" in car.happened() and car.happened().count("ask") <= 5 and car.torque > 1000 and not car.spas.take_over, v

  def test_takes_no_angle_at_all(self):
    car = Car(Eps(never=True), v=2.0).engage().stops(60)
    assert car.happened().count("ask") == 3 and car.torque > 3000 and not car.spas.take_over

  def test_leaves_at_speed_and_comes_back_below(self):
    car = Car(Eps(most=5.0), v=3.0).engage().run(1.5)
    assert car.spas.state == "steer"
    car.cs.vEgo = 5.5
    car.eps.stat = 1
    car.run(0.2)
    assert "epsLeft" in car.happened() and not car.spas.owns
    car.hears = 20
    car.run(10)
    assert car.happened().count("ask") == 1 and car.torque > 900
    car.hears = 0
    car.cs.vEgo = 3.0
    car.run(8)
    assert car.spas.state == "steer" and not car.spas.take_over

  def test_neither_angle_nor_torque_is_told(self):
    car = Car(Eps(again=False, torque=False), v=3.0).engage().run(1.5)
    car.hand = 200.0
    car.run(0.5)
    assert not car.spas.take_over
    car.run(0.3)
    assert car.spas.take_over and "noTorque" in car.happened() and "torqueTaken" not in car.happened()

  def test_a_refused_handshake_is_short(self):
    for eps in (Eps(never=True), Eps(most=2.0)):
      car = Car(eps, v=3.4).engage().run(0.9)
      without = 0
      for _ in range(300):
        car.step()
        without += car.spas.owns
      assert 0 < without <= 34 and car.torque > 100 and not car.spas.dropped, without

  def test_a_wheel_that_does_not_follow_is_told(self):
    car = Car().begin(12.0)
    car.cc.actuators.curvature = 0.01
    for _ in range(300):
      car.angle = 0.0
      car.step()
      if car.spas.dropped:
        break
    assert car.spas.dropped and "notFollowing" in car.happened()

  def test_told_of_every_end_but_the_drivers(self):
    for change in ("hand", "brake", "off", "path", "speed", "invalid"):
      car = Car().begin(12.0)
      car.cc.actuators.curvature = 0.006  # 0.9 m/s^2 sideways
      car.run(1)
      assert car.spas.state == "steer", change
      if change == "hand":
        car.hand = 200.0
      elif change == "brake":
        car.cs.brakePressed, car.paused, car.cc.latActive = True, True, False
      elif change == "off":
        car.engage(False)
      elif change == "path":
        car.vp = None
      elif change == "speed":
        car.spas.max_speed, car.spas.faster = 11.0, 1000
      else:
        car.cs.canValid = False
      car.run(0.1)
      assert car.spas.state == "cancel" and car.spas.dropped == (change in ("path", "speed", "invalid")), change

  def test_a_straight_road_is_no_reason_to_tell(self):
    """Recorded drives with five pretend power steerings: 34 of 35 warnings came with the wheel near the middle"""
    for v, limit in ((3.0, 2.4), (9.0, 7.0), (25.0, 20.0)):
      for curvature, told in ((0.0, False), (0.7 / v ** 2, True)):
        for eps_leaves in (True, False):
          car = Car().begin(v)
          car.always_go = True
          car.cc.actuators.curvature = curvature
          car.run(1.5)
          assert car.spas.state == "steer" and not car.spas.dropped
          if eps_leaves:
            car.eps.stat = 1
          else:
            car.spas.max_speed, car.spas.faster = limit, 1000
          car.run(0.1)
          assert car.spas.state == "cancel" and car.spas.dropped == told, (v, curvature, eps_leaves)
          car.run(0.2)
          before = car.torque
          car.run(1)
          assert car.torque - before > 90  # torque steers on, whether told or not
          assert car.happened().count("torqueTaken") == 1 and "noTorque" not in car.happened()

  def test_a_wheel_that_is_turned_far_is_told_of_at_walking_pace(self):
    car = Car().begin(2.5)
    car.cc.actuators.curvature = 0.03      # 33 m, 0.2 m/s^2
    car.run(3)
    assert car.spas.state == "steer" and abs(car.angle) > 30
    car.eps.stat = 1
    car.run(0.1)
    assert car.spas.dropped

  def test_starts_only_where_it_is_straight(self):
    car = Car(v=3.0)
    car.cc.actuators.curvature = 0.02
    car.engage().run(3)
    assert not car.sent and car.torque > 250
    car.cc.actuators.curvature = 0.0
    car.run(1)
    assert car.spas.state == "steer"

  def test_holds_through_a_stop(self):
    car = Car(v=3.0).engage().run(2)
    for change in (-0.01, 0.01):
      for _ in range(400):
        car.cs.vEgo = min(3.0, max(0.0, car.cs.vEgo + change))
        car.cc.latActive = car.cs.vEgo > 0.3
        car.step()
    assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and not car.refused

  def test_nothing_before_it_is_engaged_or_known(self):
    assert not Car(v=3.0).run(5).sent
    car = Car(v=3.0)
    car.vp = None
    assert not car.engage().run(5).sent and car.torque > 400

  def test_everything_that_ends_it_cancels(self):
    for change in ("invalid", "off", "panda", "controls"):
      car = Car().begin(9.0).run(0.5)
      n = len(car.sent)
      if change == "invalid":
        car.cs.canValid = False
        car.run(1)
      elif change == "off":
        car.engage(False).run(1)
      elif change == "panda":
        car.panda = SimpleNamespace(**{k: getattr(car.panda, k) for k in ("safety_rx_hook", "set_timer", "safety_a", "safety_b", "set_controls_allowed")},
                                    safety_tx_hook=lambda m: (m[0].data[0] & 0xF) == 7)
        car.run(0.5)
        assert "pandaRefused" in car.happened()
      else:
        assert {m.dat[0] & 0xF for _ in range(200) for m in car.spas.lost_control(car.cs)} == {7}
        continue
      assert car.sent[n][1] == 7 and {s for _, s, _ in car.sent[n:]} == {7}, change
