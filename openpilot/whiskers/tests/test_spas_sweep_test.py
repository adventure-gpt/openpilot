"""The lock sweep test, against panda's real safety code and a pretend power steering whose wheel follows late and has an end"""
import json
import math
import time
from collections import deque
from itertools import pairwise
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, SPAS_CAPS, HyundaiSafetyFlags
from opendbc.car.structs import CarParams
from opendbc.car.structs import car as structs
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.whiskers.spas_sweep_test import SWEEP, SWEEP_RESULT, SweepTest, create
from openpilot.whiskers.tests.test_spas_steering import MPH, SONATA, Car, Eps, params_of_car

ButtonType = structs.CarState.ButtonEvent.Type


class Wheel(Car):
  """lag: s. end: degrees where the lock is. fastest: degrees per second that the motor manages. swing: of the torque sensor at 10 Hz"""
  def __init__(self, eps=None, mph=5.0, lag=0.12, end=474.0, fastest=400.0, swing=0.0):
    super().__init__(eps, mph * MPH)
    # as in the car: steering doesn't stay on after braking, see brake_pause.py
    assert SONATA & HyundaiSafetyFlags.STEER_AFTER_BRAKING
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, SONATA & ~HyundaiSafetyFlags.STEER_AFTER_BRAKING | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[45])
    self.panda.init_tests()
    self.panda.take_own_sent(libsafety_py.make_CANPacket(0, 0, bytes(8)))
    self.saved_once: list[bool] = []
    self.spas = SweepTest(params_of_car(), lambda result: setattr(self, "saved", json.loads(json.dumps(result))), lambda: self.saved_once.append(True))
    self.late = deque([0.0] * round(lag * 100), maxlen=round(lag * 100))
    self.end, self.fastest, self.swing, self.push = end, fastest, swing, 0.0
    self.cs.buttonEvents = []

  def step(self):
    steering = self.spas.state == "steer"
    self.hand = self.push + (self.swing * math.sin(2 * math.pi * 10 * self.t / 1e6) if steering else 0.0)
    before, asked = self.angle, self.late[0]
    super().step()
    self.cs.buttonEvents = []
    # in place of the wheel of Car
    if self.eps.stat == 5 and steering:
      self.late.append(self.sent[-1][2] if self.sent else before)
      self.angle = max(-self.end, min(self.end, before + max(-self.fastest / 100, min(self.fastest / 100, asked - before))))
    else:
      self.angle = before * 0.98
      self.late.extend([self.angle] * self.late.maxlen)

  def press(self, kind=ButtonType.decelCruise):
    self.cs.buttonEvents = [SimpleNamespace(type=SimpleNamespace(raw=kind), pressed=True)]
    self.step()
    self.cs.buttonEvents = [SimpleNamespace(type=SimpleNamespace(raw=kind), pressed=False)]
    self.step()
    return self

  def brake(self):
    """as in the car: openpilot is off from the next step on"""
    self.cs.brakePressed = True
    self.step()
    self.engage(False)
    return self

  def straight_again(self):
    self.cs.brakePressed = False
    self.run(3)
    assert abs(self.angle) < 5
    return self.engage().run(1)

  @property
  def last(self):
    return self.saved["tests"][-1]

  @property
  def title(self):
    return self.spas.text[0]


