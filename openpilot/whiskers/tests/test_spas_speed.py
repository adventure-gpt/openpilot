"""The parked test with a false speed, against panda's real safety code and a pretend power steering that takes its speed from one message"""
from types import SimpleNamespace

from opendbc.can import CANPacker, CANParser
from opendbc.car.hyundai.values import SPAS_CAPS, HyundaiSafetyFlags
from opendbc.car.structs import CarParams
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.spas_drive import locked
from openpilot.whiskers.spas_speed import EMS_366, WHL_SPD11, LowSpeedTest, SpeedTest, false_speed
from openpilot.whiskers.tests.test_spas_drive import SONATA, Car, Eps

REAL = bytes.fromhex("11a60c110e0001")  # Sonata, 2026-12-31, engine on in Park


class SpeedEps(Eps):
  """hears its speed in one message, and only takes 4 while that says 0, as on the road. 0 doesn't wake it after a cancel, 3 may"""
  def __init__(self, listens=None, again=True, never=False):
    super().__init__(again=again, never=never)
    self.listens, self.speed, self.states = listens, 0.0, []

  def hears(self, state, v):
    self.states.append(state)
    self.silent = 0
    if self.never:
      return
    if state == 7:
      self.stat = 7 if self.stat in (4, 5, 7) else 6 if self.stat != 1 else 1
    elif self.stat == 7:
      self.stat = 3 if state == 3 and self.again else 7
    elif self.stat == 6:
      self.stat = 2 if state == 2 else 6
    elif state in (0, 1, 2):
      self.stat = 2
    elif state == 3 or self.speed < 1:
      self.stat = state


