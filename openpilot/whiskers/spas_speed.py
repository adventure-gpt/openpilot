"""Which message does the power steering take its speed from? Parked, with a false 20 mph (WhiskersPilot). TEST VERSION ONLY: never merged, never while rolling.

On the road, 2026-12-31, the power steering refused angle steering at 19 and at 10 mph: it answered 0 and 3, and not 4. Standing it answers all of them. Here
the car stands, and one message says 20 mph:
WhiskersSpasMode 5  the engine computer's 0x366. If the power steering takes the angle all the same and can be woken up after the cancel, 6 follows by itself
                 6  the wheel speeds, 0x386. The dash, the gearbox and others read these too
Refused with the false speed, and taken without it right after: that is the message. Taken with it says less, as the real sender goes on with 0 in between.
panda lets a false speed through only in Park, standing, with a foot on the brake, right after the real message, and 2 s of it per start: see
hyundai_false_speed_allowed. It all ends at once with a new bus error, a lamp or fault that wasn't there before, or anything that `lost` looks at.
The result is in WhiskersSpasResult under "5" or "6".
"""
from opendbc.car.can_definitions import CanData
from openpilot.whiskers.spas_drive import ANSWERS, BLOCKED, SENT, SpasDrive

ENGINE, WHEELS = 5, 6
EMS_366, WHL_SPD11, CLU11, TCS11, EMS14 = 0x366, 0x386, 0x4F1, 0x153, 0x545
KPH = 32
NAMES = {EMS_366: "engine", WHL_SPD11: "wheels"}
EACH_SECOND = {EMS_366: 100, WHL_SPD11: 50}
AGAIN = ((3, (3,)), (4, (4,)), (5, (5,)))                # from 7, as an older fork does it
FAILED = ((2, (2,)), (3, (3,)), (4, (4,)), (5, (5,)))    # from 6 and 8
ENOUGH = 0.5                                             # of the false messages have to get through
TRIES = 2                                                # panda has 2 s, a try takes 0.7


def false_speed(address: int, dat: bytes) -> CanData:
  """The real message with 20 mph in it"""
  d = bytearray(dat)
  if address == EMS_366:
    d[5] = KPH
  else:
    counter = ((d[3] >> 6) << 2 | d[1] >> 6) + 1 & 0xF   # the next one, so that it counts as new
    for i in range(0, 8, 2):
      d[i], d[i + 1] = KPH * 32 & 0xFF, KPH * 32 >> 8
    d[1] |= (counter & 3) << 6
    d[3] |= (counter >> 2) << 6
    check = (sum((b & (0x3F if i % 2 else 0xFF)).bit_count() for i, b in enumerate(d)) ^ 9) & 0xF
    d[5] |= (check & 3) << 6
    d[7] |= (check >> 2) << 6
  return CanData(address, bytes(d), 0)


