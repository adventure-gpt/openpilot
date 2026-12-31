"""The sequence, against panda's real safety code and a pretend power steering that answers as told"""
from types import SimpleNamespace

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, HyundaiSafetyFlags
from opendbc.car.structs import CarParams
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.spas_test import MAX_ANGLE, MAX_LEAD, MDPS11, PARAM, PLAN, SAS11, SPAS11, TARGET, SpasTest, allow, crc8, spas11

ALL = [name for name, *_ in PLAN]
ANSWERS = {0: 2, 3: 3, 4: 4, 5: 5, 7: 7}  # what the real one said on 2026-12-31
SONATA = 44036  # what the car had on 2026-12-30


class Car:
  def __init__(self, eps=lambda state: ANSWERS[state], speed=10.0, param=SONATA | HyundaiSafetyFlags.SPAS_TEST):
    self.eps, self.saved, self.sent, self.refused = eps, None, [], 0
    self.speed = speed  # degrees per second that the wheel follows with
    self.stat, self.angle, self.gear, self.panda_brake = 1, -6.0, 0, True
    self.lamp, self.t, self.echo = 0, 0, []
    self.cs = SimpleNamespace(gearShifter="park", standstill=True, vEgo=0.0, brakePressed=True, parkingBrake=True, seatbeltUnlatched=False, doorOpen=False,
                              steeringPressed=False, canValid=True, steerFaultTemporary=False, steerFaultPermanent=False, steeringTorqueEps=0.0)
    self.enabled = self.quiet = False
    self.angles = []
    self.tuples = True  # the card hands (address, dat, src) tuples, not objects
    self.panda = libsafety_py.libsafety
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, param)
    self.panda.init_tests()
    self.test = SpasTest(self.save)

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
        if m.dat[0] & 0xF == 5:
          asked = int.from_bytes(m.dat[1:3], "little", signed=True) / 10
          self.angle += min(max(asked - self.angle, -abs(self.speed) * 0.02), abs(self.speed) * 0.02) * (1 if self.speed >= 0 else -1)
      else:
        self.refused += 1

  def run(self, seconds):
    for _ in range(round(seconds * 100)):
      self.step()
      self.angles.append(self.angle)
    return self


def names(car):
  return [p["name"] for p in car.saved["phases"]]


def until(car, name):
  for _ in range(3000):
    car.step()
    if car.saved and car.saved["phases"] and names(car)[-1] == name:
      return car.run(0.5)
  raise AssertionError(name)


def asked(car):
  return [int.from_bytes(m.dat[1:3], "little", signed=True) / 10 for m in car.sent]


def stops(car, end):
  """Nothing but a short cancel, and then silence for good"""
  n = len(car.sent)
  car.run(1)
  assert car.saved["end"] == end, (car.saved["end"], end)
  assert {m.dat[0] & 0xF for m in car.sent[n + 1:]} <= {7} and len(car.sent) - n <= 27
  n = len(car.sent)
  vars(car.cs).update(vars(Car().cs))
  car.lamp = 0
  car.run(20)
  assert len(car.sent) == n and car.saved["end"] == end


