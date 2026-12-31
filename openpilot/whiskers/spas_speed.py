"""Which message does the power steering take its speed from? With a false speed (WhiskersPilot). TEST VERSION ONLY: never merged.

On the road, 2026-12-31, the power steering refused angle steering at 19 and at 10 mph: it answered 0 and 3, and not 4. Standing it answers all of them. Here
the car stands, and one message says 20 mph:
WhiskersSpasMode 5  the engine computer's 0x366. If the power steering takes the angle all the same: does it steer again after the cancel?
                 6  the wheel speeds, 0x386. The dash, the gearbox, the parking brake and others read these too:
                    in a start of its own, after a look at the lamps and trouble codes
Refused with the false speed, and taken without it right after: that is the message. Taken with it says less, as the real sender goes on with 0 in between.
panda lets a false speed through only in Park, standing, with a foot on the brake, right after the real message, and 2 s of it per start: see
hyundai_false_speed_allowed. It all ends at once with a new bus error, a lamp or fault that wasn't there before, or anything that `lost` looks at.
The engine lamp isn't among them: this car sends EMS14 (0x545) on no bus that the 3X sees. The driver has to watch for it.
The result is in WhiskersSpasResult under its number.

5, 2026-12-31: 0x366 is it. Asked for 4 with false speeds in between, the power steering went to 4 only in a gap of 20 ms without one, and left it at the next.
So it looks at the speed all the time, and the real one comes 100 times a second.
WhiskersSpasMode 7  rolling at 10 mph on an empty lot: 0 km/h in 0x366. Does it take the handshake then, and does it stay in state 5 between the real messages?
WhiskersSpasMode 8  the same at 30 mph, with the 45 mph cap. Locked until both tries of 7 with the false speed held.
The wheel is only asked to stay where it is, for half a second. The driver steers, openpilot only keeps the speed, and the brake ends it.
"""
from opendbc.car import DT_CTRL
from opendbc.car.can_definitions import CanData
from openpilot.whiskers.spas_drive import ANSWERS, BLOCKED, SENT, SILENT, SpasDrive

ENGINE, WHEELS = 5, 6
EMS_366, WHL_SPD11, CLU11, TCS11, TCS15 = 0x366, 0x386, 0x4F1, 0x153, 0x507
KPH = 32
NAMES = {EMS_366: "engine", WHL_SPD11: "wheels"}
EACH_SECOND = {EMS_366: 100, WHL_SPD11: 50}
AGAIN = ((3, (3,)), (4, (4,)), (5, (5,)))                # from 7, as an older fork does it
FAILED = ((2, (2,)), (3, (3,)), (4, (4,)), (5, (5,)))    # from 6 and 8
ENOUGH = 0.5                                             # of the false messages have to get through
TRIES = 2                                                # panda has 2 s, a try takes 0.7


LOW_KPH = 0                                             # it only ever began angle steering while 0x366 said 0, and refused at 3 and at 12 to 69
BETWEEN = {7: (3.0, 6.0), 8: (12.3, 14.7)}               # m/s. panda: 2.0 to 6.3, and 12.0 to 15.0
MOST_ANGLE = {7: 15.0, 8: 5.0}                           # degrees. Straight on
MOVED = 2.0                                              # degrees that the wheel may move by itself or by hand in a try
HOLD = 0.5                                               # s


def false_speed(address: int, dat: bytes, kph: int = KPH) -> CanData:
  """The real message with another speed in it"""
  d = bytearray(dat)
  if address == EMS_366:
    d[5] = kph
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
  kph = KPH

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.fake: int | None = None
    self.real: dict[int, bytes] = {}
    self.passed_fakes, self.blocked_fakes = 0, 0
    self.dash = 0.0                    # the most the dash showed during the false speed, in its own unit
    self.lamps: dict[str, int] = {}
    self.unheard = dict.fromkeys((TCS11, TCS15), SILENT * 10)  # steps since the last message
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
    self.unheard = {address: n + 1 for address, n in self.unheard.items()}
    for address, dat, src in can:
      if src == 0 and address in self.unheard:
        self.unheard[address] = 0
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
      elif src == 0 and address == TCS15:  # ABS, TCS, DBC, EBD, not the one for a stability control that is switched off. On for 2.5 s after the start
        self.lamps["brakeLamps"] = (dat[0] & 0xF9) | (dat[3] & 4) << 6

  def no_lamps(self) -> list[str]:
    """Their messages come, and before it begins none is on"""
    return (["lampMessages"] if max(self.unheard.values()) > SILENT else []) + (["lampIsOn"] if self.lamps_before is None and any(self.lamps.values()) else [])

  def lost(self, CS, CC) -> list[str]:
    missing = super().lost(CS, CC) + self.no_lamps()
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
    fake = EMS_366 if self.mode == ENGINE else WHL_SPD11
    yield from self.try_with(fake)
    if self.parked[NAMES[fake]]["listens"] == "probablyNot":
      yield from self.handshake("steersAgain", None)  # from 7
    return "done"

  def finish(self, why: str, CS) -> None:
    self.fake = None
    if why == "interrupted":
      self.parked["stoppedBy"] = list(self.missing)
    super().finish(why, CS)

  def update(self, CS, CC, vp, can) -> list[CanData]:
    sends = super().update(CS, CC, vp, can)
    if self.fake in self.real and self.end is None:
      sends = [false_speed(self.fake, self.real[self.fake], self.kph), *sends]
    return sends

  def lost_control(self, CS) -> list[CanData]:
    self.fake = None
    if self.script is not None and self.end is None:
      self.parked["stoppedBy"] = ["controls"]
      self.finish("interrupted", CS)
    return super().lost_control(CS)


