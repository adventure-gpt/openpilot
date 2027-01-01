"""Angle steering that is always on, against panda's real safety code and a pretend power steering and car"""
import json
import math
import time
from collections import defaultdict
from itertools import pairwise
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, SPAS_CAPS, HyundaiSafetyFlags
from opendbc.car.structs import CarControl, CarParams, CarState
from opendbc.car.vehicle_model import VehicleModel, calc_slip_factor
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.whiskers.spas_steering import ON, ONLY_TIGHT, RESULT, TORQUE_BEGINS, SpasSteering, create

SONATA = 44036
OF_PANDA = ("safety_rx_hook", "take_own_sent", "set_timer", "safety_a", "safety_b", "set_controls_allowed")
MPH = 0.44704


def params_of_car(name=CAR.HYUNDAI_SONATA):
  return interfaces[name].get_params(name, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)


class Eps:
  """Takes an angle only while the last speed it heard is 0 km/h. again: whether 3 makes it ready after a cancel, 0 never does. most: m/s above which it takes
  no angle all the same. torque: whether it takes torque after a cancel. strict: one true speed between the false ones ends the handshake ("ask"), or the
  steering after 0.3 s ("steer")"""
  def __init__(self, again=True, most=1000.0, never=False, torque=True, strict=""):
    self.stat, self.again, self.most, self.never, self.torque, self.strict = 1, again, most, never, torque, strict
    self.kph = self.steered = 0

  def hears_speed(self, kph, real):
    self.kph = kph
    self.steered = self.steered + real if self.stat == 5 else 0
    if kph and real and ((self.strict == "ask" and self.stat in (4, 5)) or (self.strict == "steer" and self.steered > 30)):
      self.stat = 3

  def hears(self, state, v):
    if state == 7:
      self.stat = 7 if self.stat != 1 else 1
    elif self.stat == 7:
      self.stat = 3 if state == 3 and self.again and v <= self.most else 7
    elif self.never or v > self.most:
      self.stat = 1
    elif state in (4, 5) and (self.kph or (self.strict == "ask" and v > 0.3)):
      self.stat = 3 if self.stat in (3, 4, 5) else self.stat
    elif state in (0, 1, 2):
      self.stat = 2
    elif state - 1 <= self.stat <= 5:
      self.stat = state


def plan(road, at, v):
  """The driving model's path at a steady speed. Its turn rate has the sign of the curvature that is asked for, the wheel's angle the other one"""
  t = [10 * (i / 32) ** 2 for i in range(33)]
  return SimpleNamespace(orientationRate=SimpleNamespace(t=t, z=[road(at + s * v) * v for s in t]), velocity=SimpleNamespace(t=t, x=[v] * 33))


def bends(*parts):
  """(begins, ends, curvature) in m, with 10 m to turn the wheel in and out"""
  return lambda x: sum(k * max(0.0, min(1.0, (x - a) / 10, (b - x) / 10)) for a, b, k in parts)