class SpeedCar(Car):
  def __init__(self, mode, eps, late=2000):
    """late: us between a real message and ours"""
    super().__init__(4, eps=eps)
    self.test = SpeedTest(self.CP, mode, 12, self.save, lambda one, two: self.said.append(one), {}, self.save_passed)
    self.late, self.n, self.speeds, self.states, self.lamp = late, 0, [], SimpleNamespace(totalErrorCnt=2, busOff=False, errorPassive=False), 0
    packer = CANPacker("hyundai_can_generated")
    self.wheels = [bytes(packer.make_can_msg("WHL_SPD11", 0, {"WHL_SPD_AliveCounter_LSB": c & 3, "WHL_SPD_AliveCounter_MSB": c >> 2})[1]) for c in range(16)]

  def step(self):
    self.n += 1
    real = [(EMS_366, bytes([self.n & 0xFF, *REAL[1:]]))] + ([(WHL_SPD11, self.wheels[self.n // 2 % 16])] if self.n % 2 else [])
    real += [(0x153, bytes([0, 0, 0, 0, 0, 0, 0, 0])), *([(0x507, bytes([self.lamp, 0, 0, 1]))] if self.lamp is not None else []), (0x4F1, bytes([0, 0, 0, 0]))]
    self.panda.set_timer((self.t + 10000 - self.late) % 2**32)
    extra = [self.rx(*m) for m in real]
    self.eps.speed = 0.0
    self.test.bus([SimpleNamespace(canState0=self.states)])
    update, hook = SpeedTest.update, self.eps

    def with_real(CS, CC, vp, can):
      sends = update(self.test, CS, CC, vp, [*can, *extra])
      for m in [m for m in sends if m.address in (EMS_366, WHL_SPD11)]:
        ok = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
        self.echo.append((m.address, m.dat, 128 if ok else 192))
        if ok:
          self.speeds.append((self.t, m.address))
          self.false_until = (m.address, self.t + 20000)
      address, until = getattr(self, "false_until", (None, 0))
      hook.speed = 32.0 if address == hook.listens and self.t < until else 0.0
      return [m for m in sends if m.address not in (EMS_366, WHL_SPD11)]
    self.test.update = with_real
    super().step()

  @property
  def result(self):
    return self.saved["parked"]


class TestSpasSpeed(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def test_messages(self):
    d = false_speed(EMS_366, REAL)
    assert d.address == EMS_366 and d.src == 0 and d.dat == bytes.fromhex("11a60c110e2001")
    packer = CANPacker("hyundai_can_generated")
    for c in range(16):
      real = packer.make_can_msg("WHL_SPD11", 0, {"WHL_SPD_AliveCounter_LSB": c & 3, "WHL_SPD_AliveCounter_MSB": c >> 2})
      fake = false_speed(WHL_SPD11, bytes(real[1]))
      n = c + 1 & 15
      same = packer.make_can_msg("WHL_SPD11", 0, {"WHL_SPD_AliveCounter_LSB": n & 3, "WHL_SPD_AliveCounter_MSB": n >> 2} |
                                 {f"WHL_SPD_{w}": 32.0 for w in ("FL", "FR", "RL", "RR")})
      assert bytes(fake.dat) == bytes(same[1]), c
    parser = CANParser("hyundai_can_generated", [("WHL_SPD11", 50)], 0)
    parser.update([(1, [fake])])
    assert parser.vl["WHL_SPD11"]["WHL_SPD_RL"] == 32.0

  def test_engine_message_is_it(self):
    car = SpeedCar(5, SpeedEps(EMS_366)).run(30)
    assert car.result["engine"]["listens"] == "yes" and car.result["engine"]["how"] == "refusedAfter4", car.result
    assert car.result["engineWithoutFalseSpeed"]["accepted"] and "wheels" not in car.result and car.saved["end"] == "done"
    assert {a for _, a in car.speeds} == {EMS_366} and len(car.speeds) < 100 and car.angle == 0

  def test_wheel_message_is_it(self):
    for again in (True, False):
      car = SpeedCar(5, SpeedEps(WHL_SPD11, again=again)).run(40)
      assert car.result["engine"]["listens"] == "probablyNot" and car.result["steersAgain"]["accepted"] == again and car.saved["end"] == "done", car.result
      assert {a for _, a in car.speeds} == {EMS_366}  # the wheel speeds only in a start of their own
      car = SpeedCar(6, SpeedEps(WHL_SPD11, again=again)).run(40)
      assert car.result["wheels"]["listens"] == "yes" and {a for _, a in car.speeds} == {WHL_SPD11}

  def test_neither(self):
    for mode, name in ((5, "engine"), (6, "wheels")):
      assert SpeedCar(mode, SpeedEps()).run(40).result[name]["listens"] == "probablyNot"

  def test_refusing_anyway_is_no_answer(self):
    car = SpeedCar(5, SpeedEps(never=True)).run(40)
    assert car.result["engine"]["listens"] == "unclear" and "wheels" not in car.result

  def test_too_late_for_the_bus(self):
    car = SpeedCar(5, SpeedEps(EMS_366), late=9000).run(40)
    assert not car.speeds and car.result["engine"]["share"] == 0 and car.result["engine"]["listens"] == "unclear"

  def test_everything_that_stops_it(self):
    def belt(c):
      c.cs.seatbeltUnlatched = True

    def brake(c):
      c.cs.brakePressed = False

    def rolls(c):
      c.cs.vEgo = 0.3

    def gear(c):
      c.cs.gearShifter = "drive"

    def fault(c):
      c.cs.steerFaultTemporary = True

    def lamp(c):
      c.lamp = 1

    def error(c):
      c.states.totalErrorCnt = 3

    def off(c):
      c.states.busOff = True
    for change in (belt, brake, rolls, gear, fault, lamp, error, off):
      car = SpeedCar(5, SpeedEps(EMS_366))
      while not car.speeds:
        car.step()
      car.run(0.35)
      change(car)
      n = len(car.speeds)
      car.run(10)
      assert len(car.speeds) <= n and car.saved["end"] == "interrupted" and car.result["stoppedBy"], change
      assert car.eps.states[-1] == 7 and car.test.take_over

  def test_controls_that_stop(self):
    car = SpeedCar(5, SpeedEps(EMS_366))
    while not car.speeds:
      car.step()
    car.run(0.35)
    sends = [m for _ in range(100) for m in car.test.lost_control(car.cs)]
    assert {m.address for m in sends} == {0x390} and {m.dat[0] & 15 for m in sends} == {7} and car.saved["end"] == "interrupted"

  def test_waits_for_the_driver(self):
    car = SpeedCar(5, SpeedEps(EMS_366))
    car.cs.parkingBrake = False
    car.run(20)
    assert not car.speeds and not car.sent and "Test Waits For" in car.said


class RollingEps(SpeedEps):
  """latest: goes by the last speed it heard when it looks. Otherwise any real one since the last look counts"""
  def __init__(self, latest, **kwargs):
    super().__init__(EMS_366, **kwargs)
    self.latest = latest


class RollingCar(SpeedCar):
  def __init__(self, eps, v=4.5, mode=7):
    super().__init__(7, eps)
    cap = {7: 12, 8: 45}[mode]
    self.panda.set_safety_hooks(CarParams.SafetyModel.hyundai, SONATA | HyundaiSafetyFlags.SPAS_TEST | SPAS_CAPS[cap])
    self.panda.init_tests()
    self.test = LowSpeedTest(self.CP, mode, cap, self.save, lambda one, two: self.said.append(one), {}, self.save_passed)
    self.cs.gearShifter, self.cs.brakePressed, self.cs.parkingBrake = "drive", False, False
    self.cs.vEgo = v
    self.false_now, self.fakes = -100, []

  def step(self):
    self.n += 1
    v = round(self.cs.vEgo * 3.6)
    self.panda.set_timer((self.t + 8000) % 2**32)
    extra = [self.rx(EMS_366, bytes([self.n & 0xFF, *REAL[1:5], v, 1])), self.rx(0x153, bytes(8)),
             *([self.rx(0x507, bytes([self.lamp, 0, 0, 1]))] if self.lamp is not None else [])]
    self.test.bus([SimpleNamespace(canState0=self.states)])

    def with_real(CS, CC, vp, can):
      sends = type(self.test).update(self.test, CS, CC, vp, [*can, *extra])
      for m in [m for m in sends if m.address != 0x390]:
        ok = self.panda.safety_tx_hook(libsafety_py.make_CANPacket(m.address, m.src, m.dat))
        self.echo.append((m.address, m.dat, 128 if ok else 192))
        self.fakes.append((ok, m.address, m.dat[5]))
        self.false_now = self.n if ok else self.false_now
      self.eps.speed = 0 if self.eps.latest and self.n - self.false_now < 2 else v
      if self.eps.stat in (4, 5) and self.eps.speed > 5:
        self.eps.stat = 3
      return [m for m in sends if m.address == 0x390]
    self.test.update = with_real
    Car.step(self)


class TestLowSpeed(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def go(self, latest, v=4.5, seconds=30):
    car = RollingCar(RollingEps(latest), v)
    car.engage()
    return car.run(seconds)

  def test_answers(self):
    for latest, v, answer in ((True, 4.5, "holds"), (False, 4.5, "realSpeedWins")):
      car = self.go(latest, v)
      assert car.result["lowSpeed"] == answer and car.saved["end"] == "done" and car.test.take_over, car.result
      assert all(ok and a == EMS_366 and kph == 0 for ok, a, kph in car.fakes) and 0 < len(car.fakes) < 200 and car.angle == 0 and not car.refused
      assert not car.result["real1"]["accepted"] and car.result["real1"]["how"] == "refusedAfter4"

  def test_nothing_unless_engaged_at_the_right_speed(self):
    for v, engaged in ((4.5, False), (2.5, True), (6.1, True), (15.0, True), (0.0, True)):
      car = RollingCar(RollingEps(True), v)
      car.engage(engaged)
      car.run(10)
      assert not car.sent and not car.fakes and car.test.owns and "You Steer. Test Waits For" in car.said

  def test_30_mph(self):
    for latest, answer in ((True, "holds"), (False, "realSpeedWins")):
      car = RollingCar(RollingEps(latest), 13.4, mode=8)
      car.engage()
      car.run(30)
      assert car.result["lowSpeed"] == answer and car.saved["end"] == "done" and not car.refused and 0 < len(car.fakes) < 200, car.result
      assert all(ok and kph == 0 for ok, _, kph in car.fakes) and "lowSpeedAt10" not in car.test.passed
    for v in (4.5, 12.1, 14.8, 20.0):
      car = RollingCar(RollingEps(True), v, mode=8)
      car.engage()
      car.run(10)
      assert not car.sent and not car.fakes

  def test_30_mph_waits_for_10(self):
    car = self.go(True)
    assert car.test.passed["lowSpeedAt10"] == "holds"
    for passed, free in (({}, False), ({"lowSpeedAt10": "realSpeedWins"}, False), ({"lowSpeedAt10": "unclear"}, False),
                         ({"lowSpeedAt10": "tooSlowToTell"}, False),
                         ({"lowSpeedAt10": "takesItAndDrops"}, False), ({"lowSpeedAt10": "heldOnce"}, False), (car.test.passed, True)):
      assert (not locked(8, 45, passed)) == free, passed
      assert locked(8, 12, passed) and locked(8, 90, passed)

  def test_a_wheel_that_moves_ends_the_try(self):
    for mode, v in ((7, 4.5), (8, 13.4)):
      car = RollingCar(RollingEps(True), v, mode=mode)
      car.engage()
      while car.eps.stat != 5:
        car.step()
      car.angle = 2.5
      n = len(car.fakes)
      car.run(1)
      assert len(car.fakes) <= n + 12 and car.eps.stat in (6, 7) and car.test.parked["low1"]["moved"] == 2.5

  def test_the_driver_ends_it(self):
    def hand(c, on):
      c.hand = 200.0 if on else 0.0

    def brake(c, on):
      c.cs.brakePressed = on
      c.engage(not on)

    def fast(c, on):
      c.cs.vEgo = 6.2 if on else 4.5
    for change in (hand, brake, fast):
      car = RollingCar(RollingEps(True))
      car.engage()
      while car.eps.stat != 5:
        car.step()
      change(car, True)
      n = len(car.fakes)
      car.run(0.1)
      assert len(car.fakes) <= n + 1 and car.eps.stat in (6, 7) and car.saved["end"] is None
      car.run(3)
      assert len(car.fakes) <= n + 1
      change(car, False)
      car.run(20)
      assert car.saved["end"] == "done" and car.result["lowSpeed"] == "heldOnce" and locked(8, 45, car.test.passed)

  def test_the_car_ends_it_for_good(self):
    def fault(c):
      c.cs.steerFaultTemporary = True

    def lamp(c):
      c.lamp = 1

    def error(c):
      c.states.totalErrorCnt = 3
    for change in (fault, lamp, error):
      car = RollingCar(RollingEps(True))
      car.engage()
      while car.eps.stat != 5:
        car.step()
      change(car)
      n = len(car.fakes)
      car.run(10)
      assert len(car.fakes) <= n + 1 and car.saved["end"] == "interrupted" and car.result["stoppedBy"] and car.eps.stat in (6, 7) and car.test.take_over

  def test_lamps(self):
    for make in (lambda: SpeedCar(5, SpeedEps(EMS_366)), lambda: RollingCar(RollingEps(True))):
      for lamp in (None, 0x01, 0x08, 0x10, 0x20, 0x40, 0x80):  # no message, or a lamp that is on from the start
        car = make()
        car.engage(isinstance(car, RollingCar))
        car.lamp = lamp
        car.run(12)
        assert not car.sent and car.test.end is None, lamp
        assert ("lampMessages" if lamp is None else "lampIsOn") in car.test.missing, (lamp, car.test.missing)
      for lamp in (None, 0x01, 0x08, 0x20):  # it goes away, or comes on, in the middle
        car = make()
        car.engage(isinstance(car, RollingCar))
        while not car.test.passed_fakes:
          car.step()
        car.lamp = lamp
        car.run(5)
        assert car.saved["end"] == "interrupted" and car.test.fake is None, lamp
        assert car.result["stoppedBy"] == ["lampMessages" if lamp is None else "brakeLamps"], car.result

  def test_lamps_as_recorded(self):
    test = LowSpeedTest(SpeedCar(5, SpeedEps()).CP, 7, 12)
    for dat, value in (("0b000005", 0x109), ("00000001", 0), ("02000001", 0), ("04000001", 0)):  # the engine starts, 2.5 s later, stability off
      test.read([(0x507, bytes.fromhex(dat), 0)])
      assert test.lamps["brakeLamps"] == value, dat

  def test_controls_that_stop(self):
    car = RollingCar(RollingEps(True))
    car.engage()
    while car.eps.stat != 5:
      car.step()
    sends = [m for _ in range(100) for m in car.test.lost_control(car.cs)]
    assert {m.address for m in sends} == {0x390} and {m.dat[0] & 15 for m in sends} == {7}