class SpeedTest(SpasDrive):
  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.fake: int | None = None
    self.real: dict[int, bytes] = {}
    self.passed_fakes, self.blocked_fakes = 0, 0
    self.dash = 0.0                    # the most the dash showed during the false speed, in its own unit
    self.lamps: dict[str, int] = {}
    self.lamps_before: dict[str, int] | None = None
    self.errors = self.errors_before = 0
    self.bus_bad = False

  def bus(self, panda_states) -> None:
    if len(panda_states):
      c = panda_states[0].canState0
      self.errors, self.bus_bad = c.totalErrorCnt, c.busOff or c.errorPassive

  def read(self, can) -> None:
    super().read(can)
    self.real = {}
    for address, dat, src in can:
      if address in NAMES:
        if src == 0:
          self.real[address] = bytes(dat)
        self.passed_fakes += src == SENT
        self.blocked_fakes += src == BLOCKED
      elif src == 0 and address == CLU11:
        shown = (dat[1] | (dat[2] & 1) << 8) / 2
        self.dash = max(self.dash, shown if shown < 255 else 0.0)
      elif src == 0 and address == TCS11:
        self.lamps["stability"] = (dat[0] >> 6 & 3) | (dat[1] & 0x29) << 2 | (dat[2] & 0x24) << 8
      elif src == 0 and address == EMS14:
        self.lamps["checkEngine"] = dat[0] >> 1 & 1

  def lost(self, CS, CC) -> list[str]:
    missing = super().lost(CS, CC)
    if self.bus_bad:
      missing.append("carNetwork")
    if self.script is not None and self.lamps_before is not None:
      if self.errors != self.errors_before:
        missing.append("busError")
      missing += [name for name, value in self.lamps.items() if value & ~self.lamps_before.get(name, 0)]
    return missing

  def go(self, state: str) -> None:
    super().go(state)
    if state == "ask":
      self.answers = AGAIN if self.stat == 7 else FAILED if self.stat in (6, 8) else ANSWERS

  def let_go(self):
    """Always ends with 7, and gives the power steering time"""
    for _ in self.seconds(2.5):
      yield False, 0.0

  def handshake(self, name: str, fake: int | None):
    """One handshake up to 5, which is let go at once. The wheel is asked to stay where it is"""
    passed, blocked, self.dash = self.passed_fakes, self.blocked_fakes, 0.0
    self.fake = fake
    for _ in self.seconds(0.3 if fake else 0.0):
      yield False, 0.0
    yield from self.steer_on(name)
    self.fake = None
    result = {"accepted": self.parked[name], "how": self.events[-1]["what"], "stat": self.stat}
    yield from self.let_go()
    if fake:
      n, no = self.passed_fakes - passed, self.blocked_fakes - blocked
      result |= {"falseSpeeds": n, "blocked": no, "share": round(n / max(n + no, 1), 2), "dashShowed": self.dash}
    self.parked[name] = result
    self.publish()

  def try_with(self, fake: int):
    """What the power steering says with a false speed. "yes": this is where it takes its speed from"""
    name = NAMES[fake]
    for _ in range(TRIES):
      yield from self.handshake(name, fake)
      if self.parked[name]["accepted"] or self.parked[name]["share"] >= ENOUGH:
        break
    r = self.parked[name]
    r["listens"] = "unclear"
    if r["share"] >= ENOUGH and r["falseSpeeds"] >= 0.3 * EACH_SECOND[fake]:
      if r["accepted"]:
        r["listens"] = "probablyNot"   # the real 0 is on the bus as well
      elif r["how"].startswith("refusedAfter"):
        yield from self.handshake(name + "WithoutFalseSpeed", None)
        if self.parked[name + "WithoutFalseSpeed"]["accepted"]:
          r["listens"] = "yes"
    self.publish()

  def parked_script(self):
    self.lamps_before, self.errors_before = dict(self.lamps), self.errors
    self.say("Test Runs: Hands Off", "Foot stays on the brake. Watch the dash")
    for fake in (EMS_366, WHL_SPD11) if self.mode == ENGINE else (WHL_SPD11,):
      yield from self.try_with(fake)
      if self.parked[NAMES[fake]]["listens"] != "probablyNot" or fake == WHL_SPD11:
        break
      yield from self.handshake("steersAgain", None)  # from 7
      if not self.parked["steersAgain"]["accepted"]:
        break
    return "done"

  def finish(self, why: str, CS) -> None:
    self.fake = None
    if why == "interrupted":
      self.parked["stoppedBy"] = list(self.missing)
    super().finish(why, CS)

  def update(self, CS, CC, vp, can) -> list[CanData]:
    sends = super().update(CS, CC, vp, can)
    if self.fake in self.real and self.end is None:
      sends = [false_speed(self.fake, self.real[self.fake]), *sends]
    return sends

  def lost_control(self, CS) -> list[CanData]:
    self.fake = None
    if self.script is not None and self.end is None:
      self.parked["stoppedBy"] = ["controls"]
      self.finish("interrupted", CS)
    return super().lost_control(CS)