CONDITIONS = ({"gearShifter": "reverse"}, {"standstill": False}, {"brakePressed": False}, {"parkingBrake": False}, {"seatbeltUnlatched": True},
              {"doorOpen": True}, {"steeringPressed": True}, {"canValid": False}, {"vEgo": 0.5})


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
    m = spas11(2, -6.0, 300)
    assert (m.address, m.src, len(m.dat)) == (SPAS11, 0, 7)
    assert m.dat[:5] == bytes([2, 0xC4, 0xFF, 0x10, 300 & 0xFF])
    assert m.dat[5] == crc8(m.dat[:5] + m.dat[6:], 0xFF, 0xFF)

  def test_turns_and_comes_back(self):
    for tuples in (True, False):
      for speed in (1.0, 3.0, 10.0, 50.0):
        car = Car(speed=speed)
        car.tuples = tuples
        car.run(25)
        assert car.saved["end"] == "done" and car.saved["reached"] and car.refused == 0 and names(car) == ALL
        assert TARGET - 0.6 <= max(car.angles) + 6 <= TARGET + 0.1 and min(car.angles) >= -6.1 and abs(car.angle + 6) <= 0.6
        assert max(asked(car)) <= -6 + TARGET and min(asked(car)) >= -6
        assert max(abs(b - a) for a, b in zip(asked(car), asked(car)[1:], strict=False)) < 0.7  # the last step is the cancel's
        assert [b.dat[4] - a.dat[4] & 0xFF for a, b in zip(car.sent, car.sent[1:], strict=False)] == [1] * (len(car.sent) - 1)
        n = len(car.sent)
        car.run(10)
        assert len(car.sent) == n

  def test_wheel_that_does_not_turn(self):
    car = Car(speed=0.0).run(25)
    assert car.saved["end"] == "notReached" and not car.saved["reached"] and names(car) == ALL and car.refused == 0
    assert max(asked(car)) <= -6 + MAX_LEAD
    assert len(car.sent) <= 17 * 50

  def test_no_reaction(self):
    for answer in (0, 1, 6, 7, 8):
      car = Car(lambda state, answer=answer: answer).run(25)
      assert car.saved["end"] == "noReaction" and {m.dat[0] & 0xF for m in car.sent} == {0} and set(asked(car)) == {-6.0}

  def test_eps_leaves(self):
    for state, end in ((3, "epsLeft"), (4, "epsLeft"), (5, "epsLeft")):
      car = Car(lambda s, state=state: 8 if s == state else ANSWERS[s]).run(25)
      assert car.saved["end"] == end and "turn" not in names(car)
    car = until(Car(), "turn")
    car.eps = lambda state: 6
    car.step()
    stops(car, "epsLeft")

  def test_trouble_ends_it(self):
    for phase in ("hold", "turn", "back"):
      for what, value, end in (("steerFaultTemporary", True, "fault"), ("steerFaultPermanent", True, "fault"), ("steeringTorqueEps", 15.1, "motorOutput"),
                               ("steeringTorqueEps", -15.1, "motorOutput")):
        car = until(Car(speed=1.0), phase)
        setattr(car.cs, what, value)
        stops(car, end)
      car = until(Car(speed=1.0), phase)
      car.lamp = 1
      stops(car, "warningLight")

  def test_motor_output(self):
    car = until(Car(speed=1.0), "turn")
    car.cs.steeringTorqueEps = 14.9
    car.run(0.5)
    assert car.saved["end"] is None
    car = until(Car(), "hold")
    car.cs.steeringTorqueEps = 2.5
    stops(car, "motorOutput")

  def test_wheel_goes_too_far(self):
    for phase, by in (("idle", 1.2), ("idle", -1.2), ("hold", 1.2), ("turn", -3.0), ("turn", MAX_ANGLE + 0.1), ("back", MAX_ANGLE + 0.1)):
      car = until(Car(speed=1.0), phase)
      car.angle = -6 + by
      car.speed = 0.0
      stops(car, "wheelMoved")
    car = Car(speed=-10.0).run(25)  # turns the wrong way
    assert car.saved["end"] == "wheelMoved" and min(car.angles) > -7.5

  def test_conditions_before(self):
    for change in CONDITIONS:
      car = Car()
      vars(car.cs).update(change)
      car.run(10)
      assert not car.sent and car.saved["missing"]
      vars(car.cs).update(vars(Car().cs))
      car.run(4)
      assert car.sent
    car = Car()
    car.angle = 12.0
    assert not car.run(10).sent and car.saved["missing"] == ["straight"]

  def test_conditions_while_it_steers_end_it(self):
    for phase in ("ready", "turn", "back"):
      for change in CONDITIONS:
        car = until(Car(speed=1.0), phase)
        vars(car.cs).update(change)
        stops(car, "interrupted")

  def test_foot_off_the_brake_stops_even_the_cancel(self):
    car = until(Car(speed=1.0), "turn")
    n = len(car.sent)
    car.panda_brake = car.cs.brakePressed = False
    car.run(5)
    assert len(car.sent) <= n + 1

  def test_fault_while_the_engine_starts_only_waits(self):
    car = Car()
    car.cs.steerFaultTemporary = True
    car.lamp = 1
    assert not car.run(5).sent and car.saved["end"] is None
    car.cs.steerFaultTemporary = False
    car.lamp = 0
    assert car.run(25).saved["end"] == "done"

  def test_openpilot_on_and_silence(self):
    car = Car()
    car.enabled = True
    assert not car.run(8).sent
    car = Car()
    car.quiet = True
    assert not car.run(8).sent
    car = until(Car(speed=1.0), "turn")
    n = len(car.sent)
    car.quiet = True
    car.run(5)
    assert len(car.sent) <= n + 26 and car.saved["end"] == "interrupted"

  def test_gives_up_after_interruptions(self):
    car = Car()
    for _ in range(3):
      car.cs.brakePressed = True
      car.run(4)
      assert names(car) == ["idle"]
      car.cs.brakePressed = False
      car.run(1)
    assert car.saved["end"] == "interrupted"

  def test_panda_refuses_without_the_option(self):
    car = Car(param=SONATA).run(4.8)
    assert not car.sent and car.refused > 50
    assert sum(p["blocked"] for p in car.saved["phases"]) > 50
