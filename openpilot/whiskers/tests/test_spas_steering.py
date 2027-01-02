"""Angle steering that is always on, against panda's real safety code and a pretend power steering and car"""
import json
import math
from pathlib import Path
import time
from collections import defaultdict
from itertools import pairwise
from types import SimpleNamespace
from unittest import mock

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
from openpilot.whiskers import spas_steering
from openpilot.whiskers.spas_steering import LIGHT_HAND, LIGHT_TOUCH, ON, ONLY_TIGHT, RESULT, SPEED_ONE, TORQUE_BEGINS, SpasSteering, create
from openpilot.whiskers.speed_steps import SpeedSteps

SONATA = 44036
OF_PANDA = ("safety_rx_hook", "take_own_sent", "set_timer", "safety_a", "safety_b", "set_controls_allowed")
MPH = 0.44704

# until home25 it only steered tight turns by angle between 30 and 41 mph. Since home26 there are no such speeds, the logic for them is kept and tested
dynamic = mock.patch.multiple(spas_steering, ALWAYS_BELOW=30 * MPH, ALWAYS_UNTIL=33 * MPH, TAKE_BELOW=38 * MPH, GIVE_ABOVE=41 * MPH)

# since home37 it steers all the time below 24 mph only, as the power steering ends it with a fault after 5 s above that. And after a hand it comes
# back in a bend only if that is slow. The logic for more speed is still tested
faster = mock.patch.multiple(spas_steering, HOLDS_BELOW=40 * MPH, HOLDS_UNTIL=43 * MPH, BEND_BELOW=99.0, CHECKED_FROM=99.0, SLOW_BELOW=99.0, SLOW_UNTIL=99.0)


def params_of_car(name=CAR.HYUNDAI_SONATA):
  return interfaces[name].get_params(name, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)


