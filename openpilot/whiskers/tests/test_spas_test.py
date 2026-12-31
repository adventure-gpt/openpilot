"""The sequence, against panda's real safety code and a pretend power steering that answers as told"""
from itertools import pairwise
from types import SimpleNamespace

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, HyundaiSafetyFlags
from opendbc.car.structs import CarParams
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.spas_test import (ALL, ATTEMPTS, CHECKSUMS, HANDSHAKE, IDLE, LARGE_PARAM, MDPS11, PARAM,
                                          SAS11, SMALL, SPAS11, SpasTest, allow, crc8, spas11)

SONATA = 44036  # what the car had on 2026-12-30


class Car:
  def __init__(self, eps=lambda state: 1, param=SONATA | HyundaiSafetyFlags.SPAS_TEST, large=False):
    self.eps, self.saved, self.sent, self.refused = eps, None, [], 0
    self.stat, self.angle, self.gear, self.panda_brake = 1, -6.0, 0, True
    self.lamp, self.t, self.echo = 0, 0, []
    self.cs = SimpleNamespace(gearShifter="park", standstill=True, vEgo=0.0, brakePressed=True, parkingBrake=True, seatbeltUnlatched=False, doorOpen=False,
                              steeringPressed=False, canValid=True, steerFaultTemporary=False, steerFaultPermanent=False, steeringTorqueEps=0.0,
                              steeringRateDeg=0.0)
    self.follow = 0.0  # of the way to the angle asked for, per message
    self.enabled = self.quiet = False
    self.tuples = True  # the card hands (address, dat, src) tuples, not objects
    self.panda = libsafety_py.libsafety
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, param)
    self.panda.init_tests()
    self.test = SpasTest(self.save, large)

  def save(self, result):
    self.saved = result

  def rx(self, address, data):
    self.panda.safety_rx_hook(libsafety_py.make_CANPacket(address, 0, data))
    return SimpleNamespace(address=address, src=0, dat=data)

  def step(self):
    self.t += 10000
    self.panda.set_timer(self.t % 2**32)
    raw = round(self.angle * 10) & 0xFFFF
    can = [*self.echo]
    self.echo = []
    if not self.quiet:
      can += [self.rx(SAS11, bytes([raw & 0xFF, raw >> 8, 0, 7, 0, 0])), self.rx(0x367, bytes([0, 0, 0, 0, 0x80 | self.gear, 0, 0, 0]))]
      can.append(self.rx(MDPS11, bytes([(self.stat & 1) << 7 | self.lamp, 0x30 | self.stat >> 1, 0x40, 0, 0, 0, 0, 5])))
    self.rx(0x386, bytes(8))
    if self.tuples:
      can = [(m.address, m.dat, m.src) for m in can]
    self.panda.safety_a.state.brake_pressed = self.panda.safety_b.state.brake_pressed = self.panda_brake and self.cs.brakePressed
    self.panda.set_controls_allowed(self.enabled)
    for m in self.test.update(self.cs, can, self.enabled):
      passed = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
      self.echo.append(SimpleNamespace(address=m.address, src=128 if passed else 192, dat=m.dat))
      if passed:
        self.sent.append(m)
        self.stat = self.eps(m.dat[0] & 0xF)
        if self.stat == 5:
          self.angle += self.follow * (int.from_bytes(m.dat[1:3], "little", signed=True) / 10 - self.angle)
      else:
        self.refused += 1

  def run(self, seconds):
    for _ in range(round(seconds * 100)):
      self.step()
    return self


FOLLOWS = {0: 2, 1: 2, 2: 2, 3: 3, 4: 4, 5: 5, 7: 7}.get
UNTIL_STEPS = 5 + sum(s for _, s in (*IDLE, *HANDSHAKE))


def canceled(car, n):
  after = car.sent[n:]
  return 48 <= len(after) <= 51 and all(m.dat[0] & 0xF == 7 for m in after)


def turning(seconds=0.5):
  car = Car(FOLLOWS)
  car.follow = 0.3
  car.run(UNTIL_STEPS + seconds)
  assert car.sent and car.test.step is not None and car.test.end is None
  return car


def states(car):
  return [p["state"] for p in car.saved["phases"]]


def trouble(what, value, end):
  car = Car().run(6)
  assert car.sent
  setattr(car.cs, what, value)
  n = len(car.sent)
  car.run(1)
  setattr(car.cs, what, type(value)(0))
  car.run(20)
  assert car.saved["end"] == end and canceled(car, n)