class LowSpeedTest(SpeedTest):
  """Rolling. Two tries without the false speed and two with it, in turn. Whatever the driver does ends the try that runs, and Set goes on"""
  kph = LOW_KPH

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.start_kph, self.max_set_kph = (16, 19) if self.mode == 7 else (48, 50)
    self.slowest, self.fastest = BETWEEN[self.mode]
    self.steady = 0
    self.names = ["real1", "low1", "real2", "low2"]

  @property
  def owns(self) -> bool:
    return True                      # the driver steers all the time, no usual torque

  def driver_or_speed(self, CS, CC) -> list[str]:
    checks = {f"Set at {10 if self.mode == 7 else 30} mph": CC.enabled and CC.latActive, "foot off the brake": not CS.brakePressed,
              "Drive": str(CS.gearShifter) == "drive",
              "8 to 13 mph" if self.mode == 7 else "28 to 32 mph": self.slowest < CS.vEgo < self.fastest,
              "a straight line": abs(CS.steeringAngleDeg) < MOST_ANGLE[self.mode], "light hands": not CS.steeringPressed}
    return [name for name, good in checks.items() if not good]

  def broken(self, CS) -> list[str]:
    checks = {"messages": CS.canValid and self.silence < SILENT, "fault": not (CS.steerFaultTemporary or CS.steerFaultPermanent or self.lamp > 0),
              "carNetwork": not self.bus_bad, "busError": self.lamps_before is None or self.errors == self.errors_before}
    bad = [name for name, good in checks.items() if not good] + self.no_lamps()
    return bad + [name for name, value in self.lamps.items() if self.lamps_before is not None and value & ~self.lamps_before.get(name, 0)]

  def one_try(self, name: str):
    """Yields (want, target)"""
    fake = EMS_366 if name.startswith("low") else None
    passed, blocked, held, stats = self.passed_fakes, self.blocked_fakes, 0, []
    self.fake = fake
    for _ in self.seconds(0.1 if fake else 0.0):
      yield False, 0.0
    where = self.CS.steeringAngleDeg
    for _ in self.seconds(1.0):
      yield True, where
      if not stats or stats[-1] != self.stat:
        stats.append(self.stat)
      if self.state != "ask" or abs(self.CS.steeringAngleDeg - where) > MOVED:
        break
    accepted = self.state == "steer"
    for _ in self.seconds(HOLD if accepted and fake else 0.0):
      yield True, where
      if self.state != "steer" or abs(self.CS.steeringAngleDeg - where) > MOVED:
        break
      held += 1
    how, moved = self.events[-1]["what"], round(self.CS.steeringAngleDeg - where, 1)
    for _ in self.seconds(0.1):      # let go first, while it still hears the false speed
      yield False, 0.0
    self.fake = None
    n, no = self.passed_fakes - passed, self.blocked_fakes - blocked
    self.parked[name] = {"accepted": accepted, "how": how, "stats": stats, "mph": round(self.CS.vEgo * 2.23694, 1), "heldFor": round(held * DT_CTRL, 2),
                         "moved": moved} | \
                        ({"falseSpeeds": n, "blocked": no, "share": round(n / max(n + no, 1), 2)} if fake else {})
    yield from self.let_go()

  def verdict(self) -> str:
    low = [r for n, r in self.parked.items() if n.startswith("low")]
    real = [r for n, r in self.parked.items() if n.startswith("real")]
    if any(r["accepted"] for r in real):
      return "tooSlowToTell"
    held = [r["heldFor"] >= HOLD - 0.02 and abs(r["moved"]) < 1.0 for r in low]
    if any(held):
      return "holds" if len(held) == 2 and all(held) else "heldOnce"
    if any(r["accepted"] for r in low):
      return "takesItAndDrops"
    return "realSpeedWins" if low and max(r["share"] for r in low) >= ENOUGH else "unclear"

  def park(self, CS, CC) -> list[CanData]:
    self.CS = CS
    if self.end is not None:
      if self.frame % 10 == 0:
        self.say("Test Finished: You Steer" if self.end == "done" else "Test Ended: You Steer", "Stop, shift to Park, switch the car off")
      return self.machine(False, 0.0, CS)
    broken = self.broken(CS)
    if broken and self.lamps_before is not None:
      self.missing = broken
      self.finish("interrupted", CS)
      return self.machine(False, 0.0, CS)
    missing = [*broken, *self.driver_or_speed(CS, CC)]
    if missing:
      if self.script is not None:    # the driver has ended this try
        self.script, self.fake = None, None
      self.steady = 0
      if missing != self.missing:
        self.missing = missing
        self.publish()
      if self.frame % 10 == 0:
        self.say("You Steer. Test Waits For", ", ".join(missing)[:60])
      return self.machine(False, 0.0, CS)
    self.missing = []
    self.steady += 1
    if self.lamps_before is None:
      self.lamps_before, self.errors_before = dict(self.lamps), self.errors
    if self.frame % 10 == 0:
      self.say("Test Runs: You Steer", f"Straight on, light hands. {len(self.names)} tries left")
    if self.script is None:
      if self.state != "off" or self.steady < round(1.0 / DT_CTRL):
        return self.machine(False, 0.0, CS)
      if not self.names:
        self.parked["lowSpeed"] = self.verdict()
        if self.mode == 7:
          self.passed["lowSpeedAt10"] = self.parked["lowSpeed"]
        self.finish("done", CS)
        return self.machine(False, 0.0, CS)
      self.script = self.one_try(self.names.pop(0))
    step = next(self.script, None)
    if step is None:
      self.script = None
      self.publish()
      return self.machine(False, 0.0, CS)
    return self.machine(*step, CS)