class Eps:
  """Takes an angle only while the last speed it heard is 0 km/h, and goes on up to 6, as on 00000036.
  again: whether 3 makes it ready after a cancel, 0 never does. most: m/s above which it takes
  no angle all the same. torque: whether it takes torque after a cancel. strict: one true speed between the false ones ends the handshake ("ask"), or the
  steering after 0.3 s ("steer"). gaps: whether it goes on when it hears the real speed once, from panda's gaps"""
  def __init__(self, again=True, most=1000.0, never=False, torque=True, strict="", gaps=True):
    self.gaps = gaps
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
    elif state in (4, 5) and (self.kph > (6 if self.stat == 5 else 0) or (self.strict == "ask" and v > 0.3)):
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
    self.false_kph = 0                 # the last one
    self.gaps: list[int] = []          # when panda left its answer out while it steers by angle
    self.swing, self.hz, self.over = 0.0, 10.0, 0  # of the wheel on the torque sensor while it steers by angle
    self.motor = math.inf              # degrees per second, the most that the power steering's motor does
    self.without = 0                   # steps in which nothing steered although openpilot wanted to
    self.paused = False
    self.lamp = 0                      # CF_Mdps_WLmp
    self.stop = None                   # m to where the car will stand, in its last meters
    self.speed = v
    self.cs = SimpleNamespace(standstill=v == 0, vEgo=v, vEgoRaw=v, aEgo=0.0, brakePressed=False, gasPressed=False, steeringPressed=False, canValid=True,
                              steerFaultTemporary=False, steerFaultPermanent=False, steeringTorque=0.0, steeringAngleDeg=0.0)
    self.cc = SimpleNamespace(enabled=False, latActive=False, actuators=SimpleNamespace(curvature=0.0))
    self.vp = SimpleNamespace(stiffnessFactor=1.0, steerRatio=15.0, roll=0.0, angleOffsetDeg=0.0)
    self.panda = libsafety_py.libsafety
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, SONATA | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[45])
    self.panda.init_tests()
    self.panda.take_own_sent(libsafety_py.make_CANPacket(0, 0, bytes(8)))
    for side in (self.panda.safety_a.state, self.panda.safety_b.state):
      side.hyundai_real_speed_count = 0
    self.spas = SpasSteering(params_of_car(), lambda result: setattr(self, "saved", json.loads(json.dumps(result))), only_tight)
    self.road = None                   # curvature at so many m, for the driving model's path
    self.at = 0.0

  def engage(self, on=True):
    self.cc.enabled = self.cc.latActive = on
    return self

  def on_a_straight_road(self):
    self.road = lambda x: 0.0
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
    sensor = self.hand + self.swing * math.sin(2 * math.pi * self.hz * self.t / 1e6) * min(self.spas.since / 30, 1.0) * (self.spas.state == "steer")
    self.cs.steeringTorque = sensor
    self.over = min(max(self.over + (1 if abs(sensor) > 150 else -1), 0), 11)
    self.cs.steeringPressed = self.over > 5 if self.swing else abs(self.hand) > 150
    self.spas.see_hand(self.cs)
    self.cs.standstill, self.cs.vEgoRaw = self.cs.vEgo < 0.05, self.cs.vEgo
    self.cs.aEgo += 0.1 * ((self.cs.vEgo - self.speed) / 0.01 - self.cs.aEgo)
    self.speed = self.cs.vEgo
    raw = round(self.angle * 10) & 0xFFFF
    can.append(self.rx(0x2B0, bytes([raw & 0xFF, raw >> 8, 0, 7, 0, 0])))
    can.append(self.rx(0x367, bytes([0, 0, 0, 0, 0x85, 0, 0, 0])))
    can.append(self.rx(0x381, bytes([(self.eps.stat & 1) << 7 | self.lamp, 0x30 | self.eps.stat >> 1, 0x40, 0, 0, 0, 0, 5])))
    kph = int(self.cs.vEgo * 3.6)
    can.append(self.rx(0x366, bytes([0x11, 0xA6, 0x0C, self.t // 10000 % 4, 0x0E, kph, 1])))
    self.eps.hears_speed(kph, True)
    own = libsafety_py.make_CANPacket(0, 0, bytes(8))
    if self.panda.take_own_sent(own):                    # panda's own 0, at once
      self.false_kph = int(self.spas.trial and self.eps.stat == 5)
      assert own[0].addr == 0x366 and bytes(own[0].data[0:7]) == can[-1][1][:5] + bytes([self.false_kph]) + can[-1][1][6:]
      self.false_speeds.append(self.t)
      self.eps.hears_speed(self.false_kph, False)
      can.append((0x366, bytes(own[0].data[0:7]), 128))
    elif self.eps.stat == 5 and self.spas.trial and self.panda.safety_a.state.hyundai_ems366_answered:
      self.gaps.append(self.t)
      self.eps.hears_speed(0 if self.eps.gaps else kph, False)
    self.rx(0x251, ((round(sensor) + 1024) & 0x7FF).to_bytes(2, "little") + bytes(6))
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
    for m in self.spas.update(self.cs, self.cc, self.vp, can, taken, self.paused, model, self.stop):
      passed = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
      self.echo.append((m.address, m.dat, 128 if passed else 192))
      if m.address == 0x366:
        assert m.dat == can[-1][1][:5] + bytes([self.spas.trial]) + can[-1][1][6:] and kph > 0
        if passed:
          self.false_speeds.append(self.t)
          self.false_kph = m.dat[5]
          self.eps.hears_speed(self.false_kph, False)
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

  def grab(self, hand=200.0):
    """until the hand is noticed, a bit later than the 0.06 s of the torque sensor itself"""
    self.hand = hand
    for _ in range(9):
      self.step()
      if self.cs.steeringPressed:
        return self
    raise AssertionError("no hand")

  def happened(self):
    return [e["what"] for e in self.saved["events"]]


@faster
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
    for mph in (2, 5, 10, 20, 30, 37, 40, 42.5):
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
    for mph in (3, 8, 20, 35, 42):
      car = Car().begin(mph * MPH)
      for i in range(2000):
        car.cc.actuators.curvature = 0.2 * (1 if i // 150 % 2 else -1)
        car.cs.vEgo = max(car.cs.vEgo + 0.01 * (1 if i // 400 % 2 else -1), 0.5)
        car.step()
      assert not car.refused, (mph, car.refused[:3])

  def test_the_wheels_own_swing_is_no_hand(self):
    for swing, hz in ((446, 10), (446, 9), (446, 11.5), (300, 8), (300, 13)):
      car = Car()
      car.swing, car.hz = swing, hz
      car.begin(6.0)
      by_sensor = 0
      for i in range(1000):
        car.cc.actuators.curvature = 0.02 * math.sin(i / 150)
        car.step()
        by_sensor += car.over > 5
        assert not car.cs.steeringPressed, (swing, hz, i)
      assert car.spas.state == "steer" and car.happened() == ["ask", "steers"] and not car.refused, (swing, hz, car.happened())
      assert hz != 9 or by_sensor                          # as it was on the car

  def test_a_hand_is_found_in_the_swing(self):
    for side in (-1, 1):
      for start in range(10):
        for hand in (200, 400):
          car = Car()
          car.swing = 300
          car.begin(6.0).run(1 + start / 100)
          car.hand = side * hand
          steps = 0
          while not car.cs.steeringPressed:
            car.step()
            steps += 1
            assert steps <= 12, (side, start, hand)
          assert car.cs.steeringTorque * side > 0          # a nudge to the right side
          assert car.spas.state == "cancel"
          car.run(1)
          assert car.spas.state == "off" and car.torque > 50
          car.hand = 0
          car.run(3)
          assert car.spas.state == "steer" and not car.refused

  def test_the_sensor_itself_for_the_torque_limits(self):
    car = Car()
    car.swing = 400
    car.begin(6.0).run(1.03)
    assert abs(car.spas.sensor) > 100 and abs(car.cs.steeringTorque) < 50
    car.spas.give_back(car.cs)
    assert car.cs.steeringTorque == car.spas.sensor
    car = Car(v=6.0)                                       # nothing is changed while it doesn't steer
    car.hand, car.cs.steeringTorque = 120.0, 0.0
    car.run(1)
    car.hand = -90.0
    car.step()
    assert car.cs.steeringTorque == -90.0

  def test_hand_torque_then_angle_again_and_again(self):
    car = Car(v=3.0).engage().run(1.5)
    for n in range(1, 13):
      assert car.grab().spas.state == "cancel"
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
      assert car.spas.state == "steer" and car.spas.drops == 0

  def test_starts_with_the_gas_as_without(self):
    for mph in (2, 5, 8, 15, 30, 37, 39.8):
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
        assert abs(car.angle - before) <= 2 * 0.01 * (20 + 200 * 0.01 * (i + 2)) + 0.01, (i, before, car.angle)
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
        if change == "hand" and begun:
          car.grab()
        n = len(car.sent) - (change == "hand" and begun)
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
      assert 1 <= car.happened().count("ask") <= 10 and "steers" not in car.happened() and car.spas.state == "off", (mph, car.happened())
      assert car.torque > 200 and car.without <= 40 * car.happened().count("ask") and not car.spas.take_over, (mph, car.without)

  def test_panda_keeps_refusing(self):
    car = Car(v=3.0)
    car.panda = SimpleNamespace(**{k: getattr(car.panda, k) for k in OF_PANDA},
                                safety_tx_hook=lambda m: (m[0].data[0] & 0xF) in (0, 1, 2, 7))
    car.engage().run(60)
    assert car.happened().count("ask") == 3 and car.torque > 3000

  def test_asked_at_any_speed(self):
    for mph in (2, 5, 8, 15, 30, 37, 39.8):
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
        car.grab()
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
    for strict, what, most in (("ask", "refusedAfter4", spas_steering.MAX_NO), ("steer", "epsLeft", spas_steering.MAX_IN_A_ROW)):
      for mph in (15, 37):
        car = Car(Eps(strict=strict), v=mph * MPH).engage().on_a_straight_road().run(700)
        assert car.happened().count("ask") == most and car.happened().count(what) == most, (strict, mph, car.happened())
        assert car.spas.state == "off" and car.spas.status == ("offRefused" if strict == "ask" else "offDropouts")
        assert car.torque > 30000 and not car.refused and not car.spas.take_over
        assert car.without <= 35 * most and car.t - car.false_speeds[-1] > 300e6, car.without
      car = Car(Eps(strict=strict), v=30 * MPH).engage().on_a_straight_road()
      for i in range(60000):                              # ten minutes between 15 and 80 mph
        car.cs.vEgo = (47.5 + 32.5 * math.sin(i / 3000)) * MPH
        car.step()
      assert car.happened().count("ask") <= most and car.without <= 35 * most and car.torque > 10000

  def test_panda_refuses_the_false_speed(self):
    car = Car(v=15.0)
    car.panda = SimpleNamespace(**{k: getattr(car.panda, k) for k in OF_PANDA},
                                safety_tx_hook=lambda m: m[0].addr != 0x366 and libsafety_py.libsafety.safety_tx_hook(m))
    car.engage().on_a_straight_road().run(600)
    assert car.happened().count("ask") == 10 and car.spas.status == "offRefused" and car.torque > 20000
    assert car.saved["counts"]["falseSpeedsBlocked"] > 0 and not car.false_speeds

  def test_not_above_its_speed(self):
    for mph in (40.5, 43, 45, 60, 80):
      car = Car(v=mph * MPH).engage().run(60)
      assert not car.sent and not car.false_speeds and car.torque == 6000, mph

  def test_handed_over_once_on_a_straight_road(self):
    car = Car(v=30 * MPH).engage().run(2)
    assert car.spas.state == "steer"
    for mph, state in ((42.5, "steer"), (41, "steer"), (42.9, "steer"), (43.5, "off"), (42, "off"), (40.5, "off"), (43.5, "off"), (40.2, "off"),
                       (39.5, "steer"), (42.8, "steer")):
      while abs(car.cs.vEgo - mph * MPH) > 0.02:
        car.cs.vEgo += math.copysign(0.01, mph * MPH - car.cs.vEgo)
        car.step()
      car.run(12)
      assert car.spas.state == state and not car.spas.dropped, (mph, car.happened())
    assert car.happened() == ["ask", "steers", "handedOver", "ask", "steers"] and not car.refused and car.spas.drops == 0
    # around one limit for ten minutes: nothing changes
    for middle, state in ((43, "off"), (40, "steer")):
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
    car = Car(v=42 * MPH).engage().run(3)                 # torque, slower than 40 in the bend
    self.bend(car, 1.5, 8, -0.3)
    assert car.cs.vEgo < 38 * MPH and not car.sent
    self.bend(car, 0.0, 2)
    assert car.spas.state == "steer"
    self.bend(car, 1.5, 2)
    self.bend(car, 1.5, 8, 0.42)                          # angle, faster than 43 in the bend
    assert 43.5 * MPH < car.cs.vEgo < 45 * MPH and car.spas.state == "steer"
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
      car.run(120)
      assert "refusedAfter3" in car.happened() and car.happened().count("ask") == 11 and car.spas.status == "offRefused", v
      assert car.torque > 1000 and not car.spas.take_over, v

  def test_takes_no_angle_at_all(self):
    car = Car(Eps(never=True), v=2.0).engage().run(120)
    assert car.happened().count("ask") == 10 and car.torque > 3000 and not car.spas.take_over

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

  def stopping(self, curvature, known=True, after=0.0, v=3.2):
    """From 5 m before a stop on at v: the path's curvature there, by m left. Returns the car, standing, and the wheel's angles on the way"""
    car = Car().begin(v)
    car.cc.actuators.curvature = after
    car.run(2)
    left, angles = 5.0, []
    while car.cs.vEgo > 0.05:
      car.cs.vEgo = max(math.sqrt(2 * v ** 2 / 10 * max(left, 0.0)), 0.04)
      left -= car.cs.vEgo * 0.01
      car.cc.latActive = car.cs.vEgo > 0.3  # as controlsd
      car.cc.actuators.curvature = curvature(left)
      car.stop = left if known else None
      car.step()
      angles.append(car.angle)
    return car, angles

  def test_the_wheel_is_held_in_the_last_meters_of_a_stop(self):
    """0000004a, 5:24: the path went to 0.016 1/m to the left and back, and the wheel with it, from 3 to 42 degrees"""
    for most in (0.016, -0.016):
      def drifts(left, most=most):
        return most * max(0.0, min(1.0, (4.5 - left) / 1.5))
      car, angles = self.stopping(drifts)
      assert max(angles) - min(angles) < 1.5, (min(angles), max(angles))
      assert car.spas.state == "steer" and car.happened().count("holds") == 1 and not car.refused and not car.spas.dropped and not car.spas.cannot_follow
      car, angles = self.stopping(drifts, known=False)
      assert max(angles) - min(angles) > 30  # with a turn known, and until home28

  def test_held_while_it_still_begins_softly(self):
    """0000004c, 404.4 s: the wheel was at 215 degrees and the path at 137 when angle steering began, 5 m before a stop. It went out to 255"""
    for side in (-1, 1):
      car = Car(v=2.2)
      car.angle = side * 215.0
      car.cc.actuators.curvature = -math.tan(math.radians(side * 137.0 / 15.26)) / 2.84
      car.engage().run(0.15)
      left, farthest = 5.0, 0.0
      for _ in range(150):
        car.stop = left = left - car.cs.vEgo * 0.01
        car.step()
        farthest = max(farthest, side * car.angle, side * car.spas.command)
      assert "holds" in car.happened() and farthest < 217 and car.spas.state == "steer" and not car.refused, (farthest, car.happened())

  def test_held_as_it_was_in_a_bend(self):
    car, angles = self.stopping(lambda left: 0.01 if left > 4 else 0.0, after=0.01)
    assert abs(angles[0]) > 20 and max(angles) - min(angles) < 3 and car.spas.state == "steer"

  def test_not_held_where_the_bend_goes_on_to_the_line(self):
    """or the car would stand half a meter beside it"""
    car, angles = self.stopping(lambda left: 0.06 if left < 4.8 else 0.0)
    assert min(angles) < -90 and car.spas.let_go and car.spas.held is None and not car.refused

  def test_the_path_counts_again_softly_when_there_is_no_stop_any_more(self):
    """The light turns green 2 m before the line"""
    car = Car().begin(3.0)
    car.run(2)
    car.stop, car.cc.actuators.curvature = 4.0, -0.016
    car.run(0.5)
    assert abs(car.angle) < 1.5
    car.stop, before, fastest = None, car.angle, 0.0
    for _ in range(200):
      car.step()
      fastest, before = max(fastest, abs(car.angle - before)), car.angle
    assert car.angle > 30 and fastest < 2.5 and car.spas.held is None and car.spas.state == "steer" and not car.refused

  def test_hand_and_brake_end_it_there_too(self):
    for change in ("hand", "brake"):
      car = Car().begin(3.0)
      car.run(2)
      car.stop = 3.0
      car.run(0.2)
      assert car.spas.held is not None
      if change == "hand":
        car.grab()
      else:
        car.cs.brakePressed, car.cc.enabled, car.cc.latActive = True, False, False
      car.step()
      assert car.spas.state == "cancel" and car.sent[-1][1] == 7, change

  def test_away_from_the_stop_as_before(self):
    """It held the wheel until the car stood, then the driver pulls away into a turn"""
    ways = []
    for known in (True, False):
      car, _ = self.stopping(lambda left: 0.0, known)
      car.cs.vEgo = 0.0
      car.run(2)
      car.stop, start = None, car.angle
      car.cc.actuators.curvature = 0.05
      for i in range(250):
        car.cs.vEgo = min(i * 0.012, 2.2)
        car.cc.latActive = car.cs.vEgo > 0.3
        car.step()
      ways.append(car.angle)
      assert car.spas.state == "steer" and car.angle < start - 60
    assert abs(ways[0] - ways[1]) < 1, ways

  def test_a_refused_handshake_is_short(self):
    for eps in (Eps(never=True), Eps(most=2.0)):
      car = Car(eps, v=3.4).engage().run(0.9)
      without = 0
      for _ in range(200):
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
        car.spas.off_why = "dropouts"
      else:
        car.cs.canValid = False
      car.run(0.1)
      assert car.spas.state == "cancel" and car.spas.dropped == (change in ("path", "speed", "invalid")), change

  def test_a_straight_road_is_no_reason_to_tell(self):
    """Recorded drives with five pretend power steerings: 34 of 35 warnings came with the wheel near the middle"""
    for v in (3.0, 9.0, 17.0):
      for curvature, told in ((0.0, False), (0.7 / v ** 2, True)):
        for eps_leaves in (True, False):
          car = Car().begin(v)
          car.cc.actuators.curvature = curvature
          car.run(1.5)
          assert car.spas.state == "steer" and not car.spas.dropped
          if eps_leaves:
            car.eps.stat = 1
          else:
            car.spas.off_why = "dropouts"
          car.run(0.1)
          assert car.spas.state == "cancel" and car.spas.dropped == told, (v, curvature, eps_leaves)
          car.run(0.2)
          before = car.torque
          if eps_leaves:
            assert before > 10             # torque steers on, whether told or not, until it is asked again
          else:
            car.run(1)
            assert car.torque - before > 90

  def test_a_wheel_that_is_turned_far_is_told_of_at_walking_pace(self):
    car = Car().begin(2.5)
    car.cc.actuators.curvature = 0.05      # 20 m, 0.3 m/s^2
    car.run(3)
    assert car.spas.state == "steer" and abs(car.angle) > 30
    car.eps.stat = 1
    car.run(0.1)
    assert car.spas.dropped

  def test_starts_only_where_it_is_straight(self):
    car = Car(v=4.0)                                       # at walking pace the wheel near the middle is enough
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


@faster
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

  @dynamic
  def test_usual_steering_most_of_the_time(self):
    for mph, k in ((34, 1 / 260), (37, 1 / 310)):  # 0.9 m/s^2 sideways
      car, seen = self.drive(mph * MPH, bends((100, 160, k), (200, 260, -k)), 60)
      assert not seen and not car.sent and not car.false_speeds and car.torque == 6000, (mph, seen)

  @dynamic
  def test_steers_before_the_tight_bend_and_hands_back_after_it(self):
    for mph, k in ((34, 1 / 85), (36, 1 / 95)):
      for sign in (-1, 1):
        v = mph * MPH
        car, seen = self.drive(v, bends((150, 200, sign * k)), 260 / v + 6)
        assert [what for _, what in seen] == ["ask", "steers", "turnOver"], (mph, seen)
        assert 150 - 4.5 * v < seen[0][0] and seen[1][0] < 150 - v and 200 < seen[2][0] < 200 + 4 * v, (mph, seen)
        assert car.spas.state == "off" and car.torque > 100 and not car.refused and not car.spas.dropped, mph

  def test_always_below_40_mph(self):
    for mph in (3, 10, 20, 29, 31, 35, 39.5):
      car, seen = self.drive(mph * MPH, bends(), 60)
      assert [what for _, what in seen] == ["ask", "steers"] and car.spas.state == "steer" and not car.refused, (mph, seen)
      car, seen = self.drive(mph * MPH, bends((150, 200, 2.0 / (mph * MPH) ** 2)) if mph > 15 else bends((60, 90, 0.05)), 40)
      assert [what for _, what in seen] == ["ask", "steers"] and car.spas.state == "steer" and not car.refused, (mph, seen)

  @dynamic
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

  @dynamic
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

  @dynamic
  def test_an_s_bend_is_one(self):
    _, seen = self.drive(35 * MPH, bends((150, 200, 1 / 90), (215, 265, -1 / 90), (285, 330, 1 / 90)), 30)
    assert [what for _, what in seen] == ["ask", "steers", "turnOver"], seen

  @dynamic
  def test_every_turn_again(self):
    car, seen = self.drive(35 * MPH, bends(*((a, a + 40, (-1) ** (a // 200) / 90) for a in range(200, 2000, 200))), 130)
    assert [what for _, what in seen] == ["ask", "steers", "turnOver"] * 9 and not car.refused, seen

  @dynamic
  def test_a_bend_that_came_without_notice_stays_with_torque(self):
    car = Car(v=35 * MPH, only_tight=True)
    car.engage().run(3)
    car.road = lambda x: 1 / 90
    car.run(10)
    assert not car.sent and car.torque == 1300

  @dynamic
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
      n, false = len(car.sent), len(car.false_speeds)
      if change == "hand":
        car.grab()
        n, false = len(car.sent) - (car.sent[-1][1] == 7), len(car.false_speeds)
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
          car.grab().step()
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
        assert car.spas.refused == car.spas.drops == car.spas.faults == 0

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
      assert abs(car.angle) < 450.5 and abs(car.angle - before) < 4.5
    assert car.spas.state == "steer" and not car.refused and abs(car.angle) < 3.0, car.happened()
    return car, more, told

  def test_a_corner_that_is_too_tight(self):
    """It takes 390 degrees. Out of it the car must not go on turning to the inside (home24 did), and with a slow motor the driver is told"""
    for side in (-1, 1):
      for motor in (math.inf, 125.0):
        _, more, told = self.corner(3.5, 6.5, 6.0, side, motor=motor)
        assert more < (5.0 if motor > 125 else 12.0) and not told[-1] and any(told) >= (motor == 125.0), (motor, more)

  def test_the_wheel_is_back_in_time(self):
    for side in (-1, 1):
      for motor, most in ((180.0, 0.6), (100.0, 0.1)):     # a slow one begins earlier, and is never too late
        blind, see = (self.corner(6.0, 14.0, 10.0, side, see=s, motor=motor)[1] for s in (False, True))
        assert blind > 2.0 and see < most * blind, (motor, blind, see)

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
      assert abs(spas.back_in_time(-side * 180.0, 120.0)) < 120.0 and abs(spas.back_in_time(-side * 5.0, 120.0)) <= 5.0
      assert spas.back_in_time(side * 30.0, 120.0) == side * 30.0                  # the other way than the model: as asked
      spas.ahead_age = 1000
      assert spas.back_in_time(-side * 180.0, 120.0) == -side * 180.0
    spas.see_path(plan(lambda x: math.nan, 0.0, 5.0))
    assert spas.back_in_time(180.0, 120.0) == 180.0
    spas.see_path(plan(lambda x: 0.07, 0.0, 0.5))
    assert spas.back_in_time(180.0, 120.0) == 180.0

  def test_taken_over_with_the_wheel_turned_far(self):
    """From a stop, into the turn that the driver has already turned the wheel for, or out of one"""
    for side in (-1, 1):
      for wheel, curvature in ((249.0, 0.1), (420.0, 0.17), (300.0, 0.0), (150.0, 0.15), (-200.0, 0.1)):
        car = Car(v=0.0)
        car.road = lambda x, k=-side * curvature: k
        car.angle = side * wheel
        car.engage()
        before = car.angle
        for i in range(600):
          car.cs.vEgo = min(2.0, i * 0.01)
          car.cc.latActive = car.cs.vEgo > 0.3
          car.step()
          assert abs(car.angle - before) < 4.2, (wheel, i)
          before = car.angle
        want = math.degrees(car.spas.VM.get_steer_from_curvature(side * curvature, 2.0, 0.0))
        assert [w for w in car.happened() if w != "offPath"] == ["ask", "steers"] and abs(car.angle - want) < 2.0 and not car.refused, (wheel, car.happened())

  def test_not_taken_over_with_the_wheel_turned_far_at_speed(self):
    for mph, wheel in ((6, 200.0), (10, 200.0), (13, 300.0), (16, 210.0)):  # the handshake would leave the car to itself in a bend
      car = Car(v=mph * MPH)
      car.road = lambda x: 0.0
      car.angle = wheel
      car.engage().run(2)
      assert car.spas.state == "off" and not car.sent, mph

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
    car.run(1.9)
    assert car.spas.state == "off" and car.torque > 200   # torque brings it back first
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

  @dynamic
  def test_no_model_no_angle(self):
    car, _ = self.drive(35 * MPH, bends((190, 240, 1 / 90)), 13.0)
    assert car.spas.state == "steer"
    car.road, car.cc.actuators.curvature = None, 0.0     # its messages stop
    car.run(5)
    assert car.spas.state == "off" and car.happened()[-1] == "turnOver" and car.torque > 100

  @dynamic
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

  @dynamic
  def test_never_ready_again_after_a_turn(self):
    # the power steering stays at 7: the first turn by angle, torque for the others, and it isn't asked forever
    car, seen = self.drive(35 * MPH, bends(*((a, a + 40, 1 / 90) for a in range(200, 4000, 200))), 256, Eps(again=False))
    assert seen[1][1] == "steers" and [w for _, w in seen].count("refusedAfter3") <= 10 and car.torque > 500 and not car.spas.take_over
    assert car.without <= 350, car.without             # 0.35 s for each time


class TestReturns(OpenpilotTestCase):
  """After the power steering has let go by itself: when it is asked again, when not any more, and that it is said"""
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def drive(self, v=10.0, **more):
    car = Car(v=v)
    for name, value in more.items():
      setattr(car.spas, name, value)
    car.engage().on_a_straight_road().run(1.5)
    assert car.spas.state == "steer" and car.spas.status == "ready"
    return car

  def drop(self, car, fault=0.0, lamp=2):
    """It lets go by itself, perhaps with a fault of so many s"""
    car.eps.stat = 7
    car.lamp = lamp if fault else 0
    car.cs.steerFaultTemporary = fault > 0
    car.run(fault or 0.01)
    car.lamp, car.cs.steerFaultTemporary = 0, False
    return car.run(0.2)

  def until_it_steers(self, car, most):
    for i in range(round(most * 100)):
      if car.spas.state == "steer":
        return i / 100
      car.step()
    return None

  def test_comes_back_at_once_when_it_had_steered(self):
    car = self.drive()
    for n in range(1, 31):                                # however often in a drive
      self.drop(car)
      assert car.spas.status == "waits" and car.spas.why == "retries" and car.spas.drops == n and car.spas.in_a_row == 1
      took = self.until_it_steers(car, 3)
      assert took is not None and took < 0.6, (n, took)   # after 0.5 s in all, and the handshake
      assert car.spas.status == "ready" and car.spas.why == "none" and car.spas.again_in_seconds == 0
      car.run(4.8)                                        # as long as it often took on the road
    assert not car.refused and not car.spas.off_why and car.without < 30 * 30

  def test_later_each_time_if_it_never_holds_and_then_not_at_all(self):
    car = self.drive()
    car.spas.in_a_row = 0
    waits = spas_steering.AGAIN_AFTER
    for n, after in enumerate([*waits, *[waits[-1]] * (spas_steering.MAX_IN_A_ROW - 1 - len(waits))], 1):
      self.drop(car)
      assert car.spas.in_a_row == n and car.spas.again_in_seconds <= after + 1
      took = self.until_it_steers(car, after + 2)
      assert took is not None and after - 0.4 < took < after + 0.6, (n, took)
    self.drop(car)
    asked = car.happened().count("ask")
    assert car.spas.status == "offDropouts" and car.saved["offWhy"] == "dropouts" and car.saved["maxMph"] == 0
    for v in (10.0, 2.0, 0.0, 2.0, 10.0):
      car.cs.vEgo = v
      car.run(100)
    assert car.happened().count("ask") == asked and car.torque > 50000 and not car.spas.take_over and not car.refused

  def test_without_the_setting_the_second_one_is_the_last(self):
    car = self.drive(returns=False)
    self.drop(car)
    assert self.until_it_steers(car, 3) is not None
    car.run(30)
    assert self.drop(car).spas.status == "offDropouts"
    Params().put(spas_steering.RETURNS, False, block=True)
    assert not create(params_of_car(), Params()).returns
    Params().remove(spas_steering.RETURNS)
    assert create(params_of_car(), Params()).returns

  def test_short_faults(self):
    """As on 0000004a at 196.80 and 0000004c at 162.72: lamp and fault for 0.07 s. The third one ends it"""
    for fault, lamp in ((0.05, 2), (0.07, 2), (0.07, 0)):
      car = self.drive()
      for n in (1, 2):
        self.drop(car, fault, lamp)
        assert car.spas.faults == n and car.spas.drops == 0 and car.spas.status == "waits" and car.spas.again_in_seconds in (10, 9), (fault, lamp)
        assert car.happened()[-2:] == ["epsFault", "triesAgain"], car.happened()
        asked = car.happened().count("ask")
        car.cs.vEgo = 2.0                                 # not at walking pace either
        car.run(5)
        assert car.spas.state == "off" and car.happened().count("ask") == asked
        car.cs.vEgo = 10.0
        assert self.until_it_steers(car, 6) is not None
      self.drop(car, fault, lamp)
      assert car.spas.status == "offFault" and car.saved["offWhy"] == "fault"
      asked = car.happened().count("ask")
      car.run(300)
      assert car.happened().count("ask") == asked

  def test_a_fault_that_comes_after_it_has_let_go(self):
    car = self.drive()
    car.eps.stat = 7
    car.run(0.03)
    car.cs.steerFaultTemporary = True
    car.run(0.04)
    car.cs.steerFaultTemporary = False
    car.run(0.2)
    assert car.spas.faults == 1 and car.spas.drops == 0

  def test_a_fault_that_stays(self):
    for by_angle in (True, False):                        # also while torque steers
      for what in ("lamp", "temporary", "permanent"):
        car = self.drive()
        if not by_angle:
          car.cs.vEgo = 50 * MPH
          car.run(2)
        assert (car.spas.state == "steer") == by_angle
        if what == "lamp":
          car.lamp = 2
        elif what == "temporary":
          car.cs.steerFaultTemporary = True
        else:
          car.cs.steerFaultPermanent = True
        car.run(0.9)
        assert not car.spas.off_why
        car.run(0.2)
        assert car.spas.status == "offFault", (by_angle, what)
        car.lamp, car.cs.steerFaultTemporary, car.cs.steerFaultPermanent, car.cs.vEgo = 0, False, False, 10.0
        car.run(200)
        assert car.happened().count("ask") == 1

  def test_a_power_steering_that_says_nothing(self):
    car = self.drive()
    rx = car.rx
    car.rx = lambda address, data: rx(address, data) if address != 0x381 else (0x7FF, data, 0)
    car.run(2)
    assert car.spas.status == "offFault"

  def test_standing_with_the_lamp_on_is_no_fault(self):
    """The engine is switched off and on at a light"""
    car = self.drive(v=3.0)
    car.cs.vEgo = 0.0
    car.lamp, car.cs.steerFaultTemporary = 2, True
    car.eps.stat = 7
    car.run(20)
    car.lamp, car.cs.steerFaultTemporary = 0, False
    car.run(1)
    assert car.spas.status == "ready" and car.spas.faults == car.spas.drops == car.spas.refused == 0
    car.cs.vEgo = 3.0
    assert self.until_it_steers(car, 8) is not None

  def test_a_hand_is_no_dropout(self):
    """0000004d, 146 s and 162 s: the power steering let go a moment before the hand was noticed"""
    car = self.drive()
    for _ in range(8):
      car.hand = 400.0
      car.eps.stat = 7
      car.run(0.5)
      assert car.spas.drops == car.spas.faults == 0 and car.spas.status == "ready" and "byHand" in car.happened(), car.happened()
      car.hand = 0.0
      took = self.until_it_steers(car, 3)
      assert took is not None and took < 1.5              # 0.4 s, and the handshake
      car.run(1)

  def test_before_a_bend(self):
    """Right before a bend it isn't asked again, and 13 m before it only if it has held until now"""
    for at, radius, in_a_row, asks in ((2, 90, 1, False), (22, 90, 1, True), (13, 90, 3, False), (2, 40, 1, False), (22, 40, 1, True), (13, 40, 3, False)):
      car = Car(v=10.5)
      car.spas.returning, car.spas.in_a_row, car.spas.again_works, car.spas.hands_off = True, in_a_row, True, 1000
      car.road = bends((at, 120, 1 / radius))
      car.engage()
      for _ in range(50):
        car.step()
        assert asks or not car.spas.by_angle, (at, radius)  # "Steer This Turn" counts on it
      assert (car.spas.state == "steer") == asks, (at, radius, in_a_row, car.spas.state, car.spas.load)
      assert asks or car.spas.why == "bend"
      if not asks:
        car.run(12)                                       # after it
        assert car.spas.state == "steer"

  def test_lets_go_in_a_bend(self):
    """Nothing steers while it is asked, and the wheel springs back. So torque finishes the bend, and it comes back right after it"""
    for v, radius in ((7.0, 21), (7.0, 50), (10.4, 50), (10.4, 90)):
      car = self.drive(v=v)
      car.spas.again_works = True
      car.road = bends((car.at + 30, car.at + 30 + 9 * v, 1 / radius))
      car.run(30 / v + 2)
      assert car.spas.state == "steer" and abs(car.angle) > 10
      self.drop(car)
      assert self.until_it_steers(car, 4) is None and car.spas.why == "bend" and car.torque > 350, (v, radius)
      car.angle = 0.0                                     # torque doesn't turn the wheel here
      assert self.until_it_steers(car, 5) is not None and not car.refused

  def test_after_a_hand_in_a_bend(self):
    """Again at once where it is slow. Faster than that torque finishes the bend, or the hand does"""
    for v, radius, again in ((16 * MPH, 21, True), (23 * MPH, 43, False)):
      car = self.drive(v=v)
      car.spas.again_works = True
      car.road = bends((car.at + 30, car.at + 30 + 12 * v, 1 / radius))
      car.run(30 / v + 2)
      assert car.spas.state == "steer" and abs(car.angle) > 20
      car.grab()
      car.run(0.5)
      car.hand = 0.0
      car.run(2)
      assert (car.spas.state == "steer") == again and not car.refused and (again or car.torque > 200), v

  def test_the_speed_on_the_driving_screen(self):
    """It is written there once more. The screen's code can't be imported without a display"""
    plate = Path(spas_steering.__file__).parents[1] / "selfdrive/ui/whiskers/overlays/angle_steering.py"
    assert f"HOLDS_MPH = {round(spas_steering.HOLDS_BELOW / MPH)} " in plate.read_text()

  def test_an_old_hand_is_forgotten(self):
    """0000004f, 398 s: 38 s after a hand it was asked in the middle of another bend at 30 mph. panda refused, and nothing steered for 0.3 s"""
    for v in (23.0, 15.0):
      car = self.drive()
      car.spas.again_works = True
      car.grab()
      car.cs.vEgo, car.hand = 40 * MPH, 0.0               # too fast to go on
      car.run(38)
      asked = car.happened().count("ask")
      assert car.spas.state == "off" and not car.spas.resume
      radius = (v * MPH) ** 2 / 2.2
      car.road = bends((car.at + 20, car.at + 400, 1 / radius))
      car.run(4)
      car.cs.vEgo = v * MPH
      car.run(5)
      assert car.spas.load > 0.6 and car.happened().count("ask") == asked and car.torque > 500, v

  def test_a_turn_out_of_a_stop_does_not_wait(self):
    car = self.drive(v=10.0, in_a_row=6)                  # 15 s now
    car.spas.steers_for = 0
    self.drop(car)
    car.cs.vEgo = 0.0
    car.cc.latActive = False
    car.run(6)
    assert car.spas.status == "waits" and car.spas.again_in
    car.cs.vEgo, car.cc.latActive = 2.0, True
    assert self.until_it_steers(car, 1) is not None
    car.cs.vEgo = 6.0                                     # and it isn't taken away in the middle of it
    car.run(5)
    assert car.spas.state == "steer" and car.spas.again_in == 0 and car.happened().count("ask") == 2

  def test_refusals_count_as_well(self):
    for v in (10.0, 2.5):                                 # two at walking pace on 0000004f. A third one ended it for the drive until home34
      car = self.drive(v=v)
      self.drop(car)
      car.eps.again = False
      car.run(200)
      assert car.happened().count("refusedAfter3") == spas_steering.MAX_NO and car.spas.status == "offRefused", car.happened()
      assert car.without <= (spas_steering.MAX_NO + 1) * 35

  def test_why_it_does_not_steer_by_angle(self):
    car = Car(v=10.0).on_a_straight_road()
    seen = []
    def see(seconds):
      seen.clear()
      for _ in range(round(seconds * 100)):
        car.step()
        seen.extend([car.spas.why] if seen[-1:] != [car.spas.why] else [])
      return list(seen)
    assert see(1) == ["none"]                             # openpilot is off
    car.engage()
    assert see(2)[-1] == "none" and car.spas.state == "steer"
    car.grab()
    assert see(1) == ["hand"]
    car.hand = 0.0
    assert see(1.5) in (["hand", "none"], ["hand", "bend", "none"]), seen
    self.drop(car)
    assert see(1)[0] == "retries" and car.spas.why == "none"
    self.drop(car, 0.05)
    assert see(5) == ["retries"] and car.spas.again_in_seconds == 5
    car.engage(False)
    assert see(0.5) == ["none"]
    car.engage()
    car.road = lambda x: 1 / 80
    assert see(6)[-1] == "bend"
    car.road = lambda x: 0.0
    assert see(2)[-1] == "none" and car.spas.state == "steer"
    car.cs.vEgo = 15.0                                    # only some bends are by angle here, and the driving screen needn't say it
    assert see(3)[-1] == "none" and car.spas.state == "off"
    car.cs.vEgo = 17.0
    assert see(3)[-1] == "speed"
    without = car.saved["without"]
    assert without["hand"] > 0.5 and without["retries"] > 5 and without["bend"] > 0.5

  def test_an_error_is_said(self):
    car = self.drive()
    with mock.patch.object(car.spas, "steer", side_effect=ValueError):
      car.step()
    assert car.spas.status == "offError"

  def replayed(self, drops, seconds):
    """drops: (s, mph, s of fault) of a recorded drive. It lets go then, if it steers. Returns the car and the share of the drive by angle after the first"""
    car, by_angle, first = Car(v=23 * MPH).engage().on_a_straight_road(), 0, drops[0][0]
    left = list(drops)
    while car.t < seconds * 1e6:
      if left and car.t >= left[0][0] * 1e6:
        fault = left.pop(0)[2]
        if car.spas.state == "steer":
          self.drop(car, fault)
      car.step()
      by_angle += car.spas.state == "steer" and car.t > first * 1e6
    return car, by_angle / 100 / (seconds - first)

  def test_the_recorded_drives(self):
    """When the power steering let go by itself on 0000004a, 0000004c and 0000004f. On the last one it waited for 20 to 120 s each time"""
    for drops, seconds, share in ((((196.8, 29, 0.05), (296.5, 29, 0), (315.0, 22, 0), (321.4, 8, 0)), 715, 0.96),
                                  (((53.4, 15, 0), (162.7, 40, 0.07), (185.5, 34, 0.07), (200.0, 7, 0)), 720, 0.96),
                                  (((82.5, 17, 0), (110.4, 35, 0), (208.4, 43, 0.08), (404.8, 31, 0), (471.0, 30, 0), (781.4, 30, 0)), 960, 0.96)):
      car, by_angle = self.replayed(drops, seconds)
      assert by_angle > share and car.spas.status == "ready" and not car.refused and car.without < 200, (by_angle, car.happened())


class CheckedCar(Car):
  """Its power steering is like the real one: 5.01 s after the first 0, or after the dash has shown 25.5 mph if that is later, it lets go with a lamp and a
  fault for 0.06 s. 1.2 s without a 0 begin that anew. clock: ms from the real speed to its own message. From 4 to 5.3 ms it lets go after 0.1 s"""
  def __init__(self, eps=None, v=0.0, clock=None):
    super().__init__(eps, v=v, only_tight=True)
    self.gaps_help = False             # whether one real speed begins the check anew
    self.clock, self.checks, self.since, self.faults, self.fault, self.by_angle = clock, 0, 1000, 0, 0, 0
    self.longest = self.five = 0
    self.only_zero = False             # whether the check looks for exactly 0 km/h, and 1 begins it anew

  def step(self):
    if self.spas.clock is not None:
      self.spas.clock.phase = self.clock
    super().step()
    self.since = 0 if self.false_speeds and self.false_speeds[-1] == self.t else self.since + 1
    if self.since > 120 or (self.only_zero and self.false_kph) or (self.gaps_help and self.gaps and self.gaps[-1] == self.t):
      self.checks = 0
    elif self.cs.vEgo > 25.5 * MPH:
      self.checks += 1
    self.five = self.five + 1 if self.eps.stat == 5 else 0
    if self.torque:                                       # follows the road, too
      path = math.degrees(self.spas.VM.get_steer_from_curvature(-self.cc.actuators.curvature, max(self.cs.vEgo, 1.0), 0.0))
      self.angle += max(-1.0, min(1.0, 0.1 * (path - self.angle)))
    self.longest = max(self.longest, self.five)
    self.by_angle += self.eps.stat == 5
    if self.eps.stat == 5 and self.checks >= 501:
      self.eps.stat, self.fault, self.checks = 7, 6, 0
      self.faults += 1
    if self.eps.stat == 5 and self.clock is not None and 4.0 <= self.clock <= 5.3 and self.five > 10:
      self.eps.stat = 7
    self.lamp, self.cs.steerFaultTemporary = 2 * (self.fault > 0), self.fault > 0
    self.fault = max(0, self.fault - 1)


class TestFiveSeconds(OpenpilotTestCase):
  """Above 25.5 mph the power steering ends angle steering with a fault after 5.01 s: all seven on the road"""
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_the_pretend_one_is_like_the_real_one(self):
    """What home36 did on 00000051: 3 faults, and off for the drive"""
    with mock.patch.multiple(spas_steering, HOLDS_BELOW=30 * MPH, HOLDS_UNTIL=31 * MPH, CHECKED_FROM=99.0, SLOW_BELOW=99.0, SLOW_UNTIL=99.0):
      car = CheckedCar(v=29 * MPH).on_a_straight_road().engage().run(60)
      assert car.faults == 3 and car.spas.status == "offFault" and 470 < car.longest < 500

  def test_all_the_time_below_and_not_above(self):
    for mph, always in ((5, True), (15, True), (23, True), (25, True), (25.4, False), (26, False), (30, False), (35, False)):
      car = CheckedCar(v=mph * MPH)
      car.road = bends((200, 400, min(0.02, 1.2 / (mph * MPH) ** 2)))
      car.engage().run(60)
      assert car.faults == 0 and not car.refused and car.spas.why == "none" and car.by_angle == (car.by_angle if always else 0), mph
      assert not always or car.by_angle > 5850, mph

  def test_up_and_down_in_speed(self):
    car = CheckedCar(v=15 * MPH).on_a_straight_road().engage().run(2)
    told = 0
    for target in (35, 22, 27, 22, 25.6, 24.2, 25.6, 33, 20):
      while abs(car.cs.vEgo - target * MPH) > 0.011:
        car.cs.vEgo += math.copysign(0.01, target * MPH - car.cs.vEgo)
        car.step()
        told += car.spas.dropped
      car.run(6)
      assert (car.spas.state == "steer") == (target < 25), (target, car.happened())
    assert car.faults == told == 0 and not car.refused

  def test_the_dash_counts_when_it_shows_more(self):
    """While the car brakes it lags behind the wheels by up to 3 mph"""
    def clu11(mph):
      n = round(mph * 8)
      return 0x4F1, bytes([(n & 3) << 6, n >> 2 & 0xFF, n >> 10 & 1 | 2, 0]), 0
    car = CheckedCar(v=24 * MPH).on_a_straight_road()
    for shown, checked in ((23.875, False), (25.125, False), (25.375, True), (70.0, True)):
      car.spas.read([clu11(shown)])
      assert abs(car.spas.dash - shown * MPH) < 1e-6
      car.spas.see_five_seconds(car.cs)
      assert car.spas.checked == checked, shown
    car.spas.read([(0x4F1, bytes([0, 82, 0, 0]), 0)])      # km/h
    assert abs(car.spas.dash - 41 / 3.6) < 1e-6
    car.spas.read([(0x4F1, bytes([0, 82, 0, 0]), 128)])
    car.spas.read([(0x4F1, bytes([0]), 0)])
    assert abs(car.spas.dash - 41 / 3.6) < 1e-6

  def test_speeds_up_in_a_bend(self):
    """It can't wait for the straight road. So the driver is told a second before, and torque goes on"""
    for accel in (0.8, 1.6, 2.2):
      car = CheckedCar(v=22 * MPH)
      car.road = lambda x, k=accel / (28 * MPH) ** 2: k * max(0.0, min(1.0, (x - 40) / 10))
      car.engage()
      said, ended = [], None
      for _ in range(2000):
        car.cs.vEgo = min(car.cs.vEgo + 0.01 * (car.at > 60), 28 * MPH)
        car.step()
        said += [car.t] * car.spas.cannot_follow
        ended = car.t if ended is None and car.at > 80 and car.spas.state == "cancel" else ended
      assert car.faults == 0 and car.spas.state == "off" and car.torque > 100 and "timeUp" in car.happened(), (accel, car.happened())
      assert accel < 1 or 0.9e6 < ended - said[0] < 1.1e6, (accel, ended, said[:1])

  def tight(self, mph, meters, accel=2.9, **more):
    car = CheckedCar(v=mph * MPH, **more)
    car.road = bends((150, 150 + meters, accel / (mph * MPH) ** 2))
    car.engage()
    dropped = 0
    while car.at < 150 + meters + 60:
      car.step()
      dropped += car.spas.dropped
    return car, dropped

  def test_a_short_tight_bend_up_to_36(self):
    for mph, meters in ((26, 33), (30, 36), (33, 38), (35.5, 40)):
      for accel in (-2.9, 2.9):
        car, dropped = self.tight(mph, meters, accel)
        assert car.happened()[:2] == ["ask", "steers"] and car.happened().count("ask") == 1, (mph, car.happened())
        assert car.faults == dropped == 0 and car.longest < 440 and not car.refused, (mph, car.longest, dropped)
        first = next(t for t, state, _ in car.sent if state == 5)
        assert 2.0 * 1e6 < car.by_angle * 1e4 and first < 150 / (mph * MPH) * 1e6, mph

  def test_a_long_or_an_easy_one_stays_with_torque(self):
    for mph, meters, accel in ((28, 90, 2.9), (33, 120, 3.2), (33, 38, 1.8), (37, 40, 2.9), (45, 60, 2.9)):
      car, _ = self.tight(mph, meters, accel)
      assert not car.sent and not car.false_speeds and car.torque > 500, (mph, meters, accel)

  def test_the_next_bend_waits_for_the_true_speed(self):
    car = CheckedCar(v=30 * MPH)
    k = 2.9 / (30 * MPH) ** 2
    car.road = bends(*((a, a + 36, k) for a in range(100, 2000, 80)))
    car.engage().run(120)
    assert car.faults == 0 and car.happened().count("steers") > 3 and not car.refused
    pauses = [b - a for a, b in pairwise(car.false_speeds) if b - a > 50000]
    assert min(pauses) >= 1.25e6

  def test_after_a_fault_all_the_same_only_slow(self):
    car = CheckedCar(v=30 * MPH)
    k = 2.9 / (30 * MPH) ** 2
    car.road = bends((100, 136, k), (400, 436, k))
    car.engage()
    while car.spas.state != "steer":
      car.step()
    car.run(0.5)
    car.eps.stat, car.fault, car.lamp, car.cs.steerFaultTemporary = 7, 6, 2, True
    car.run(30)
    assert car.spas.faults == 1 and not car.spas.off_why and car.happened().count("ask") == 1 and car.spas.only_slow
    car.cs.vEgo = 10.0
    assert car.run(3).spas.state == "steer"

  def test_not_while_it_is_about_to_read_the_true_speed(self):
    car = CheckedCar(v=10.0, clock=4.7).on_a_straight_road().run(3).engage().run(30)
    assert car.spas.clock.bad and not car.sent and car.torque == 3000 and car.spas.why == "retries"
    car.clock = 2.5
    steps = 0
    while car.spas.state != "steer":
      car.step()
      steps += 1
      assert steps < 300
    car.run(20)
    assert car.spas.drops == 0 and car.happened() == ["ask", "steers"]
    car.clock = 4.7                                       # it comes back while it steers: once, and then it waits
    car.run(30)
    assert car.spas.drops <= 1 and car.spas.state == "off" and car.happened().count("ask") <= 2
    car.clock = 7.0
    assert car.run(4).spas.state == "steer" and not car.refused

  def test_pulls_away_whatever_the_clock_says(self):
    car = CheckedCar(v=0.0, clock=4.7).on_a_straight_road().run(3).engage()
    car.cs.vEgo = 1.0
    car.run(1)
    assert "ask" in car.happened()

  def test_an_error_in_the_clock_ends_nothing(self):
    car = CheckedCar(v=10.0, clock=4.7).on_a_straight_road()
    with mock.patch.object(car.spas.clock, "see", side_effect=ValueError):
      car.engage().run(0.1)
    assert car.spas.clock is None and car.spas.status == "ready"
    car.clock = 2.0
    assert car.run(3).spas.state == "steer"


class TestSpeedSteps(OpenpilotTestCase):
  """The order of the questions: at most one fault"""
  def after(self, *ends):
    """ends: (end, times). Each step is another start of the car"""
    steps = SpeedSteps(True)
    for end, times in ends:
      steps = SpeedSteps(True, json.loads(json.dumps(steps.result())))
      for _ in range(times):
        assert steps.runs
        steps.add(end, 5.0)
      assert not steps.runs or times < (2 if end == "left" else 3)
    return SpeedSteps(True, steps.result())

  def test_every_way(self):
    for ends, step, flag, answer in (((), 1, 4096, ""), ((("held", 2),), 1, 4096, ""), ((("left", 1),), 1, 4096, ""),
                                     ((("faults", 1),), 1, 0, "no: 1 km/h doesn't help, nor does the real speed every 9th"),
                                     ((("held", 3),), 3, 0, ""), ((("left", 2),), 2, 8192, ""),
                                     ((("left", 2), ("faults", 1)), 2, 0, "no: 1 km/h doesn't help, nor does the real speed every 19th"),
                                     ((("left", 2), ("held", 3)), 3, 0, ""), ((("left", 2), ("left", 2)), 3, 0, ""),
                                     ((("held", 3), ("held", 3)), 3, 0, "yes"), ((("held", 3), ("left", 2)), 3, 0, "open"),
                                     ((("held", 3), ("faults", 1)), 3, 0, "1 km/h alone doesn't help, the real speed every 9th time does"),
                                     ((("left", 2), ("held", 3), ("faults", 1)), 3, 0, "1 km/h alone doesn't help, the real speed every 19th time does"),
                                     ((("left", 2), ("left", 2), ("faults", 1)), 3, 0, "no: 1 km/h doesn't help. The real")):
      steps = self.after(*ends)
      assert (steps.step, steps.alternative_experience) == (step, flag) and steps.answer.startswith(answer) and bool(steps.answer) == bool(answer), ends
      assert steps.runs == (not answer) and not SpeedSteps(False, steps.result()).runs
      assert SpeedSteps(False, steps.result()).alternative_experience == 0
    assert self.after(("left", 2), ("held", 1)).result()["steps"][1] == {"every": 19, "held": 1, "left": 0, "faults": 0, "noGaps": False, "seconds": [5.0]}

  def test_panda_gets_its_flag_at_the_start(self):
    steps = SpeedSteps(True)
    for _ in range(3):
      steps.add("held", 12.0)
    assert steps.step == 3 and steps.every == 9 and not steps.runs  # only with the next start of the car

  def test_old_or_broken_results(self):
    for last in (None, {}, {"held": 2, "faults": 1}, {"steps": None}, {"steps": [{"every": 7, "faults": 1}]}):
      assert SpeedSteps(True, last).runs and SpeedSteps(True, last).step == 1, last


class TestSpeedOne(OpenpilotTestCase):
  """The trials with 1 km/h, and with the real speed in between: whether they keep the power steering's fault after 5 s away"""
  def tearDown(self):
    libsafety_py.libsafety.set_alternative_experience(0)
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def car(self, mph=30, clock=1.5, only_zero=False, gaps_help=False, step=1, last=None, **eps):
    last = last or {"steps": [{"every": 9, "held": 3 * (step == 3), "left": 2 * (step == 2)}]}
    car = CheckedCar(Eps(**eps), v=mph * MPH, clock=clock).on_a_straight_road()
    car.only_zero, car.gaps_help = only_zero, gaps_help
    car.spas.one = SpeedSteps(True, last)
    car.panda.set_alternative_experience(car.spas.one.alternative_experience)
    return car

  def test_off_by_default(self):
    params = Params()
    spas = create(params_of_car(), params)
    assert not spas.one.on and not spas.one.runs and spas.one.alternative_experience == 0
    params.put(SPEED_ONE, True, block=True)
    params.put(RESULT, {"speedOne": {"steps": [{"every": 9, "left": 2, "seconds": [1.0, 2.0]}]}}, block=True)
    spas = create(params_of_car(), params)
    assert spas.one.runs and spas.one.step == 2 and spas.one.every == 19 and spas.one.alternative_experience == 8192
    car = self.car()
    car.spas.one.on = False
    assert not car.engage().run(60).sent and not car.false_speeds

  def test_card_tells_panda(self):
    from openpilot.selfdrive.car.card import Car as Card
    for on, flag in ((False, 0), (True, 4096)):
      Params().put(SPEED_ONE, on, block=True)
      CP = params_of_car()
      interface = interfaces[CP.carFingerprint]
      assert Card(CI=interface(CP), RI=interface.RadarInterface(CP)).CP.alternativeExperience == flag

  def test_all_steps(self):
    """What the answer is for each kind of power steering, and that it takes one fault at most"""
    for name, kind, steps, faults, answer in (
        ("nothing helps", {}, [1], 1, "no: 1 km/h doesn't help, nor does the real speed every 9th"),
        ("1 helps", {"only_zero": True}, [1, 3], 0, "yes"),
        ("gaps help", {"gaps_help": True}, [1, 3], 1, "1 km/h alone doesn't help, the real speed every 9th time does"),
        ("lets go at a gap", {"gaps": False}, [1, 2, 3], 1, "no: 1 km/h doesn't help. The real"),
        ("lets go at a gap, and 1 helps", {"gaps": False, "only_zero": True}, [1, 2, 3], 0, "yes")):
      last, seen, happened = {"steps": []}, [], 0
      for _ in range(5):                                  # drives
        car = self.car(last=last, **kind)
        if not car.spas.one.runs:
          break
        seen.append(car.spas.one.step)
        car.engage().run(170)
        happened += car.faults
        last = car.saved["speedOne"]
        assert not car.refused and car.torque > 2000, (name, car.refused)
      assert seen == steps and happened == faults and last["answer"].startswith(answer), (name, seen, happened, last)

  def test_it_holds_with_gaps(self):
    for step, every in ((1, 9), (2, 19), (3, 0)):
      car = self.car(only_zero=True, step=step).engage().run(150)
      result = car.saved["speedOne"]["steps"][step - 1]
      assert result["held"] == 3 and result["every"] == every and car.faults == 0 and not car.refused and min(result["seconds"]) >= 12.0
      assert car.happened() == ["ask", "steers", "oneHeld"] * 3 and 1160 < car.longest < 1210, car.longest
      for event in (e for e in car.saved["events"] if e["what"] == "oneHeld"):
        assert event["step"] == step and event["every"] == every and abs(event["gaps"] - (1180 / every if every else 0)) < 4, event
      between = {b - a for a, b in pairwise(car.gaps) if b - a < 1e6}
      assert between == ({every * 10000} if every else set()), between

  def test_the_fault(self):
    car = self.car().engage()
    told = 0
    for _ in range(20000):
      car.step()
      told += car.spas.dropped
    first = car.saved["speedOne"]["steps"][0]
    assert car.faults == 1 and (first["held"], first["faults"], first["left"]) == (0, 1, 0) and car.happened().count("ask") == 1
    fault = next(e for e in car.saved["events"] if e["what"] in ("epsFault", "epsLeft"))
    assert 4.9 < fault["trial"] < 5.1 and fault["step"] == 1 and fault["every"] == 9 and 50 <= fault["gaps"] <= 56, fault
    assert first["seconds"] == [fault["trial"]] and not told and not car.spas.off_why and car.torque > 10000 and not car.refused
    gaps = len(car.gaps)
    car.cs.vEgo = 10.0                                    # the usual angle steering goes on, with 0 and without gaps
    assert car.run(3).spas.state == "steer" and not car.spas.trial and car.false_kph == 0 and len(car.gaps) == gaps
    assert not self.car(last=car.saved["speedOne"]).engage().run(60).sent  # nor on the next drives

  def test_usual_steering_has_no_gaps(self):
    """In the same drive, with panda's flag on: 0, and every real one answered"""
    car = self.car(mph=22).engage().run(20)
    assert car.spas.state == "steer" and car.panda.safety_a.state.hyundai_mdps_state == 5 and not car.spas.trial and car.false_kph == 0
    times = car.false_speeds[20:]
    assert {b - a for a, b in pairwise(times)} == {10000}

  def test_a_late_step_in_a_gap(self):
    """openpilot doesn't send a 0 of its own into it, and still begins anew when panda has really stopped"""
    car = self.car(only_zero=True).engage().run(3)
    for late in range(1, 4):                              # steps later than it was
      while not car.gaps or car.gaps[-1] != car.t:
        car.step()
      car.spas.since_zero = car.spas.since_begun = 1 + late
      car.step()
      assert not any(address == 0x366 for address, _, _ in car.echo) and not car.refused, late
    for side in (car.panda.safety_a.state, car.panda.safety_b.state):
      side.hyundai_false_speed_goes_on = False
    sent = len(car.false_speeds)
    car.eps.kph, car.eps.hears_speed = 0, lambda kph, real: None  # it would have let go before
    for _ in range(9):
      car.step()
    assert len(car.false_speeds) > sent and car.spas.counts["falseSpeedsBlocked"] == 0

  def test_without_gaps_it_says_nothing(self):
    """panda doesn't leave any out, though it should"""
    car = self.car(only_zero=True)
    car.panda.set_alternative_experience(0)
    car.engage().run(40)
    assert car.happened()[:3] == ["ask", "steers", "noGaps"] and car.saved["speedOne"]["steps"][0]["held"] == 0
    car = self.car()
    car.panda.set_alternative_experience(0)
    car.engage().run(40)
    assert car.faults == 1 and car.saved["speedOne"]["answer"].startswith("no: 1 km/h doesn't help. panda didn't")

  def test_only_where_it_says_something(self):
    for mph, clock in ((26, 1.5), (27.5, 1.5), (34.5, 1.5), (40, 1.5), (30, None), (30, 3.5), (30, 5.0), (30, 6.2)):
      assert not self.car(mph, clock).engage().run(60).sent, (mph, clock)
    for change in ("clock", "slower", "wheel"):
      car = self.car(only_zero=True).engage().run(3)
      assert car.spas.state == "steer" and car.false_kph == 1
      if change == "clock":
        car.clock = 3.4
      elif change == "slower":
        car.cs.vEgo = 26 * MPH
      else:                                               # panda would leave none out
        car.angle = 9.5
        car.step()
      car.run(2)
      assert "trialEnds" in car.happened() and car.saved["speedOne"]["steps"][0]["held"] == 0 and not car.faults, change

  def test_torque_has_the_bend(self):
    for side in (-1, 1):
      for begins in range(60, 260, 25):
        car = self.car(only_zero=True)
        car.road = bends((begins, begins + 200, side * 2.0 / (30 * MPH) ** 2))
        car.engage()
        while car.at < begins - 5:
          car.step()
        assert car.spas.state == "off" and car.torque > 100 and not car.faults and not car.refused, (side, begins, car.happened())

  def test_hand_and_brake_end_it(self):
    for change in ("hand", "brake"):
      car = self.car().engage().run(3)
      assert car.spas.trial and car.spas.state == "steer"
      if change == "hand":
        car.grab()
      else:
        car.cs.brakePressed = True
      car.run(2)
      first = car.saved["speedOne"]["steps"][0]
      assert car.spas.state == "off" and car.faults == 0 and not (first["held"] or first["faults"] or first["left"]), change

  def test_not_too_often(self):
    car = self.car(only_zero=True).engage()
    for _ in range(12):                                   # never for long enough
      car.clock = 1.5
      car.run(10)
      car.clock = 3.4
      car.run(30)
    assert car.happened().count("ask") <= 6


@faster
class TestRange(OpenpilotTestCase):
  """All of the wheel's range and a quick wheel in slow corners, neither of them at speed"""
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_by_speed(self):
    most = [spas_steering.most_angle(mph * MPH) for mph in range(60)]
    assert all(abs(a - 450.0) < 0.01 for a in most[:9]) and all(abs(a - 200.0) < 0.01 for a in most[15:]) and abs(most[10] - 378.6) < 0.1
    assert all(a >= b for a, b in pairwise(most))
    car = Car()
    rates = []
    for mph in range(60):
      car.cs.vEgoRaw = mph * MPH
      rates.append(car.spas.rate(car.cs))
    assert rates[:12] == [200.0] * 12 and abs(rates[12] - 200.0) < 0.01 and all(abs(r - 120.0) < 0.01 for r in rates[15:]) and abs(rates[14] - 440 / 3) < 0.1

  def test_a_wrong_path_at_every_speed(self):
    """Full lock asked for out of nothing, to one side and the other: as far and as fast as the speed allows, and panda agrees"""
    for mph, rate in ((3, 200.0), (8, 200.0), (12, 200.0), (15.1, 120.0), (20, 120.0), (30, 60.0), (40, 35.0)):
      car = Car().begin(mph * MPH).run(1.5)
      car.sent.clear()
      for i in range(1200):
        car.cc.actuators.curvature = 0.2 * (1 if i // 300 % 2 else -1)
        car.step()
      angles = [a for _, _, a in car.sent]
      sideways = abs(car.spas.VM.calc_curvature(math.radians(max(angles)), mph * MPH, 0.0)) * (mph * MPH) ** 2
      assert max(abs(b - a) for a, b in pairwise(angles)) <= rate / 50 + 0.11, mph
      assert max(map(abs, angles)) <= spas_steering.most_angle(mph * MPH) and sideways < 3.7 and not car.refused, (mph, max(angles), sideways)

  def test_pulls_away_in_a_tight_turn(self):
    """The most angle sinks as the car gets faster, quicker than panda lets the wheel turn"""
    for side in (-1, 1):
      for accel in (1.0, 2.0, 3.0):
        car = Car(v=2.0).engage().run(2)
        car.cc.actuators.curvature = side * 0.18
        car.run(4)
        assert abs(car.angle) > 400
        while car.cs.vEgo < 12.0:
          car.cs.vEgo += accel * 0.01
          car.step()
        assert not car.refused and car.spas.state == "steer", (accel, car.happened())

  def test_the_motors_speed_is_found(self):
    for motor, low, high in ((90.0, 88, 91), (125.0, 123, 126), (150.0, 148, 151), (math.inf, 185, 205)):
      car = Car(v=3.0)
      car.motor = motor
      car.engage().run(2)
      for i in range(900):
        car.cc.actuators.curvature = 0.15 * (1 if i // 300 % 2 else -1)
        car.step()
      if motor < 200:
        assert low <= car.spas.motor <= high and car.spas.rate(car.cs) == max(120.0, 1.1 * car.spas.motor), (motor, car.spas.motor)
        car.run(10)
        assert abs(car.saved["motorRate"] - motor) < 2
      else:                                                # it keeps up: nothing holds the rate down
        assert car.spas.rate(car.cs) > 190, car.spas.motor
      assert not car.refused and car.spas.state == "steer" and "notFollowing" not in car.happened()

  def test_a_wheel_that_was_held_back_once_does_not_count_for_good(self):
    car = Car(v=3.0)
    car.spas.motor = 60.0                                  # as kept from the last drive
    car.engage().run(2)
    for i in range(900):
      car.cc.actuators.curvature = 0.15 * (1 if i // 300 % 2 else -1)
      car.step()
    assert car.spas.motor > 150 and car.spas.rate(car.cs) > 180 and not car.refused, car.spas.motor

  def test_without_the_quick_rate_after_it_has_failed(self):
    car = Car(v=3.0).engage().run(2)
    car.cc.actuators.curvature = 0.15
    car.run(0.5)
    car.eps.never = True                                   # it leaves the angle while it is asked for 200 degrees per second
    car.run(0.3)
    assert "epsLeft" in car.happened() and not car.spas.quick and car.saved["quickFailed"] == 1 and car.spas.rate(car.cs) == 120.0
    for failed, quick in ((0, True), (1, True), (2, False)):  # the next drive
      Params().put(RESULT, {"againWorks": True, "motorRate": 130, "quickFailed": failed}, block=True)
      spas = create(params_of_car(), Params())
      assert spas.quick == quick and spas.quick_failed == failed and spas.motor == 130
    Params().put(RESULT, {"againWorks": True}, block=True)  # written by home27
    spas = create(params_of_car(), Params())
    assert spas.quick and spas.motor is None

  def test_a_failure_at_the_usual_rate_says_nothing_about_the_quick_one(self):
    for mph, curvature in ((3, 0.01), (25, 0.02)):
      car = Car(v=mph * MPH).engage().run(4)
      car.cc.actuators.curvature = curvature
      car.run(2)
      car.eps.never = True
      car.run(0.3)
      assert "epsLeft" in car.happened() and car.spas.quick and car.saved["quickFailed"] == 0, mph


@faster
class TestAlways(OpenpilotTestCase):
  """Up to 40 mph by angle whatever the road is, and the setting for tight turns only changes nothing"""
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_the_speeds(self):
    for only_tight in (False, True):
      for mph in (1, 5, 15, 25, 30, 33, 35, 38, 39.9):
        car = Car(v=mph * MPH, only_tight=only_tight)
        car.road = bends()
        car.engage().run(1.8)
        assert car.spas.state == "steer" and car.without <= 34, (only_tight, mph)
        car.run(30)
        assert car.happened() == ["ask", "steers"] and not car.refused and car.spas.drops == 0, (only_tight, mph, car.happened())
      for mph in (40.1, 43, 50, 70):
        car = Car(v=mph * MPH, only_tight=only_tight)
        car.road = bends((150, 220, 2.0 / (mph * MPH) ** 2))
        car.engage().run(20)
        assert not car.sent and not car.false_speeds and car.torque == 2000, (only_tight, mph)

  def test_once_up_and_once_down(self):
    for only_tight in (False, True):
      car = Car(v=35 * MPH, only_tight=only_tight)
      car.road = bends()
      car.engage().run(2)
      for target, state in ((39.9, "steer"), (42.9, "steer"), (40.1, "steer"), (43.3, "off"), (40.1, "off"), (42.9, "off"), (40.1, "off"),
                            (39.8, "steer"), (42.8, "steer")):
        while abs(car.cs.vEgo - target * MPH) > 0.011:
          car.cs.vEgo += math.copysign(0.01, target * MPH - car.cs.vEgo)
          car.step()
        car.run(8)
        assert car.spas.state == state and not car.spas.dropped, (only_tight, target, car.happened())
      assert car.happened().count("ask") == 2 and car.happened().count("steers") == 2 and not car.refused and len(car.happened()) == 5

  def test_no_going_back_and_forth(self):
    """Three minutes at a speed near the limits, as cruise control and traffic hold it, with the speed sensor's noise"""
    for only_tight in (False, True):
      for middle, swing in ((40, 1.0), (40, 2.5), (41.5, 1.4), (43, 1.0), (43, 2.5)):
        car = Car(v=36 * MPH, only_tight=only_tight)
        car.road = bends()
        car.engage().run(2)
        for i in range(18000):
          car.cs.vEgo = min(car.cs.vEgo + 0.02, (middle + swing * math.sin(i / 700) + 0.15 * math.sin(i * 1.7)) * MPH)
          car.step()
        assert len(car.happened()) <= 3 and car.spas.drops == 0 and not car.refused, (middle, swing, car.happened())

  def test_through_bends_at_the_limit(self):
    """Faster than 43 in a bend: the angle finishes it. Over 45: torque, and the driver is told"""
    for only_tight in (False, True):
      for most, told in ((44.5, False), (46, True)):
        car = Car(v=38 * MPH, only_tight=only_tight)
        k = 1.5 / (40 * MPH) ** 2
        car.road = bends((60, 360, k))
        car.engage()
        dropped = False
        while car.at < 460:
          if car.at > 100:
            car.cs.vEgo = min(car.cs.vEgo + 0.01, most * MPH)
          car.step()
          dropped |= car.spas.dropped
          if car.cs.vEgo < 43 * MPH:
            assert car.at < 40 or car.spas.state == "steer", (car.at, car.happened())
        ends = [w for w in car.happened() if w != "offPath"][2:]
        assert ends == (["tooFast"] if told else ["handedOver"]) and dropped == told and car.torque > 50 and not car.refused, (only_tight, most, ends)

  def test_hand_brake_cancel_at_every_speed(self):
    for only_tight in (False, True):
      for mph in (20, 32, 39):
        for change in ("hand", "brake", "cancel"):
          car = Car(v=mph * MPH, only_tight=only_tight)
          car.road = bends()
          car.engage().run(2)
          assert car.spas.state == "steer"
          if change == "hand":
            car.grab()
          elif change == "brake":
            car.cs.brakePressed, car.paused, car.cc.latActive = True, True, False
          else:
            car.engage(False)
          car.step()
          assert car.spas.state == "cancel" and car.sent[-1][1] == 7, (mph, change)
          car.run(1)
          assert car.spas.state == "off" and (car.torque > 80) == (change == "hand") and not car.spas.dropped
          car.hand = 0.0
          car.run(3)
          assert (car.spas.state == "steer") == (change == "hand") and not car.refused, (mph, change)

  def test_pulls_away_into_a_turn_with_either_setting(self):
    for only_tight in (False, True):
      car = Car(v=0.0, only_tight=only_tight)
      car.road = lambda x: 0.07 if x > 1 else 0.0
      car.engage()
      for i in range(500):
        car.cs.vEgo = min(3.4, i * 0.01)
        car.cc.latActive = car.cs.vEgo > 0.3
        car.step()
      assert car.happened()[:2] == ["ask", "steers"] and car.spas.state == "steer" and abs(car.angle) > 80, (only_tight, car.happened())

  def test_a_wobble_is_found_with_its_speed(self):
    for mph, degrees, hz in ((38, 1.5, 2.0), (34, 1.2, 1.0), (41, 3.0, 4.0)):
      car = Car(v=36 * MPH)
      car.engage().run(3)
      car.cs.vEgo = mph * MPH
      car.run(3)
      assert car.spas.state == "steer" and car.saved["wobble"] == {"fromMph": None, "worst": None}
      for i in range(400):
        car.step()
        car.angle = degrees * math.sin(2 * math.pi * hz * i / 100)   # whatever is asked
      found = [e for e in car.saved["events"] if e["what"] == "wobble"]
      assert car.spas.state == "steer" and len(found) == 1 and abs(found[0]["wobble"]["mph"] - mph) < 0.1, (mph, car.happened())
      car.run(10)                                          # it is written every 10 s
      low = int(mph // 5 * 5)
      assert car.saved["speeds"][f"{low}-{low + 5}"]["wobbleSeconds"] > 1 and abs(car.saved["wobble"]["fromMph"] - mph) < 0.1, car.saved["speeds"]
      assert abs(found[0]["wobble"]["hz"] - hz) < 0.3 * hz and abs(found[0]["wobble"]["degrees"] - degrees) < 0.3 * degrees, found

  def test_an_error_in_the_measurement_ends_nothing(self):
    car = Car(v=36 * MPH).engage().run(3)
    def broken(*args):
      raise ValueError
    car.spas.wobble.update = broken
    car.run(20)
    assert car.spas.state == "steer" and car.spas.wobble is None and not car.spas.broken and car.saved["wobble"] is None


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


@faster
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
          assert first == 2 and all(passed for *_, passed in car.torques) and car.spas.dropped, (v, accel, first)
          torques = [side * torque for _, torque, _ in car.torques[first:]]
          assert 0.6 * needs < torques[0] < 0.85 * needs and torques[0] <= 280, (v, accel, needs, torques[:3])
          assert all(0 <= b - a <= 4 for a, b in pairwise(torques)) and torques[30] > 0.95 * needs, (v, accel, needs, torques[:31])
          assert [state for _, state, _ in car.sent if state == 7] and not car.refused and car.spas.counts["torqueRefused"] == 0

  def test_a_fault_right_after_it_wastes_nothing(self):
    # 0000004a, 202.21 s: a fault 16 ms after the 7, openpilot steers again 63 ms after it
    for v, accel in ((3.5, 1.8), (6.0, 2.0), (13.0, 2.0), (15.6, 2.5)):
      for side in (-1, 1):
        for begins, ends in ((0, 5), (1, 6), (2, 7), (1, 14), (1, 20), (1, 40)):
          car = TorqueCar(v=v).turn(side, accel)
          needs = abs(car.needs())
          car.lets_go()
          for i in range(100):
            car.cs.steerFaultTemporary = begins <= i < ends
            car.lamp = 2 if begins == 1 and i < ends else 0  # with the 7
            car.cc.latActive = not begins < i <= ends
            car.step()
          torques = [(i, side * torque) for i, (_, torque, _) in enumerate(car.torques) if torque]
          assert all(passed for *_, passed in car.torques) and torques[0][0] > ends, (v, begins, ends, torques[:4])
          assert all(abs(b - a) <= 4 for (_, a), (_, b) in pairwise(torques)), (v, begins, ends)
          if ends <= 14:
            assert 0.6 * needs < torques[0][1] < 0.85 * needs, (v, begins, ends, needs, torques[:4])
          elif ends >= 20:                                 # too late for panda: from 0, and it isn't even tried
            assert torques[0][1] <= 4 and not car.spas.counts["torqueRefused"], (v, begins, ends, torques[:4])

  def test_nothing_above_0_after_the_driver_has_done_something(self):
    # in the 0.15 s in which it could still begin
    for what in ("hand", "brake", "off", "back at 5"):
      car = TorqueCar(v=11.2).turn()
      car.lets_go()
      car.cs.steerFaultTemporary, car.cc.latActive = True, False
      car.run(0.04)
      if what == "hand":
        car.grab()
      elif what == "brake":
        car.cs.brakePressed, car.paused = True, True
      elif what == "off":
        car.engage(False)
      else:
        car.eps.stat = 5
      car.step()
      assert not car.spas.begin_with and not any(torque for *_, torque, _ in car.torques), what
      car.cs.brakePressed = car.paused = car.cs.steerFaultTemporary = False
      car.engage().run(0.3)
      torques = [torque for *_, torque, _ in car.torques]
      assert max(abs(b - a) for a, b in pairwise(torques)) <= 4, (what, torques[:12])

  def test_the_whole_range_in_slow_corners(self):
    # home28 and later turn the wheel by up to 450 degrees below 8 mph
    for mph, least in ((5, 300), (8, 400), (10, 300)):
      for side in (-1, 1):
        car = TorqueCar(v=mph * MPH).engage().run(1.5)
        car.cc.actuators.curvature = -side * 0.2
        car.run(5)
        needs = abs(car.needs())
        assert car.spas.state == "steer" and abs(car.angle) > least and not car.refused, (mph, car.angle)
        car.torques.clear()
        car.lets_go().run(0.5)
        torques = [side * torque for _, torque, _ in car.torques]
        first = next(torque for torque in torques if torque)
        assert 0.5 * needs < first <= min(280, 0.8 * needs) and not car.spas.counts["torqueRefused"], (mph, car.angle, needs, first)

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
        car.grab()                     # home29 notices it a bit later than the torque sensor does, see test_a_hand_before_it_is_noticed
      elif what == "brake":
        car.cs.brakePressed, car.paused, car.cc.latActive = True, True, False
      else:
        car.engage(False)
      car.step()
      car.lets_go().run(0.3)
      torques = [torque for *_, torque, _ in car.torques]
      assert not torques[0] and max(abs(b - a) for a, b in pairwise(torques)) <= 4 and all(passed for *_, passed in car.torques), what
      assert what == "hand" or not any(torques)

  def test_a_hand_before_it_is_noticed(self):
    # panda itself knows a hand after 6 samples. From then on nothing above 0 gets through, whatever openpilot thinks
    for steps in range(12):
      car = TorqueCar(v=11.2).turn()
      car.hand = 200.0
      car.run(steps / 100)
      car.lets_go().run(0.3)
      passed = [(when, torque) for when, torque, ok in car.torques if ok and torque]
      assert all(abs(b - a) <= 4 for (_, a), (_, b) in pairwise(passed)) and sum(not ok for *_, ok in car.torques) <= 3, (steps, car.torques[:9])
      assert steps < 5 or passed[0][1] <= 4, (steps, passed[:3])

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
        torques = [side * torque for _, torque, _ in car.torques[2:]]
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


class TestLightTouch(OpenpilotTestCase):
  """WhiskersSpasLightTouch: a mean of 100 on the torque sensor lets go of the angle, if it is a hand. Before it took 150"""
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  @staticmethod
  def steers(light=True, v=9.0):
    car = Car(v=v).on_a_straight_road()
    car.spas.light = light
    car.engage().run(2)
    assert car.spas.state == "steer" and car.happened() == ["ask", "steers"]
    return car

  @staticmethod
  def until_it_lets_go(car, seconds=1.0):
    for i in range(round(seconds * 100)):
      car.step()
      if car.spas.state != "steer":
        return i + 1
    return None

  def test_the_setting(self):
    assert Params().get(LIGHT_TOUCH, return_default=True) and create(params_of_car(), Params()).light
    Params().put(LIGHT_TOUCH, False, block=True)
    assert not create(params_of_car(), Params()).light

  def test_a_light_hand_is_enough(self):
    for hand in (-140, -105, 105, 140):
      for swing in (0, 15):
        car = self.steers()
        car.swing, car.hand = swing, hand
        assert self.until_it_lets_go(car) <= 11, (hand, swing)
        assert car.cs.steeringPressed and car.cs.steeringTorque * hand > 0 and car.happened()[-1] == "cancel" and not car.refused
        old = self.steers(light=False)
        old.swing, old.hand = swing, hand
        assert self.until_it_lets_go(old, 3) is None and not old.cs.steeringPressed

  def test_a_lighter_one_is_not(self):
    for hand in (-95, 95):
      car = self.steers()
      car.hand = hand
      assert self.until_it_lets_go(car, 5) is None and not car.cs.steeringPressed

  def test_never_later_than_before(self):
    for rises in (200, 400, 1000, 4000, 20000):            # of the sensor's units per second
      for side in (-1, 1):
        took = []
        for light in (True, False):
          car = self.steers(light)
          for i in range(200):
            car.hand = side * min(300.0, rises * (i + 1) / 100)
            car.step()
            if car.spas.state != "steer":
              break
          took.append(i)
        assert took[0] <= took[1] and (rises > 1000 or took[1] - took[0] >= 4), (rises, side, took)

  def test_a_knock_on_the_wheel_is_no_hand(self):
    # 0000004d 127 s: 0.02 s of a mean of 103. By the mean alone it would have let go, for nothing
    knock = [77, 74, 48, 8, -39, -71, -14, 111, 161, -62, -373, -417, -25, 400, 599, 483, 156, -202, -421, -404, -233, -80, 103, 186, 169, 111, 85, 36, -29]
    for side in (-1, 1):
      car = self.steers()
      means = []
      for torque in [*knock, *[0] * 50]:
        car.hand = side * torque
        car.step()
        means.append(abs(car.cs.steeringTorque))
      assert max(means) > LIGHT_HAND and car.spas.state == "steer" and car.happened() == ["ask", "steers"]

  def test_the_wheels_own_weight_is_no_hand(self):
    # 00000031, parked, hands off: the wheel begins to turn at 125 degrees per second
    push = [-26, -26, -26, -30, -53, -81, -118, -155, -179, -199, -199, -167, -106, -25, 37, 68, 47, 5]
    for turns in (True, False):
      car = self.steers(v=3.0)
      for torque in push:
        if turns:
          car.angle += 1.0
        car.hand = torque
        car.step()
      assert (car.spas.state == "steer") == turns            # the same push on a wheel that stands still is a hand

  def test_while_the_wheel_turns_fast_the_usual_hand_ends_it(self):
    for hand, ends in ((130, False), (170, True)):
      car = self.steers(v=3.0)
      car.road = lambda x: 0.07
      while abs(car.angle) < 60:
        car.step()
      before, car.hand = car.angle, hand
      assert (self.until_it_lets_go(car, 0.15) is not None) == ends and (ends or abs(car.angle - before) > 9), (hand, before, car.angle)

  def test_a_hand_that_stays_is_not_asked_against(self):
    car = self.steers()
    car.hand = 120.0
    car.run(10)
    assert car.happened().count("ask") == 1 and car.spas.state == "off" and car.torque > 900 and car.spas.why == "hand" and not car.refused
    car.hand = 0.0
    car.run(1.5)
    assert car.spas.state == "steer" and car.happened().count("ask") == 2 and not car.refused

  def test_a_hand_at_the_limit_costs_little(self):
    # it comes and goes over the limit: angle and torque take turns, and nothing steers only in the handshakes
    car = self.steers()
    for i in range(3000):
      car.hand = 100.0 + 15 * math.sin(i / 40)
      car.step()
    assert not car.refused and not car.spas.off_why and car.happened().count("ask") <= 13 and car.without <= 35 * car.happened().count("ask")

  def test_letting_go_by_itself_still_counts_as_that(self):
    # the wheel springs back then, and the sensor shows up to 126 for a moment (0000004f 155 s): no hand
    car = self.steers()
    car.eps.stat = 7
    car.step()
    car.hand = 125.0
    car.run(0.14)
    car.hand = 0.0
    car.run(0.1)
    assert "epsLeft" in car.happened() and "byHand" not in car.happened() and car.spas.drops == 1

  def test_nothing_changes_while_torque_steers(self):
    car = Car(v=20.0).on_a_straight_road().engage()
    car.hand = 120.0
    for _ in range(300):
      car.step()
      assert not car.cs.steeringPressed and car.cs.steeringTorque == 120.0


class TestCard(OpenpilotTestCase):
  def test_the_real_card(self):
    self.card(True)

  def test_the_real_card_before_a_tight_turn(self):
    self.card(True, only_tight=True)

  def test_the_real_card_on_a_straight_road(self):
    self.card(False, only_tight=True)

  def test_who_gets_the_swing(self):
    """carState without it, and the limits of the usual torque with it, as panda has it"""
    from openpilot.selfdrive.car.card import Car as Card
    packer, CP = CANPacker("hyundai_can_generated"), params_of_car()
    interface = interfaces[CP.carFingerprint]
    card = Card(CI=interface(CP), RI=interface.RadarInterface(CP))
    card.initialized_prev = True
    pm, states = messaging.PubMaster(['can', 'carControl']), messaging.sub_sock('carState', conflate=False)
    limits, apply = [], card.CI.apply
    card.CI.apply = lambda CC, now: limits.append(card.CI.CS.out.steeringTorque) or apply(CC, now)
    for swings in (True, False):
      hands, sensors, seen = [], [], []
      limits.clear()
      for i in range(60):
        card.spas.rings = 100 if swings and i >= 10 else 0
        sensors.append(round(400 * math.sin(2 * math.pi * (i + 0.5) / 10.4)))
        pm.send('can', can_list_to_can_capnp([packer.make_can_msg("MDPS12", 0, {"CR_Mdps_StrColTq": sensors[-1]})]))
        pm.send('carControl', messaging.new_message('carControl', valid=True))
        time.sleep(0.003)
        CS, RD = card.state_update()
        card.state_publish(CS, RD)
        card.controls_update(CS, card.sm['carControl'])
        for m in messaging.drain_sock(states):
          seen.append(m.carState.steeringTorque)
          hands.append(m.carState.steeringPressed)
      assert len(seen) == 60 and len(limits) > 50 and limits == sensors[-len(limits):], (limits[-5:], sensors[-5:])
      assert (max(map(abs, seen[10:])) < 60 and not any(hands[10:])) if swings else seen == sensors, (swings, hands, seen[-5:])

  def card(self, turn, only_tight=False):
    """Engaged at 22 mph (47 on the straight road) with the real card.py: it tells the power steering 0 km/h and asks. No answer: torque
    again, nothing else changes"""
    Params().put(ONLY_TIGHT, only_tight, block=True)
    from openpilot.selfdrive.car.card import Car as Card
    packer = CANPacker("hyundai_can_generated")
    CP = params_of_car()
    interface = interfaces[CP.carFingerprint]
    card = Card(CI=interface(CP), RI=interface.RadarInterface(CP))
    card.initialized_prev = True       # no radar to switch off here
    pm = messaging.PubMaster(['can', 'carControl', 'vehicleParameters', 'modelV2'])
    sent = messaging.sub_sock('sendcan', conflate=False)
    real, seen, torque = bytes.fromhex("11a60c110e4801"), [], []
    for i in range(300):
      wheels = packer.make_can_msg("WHL_SPD11", 0, {f"WHL_SPD_{w}": 36.0 if turn else 76.0 for w in ("FL", "FR", "RL", "RR")})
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