def condition(change):
  before = vars(Car().cs).copy()
  car = Car()
  vars(car.cs).update(change)
  car.run(10)
  assert not car.sent and car.saved["missing"]
  vars(car.cs).update(before)
  car.run(6)
  assert car.sent
  n = len(car.sent)
  vars(car.cs).update(change)
  car.run(5)
  assert len(car.sent) == n and car.saved["end"] is None


class TestSpasTest(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_only_with_the_param(self):
    CP = interfaces[CAR.HYUNDAI_SONATA].get_params(CAR.HYUNDAI_SONATA, {i: {} for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)
    assert CP.openpilotLongitudinalControl
    before = CP.safetyConfigs[-1].safetyParam
    assert not allow(CP, Params()) and CP.safetyConfigs[-1].safetyParam == before
    Params().put_bool(PARAM, True, block=True)
    assert allow(CP, Params()) and CP.safetyConfigs[-1].safetyParam == before | HyundaiSafetyFlags.SPAS_TEST

  def test_checksum_of_recorded_messages(self):
    for message in ("8030400000af7e05", "8030400000b12505", "8030400000b2f105"):  # MDPS11, 2026-12-30
      d = bytes.fromhex(message)
      assert crc8(d[:6] + d[7:], 0xFF, 0xFF) == d[6]

  def test_message(self):
    m = spas11(2, -6.0, 300, "crcFF")
    assert (m.address, m.src, len(m.dat)) == (SPAS11, 0, 7)
    assert m.dat[:5] == bytes([2, 0xC4, 0xFF, 0x10, 300 & 0xFF])
    assert len({spas11(2, -6.0, 1, c).dat for c in CHECKSUMS}) == len(CHECKSUMS)

  def test_no_reaction(self):
    car = Car().run(40)
    assert car.saved["end"] == "done" and car.refused == 0
    assert states(car) == [s for s, _ in IDLE] * len(CHECKSUMS)
    assert {m.dat[0] & 0xF for m in car.sent[:-52]} == {0, 1, 2}
    assert all(p["stat"] == [1] and p["spasFunc"] == [0] and p["blocked"] == 0 and p["fromOthers"] == 0 for p in car.saved["phases"])
    assert abs(sum(p["sent"] for p in car.saved["phases"]) - len(car.sent)) <= 3 and abs(len(car.sent) - 6 * 50 - 50) <= 3
    assert [b.dat[4] - a.dat[4] & 0xFF for a, b in zip(car.sent, car.sent[1:], strict=False)] == [1] * (len(car.sent) - 1)
    n = len(car.sent)
    car.run(10)
    assert len(car.sent) == n

  def test_wheel_follows_all_steps(self):
    for tuples in (True, False):  # 2026-12-30: the first car run crashed because read() took card's tuples for objects
      car = Car(FOLLOWS, large=True)
      car.tuples, car.follow = tuples, 0.3
      car.run(120)
      assert car.saved["end"] == "done" and car.refused == 0, (car.saved["end"], car.refused)
      assert states(car) == [0, 3, 4, 5] + [5] * len(ALL)
      assert [p["target"] for p in car.saved["phases"][4:]] == [s[0] for s in ALL]
      assert all(p["reached"] is not None and abs(p["last"] + 6.0 - p["target"]) < 1 for p in car.saved["phases"][4:])
      asked = [int.from_bytes(m.dat[1:3], "little", signed=True) / 10 for m in car.sent]
      assert (min(asked), max(asked)) == (-426.0, 414.0)
      assert max(abs(b - a) for a, b in pairwise(asked)) <= 1.91
      assert abs(car.angle + 6.0) < 1 and car.sent[-1].dat[0] & 0xF == 7
      n = len(car.sent)
      car.run(20)
      assert len(car.sent) == n

  def test_only_small_steps_without_the_second_param(self):
    assert not Params().get_bool(LARGE_PARAM)
    car = Car(FOLLOWS)
    car.follow = 0.3
    car.run(60)
    assert car.saved["end"] == "done" and car.refused == 0 and [p["target"] for p in car.saved["phases"][4:]] == [s[0] for s in SMALL]
    asked = [int.from_bytes(m.dat[1:3], "little", signed=True) / 10 for m in car.sent]
    assert (min(asked), max(asked)) == (-16.0, 4.0) and abs(car.angle + 6.0) < 1

  def test_wheel_that_stays_ends_it_at_the_first_step(self):
    car = Car(FOLLOWS).run(40)
    assert car.saved["end"] == "notReached" and car.saved["phases"][-1]["target"] == 10 and car.refused == 0
    assert max(int.from_bytes(m.dat[1:3], "little", signed=True) for m in car.sent) == 40
    assert car.sent[-1].dat[0] & 0xF == 7

  def test_while_the_wheel_turns(self):
    for change, end in (({"steeringTorqueEps": 81.0}, "motorOutput"), ({"steeringRateDeg": -251.0}, "wheelSpeed"), ({"steerFaultTemporary": True}, "fault"),
                        ({"steeringPressed": True}, "interrupted"), ({"doorOpen": True}, "interrupted")):
      car = turning()
      before = vars(car.cs).copy()
      n = len(car.sent)
      vars(car.cs).update(change)
      car.run(2)
      vars(car.cs).update(before)
      car.run(20)
      assert car.saved["end"] == end and canceled(car, n), (change, car.saved["end"])
    car = turning()
    car.cs.steeringTorqueEps = 79.0
    assert car.run(1).test.end is None

  def test_brake_or_gear_while_the_wheel_turns(self):
    for change in ({"brakePressed": False}, {"gearShifter": "drive"}):
      car = turning()
      n = len(car.sent)
      vars(car.cs).update(change)
      car.gear = 5 if "gearShifter" in change else 0
      car.run(20)
      assert car.saved["end"] == "interrupted" and len(car.sent) == n  # panda lets nothing through

  def test_wheel_far_away(self):
    car = turning()
    car.follow, car.angle = 0.0, 60.0
    assert car.run(1).saved["end"] == "notFollowing"

  def test_only_from_straight(self):
    car = Car()
    car.angle = 10.5
    assert not car.run(10).sent and car.saved["missing"] == ["wheelStraight"]
    car.angle = 9.5
    assert car.run(6).sent

  def test_never_asks_for_steering_without_a_reaction(self):
    for answer in (0, 1, 6, 7, 8):
      car = Car(lambda state, answer=answer: answer).run(40)
      assert {m.dat[0] & 0xF for m in car.sent} == {0, 1, 2, 7}

  def test_eps_leaves_during_the_handshake(self):
    car = Car(lambda state: {2: 2, 3: 3, 4: 8}.get(state, 1)).run(40)
    assert car.saved["end"] == "epsLeft"

  def test_trouble_ends_it(self):
    for what, value, end in (("steerFaultTemporary", True, "fault"), ("steerFaultPermanent", True, "fault"), ("steeringTorqueEps", 2.5, "motorOutput"),
                             ("steeringTorqueEps", -2.5, "motorOutput")):
      trouble(what, value, end)

  def test_movement_and_light_end_it(self):
    for change, end in (({"angle": -7.2}, "wheelMoved"), ({"lamp": 1}, "warningLight")):
      car = Car().run(6)
      n = len(car.sent)
      vars(car).update(change)
      car.run(20)
      assert car.saved["end"] == end and canceled(car, n)

  def test_conditions(self):
    for change in ({"gearShifter": "reverse"}, {"standstill": False}, {"brakePressed": False}, {"parkingBrake": False}, {"seatbeltUnlatched": True},
                   {"doorOpen": True}, {"steeringPressed": True}, {"canValid": False}, {"vEgo": 0.5}):
      condition(change)

  def test_openpilot_on_and_silence(self):
    car = Car()
    car.enabled = True
    assert not car.run(8).sent
    car = Car()
    car.quiet = True
    assert not car.run(8).sent
    car = Car().run(6)
    n = len(car.sent)
    car.quiet = True
    car.run(5)
    assert len(car.sent) <= n + 26

  def test_gives_up_after_interruptions(self):
    car = Car()
    for _ in range(ATTEMPTS):
      car.cs.brakePressed = True
      car.run(5)
      car.cs.brakePressed = False
      car.run(1)
    assert car.saved["end"] == "interrupted"

  def test_panda_refuses_without_the_option(self):
    car = Car(param=SONATA).run(10)
    assert not car.sent and car.refused > 50
    assert sum(p["blocked"] for p in car.saved["phases"]) > 50