class TestSweep(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_off_by_default(self):
    CP = params_of_car()
    before = CP.safetyConfigs[-1].safetyParam
    assert create(CP, Params()) is None and CP.safetyConfigs[-1].safetyParam == before
    Params().put_bool(SWEEP, True, block=True)
    test = create(CP, Params())
    assert test is not None and CP.safetyConfigs[-1].safetyParam == before | 32 | SPAS_CAPS[45]
    test.publish()
    assert create(params_of_car(CAR.HYUNDAI_ELANTRA_2021), Params()) is None

  def test_nothing_without_set(self):
    car = Wheel().engage().run(20)
    assert not car.sent and not car.false_speeds and car.title == "Lock Test: Press Set for LEFT"
    for kind in (ButtonType.accelCruise, ButtonType.cancel, ButtonType.resumeCruise):
      car.press(kind).run(3)
    assert not car.sent

  def test_the_press_that_engages_does_not_count(self):
    car = Wheel().run(1).press()
    car.engage().run(5)
    assert not car.sent
    car = Wheel().run(1).engage().run(0.2).press().run(5)
    assert not car.sent

  def test_left_brake_right_brake(self):
    for end, swing in ((474, 0), (474, 400), (430, 0), (430, 400)):
      car = Wheel(end=end, swing=swing).engage().run(1).press().run(6)
      assert car.spas.state == "steer" and not car.refused, (end, swing, car.refused[:3], car.happened())
      assert abs(car.angle - min(450, end)) < 2 and "LEFT at" in car.title
      car.run(10)                                             # it holds
      assert car.spas.state == "steer" and abs(car.angle - min(450, end)) < 2 and not car.refused
      sent = len(car.sent)
      car.brake()
      assert car.sent[sent][1] == 7 and all(s[1] == 7 for s in car.sent[sent:])
      assert car.last["ended"] == "brake" and car.last["reachedLock"] and car.last["side"] == "left"
      assert car.last["reached450"] == (end > 450) and 3.5 < car.last["secondsToLock"] < 5.5 and 110 < car.last["maxRate"] < 140, car.last
      zeros, sent = len(car.false_speeds), len(car.sent)
      car.run(1).straight_again().run(10)
      assert len(car.false_speeds) == zeros and all(s[1] == 7 for s in car.sent[sent:])  # nothing by itself
      assert car.title == "Lock Test: Press Set for RIGHT" and not car.saved_once
      car.press().run(6)
      assert abs(car.angle + min(450, end)) < 2 and "RIGHT at" in car.title and not car.refused
      car.brake().run(1)
      assert car.saved["next"] == "done" and car.saved_once == [True] and car.title == "Lock Test Done"
      sent = len(car.sent)
      car.straight_again().press().run(5)
      assert all(s[1] == 7 for s in car.sent[sent:])           # and never a third
      assert len(json.dumps(car.saved)) < 100000

  def test_brake_in_the_middle_keeps_the_side(self):
    for after in (0.05, 0.12, 0.2, 0.3, 1.0, 2.5):
      car = Wheel().engage().run(1).press().run(after)
      sent = len(car.sent)
      car.brake().run(1)
      assert all(s[1] == 7 for s in car.sent[sent:]) and car.last["ended"] == "brake" and not car.last["reachedLock"], after
      car.straight_again().run(3)
      assert car.title == "Lock Test: Press Set for LEFT" and car.spas.state == "off"
      car.press().run(6)
      assert abs(car.angle - 450) < 2

  def test_other_ends(self):
    def cancel(car):
      car.engage(False)

    def hand(car):
      car.push = -220.0

    def fast(car):
      car.cs.vEgo = 8 * MPH

    def slow(car):
      car.cs.vEgo = 1.5 * MPH

    def fault(car):
      car.cs.steerFaultTemporary = True
    for why, do in (("cancel", cancel), ("hand", hand), ("tooFast", fast), ("tooSlow", slow), ("fault", fault)):
      car = Wheel(swing=300).engage().run(1).press().run(2)
      assert car.spas.state == "steer"
      do(car)
      car.run(0.15)
      assert car.spas.state != "steer" and not car.spas.owns and car.last["ended"] == why, (why, car.last["ended"])
      assert car.spas.dropped == (why in ("tooFast", "tooSlow", "fault") and car.cs.vEgo > 2), why
      sent = len(car.sent)
      car.run(5)
      assert all(s[1] == 7 for s in car.sent[sent:]) and car.spas.state == "off"

  def test_does_not_start(self):
    def not_engaged(car):
      car.engage(False)

    def pushing(car):
      car.push = 200.0

    def turned(car):
      car.angle = 120.0
    for what in (not_engaged, pushing, turned):
      car = Wheel().engage().run(1)
      what(car)
      car.step()
      car.press().run(0.5)
      assert not car.sent, what.__name__
    for mph in (0, 1, 2.5, 7.5, 12, 30):
      car = Wheel(mph=mph).engage().run(1).press().run(3)
      assert not car.sent, mph

  def test_a_hand_that_leaves_late_needs_set_again(self):
    car = Wheel().engage().run(1)
    car.push = 200.0
    car.press().run(3)
    car.push = 0.0
    car.run(5)
    assert not car.sent

  def test_power_steering_that_refuses_or_lets_go(self):
    car = Wheel(Eps(never=True)).engage().run(1).press().run(8)
    assert car.last["ended"].startswith("refusedAfter") and car.spas.state == "off" and car.saved["next"] == "left"
    car = Wheel().engage().run(1).press().run(2)
    car.eps.never = True
    car.run(0.2)
    assert car.last["ended"] == "epsLeft" and car.spas.dropped

  def test_slow_or_blocked_wheel(self):
    car = Wheel(fastest=60).engage().run(1).press().run(10)
    assert abs(car.angle - 450) < 2 and not car.refused and car.last["reached450"]
    car = Wheel(end=200).engage().run(1).press().run(10)
    assert car.spas.state == "steer" and not car.refused and not car.last["reachedLock"] and abs(car.last["stoppedAt"] - 200) < 2
    car.brake().run(1)
    assert car.saved["next"] == "left"

  def test_every_speed_of_the_window(self):
    for mph in (3.1, 4, 5, 6, 6.9):
      car = Wheel(mph=mph).engage().run(1).press().run(6)
      assert abs(car.angle - 450) < 2 and not car.refused, mph

  def test_set_speed(self):
    spas = Wheel().spas
    cs = SimpleNamespace(vEgo=5 * MPH)
    assert spas.set_speed(40, cs, False) == 40 and spas.set_speed(40, cs, True) == 8 and spas.set_speed(100, cs, True) == 8
    cs.vEgo = 30 * MPH
    assert spas.set_speed(50, cs, True) == 8                   # as long as it stays engaged
    assert spas.set_speed(50, cs, False) == 50 and spas.set_speed(50, cs, True) == 50  # engaged on a road: no braking to 5 mph
    cs.vEgo = 5 * MPH
    assert spas.set_speed(50, cs, True) == 50

  def test_controls_that_are_gone(self):
    car = Wheel().engage().run(1).press().run(2)
    sends = car.spas.lost_control(car.cs)
    assert [m.dat[0] & 0xF for m in sends] == [7] and car.last["ended"] == "notSteering"

  def test_result_param(self):
    Params().put_bool(SWEEP, True, block=True)
    car = Wheel()
    test = create(params_of_car(), Params())
    assert test is not None
    car.spas = test
    car.engage().run(1).press().run(5).brake().run(0.5)
    for _ in range(100):               # written in the background
      result = Params().get(SWEEP_RESULT) or {"tests": [{}]}
      if "ended" in result["tests"][0]:
        break
      time.sleep(0.02)
    assert result["tests"][0]["reachedLock"] and len(result["tests"][0]["samples"]) > 50


class TestRealCard(OpenpilotTestCase):
  def test_the_real_card(self):
    """Real card.py at 5 mph: Set engages, the set speed is 5 mph instead of 25 or more, Set again turns the wheel to the left, the brake lets go"""
    Params().put_bool(SWEEP, True, block=True)
    from openpilot.selfdrive.car.card import Car as Card
    from openpilot.selfdrive.selfdrived.events import Priority, sweep_test_alert
    packer = CANPacker("hyundai_can_generated")
    CP = params_of_car()
    interface = interfaces[CP.carFingerprint]
    card = Card(CI=interface(CP), RI=interface.RadarInterface(CP))
    card.initialized_prev = True
    pm, sent = messaging.PubMaster(['can', 'carControl', 'vehicleParameters']), messaging.sub_sock('sendcan', conflate=False)
    sm = messaging.SubMaster(['whiskersCarState', 'carState'])
    stat, wheel, angles, states, titles, speeds, zeros = 1, 0.0, [], [], set(), set(), 0
    for i in range(800):
      brake, button = i >= 700, 2 if i in range(90, 100) or i in range(250, 260) else 0  # 2: Set
      out = [packer.make_can_msg("WHL_SPD11", 0, {f"WHL_SPD_{w}": 8.0 for w in ("FL", "FR", "RL", "RR")}),
             packer.make_can_msg("MDPS12", 0, {"CF_Mdps_ToiActive": 1, "CR_Mdps_StrColTq": 0, "CR_Mdps_OutTq": 0}),
             packer.make_can_msg("SAS11", 0, {"SAS_Angle": wheel}),
             packer.make_can_msg("TCS13", 0, {"DriverOverride": 2 if brake else 0, "ACC_EQUIP": 1}),
             packer.make_can_msg("CLU11", 0, {"CF_Clu_CruiseSwState": button, "CF_Clu_SPEED_UNIT": 1}),
             (0x366, bytes.fromhex("11a60c110e0801"), 0), (0x381, bytes([(stat & 1) << 7, stat >> 1, 0x40, 0, 0, 0, 0, 0]), 0)]
      pm.send('can', can_list_to_can_capnp(out))
      cc = messaging.new_message('carControl', valid=True)
      cc.carControl.enabled = cc.carControl.latActive = cc.carControl.longActive = 100 <= i < 701
      pm.send('carControl', cc)
      pm.send('vehicleParameters', messaging.new_message('vehicleParameters', valid=True))
      time.sleep(0.002)
      CS, RD = card.state_update()
      CS.canValid = True
      card.state_publish(CS, RD)
      card.controls_update(CS, card.sm['carControl'])
      sm.update(0)
      if sm['whiskersCarState'].sweepTitle:
        titles.add(sm['whiskersCarState'].sweepTitle)
        alert = sweep_test_alert(sm, Priority.LOW)
        assert alert.alert_text_1 == sm['whiskersCarState'].sweepTitle
      if 105 <= i < 700:
        speeds.add(round(CS.vCruise, 1))
      for m in (m for e in messaging.drain_sock(sent) for m in e.sendcan):
        if m.address == 0x366:
          zeros += 1
        elif m.address == 0x390:
          state = m.dat[0] & 0xF
          stat = {0: 2, 3: 3, 4: 4, 5: 5, 7: 7}[state]
          states.append((i, state))
          if state == 5:
            angles.append((i, int.from_bytes(m.dat[1:3], "little", signed=True) / 10))
            wheel += 0.5 * (angles[-1][1] - wheel)
    assert speeds == {8.0}, speeds
    assert min(i for i, _ in states) in range(250, 300) and zeros, states[:5]
    assert max(a for _, a in angles) == 450 and min(a for _, a in angles) >= 0
    assert max(i for i, _ in angles) <= 701 and states[-1][1] == 7
    assert max(abs(b - a) for (_, a), (_, b) in pairwise(angles)) < 2.51
    assert {"Lock Test: Press Set for LEFT", "Turning LEFT", "LEFT at 450°: Holding", "Lock Test: Press Set for RIGHT"} <= titles, titles