class Car:
  def __init__(self, eps=None, v=0.0, only_tight=False):
    self.eps, self.sent, self.refused = eps or Eps(), [], []
    self.saved: dict = {}
    self.angle, self.t, self.echo, self.hand, self.torque = 0.0, 0, [], 0.0, 0
    self.false_speeds: list[int] = []  # when
    self.motor = math.inf              # degrees per second, the most that the power steering's motor does
    self.without = 0                   # steps in which nothing steered although openpilot wanted to
    self.paused = False
    self.cs = SimpleNamespace(standstill=v == 0, vEgo=v, vEgoRaw=v, brakePressed=False, gasPressed=False, steeringPressed=False, canValid=True,
                              steerFaultTemporary=False, steerFaultPermanent=False, steeringTorque=0.0, steeringAngleDeg=0.0)
    self.cc = SimpleNamespace(enabled=False, latActive=False, actuators=SimpleNamespace(curvature=0.0))
    self.vp = SimpleNamespace(stiffnessFactor=1.0, steerRatio=15.0, roll=0.0, angleOffsetDeg=0.0)
    self.panda = libsafety_py.libsafety
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, SONATA | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[45])
    self.panda.init_tests()
    self.panda.take_own_sent(libsafety_py.make_CANPacket(0, 0, bytes(8)))
    self.spas = SpasSteering(params_of_car(), lambda result: setattr(self, "saved", json.loads(json.dumps(result))), only_tight)
    self.road = None                   # curvature at so many m, for the driving model's path
    self.at = 0.0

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
    kph = int(self.cs.vEgo * 3.6)
    can.append(self.rx(0x366, bytes([0x11, 0xA6, 0x0C, self.t // 10000 % 4, 0x0E, kph, 1])))
    self.eps.hears_speed(kph, True)
    own = libsafety_py.make_CANPacket(0, 0, bytes(8))
    if self.panda.take_own_sent(own):                    # panda's own 0, at once
      assert own[0].addr == 0x366 and bytes(own[0].data[0:7]) == can[-1][1][:5] + b"\0" + can[-1][1][6:]
      self.false_speeds.append(self.t)
      self.eps.hears_speed(0, False)
      can.append((0x366, bytes(own[0].data[0:7]), 128))
    self.rx(0x251, ((round(self.hand) + 1024) & 0x7FF).to_bytes(2, "little") + bytes(6))
    for side in (self.panda.safety_a.state, self.panda.safety_b.state):
      side.brake_pressed = self.cs.brakePressed
      side.vehicle_moving = not self.cs.standstill
      side.vehicle_speed.min = side.vehicle_speed.max = round(self.cs.vEgo * 1000)
    self.panda.set_controls_allowed(self.cc.enabled and not self.paused)
    taken = self.torque > 2 and (self.eps.stat == 1 or self.eps.torque)
    steers = False
    model = None
    if self.road is not None:
      self.at += self.cs.vEgo * 0.01
      self.cc.actuators.curvature = self.road(self.at + 0.2 * self.cs.vEgo)
      model = plan(self.road, self.at, self.cs.vEgo) if self.t // 10000 % 5 == 0 else None
    for m in self.spas.update(self.cs, self.cc, self.vp, can, taken, self.paused, model):
      passed = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
      self.echo.append((m.address, m.dat, 128 if passed else 192))
      if m.address == 0x366:
        assert m.dat == can[-1][1][:5] + b"\0" + can[-1][1][6:] and kph > 0
        if passed:
          self.false_speeds.append(self.t)
          self.eps.hears_speed(0, False)
        else:
          self.refused.append((self.t, "speed"))
        continue
      state = m.dat[0] & 0xF
      if passed:
        self.sent.append((self.t, state, int.from_bytes(m.dat[1:3], "little", signed=True) / 10))
        self.eps.hears(state, self.cs.vEgo)
        steers = self.eps.stat == 5
      else:
        self.refused.append((self.t, state))
    self.torque = self.torque + 1 if self.cc.latActive and not self.spas.owns else 0  # steps for which the usual torque has steered
    self.without += self.cc.latActive and self.eps.stat != 5 and self.torque == 0
    if steers and abs(self.hand) < 150:
      self.angle += max(-self.motor * 0.02, min(self.motor * 0.02, 0.3 * (self.sent[-1][2] - self.angle)))

  def run(self, seconds):
    for _ in range(round(seconds * 100)):
      self.step()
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
      assert create(CP, Params()) is not None and CP.safetyConfigs[-1].safetyParam == before | 32 | SPAS_CAPS[45]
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
    for mph in (2, 5, 10, 20, 30, 37):
      for sign in (-1, 1):
        car = Car().begin(mph * MPH).run(0.1)
        assert car.spas.state == "steer" and car.spas.owns
        curvature = sign * min(0.075, 2.0 / max(car.cs.vEgo, 1) ** 2)
        for i in range(500):
          car.cc.actuators.curvature = curvature * min(1.0, i / 250)
          car.step()
        want = math.degrees(car.spas.VM.get_steer_from_curvature(-curvature, car.cs.vEgo, 0))
        assert abs(car.angle - want) < 0.5 and not car.refused and car.happened() == ["ask", "steers"], (mph, car.angle, want)

  def test_path_that_jumps_is_never_refused_by_panda(self):
    for mph in (3, 8, 20, 35):
      car = Car().begin(mph * MPH)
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
      car.cs.vEgo = 15.0
      car.run(1)
      assert car.spas.state == "steer" and car.spas.max_speed == math.inf

  def test_starts_with_the_gas_as_without(self):
    for mph in (2, 5, 8, 15, 30, 37):
      cars = []
      for gas in (False, True):
        car = Car(v=mph * MPH)
        car.cs.gasPressed = gas
        cars.append(car.engage().run(5))
        assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and not car.refused and car.without <= 34, (mph, gas, car.happened())
      assert cars[0].sent == cars[1].sent, mph

  def test_the_gas_comes_and_goes(self):
    car = Car(v=3.0).engage()
    for i in range(3000):
      car.cs.gasPressed = i // 20 % 2 == 0
      car.step()
    assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and not car.refused

  def test_softly_with_the_gas(self):
    # torque has left the wheel some degrees beside the path
    for side in (-1, 1):
      car = Car(v=2.0, only_tight=True)
      car.cs.gasPressed, car.angle = True, side * 12.0
      car.engage()
      while car.spas.state != "steer":
        before = car.angle
        car.step()
        assert abs(car.angle - before) < 0.3 and car.t < 3e6
      for i in range(150):
        before = car.angle
        car.cs.vEgo += 0.025
        car.step()
        assert abs(car.angle - before) <= 2 * 0.01 * (20 + 60 * 0.01 * (i + 2)) + 0.01, (i, before, car.angle)
      assert abs(car.angle) < 1.0 and car.spas.state == "steer" and not car.refused

  def test_hand_and_brake_win_over_the_gas(self):
    for change in ("hand", "brake", "off"):
      for begun in (False, True):                        # before it is asked, and while it steers
        car = Car(v=3.0)
        car.cs.gasPressed = True
        car.engage()
        if begun:
          car.run(1.5)
          assert car.spas.state == "steer"
        else:
          car.step()
        n = len(car.sent)
        if change == "hand":
          car.hand = 200.0
        elif change == "brake":                          # both feet, or a foot that slips
          car.cs.brakePressed = True
        else:
          car.engage(False)
        car.step()
        assert car.spas.state == ("cancel" if begun else "off"), (change, begun)
        car.run(5)
        assert {state for _, state, _ in car.sent[n:]} <= {7} and car.spas.state == "off" and not car.spas.owns, (change, begun)
        if change == "hand":
          assert car.torque > 400
          car.hand = 0.0
          car.run(2)
          assert car.spas.state == "steer" and car.cs.gasPressed and not car.refused

  def test_refused_with_the_gas_torque_goes_on(self):
    for mph in (4, 20):
      car = Car(Eps(never=True), v=mph * MPH)
      car.cs.gasPressed = True
      car.engage().run(60)
      assert 1 <= car.happened().count("ask") <= 3 and "steers" not in car.happened() and car.spas.state == "off", (mph, car.happened())
      assert car.torque > 3000 and car.without <= 40 * car.happened().count("ask") and not car.spas.take_over, (mph, car.without)

  def test_panda_keeps_refusing(self):
    car = Car(v=3.0)
    car.panda = SimpleNamespace(**{k: getattr(car.panda, k) for k in OF_PANDA},
                                safety_tx_hook=lambda m: (m[0].data[0] & 0xF) in (0, 1, 2, 7))
    car.engage().run(60)
    assert car.happened().count("ask") == 3 and car.torque > 3000

  def test_dropping_out_at_speed(self):
    # not asked again before it is slow. Once can be a bump: any speed again after a minute. After the second time only at walking pace
    car = Car().begin(15.0)
    for n in (1, 2):
      car.run(0.5)
      car.eps.stat = 1
      car.run(0.2)
      assert not car.spas.dropped and car.happened().count("epsLeft") == n  # the road is straight
      car.run(50)
      assert car.spas.state == "off" and car.happened().count("ask") == n and not car.false_speeds[-1] > car.t - 49e6
      car.run(20)
      assert (car.spas.state == "steer") == (n == 1)
      if n == 1:
        continue
      car.run(200)
      assert car.spas.state == "off" and car.happened().count("ask") == n
      car.cs.vEgo = 3.0
      car.run(1)
      assert car.spas.state == "steer"
      car.cs.vEgo = 15.0
      car.run(0.05)
      assert car.spas.state != "steer"

  def test_asked_at_any_speed(self):
    for mph in (2, 5, 8, 15, 30, 37):
      car = Car(v=mph * MPH).engage().run(30)
      assert car.happened()[:2] == ["ask", "steers"] and car.happened().count("ask") == 1 and not car.refused, mph
      assert car.spas.state == "steer" and car.without <= 34 and not car.spas.dropped, (mph, car.without)
      assert len(car.false_speeds) > 2800 and car.saved["counts"]["falseSpeedsBlocked"] == 0

  def test_false_speed_only_with_angle_steering(self):
    car = Car(v=15.0).run(5)
    assert not car.false_speeds                        # not engaged
    car.engage().run(1.5)
    assert car.spas.state == "steer" and car.false_speeds
    for change in ("hand", "brake", "off", "invalid", "path", "epsLeft", "panda"):
      car = Car(v=15.0).engage().run(1.5)
      assert car.spas.state == "steer" and car.false_speeds[-1] == car.t
      if change == "hand":
        car.hand = 200.0
      elif change == "brake":
        car.cs.brakePressed, car.paused, car.cc.latActive = True, True, False
      elif change == "off":
        car.engage(False)
      elif change == "invalid":
        car.cs.canValid = False
      elif change == "path":
        car.vp = None
        car.run(1.0)                                     # kept for a second
      elif change == "epsLeft":
        car.eps.never = True
      else:
        car.spas.blocked = 3
      at, n = car.t, len(car.false_speeds)
      car.run(0.5)
      assert len(car.false_speeds) - n <= (7 if change == "epsLeft" else 1), (change, at, car.false_speeds[-1])
      if change not in ("brake", "off"):
        assert car.torque > 35 and not car.spas.take_over, (change, car.torque)
    for m in car.spas.lost_control(car.cs):
      assert m.address == 0x390

  def test_no_false_speed_at_a_standstill(self):
    car = Car(v=3.0).engage().run(2)
    car.cs.vEgo, car.cc.latActive = 0.0, False
    car.step()                                           # the wheels' speed comes after this one here
    n = len(car.false_speeds)
    car.run(5)
    assert len(car.false_speeds) == n and car.spas.state == "steer"

  def test_the_true_speed_in_between_ends_it(self):
    # the power steering hears both in turn: perhaps it says no to every handshake, or takes it and leaves at once. Torque goes on, and it isn't asked forever
    for strict, what, most in (("ask", "refusedAfter4", 3), ("steer", "epsLeft", 2)):
      for mph in (15, 25, 37):
        car = Car(Eps(strict=strict), v=mph * MPH).engage().run(900)
        assert car.happened().count("ask") == most and car.happened().count(what) == most, (strict, mph, car.happened())
        assert car.spas.state == "off" and car.torque > 50000 and not car.refused and not car.spas.take_over
        assert car.without <= 35 * most and car.t - car.false_speeds[-1] > 600e6, car.without
      car = Car(Eps(strict=strict), v=30 * MPH).engage()
      for i in range(60000):                              # ten minutes between 15 and 80 mph
        car.cs.vEgo = (47.5 + 32.5 * math.sin(i / 3000)) * MPH
        car.step()
      assert car.happened().count("ask") <= 3 and car.without <= 110 and car.torque > 10000

  def test_panda_refuses_the_false_speed(self):
    car = Car(v=15.0)
    car.panda = SimpleNamespace(**{k: getattr(car.panda, k) for k in OF_PANDA},
                                safety_tx_hook=lambda m: m[0].addr != 0x366 and libsafety_py.libsafety.safety_tx_hook(m))
    car.engage().run(600)
    assert car.happened().count("ask") == 3 and car.torque > 20000 and car.saved["counts"]["falseSpeedsBlocked"] > 0 and not car.false_speeds

  def test_not_above_its_speed(self):
    for mph in (38.5, 41, 45, 60, 80):
      car = Car(v=mph * MPH).engage().run(60)
      assert not car.sent and not car.false_speeds and car.torque == 6000, mph

  def test_handed_over_once_on_a_straight_road(self):
    car = Car(v=30 * MPH).engage().run(2)
    assert car.spas.state == "steer"
    for mph, state in ((40.5, "steer"), (39, "steer"), (40.9, "steer"), (41.5, "off"), (40, "off"), (38.5, "off"), (41.5, "off"), (38.2, "off"),
                       (37.5, "steer"), (40.8, "steer")):
      while abs(car.cs.vEgo - mph * MPH) > 0.02:
        car.cs.vEgo += math.copysign(0.01, mph * MPH - car.cs.vEgo)
        car.step()
      car.run(12)
      assert car.spas.state == state and not car.spas.dropped, (mph, car.happened())
    assert car.happened() == ["ask", "steers", "handedOver", "ask", "steers"] and not car.refused and car.spas.max_speed == math.inf
    # around one limit for ten minutes: nothing changes
    for middle, state in ((41, "off"), (38, "steer")):
      n = len(car.happened())
      for i in range(60000):
        car.cs.vEgo = (middle + 1.5 * math.sin(i / 300)) * MPH
        car.step()
      assert len(car.happened()) - n <= 2 and car.spas.state == state, (middle, car.happened())

  def bend(self, car, accel, seconds, change=0.0):
    for _ in range(round(seconds * 100)):
      car.cs.vEgo += change * 0.01
      car.cc.actuators.curvature = accel / car.cs.vEgo ** 2
      car.step()

  def test_whoever_steers_finishes_the_bend(self):
    car = Car(v=40 * MPH).engage().run(3)                 # torque, slower than 38 in the bend
    self.bend(car, 1.5, 8, -0.3)
    assert car.cs.vEgo < 36 * MPH and not car.sent
    self.bend(car, 0.0, 2)
    assert car.spas.state == "steer"
    self.bend(car, 1.5, 2)
    self.bend(car, 1.5, 8, 0.42)                          # angle, faster than 41 in the bend
    assert 41.5 * MPH < car.cs.vEgo < 45 * MPH and car.spas.state == "steer"
    for sign in (-1, 1, -1):                              # through the middle of an S-bend
      self.bend(car, 0.0, 0.2)
      self.bend(car, 1.5 * sign, 2)
      assert car.spas.state == "steer"
    self.bend(car, 0.0, 2)
    happened = [what for what in car.happened() if what != "offPath"]  # a real path doesn't jump from side to side
    assert car.spas.state == "off" and happened == ["ask", "steers", "handedOver"] and car.torque > 50 and not car.spas.take_over and not car.refused

  def test_much_too_fast_in_a_bend(self):
    car = Car(v=37 * MPH).engage().run(3)
    self.bend(car, 1.5, 2)
    while car.cs.vEgo < 45 * MPH:
      assert car.spas.state == "steer"
      self.bend(car, 1.5, 0.01, 0.5)
    self.bend(car, 1.5, 0.1)
    assert car.spas.state != "steer" and car.spas.dropped and car.happened()[-1] == "tooFast" and not car.refused
    self.bend(car, 1.5, 0.5)
    assert car.torque > 40 and car.happened().count("ask") == 1

  def test_stop_and_go_and_a_hand_at_speed(self):
    car = Car(v=1 * MPH).engage().run(1.5)
    for _ in range(3000):
      car.cs.vEgo = min(car.cs.vEgo + 0.01, 36 * MPH)
      car.step()
    assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and car.cs.vEgo > 16
    car.hand = 200.0
    car.run(1)
    assert car.spas.state == "off" and car.torque > 80
    car.hand = 0.0
    car.run(1.5)
    assert car.spas.state == "steer" and not car.refused

  def test_never_again_after_a_cancel(self):
    # the power steering doesn't take 3 at Stat 7: torque for the rest of the drive, and only a few tries
    for v in (2.0, 3.3):
      car = Car(Eps(again=False), v=v).engage().run(1.5)
      car.hand = 200.0
      car.run(0.5)
      car.hand = 0.0
      car.run(60)
      assert "refusedAfter3" in car.happened() and car.happened().count("ask") <= 5 and car.torque > 1000 and not car.spas.take_over, v

  def test_takes_no_angle_at_all(self):
    car = Car(Eps(never=True), v=2.0).engage().run(60)
    assert car.happened().count("ask") == 3 and car.torque > 3000 and not car.spas.take_over

  def test_leaves_at_speed_and_comes_back_below(self):
    car = Car(Eps(most=5.0), v=3.0).engage().run(1.5)
    assert car.spas.state == "steer"
    car.cs.vEgo = 5.5
    car.eps.stat = 1
    car.run(0.2)
    assert "epsLeft" in car.happened() and not car.spas.owns
    car.run(10)
    assert car.happened().count("ask") == 1 and car.torque > 900
    car.cs.vEgo = 3.0
    car.run(8)
    assert car.spas.state == "steer" and not car.spas.take_over

  def test_neither_angle_nor_torque_is_told(self):
    car = Car(Eps(again=False, torque=False), v=3.0).engage().run(1.5)
    car.hand = 200.0
    car.run(0.5)
    assert not car.spas.take_over
    car.run(0.3)
    assert car.spas.take_over and "noTorque" in car.happened()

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
        car.run(1.0)                                     # kept for a second
      elif change == "speed":
        car.spas.max_speed, car.spas.faster = 11.0, 1000
      else:
        car.cs.canValid = False
      car.run(0.1)
      assert car.spas.state == "cancel" and car.spas.dropped == (change in ("path", "speed", "invalid")), change

  def test_a_straight_road_is_no_reason_to_tell(self):
    """Recorded drives with five pretend power steerings: 34 of 35 warnings came with the wheel near the middle"""
    for v, limit in ((3.0, 2.4), (9.0, 7.0), (17.0, 13.0)):
      for curvature, told in ((0.0, False), (0.7 / v ** 2, True)):
        for eps_leaves in (True, False):
          car = Car().begin(v)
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

  def test_a_wheel_that_is_turned_far_is_told_of_at_walking_pace(self):
    car = Car().begin(2.5)
    car.cc.actuators.curvature = 0.05      # 20 m, 0.3 m/s^2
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
        car.panda = SimpleNamespace(**{k: getattr(car.panda, k) for k in OF_PANDA},
                                    safety_tx_hook=lambda m: (m[0].data[0] & 0xF) == 7)
        car.run(0.5)
        assert "pandaRefused" in car.happened()
      else:
        assert {m.dat[0] & 0xF for _ in range(200) for m in car.spas.lost_control(car.cs)} == {7}
        continue
      assert car.sent[n][1] == 7 and {s for _, s, _ in car.sent[n:]} == {7}, change


class TestOnlyTight(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def drive(self, v, road, seconds, eps=None):
    """[(m, state, what)] for each event"""
    car = Car(eps, v=v, only_tight=True)
    car.road = road
    car.engage()
    seen = []
    for _ in range(round(seconds * 100)):
      n = len(car.spas.events)
      car.step()
      seen += [(car.at, e["what"]) for e in car.spas.events[n:]]
    return car, seen

  def test_default_and_switch(self):
    assert create(params_of_car(), Params()).only_tight
    Params().put(ONLY_TIGHT, False, block=True)
    assert not create(params_of_car(), Params()).only_tight

  def test_usual_steering_most_of_the_time(self):
    for mph, k in ((34, 1 / 260), (37, 1 / 310)):  # 0.9 m/s^2 sideways
      car, seen = self.drive(mph * MPH, bends((100, 160, k), (200, 260, -k)), 60)
      assert not seen and not car.sent and not car.false_speeds and car.torque == 6000, (mph, seen)

  def test_steers_before_the_tight_bend_and_hands_back_after_it(self):
    for mph, k in ((34, 1 / 85), (36, 1 / 95)):
      for sign in (-1, 1):
        v = mph * MPH
        car, seen = self.drive(v, bends((150, 200, sign * k)), 260 / v + 6)
        assert [what for _, what in seen] == ["ask", "steers", "turnOver"], (mph, seen)
        assert 150 - 4.5 * v < seen[0][0] and seen[1][0] < 150 - v and 200 < seen[2][0] < 200 + 4 * v, (mph, seen)
        assert car.spas.state == "off" and car.torque > 100 and not car.refused and not car.spas.dropped, mph

  def test_always_below_30_mph(self):
    for mph in (3, 10, 20, 29):
      car, seen = self.drive(mph * MPH, bends(), 60)
      assert [what for _, what in seen] == ["ask", "steers"] and car.spas.state == "steer" and not car.refused, (mph, seen)
      car, seen = self.drive(mph * MPH, bends((150, 200, 2.0 / (mph * MPH) ** 2)) if mph > 15 else bends((60, 90, 0.05)), 40)
      assert [what for _, what in seen] == ["ask", "steers"] and car.spas.state == "steer" and not car.refused, (mph, seen)

  def test_up_and_down_in_speed_on_a_straight_road(self):
    car = Car(v=25 * MPH, only_tight=True)
    car.road = bends()
    car.engage().run(3)
    for mph, state in ((32, "steer"), (30, "steer"), (34, "off"), (31, "off"), (45, "off"), (31, "off"), (29, "steer"), (32.5, "steer")):
      while abs(car.cs.vEgo - mph * MPH) > 0.02:
        car.cs.vEgo += math.copysign(0.01, mph * MPH - car.cs.vEgo)
        car.step()
      car.run(8)
      assert car.spas.state == state and not car.spas.dropped, (mph, car.happened())
    assert car.happened() == ["ask", "steers", "turnOver", "ask", "steers"] and not car.refused

  def test_faster_than_30_in_a_bend_changes_nothing(self):
    car = Car(v=28 * MPH, only_tight=True)
    car.road = bends((60, 400, 1 / 90))
    car.engage()
    while car.at < 380:
      car.cs.vEgo = min(car.cs.vEgo + 0.005, 37 * MPH)
      car.step()
      assert car.at < 30 or car.spas.state == "steer", car.happened()

  def test_the_wheel_follows_without_a_step(self):
    car = Car(v=25 * MPH, only_tight=True)
    car.road = bends((120, 170, 1 / 45))
    car.engage()
    for _ in range(2500):
      before = car.angle
      car.step()
      assert abs(car.angle - before) < 1.5, (car.at, before, car.angle)
    assert not car.refused

  def test_an_s_bend_is_one(self):
    _, seen = self.drive(35 * MPH, bends((150, 200, 1 / 90), (215, 265, -1 / 90), (285, 330, 1 / 90)), 30)
    assert [what for _, what in seen] == ["ask", "steers", "turnOver"], seen

  def test_every_turn_again(self):
    car, seen = self.drive(35 * MPH, bends(*((a, a + 40, (-1) ** (a // 200) / 90) for a in range(200, 2000, 200))), 130)
    assert [what for _, what in seen] == ["ask", "steers", "turnOver"] * 9 and not car.refused, seen

  def test_a_bend_that_came_without_notice_stays_with_torque(self):
    car = Car(v=35 * MPH, only_tight=True)
    car.engage().run(3)
    car.road = lambda x: 1 / 90
    car.run(10)
    assert not car.sent and car.torque == 1300

  def test_a_path_that_flickers(self):
    car = Car(v=35 * MPH, only_tight=True)
    car.engage()
    for i in range(6000):                                # tight in 2 of the model's messages of every 10
      car.road = bends((car.at + 20, car.at + 60, 1 / 90)) if i // 5 % 10 < 2 else bends()
      car.step()
    assert not car.sent
    for i in range(6000):                                # around both limits: never back and forth
      car.road = bends((car.at + 20, car.at + 60, (0.36 + 0.1 * math.sin(i / 100)) * car.spas.capacity / car.cs.vEgo ** 2))
      car.step()
    assert car.happened() == ["ask", "steers"]

  def test_turning_out_of_a_stop(self):
    for sign in (-1, 1):
      car = Car(v=0.0, only_tight=True)
      car.road = lambda x, s=sign: s * 0.07 if x > 1 else 0.0
      car.engage()
      car.cc.latActive = False
      for i in range(500):
        car.cs.vEgo = min(4.0, i * 0.01)
        car.cc.latActive = car.cs.vEgo > 0.3
        car.step()
      assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and abs(car.angle) > 80, (car.happened(), car.angle)

  def test_pulling_away_from_a_stop_on_the_gas(self):
    """As fast as a driver does it, straight on at first and then into a turn. It steers before the turn begins, and the wheel never jumps"""
    for begins in (3.0, 6.0):
      for accel in (1.0, 2.5):
        for sign in (-1, 1):
          car = Car(v=0.0, only_tight=True)
          car.road = lambda x, s=sign, b=begins: s / 20 * max(0.0, min(1.0, (x - b) / 8))
          car.engage()
          car.cs.gasPressed = True
          i = 0
          while car.at < begins + 20:
            i += 1
            car.cs.vEgo = min(6.0, i * accel * 0.01)
            car.cc.latActive = car.cs.vEgo > 0.3
            before, state = car.angle, car.spas.state
            car.step()
            assert abs(car.angle - before) < 3.0, (begins, accel, i, before, car.angle)
            if state == "ask" and car.spas.state == "steer":
              assert car.at < begins, (begins, accel, car.at)
          want = math.degrees(car.spas.VM.get_steer_from_curvature(-sign / 20, car.cs.vEgo, 0.0))
          assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and not car.refused and abs(car.angle - want) < 3.0, (car.angle, want)

  def test_not_in_a_turn_by_the_gas(self):
    """Nothing steers during the handshake. A turn that is under way stays with torque, with the gas as without"""
    for gas in (False, True):
      car = Car(v=15 * MPH, only_tight=True)
      car.road = lambda x: 1 / 25
      car.angle, car.cs.gasPressed = -60.0, gas
      car.engage().run(4)
      assert not car.sent and car.torque == 400

  def test_the_driver_ends_it_at_once_in_the_middle_of_a_turn(self):
    for change in ("brake", "cancel", "hand"):
      car, _ = self.drive(25 * MPH, bends((150, 400, 1 / 45)), 180 / (25 * MPH))
      assert car.spas.state == "steer" and abs(car.angle) > 30
      if change == "brake":
        car.cs.brakePressed = True
      elif change == "cancel":
        car.cc.enabled = car.cc.latActive = False
      else:
        car.hand = 200.0
      n, false = len(car.sent), len(car.false_speeds)
      car.run(0.03)
      assert car.spas.state == "cancel" and car.sent[n][1] == 7 and len(car.false_speeds) <= false + 1, change  # the pedal comes after the speed here
      car.hand = 0.0
      car.run(4)                                         # nor again in this bend
      assert {s for _, s, _ in car.sent[n:]} == {7} and not car.spas.dropped, change

  def in_a_turn(self, again_works=True, only_tight=True):
    car = Car(v=25 * MPH, only_tight=only_tight)
    car.spas.again_works = again_works
    car.road = bends((150, 900, 1 / 60))
    car.engage().run(180 / car.cs.vEgo)
    assert car.spas.state == "steer" and abs(car.angle) > 30
    return car

  def test_a_hand_only_pauses_it(self):
    for only_tight in (True, False):
      for moved in (-25.0, 0.0, 5.0):
        car = self.in_a_turn(only_tight=only_tight)
        held = car.angle
        for n in range(1, 6):                            # as often as he likes, and nothing is counted against it
          car.hand = 200.0
          car.step()
          car.step()
          assert car.spas.state == "cancel" and car.sent[-1][1] == 7
          for _ in range(100):
            car.angle += (held + math.copysign(moved, held) * (1 if moved > 0 else -1) - car.angle) * 0.1
            car.step()
          assert car.spas.state == "off" and car.torque > 90 and car.sent[-1][1] == 7
          car.hand, left_at, let_go = 0.0, car.angle, car.t
          while car.spas.state != "steer":
            car.step()
            assert car.t - let_go < 900000, car.happened()[-3:]
          last, first = car.angle, car.angle
          assert abs(first - left_at) < 0.5
          for i in range(300):
            car.step()
            assert abs(car.angle - last) < 0.4 + 0.012 * i, (i, last, car.angle)  # no step
            last = car.angle
          assert abs(car.angle - held) < 1.5 and car.happened().count("steers") == n + 1 and not car.refused and not car.spas.dropped
        assert car.spas.refused == car.spas.rolling == 0

  def test_lets_go_on_the_way_out_of_a_turn(self):
    """The wheel straightens with the path: on a recorded turn it was still at 88 degrees where the path wanted 11, toward the inside. If the path is already
    away from the wheel, torque brings it back first"""
    v = 16 * MPH
    for side in (-1, 1):
      for early, by_angle in ((1.0, True), (0.6, True), (0.3, False), (0.0, False), (-0.3, False)):  # s from letting go to where the turn begins to end
        car = Car(v=v, only_tight=True)
        car.spas.again_works = True
        car.road = bends((60, 130, side / 25))
        car.engage().run((120 - 0.2 * v) / v - early - 0.5)
        assert car.spas.state == "steer" and abs(car.angle) > 80
        car.hand = 200.0
        car.run(0.5)
        car.hand = 0.0
        resumed = 0
        for _ in range(250):
          car.step()
          if car.spas.state == "steer":
            resumed += 1
            off = abs(car.angle - car.spas.path(car.cs, car.cc.actuators.curvature, car.vp))
            assert off < 7, (side, early, car.at, off)
        assert (resumed > 150) == by_angle and not car.refused, (side, early, resumed)
        if not by_angle:
          assert resumed == 0 and car.torque > 200
          car.angle = 0.0
          car.run(0.7)
          assert car.spas.state == "steer"

  def corner(self, v, radius, length, side=1, ramp=3.0, see=True, motor=math.inf):
    """(car, heading in degrees that it turned more than the road from the middle of the corner on, [whether it told the driver])"""
    car = Car(v=v, only_tight=True)
    car.motor = motor
    k = side / radius
    car.road = lambda x: k * max(0.0, min(1.0, (x - 30) / ramp, (30 + ramp + length - x) / ramp))
    car.engage()
    if not see:
      car.spas.see_path = lambda model: None
    more, told = 0.0, []
    while car.at < 60 + length:
      before = car.angle
      car.step()
      want = math.degrees(car.spas.VM.get_steer_from_curvature(-car.road(car.at), v, 0.0))
      if car.at > 30 + ramp + length / 2:
        more += math.degrees(-car.spas.VM.calc_curvature(math.radians(car.angle - want), v, 0.0)) * v * 0.01 * side
      told.append(car.spas.cannot_follow)
      assert abs(car.angle) < 200.5 and abs(car.angle - before) < 3.0
    assert car.spas.state == "steer" and not car.refused and abs(car.angle) < 3.0, car.happened()
    return car, more, told

  def test_a_corner_that_is_too_tight(self):
    """By hand it takes 400 degrees. Out of it the car must not go on turning to the inside (home24 did), and the driver is told"""
    for side in (-1, 1):
      car, more, told = self.corner(3.5, 6.5, 6.0, side)
      assert more < 2.0 and any(told) and "offPath" in car.happened() and not told[-1], more

  def test_the_wheel_is_back_in_time(self):
    for side in (-1, 1):
      blind, see = (self.corner(6.0, 14.0, 10.0, side, see=s)[1] for s in (False, True))
      assert blind > 2.0 and abs(see) < 0.6 * blind, (blind, see)

  def test_a_turn_that_it_can_steer_is_not_told(self):
    for v, radius in ((4.0, 20.0), (8.0, 30.0), (11.0, 50.0)):
      _, more, told = self.corner(v, radius, 15.0, ramp=10.0)
      assert not any(told) and abs(more) < 3.0, (v, more)

  def test_a_motor_that_is_slower_still_follows(self):
    for motor in (80.0, 90.0, 105.0):
      car, _, _ = self.corner(3.5, 6.5, 6.0, motor=motor)
      assert car.happened()[:2] == ["ask", "steers"] and "notFollowing" not in car.happened() and not car.spas.dropped

  def test_an_old_or_broken_path_changes_nothing(self):
    spas = Car(v=5.0).spas
    for side in (-1, 1):
      spas.see_path(plan(lambda x, s=side: s * (0.07 if x < 2 else 0.0), 0.0, 5.0))
      assert abs(spas.back_in_time(-side * 180.0)) < 120.0 and abs(spas.back_in_time(-side * 5.0)) <= 5.0
      assert spas.back_in_time(side * 30.0) == side * 30.0                  # the other way than the model: as asked
      spas.ahead_age = 1000
      assert spas.back_in_time(-side * 180.0) == -side * 180.0
    spas.see_path(plan(lambda x: math.nan, 0.0, 5.0))
    assert spas.back_in_time(180.0) == 180.0
    spas.see_path(plan(lambda x: 0.07, 0.0, 0.5))
    assert spas.back_in_time(180.0) == 180.0

  def test_not_taken_over_with_the_wheel_turned_far(self):
    car = Car(v=2.0, only_tight=True)
    car.spas.again_works = True
    car.road = lambda x: -0.1
    car.angle = 249.0
    car.engage().run(2)
    assert car.spas.state == "off" and not car.sent

  def test_not_in_a_bend_before_it_is_known_to_come_back(self):
    car = self.in_a_turn(again_works=False)
    car.hand = 200.0
    car.run(0.5)
    car.hand = 0.0
    car.run(5)
    assert car.spas.state == "off" and car.torque > 500
    car.angle, car.road = 0.0, bends((car.at + 90, car.at + 200, 1 / 60))  # torque has brought the wheel back
    car.run(6)
    assert car.spas.state == "steer" and car.saved["againWorks"]

  def test_a_wheel_turned_further_than_panda_allows(self):
    car = self.in_a_turn()
    car.hand = 200.0
    car.run(0.5)
    held, car.hand, car.angle = car.angle, 0.0, car.angle * 1.5
    car.run(3)
    assert car.spas.state == "off" and car.torque > 300   # torque brings it back first
    car.angle = held
    car.run(0.6)
    assert car.spas.state == "steer" and not car.refused

  def test_a_light_hand_that_stays(self):
    car = self.in_a_turn()
    car.hand = 200.0
    car.run(0.5)
    car.hand = 130.0
    car.run(0.8)
    assert car.spas.state == "off"
    car.hand = 0.0
    car.run(0.8)
    assert car.spas.state == "steer"

  def test_nothing_is_resumed_after_brake_or_cancel(self):
    for first in ("hand", ""):
      for change in ("brake", "cancel"):
        car = self.in_a_turn()
        if first:
          car.hand = 200.0
          car.run(0.3)
          car.hand = 0.0
        n = len(car.sent)
        car.cs.brakePressed, car.cc.enabled, car.cc.latActive = change == "brake", False, False
        car.run(0.5)
        assert not car.spas.resume and {s for _, s, _ in car.sent[n:]} <= {7}
        car.cs.brakePressed = False
        car.run(5)                                       # openpilot is off
        assert {s for _, s, _ in car.sent[n:]} <= {7} and car.spas.state == "off"
        car.engage().run(3)                              # Set, still in the bend: torque
        assert {s for _, s, _ in car.sent[n:]} <= {7} and car.torque > 290, (first, change)

  def test_a_failed_return_in_a_bend_is_the_only_one(self):
    car = self.in_a_turn()
    car.eps.again = False
    for _ in range(4):
      car.hand = 200.0
      car.run(0.5)
      car.hand = 0.0
      car.run(6)
    assert car.happened().count("refusedAfter3") == 1 and not car.spas.again_works and car.torque > 500

  def test_known_from_the_last_drive(self):
    Params().put(RESULT, {"againWorks": True}, block=True)
    assert create(params_of_car(), Params()).again_works
    Params().remove(RESULT)
    assert not create(params_of_car(), Params()).again_works

  def test_it_leaves_in_the_middle_of_a_turn(self):
    car, _ = self.drive(25 * MPH, bends((150, 400, 1 / 45)), 180 / (25 * MPH))
    car.eps.stat = 1
    car.run(0.1)
    assert not car.spas.owns and car.spas.dropped and car.happened()[-1] == "epsLeft"
    n = car.torque
    car.run(3)
    assert car.torque >= n + 295 and car.happened().count("ask") == 1

  def test_parameters_missing_for_a_moment(self):
    car = self.in_a_turn()
    held, car.vp = car.angle, None
    car.run(0.9)
    assert car.spas.state == "steer" and abs(car.angle - held) < 1 and not car.spas.dropped
    car.vp = SimpleNamespace(stiffnessFactor=1.0, steerRatio=15.0, roll=0.0, angleOffsetDeg=0.0)
    car.run(0.1)
    car.vp = None
    car.run(0.9)
    assert car.spas.state == "steer"
    car.run(0.3)
    assert car.spas.state != "steer" and car.spas.dropped and car.happened()[-1] == "cancel"

  def test_no_step_is_lost_at_the_end(self):
    """7 in the step in which it ends. Torque as soon as the power steering says that it has left, after 3 steps at most"""
    for odd in (0, 1):
      for change in ("left", "hand"):
        car = self.in_a_turn()
        for _ in range(odd):
          car.step()
        if change == "left":
          car.eps.stat = 1
        else:
          car.hand = 200.0
        while car.spas.state == "steer":
          car.step()
        assert car.sent[-1][:2] == (car.t, 7) and car.torque == (change == "left")  # by itself: torque goes out right behind the 7
        for _ in range(1 if change == "left" else 3):
          car.step()
          assert car.torque == 0 or car.spas.stat != 5
        assert car.torque > 0, (odd, change)

  def test_it_begins_without_a_step(self):
    for off in (-4.0, 4.0):
      car = Car(v=25 * MPH, only_tight=True)
      car.road = bends()
      car.angle = off                                    # torque holds the wheel there on a road that leans
      car.engage()
      last, steered = off, 0
      for _ in range(400):
        car.step()
        steered += car.spas.state == "steer"
        assert abs(car.angle - last) < 0.6, (off, last, car.angle)
        last = car.angle
      assert steered > 250 and abs(car.angle) < 0.3 and not car.refused

  def test_torque_finishes_a_bend_that_it_can_hold(self):
    car = Car(v=25 * MPH, only_tight=True)
    car.spas.again_works = True
    car.road = bends((150, 250, 1 / 120))                # 1.0 m/s^2
    car.engage().run(180 / car.cs.vEgo)
    assert car.spas.state == "steer"
    car.hand = 200.0
    car.run(0.5)
    car.hand, n = 0.0, len(car.sent)
    car.run(2)
    assert {s for _, s, _ in car.sent[n:]} <= {7} and car.torque > 200 and not car.spas.by_angle
    car.angle, car.road = 0.0, bends()
    car.run(1.2)
    assert car.spas.state == "steer"

  def test_torque_comes_back_in_small_steps(self):
    # nothing was asked for while the angle steered: the car controller begins at 0 and rises by at most 4 of 384 in 10 ms
    CP = params_of_car()
    CI = interfaces[CP.carFingerprint](CP)
    CI.update([])
    CI.CS.out = CarState(steeringAngleDeg=60.0, vEgo=11.0, vEgoRaw=11.0)
    CC = CarControl()
    out = []
    for i in range(300):
      CC.enabled, CC.latActive, CC.actuators.torque = True, i >= 100, 1.0 if i >= 100 else 0.0
      out.append(CI.apply(CC.as_reader(), i * 10_000_000)[0].torque * 384)
    assert out[99] == 0 and max(abs(b - a) for a, b in pairwise(out)) <= 4.01 and out[-1] > 380

  def test_no_model_no_angle(self):
    car, _ = self.drive(35 * MPH, bends((190, 240, 1 / 90)), 13.0)
    assert car.spas.state == "steer"
    car.road, car.cc.actuators.curvature = None, 0.0     # its messages stop
    car.run(5)
    assert car.spas.state == "off" and car.happened()[-1] == "turnOver" and car.torque > 100

  def test_any_error_is_torque(self):
    for at in (5.0, 13.0):
      car, _ = self.drive(35 * MPH, bends((190, 500, 1 / 90)), at)
      steers = car.spas.state == "steer"
      assert steers == (at > 10)
      def broken(*args):
        raise ValueError
      car.spas.look_ahead = broken
      n = len(car.sent)
      car.run(0.05)
      assert not car.spas.owns and car.spas.dropped == steers and {s for _, s, _ in car.sent[n:]} == ({7} if steers else set())
      car.run(20)
      assert car.torque > 1900 and not car.spas.dropped and not car.spas.take_over and car.spas.state == "off"
      n = len(car.sent)
      car.run(5)
      assert len(car.sent) == n

  def test_never_ready_again_after_a_turn(self):
    # the power steering stays at 7: the first turn by angle, torque for the others, and it isn't asked forever
    car, seen = self.drive(35 * MPH, bends(*((a, a + 40, 1 / 90) for a in range(200, 4000, 200))), 256, Eps(again=False))
    assert seen[1][1] == "steers" and [w for _, w in seen].count("refusedAfter3") <= 3 and car.torque > 5000 and not car.spas.take_over
    assert car.without <= 140, car.without             # 0.35 s for each of the four times


class TorqueCar(Car):
  """The same, with openpilot's own CarController for the torque, and a wheel that springs back or is held by it"""
  def __init__(self, **kwargs):
    super().__init__(**kwargs)
    CP = params_of_car()
    interface = interfaces[CP.carFingerprint](CP)
    self.controller = interface.CC
    self.state = SimpleNamespace(out=self.cs, lkas11=defaultdict(int), clu11=defaultdict(int), is_metric=False)
    self.cs.stockAeb, self.cs.cruiseState = False, SimpleNamespace(enabled=True, speed=10.0)
    self.command = CarControl()
    self.torques: list[tuple[int, int, bool]] = []  # when, of 384, let through
    self.held = True                   # the wheel stays where it is, as it nearly did on the car for 0.1 s
    self.refuse = False                # panda lets no torque begin above 0

  def needs(self):
    """of 384, to hold the wheel where it is"""
    return 384 / 2.96 * self.spas.VM_limits.calc_curvature(math.radians(self.angle), self.cs.vEgo, 0.0) * self.cs.vEgo ** 2

  def step(self):
    super().step()
    self.spas.tell_torque(self.controller)
    self.command.enabled, self.command.latActive = self.cc.enabled, bool(self.cc.latActive and not self.spas.owns)
    self.command.actuators.torque = max(-1.0, min(1.0, self.needs() / 384)) if self.command.latActive else 0.0
    _, sends = self.controller.update(self.command.as_reader(), self.state, self.t * 1000)
    for address, dat, src in sends:
      if address == 0x340:
        torque = (int.from_bytes(dat[:4], "little") >> 16 & 0x7FF) - 1024
        if self.refuse:
          for side in (self.panda.safety_a.state, self.panda.safety_b.state):
            side.hyundai_torque_may_begin = False
        passed = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(address, src, dat))
        self.torques.append((self.t, torque, passed))
        self.echo.append((address, dat, 128 if passed else 192))

  def turn(self, side=1, accel=2.0):
    """In the middle of a steady turn, by angle"""
    self.engage().run(1.5)
    self.cc.actuators.curvature = -side * accel / self.cs.vEgo ** 2
    self.run(3)
    assert self.spas.state == "steer" and self.needs() * side > 100 and not self.refused and not any(t for _, t, _ in self.torques[-200:])
    self.torques.clear()
    return self

  def lets_go(self, stat=7):
    self.eps.stat, self.eps.again = stat, False
    return self


class TestTorqueBegins(OpenpilotTestCase):
  """The power steering lets go by itself in the middle of a turn"""
  def test_torque_is_there_at_once(self):
    for v in (6.0, 11.2, 15.6):
      for side in (-1, 1):
        for accel in (1.0, 2.0, 2.5):
          car = TorqueCar(v=v).turn(side, accel)
          needs = abs(car.needs())
          car.lets_go().run(1)
          first = next(i for i, (_, torque, _) in enumerate(car.torques) if torque)
          assert first == 0 and all(passed for *_, passed in car.torques) and car.spas.dropped, (v, accel, first)
          torques = [side * torque for _, torque, _ in car.torques]
          assert 0.6 * needs < torques[0] < 0.85 * needs and torques[0] <= 280, (v, accel, needs, torques[:3])
          assert all(0 <= b - a <= 4 for a, b in pairwise(torques)) and torques[30] > 0.95 * needs, (v, accel, needs, torques[:31])
          assert [state for _, state, _ in car.sent if state == 7] and not car.refused and car.spas.counts["torqueRefused"] == 0

  def test_from_0_without_it(self):
    car = TorqueCar(v=11.2).turn()
    car.spas.begins = False
    car.lets_go().run(1)
    torques = [torque for *_, torque, _ in car.torques]
    assert torques[0] == 0 and max(b - a for a, b in pairwise(torques)) <= 4 and torques[40] < 170
    assert Params().get(TORQUE_BEGINS, return_default=True) and create(params_of_car(), Params()).begins
    Params().put(TORQUE_BEGINS, False, block=True)
    assert not create(params_of_car(), Params()).begins

  def test_left_to_another_state(self):
    # not a clear end: 4 steps, and torque begins all the same
    for stat in (1, 3, 6):
      car = TorqueCar(v=11.2).turn()
      needs = car.needs()
      car.lets_go(stat).run(0.5)
      first = next(i for i, (_, torque, _) in enumerate(car.torques) if torque)
      assert first <= 5 and car.torques[first][1] > 0.6 * needs and all(passed for *_, passed in car.torques), (stat, car.torques[:8])

  def test_panda_says_no(self):
    # it isn't stuck at a torque that panda goes on refusing
    car = TorqueCar(v=11.2).turn()
    needs, car.refuse = car.needs(), True
    car.lets_go().run(1.2)
    passed = [torque for _, torque, passed in car.torques if passed]
    assert 1 <= car.spas.counts["torqueRefused"] <= 3 and all(ok for *_, ok in car.torques[5:]), car.torques[:9]
    assert passed[0] <= 4 and all(b - a <= 4 for a, b in pairwise(passed)) and passed[-1] > 0.9 * needs

  def test_any_refused_torque_begins_at_0_again(self):
    car = TorqueCar(v=11.2)
    car.spas.wait = 10 ** 6            # torque steers all the time
    car.angle = 40.0
    car.engage().run(2)
    assert car.torques[-1][1] > 150 and not car.spas.used
    for side in (car.panda.safety_a.state, car.panda.safety_b.state):
      side.desired_torque_last = 0     # as after a message that came while panda allowed no torque
    car.torques.clear()
    car.run(1.2)
    assert sum(not passed for *_, passed in car.torques) <= 3 and car.torques[-1][1] > 150

  def test_the_drivers_ends_begin_at_0(self):
    for what in ("hand", "brake", "off"):
      car = TorqueCar(v=11.2).turn()
      if what == "hand":
        car.hand = 200.0
      elif what == "brake":
        car.cs.brakePressed, car.paused, car.cc.latActive = True, True, False
      else:
        car.engage(False)
      car.step()
      car.lets_go().run(0.3)
      torques = [torque for *_, torque, _ in car.torques]
      assert not torques[0] and max(abs(b - a) for a, b in pairwise(torques)) <= 4 and all(passed for *_, passed in car.torques), what
      assert what == "hand" or not any(torques)

  def test_the_vibration_of_the_angle_is_no_hand(self):
    # 0x42, 2026-12-31: 10 Hz on the torque sensor while it steers by angle, up to 285 of it, and a while after that
    for phase in range(10):
      for side in (-1, 1):
        car = TorqueCar(v=11.2).turn(side)
        needs = abs(car.needs())
        for i in range(40):
          car.hand = 145 * math.sin(2 * math.pi * (i + phase) / 10)
          if i == 20:
            car.lets_go()
            car.torques.clear()
          elif i > 20:
            car.hand = 285 * math.sin(2 * math.pi * (i + phase) / 10) * (40 - i) / 20
          car.step()
        torques = [side * torque for _, torque, _ in car.torques]
        assert torques[0] > 0.6 * needs and min(torques) > 0.5 * needs and all(passed for *_, passed in car.torques), (phase, side, needs, car.torques)

  def test_on_a_straight_road(self):
    car = TorqueCar(v=11.2).engage().run(3).lets_go().run(0.5)
    assert all(abs(torque) <= 4 and passed for _, torque, passed in car.torques)

  def test_an_error_lets_nothing_begin(self):
    car = TorqueCar(v=11.2).turn()
    car.spas.said_no = None
    car.lets_go().run(0.5)
    torques = [torque for *_, torque, _ in car.torques]
    assert car.spas.broken and torques[0] <= 4 and max(b - a for a, b in pairwise(torques)) <= 4 and torques[-1] > 100
    assert all(passed for *_, passed in car.torques)


class TestCard(OpenpilotTestCase):
  def test_the_real_card(self):
    self.card(True)

  def test_the_real_card_before_a_tight_turn(self):
    self.card(True, only_tight=True)

  def test_the_real_card_on_a_straight_road(self):
    self.card(False, only_tight=True)

  def card(self, turn, only_tight=False):
    """Engaged at 34 mph with the real card.py: it tells the power steering 0 km/h and asks. No answer: torque again, nothing else changes"""
    Params().put(ONLY_TIGHT, only_tight, block=True)
    from openpilot.selfdrive.car.card import Car as Card
    packer = CANPacker("hyundai_can_generated")
    CP = params_of_car()
    interface = interfaces[CP.carFingerprint]
    card = Card(CI=interface(CP), RI=interface.RadarInterface(CP))
    card.initialized_prev = True       # no radar to switch off here
    pm, sent = messaging.PubMaster(['can', 'carControl', 'vehicleParameters', 'modelV2']), messaging.sub_sock('sendcan', conflate=False)
    real, seen, torque = bytes.fromhex("11a60c110e4801"), [], []
    for i in range(400):
      wheels = packer.make_can_msg("WHL_SPD11", 0, {f"WHL_SPD_{w}": 54.0 for w in ("FL", "FR", "RL", "RR")})
      takes = packer.make_can_msg("MDPS12", 0, {"CF_Mdps_ToiActive": 1, "CR_Mdps_StrColTq": 0, "CR_Mdps_OutTq": 0})
      pm.send('can', can_list_to_can_capnp([wheels, takes, (0x366, real, 0), (0x381, bytes([0x80, 0, 0x40, 0, 0, 0, 0, 0]), 0)]))
      cc = messaging.new_message('carControl', valid=True)
      cc.carControl.enabled = cc.carControl.latActive = cc.carControl.longActive = True
      cc.carControl.actuators.torque = 0.3
      pm.send('carControl', cc)
      vp = messaging.new_message('vehicleParameters', valid=True)
      vp.vehicleParameters.stiffnessFactor, vp.vehicleParameters.steerRatio = 1.0, 15.0
      pm.send('vehicleParameters', vp)
      if i % 5 == 0:
        md, path = messaging.new_message('modelV2', valid=True), plan(lambda x: 1 / 80 if turn and x > 40 else 0.0, 0.0, 15.0)
        md.modelV2.orientationRate.t, md.modelV2.orientationRate.z = path.orientationRate.t, path.orientationRate.z
        md.modelV2.velocity.t, md.modelV2.velocity.x = path.velocity.t, path.velocity.x
        pm.send('modelV2', md)
      time.sleep(0.003)
      CS, RD = card.state_update()
      CS.canValid = True               # only a few of the car's messages are sent here
      card.state_publish(CS, RD)
      card.controls_update(CS, card.sm['carControl'])
      for m in (m for e in messaging.drain_sock(sent) for m in e.sendcan):
        if m.address in (0x366, 0x390):
          seen.append((i, m.address, bytes(m.dat)))
        elif m.address == 0x340:
          torque.append((i, int.from_bytes(m.dat[:4], "little") >> 16 & 0x7FF != 1024))
    if not turn:
      assert not seen and all(on for i, on in torque if i > 20)
      return
    false = [i for i, address, dat in seen if address == 0x366]
    assert {dat for _, address, dat in seen if address == 0x366} == {bytes.fromhex("11a60c110e0001")}
    asked = [i for i, address, dat in seen if address == 0x390 and dat[0] & 0xF != 7]
    assert asked and false[0] < asked[0] and false[-1] <= asked[-1] + 1 and asked[-1] - asked[0] < 40, (false[:3], asked)
    assert {dat[0] & 0xF for i, address, dat in seen if address == 0x390 and i > asked[-1] + 1} == {7}
    assert all(on for i, on in torque if i > asked[-1] + 20) and card.CC_prev.latActive and not CS.steerFaultPermanent
