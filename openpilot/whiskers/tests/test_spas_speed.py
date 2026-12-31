"""The parked test with a false speed, against panda's real safety code and a pretend power steering that takes its speed from one message"""
from types import SimpleNamespace

from opendbc.can import CANPacker, CANParser
from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers.spas_speed import EMS_366, WHL_SPD11, SpeedTest, false_speed
from openpilot.whiskers.tests.test_spas_drive import Car, Eps

REAL = bytes.fromhex("11a60c110e0001")  # Sonata, 2026-12-31, engine on in Park


class SpeedEps(Eps):
  """hears its speed in one message, and doesn't take 4 above walking pace, as on the road. 0 doesn't wake it after a cancel, 3 may"""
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
    elif state == 3 or self.speed < 5:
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
    real += [(0x153, bytes([0, 0, 0, 0, 0, 0, 0, 0])), (0x545, bytes([self.lamp << 1, 0, 0, 0, 0, 0, 0, 0])), (0x4F1, bytes([0, 0, 0, 0]))]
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
    car = SpeedCar(5, SpeedEps(WHL_SPD11)).run(40)
    assert car.result["engine"]["listens"] == "probablyNot" and car.result["steersAgain"]["accepted"]
    assert car.result["wheels"]["listens"] == "yes" and car.saved["end"] == "done", car.result

  def test_after_a_cancel_it_stays_off(self):
    car = SpeedCar(5, SpeedEps(WHL_SPD11, again=False)).run(40)
    assert car.result["engine"]["listens"] == "probablyNot" and not car.result["steersAgain"]["accepted"] and "wheels" not in car.result
    car = SpeedCar(6, SpeedEps(WHL_SPD11, again=False)).run(40)
    assert car.result["wheels"]["listens"] == "yes" and {a for _, a in car.speeds} == {WHL_SPD11}

  def test_neither(self):
    car = SpeedCar(5, SpeedEps()).run(40)
    assert car.result["engine"]["listens"] == car.result["wheels"]["listens"] == "probablyNot"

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
