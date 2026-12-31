"""Does the 2020 Sonata's power steering turn the wheel to an angle given in parking steering messages (SPAS11)? One test of a parked car (WhiskersPilot),
in a TEST VERSION ONLY, never merged into a version for driving. THE WHEEL TURNS BY ITSELF.

The param WhiskersSpasTest is set over SSH while the car is off, and goes away when it is switched off again. Then, with the engine on: wheel straight,
lever in Park, parking brake on, doors closed, foot on the brake, hands off the wheel, seat belt on last. After five seconds of that it goes by itself.

It sends the states 0 to 5 with the angle that the wheel already has (the power steering followed that on 2026-12-31), and in state 5 moves the angle
gradually: 10 degrees to each side and back. Only with the param WhiskersSpasTestLarge, set the same way, it goes on up to 420 to one side, back,
and the same to the other side. Each step has to be reached before the
next, larger one. It ends with state 7 (cancel) and the wheel's own angle.
A fault, a warning light, too much motor output or speed, a wheel that doesn't follow, a hand on the wheel or any other lost condition ends it for good.
Then it also sends state 7: the power steering keeps its last state when the messages just stop.

panda checks by itself (HyundaiSafetyFlags.SPAS_TEST): Park, no road wheel turning, foot on the brake, controls off, states 3 to 5 only after the power
steering said it is ready, the angle starting at the wheel's, at most 2 degrees per message, within 450 degrees.
"""
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_test
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog

PARAM = "WhiskersSpasTest"
LARGE_PARAM = "WhiskersSpasTestLarge"  # without it only the 10 degree steps
RESULT = "WhiskersSpasTestResult"

SPAS11, MDPS11, SAS11 = 0x390, 0x381, 0x2B0
SENT, BLOCKED = 128, 192             # what panda adds to the bus of a message it sent, or refused

MAX_TURN = 1.0                       # degrees since the start, before any other angle is asked for
MAX_OUTPUT = 2.0                     # of the motor, 0 at rest, before any other angle is asked for
MAX_OUTPUT_TURNING = 80.0            # a driver who turns the wheel of the standing car gets 46 typically and 94 at most (recordings)
MAX_RATE = 250.0                     # degrees per second, the driver: up to 500
MAX_BEHIND = 45.0                    # degrees between the angle asked for and the wheel's
MAX_START = 10.0                     # degrees from straight
READY = round(5.0 / DT_CTRL)
SILENT = round(0.5 / DT_CTRL)        # without MDPS11 or SAS11
ATTEMPTS = 3

# seconds of each state
IDLE = ((0, 0.5), (1, 0.5), (2, 1.0))
HANDSHAKE = ((3, 0.5), (4, 0.5), (5, 1.0))
READY_STATES = (2, 3, 4, 5)
CANCEL = round(1.0 / DT_CTRL)

# degrees from the start angle, degrees per second, seconds to hold it
SMALL = ((10, 30, 2.0), (0, 30, 1.0), (-10, 30, 2.0), (0, 30, 1.0))
LARGE = ((30, 30, 1.0), (90, 90, 1.0), (180, 90, 1.0), (360, 90, 1.0), (420, 90, 1.0), (0, 90, 1.0))
ALL = (*SMALL, *LARGE, *((-angle, rate, hold) for angle, rate, hold in LARGE))
REACHED = 3.0                        # degrees
MAX_WAIT = round(3.0 / DT_CTRL)      # for the wheel, after the angle asked for has arrived


def crc8(data: bytes, init: int, xor: int) -> int:
  crc = init
  for byte in data:
    crc ^= byte
    for _ in range(8):
      crc = ((crc << 1) ^ 0x1D) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
  return crc ^ xor


# on the message with a zero as its checksum (byte 5)
CHECKSUMS = {
  "crcFF": lambda d: crc8(d[:5] + d[6:], 0xFF, 0xFF),   # what this car's MDPS11 has, 3000 of 3000 messages
  "crcFD": lambda d: crc8(d[:6], 0xFD, 0xDF),           # both from the old fork that steered this way
  "sum": lambda d: sum(d[:6]) & 0xFF,
}


def spas11(state: int, angle: float, alive: int, checksum: str) -> CanData:
  raw = round(angle * 10) & 0xFFFF
  data = bytes([state & 0xF, raw & 0xFF, raw >> 8, 1 << 4, alive & 0xFF, 0, 0])  # the 1 is CF_Spas_Mode_Seq
  return CanData(SPAS11, data[:5] + bytes([CHECKSUMS[checksum](data)]) + data[6:], 0)


def allow(CP, params) -> bool:
  """For card, before anything reads CarParams."""
  allowed = params.get_bool(PARAM) and allow_spas_test(CP)
  if allowed:
    cloudlog.event("spas test")
  return allowed


class SpasTest:
  def __init__(self, save=lambda result: None, large: bool = False):
    self.save = save
    self.all_steps = ALL if large else SMALL
    self.end: str | None = None
    self.missing: list[str] = []
    self.attempts = 0
    self.ready = 0
    self.frame = 0
    self.alive = 0
    self.eps: dict[str, int] = {}
    self.angle: float | None = None
    self.silence = {MDPS11: SILENT, SAS11: SILENT}
    self.cancel = 0
    self.checksum = next(iter(CHECKSUMS))
    self.reset()

  def reset(self) -> None:
    self.running = False
    self.start_angle = 0.0
    self.plan: list[tuple[str, int, int]] = []
    self.handshake = False
    self.steps: list[tuple[float, float, float]] = []
    self.step: tuple[float, float, float] | None = None
    self.command = 0.0
    self.waited = self.held = 0
    self.left = 0
    self.phases: list[dict] = []

  def read(self, can) -> None:
    for address in self.silence:
      self.silence[address] += 1
    for m in can:
      # The card's can list holds (address, dat, src) tuples; tests may pass CanData-like objects.
      if isinstance(m, tuple):
        address, dat, src = m
      else:
        address, dat, src = m.address, m.dat, m.src
      if address == MDPS11 and src == 0 and len(dat) == 8:
        v = int.from_bytes(dat, "little")
        self.eps = {"stat": v >> 7 & 0xF, "spasFunc": v >> 57 & 1, "lkasFunc": v >> 58 & 1, "currMode": v >> 59 & 3, "warningLight": v & 3}
        self.silence[MDPS11] = 0
      elif address == SAS11 and src == 0 and len(dat) >= 2:
        self.angle = int.from_bytes(dat[:2], "little", signed=True) / 10
        self.silence[SAS11] = 0
      elif address == SPAS11 and self.phases:
        key = {SENT: "sent", BLOCKED: "blocked"}.get(src, "fromOthers")
        self.phases[-1][key] += 1

  def lost(self, CS, enabled: bool) -> list[str]:
    checks = {"park": str(CS.gearShifter) == "park", "standing": CS.standstill and CS.vEgo < 0.1, "brakePedal": CS.brakePressed,
              "parkingBrake": CS.parkingBrake, "seatBelt": not CS.seatbeltUnlatched,
              "doors": not CS.doorOpen, "handsOff": not CS.steeringPressed,
              "wheelStraight": self.running or (self.angle is not None and abs(self.angle) <= MAX_START), "openpilotOff": not enabled,
              "messages": CS.canValid and max(self.silence.values()) < SILENT}
    return [name for name, good in checks.items() if not good]

  def trouble(self, CS) -> str | None:
    if CS.steerFaultTemporary or CS.steerFaultPermanent:
      return "fault"
    if self.eps.get("warningLight"):
      return "warningLight"
    if self.running and self.angle is not None:
      turning = self.step is not None
      if abs(CS.steeringTorqueEps) > (MAX_OUTPUT_TURNING if turning else MAX_OUTPUT):
        return "motorOutput"
      if not turning and abs(self.angle - self.start_angle) > MAX_TURN:
        return "wheelMoved"
      if turning and abs(CS.steeringRateDeg) > MAX_RATE:
        return "wheelSpeed"
      if turning and abs(self.angle - self.command) > MAX_BEHIND:
        return "notFollowing"
    return None

  def finish(self, why: str) -> None:
    self.end = why
    self.cancel = CANCEL if self.running else 0
    self.publish()
    self.running = False

  def publish(self) -> None:
    self.save({"end": self.end, "running": self.running, "missing": self.missing, "attempts": self.attempts, "startAngle": self.start_angle,
               "eps": self.eps, "angle": self.angle, "phases": self.phases})

  def next_phase(self) -> None:
    reacted = self.eps.get("stat") in READY_STATES
    if self.phases and reacted and not self.handshake:
      self.handshake = True
      checksum = self.phases[-1]["checksum"]
      self.plan = [(checksum, state, round(seconds / DT_CTRL)) for state, seconds in HANDSHAKE]
      self.steps = list(self.all_steps)
    if not self.plan and self.handshake and self.steps:
      self.step = self.steps.pop(0)
      self.waited = self.held = 0
      self.plan = [(self.checksum, 5, 0)]
    if not self.plan:
      self.finish("done")
      return
    self.checksum, state, self.left = self.plan.pop(0)
    self.phases.append({"checksum": self.checksum, "state": state, "target": self.step and self.step[0], "reached": None, "sent": 0, "blocked": 0,
                        "fromOthers": 0, "stat": [], "spasFunc": [], "lkasFunc": [],
                        "currMode": [], "angle": [self.angle, self.angle], "last": self.angle, "output": 0.0, "rate": 0.0})
    self.publish()

  def turn(self) -> bool:
    """Every 10 ms of a step. True when it is over"""
    assert self.step is not None and self.angle is not None
    offset, rate, hold = self.step
    target = self.start_angle + offset
    self.command += max(-rate * DT_CTRL, min(rate * DT_CTRL, target - self.command))
    if abs(self.command - target) > 0.01:
      return False
    self.waited += 1
    if self.held or abs(self.angle - target) <= REACHED:
      if not self.held:
        self.phases[-1]["reached"] = round(self.waited * DT_CTRL, 2)  # seconds after the angle asked for
      self.held += 1
    elif self.waited > MAX_WAIT:
      self.finish("notReached")
    return self.held > round(hold / DT_CTRL)

  def update(self, CS, can, enabled: bool) -> list[CanData]:
    """Every 10 ms. CS: carState. Returns what to send"""
    self.frame += 1
    self.read(can)
    if self.end is not None:
      return self.send_cancel()

    trouble = self.trouble(CS)
    if trouble is not None:
      self.finish(trouble)
      return self.send_cancel()

    missing = self.lost(CS, enabled)
    if missing:
      changed = missing != self.missing
      self.missing, self.ready = missing, 0
      if self.running and self.step is not None:  # never start again by itself once the wheel turns
        self.finish("interrupted")
        return self.send_cancel()
      if self.running:
        self.running = False
        if self.attempts >= ATTEMPTS:
          self.finish("interrupted")
          return []
      if changed or self.frame % round(5 / DT_CTRL) == 0:
        self.publish()
      return []
    self.missing = []

    if not self.running:
      self.ready += 1
      if self.ready < READY:
        return []
      self.reset()
      self.running = True
      self.attempts += 1
      self.start_angle = self.command = self.angle
      self.plan = [(checksum, state, round(seconds / DT_CTRL)) for checksum in CHECKSUMS for state, seconds in IDLE]
      self.next_phase()

    phase = self.phases[-1]
    for name in ("stat", "spasFunc", "lkasFunc", "currMode"):
      if self.eps[name] not in phase[name]:
        phase[name].append(self.eps[name])
    phase["angle"] = [min(phase["angle"][0], self.angle), max(phase["angle"][1], self.angle)]
    phase["last"] = self.angle
    phase["rate"] = max(phase["rate"], round(abs(CS.steeringRateDeg), 1))
    phase["output"] = max(phase["output"], round(abs(CS.steeringTorqueEps), 2))

    # the states that ask for steering end as soon as the power steering isn't ready any more
    if phase["state"] in (3, 4, 5) and self.eps["stat"] not in READY_STATES:
      self.finish("epsLeft")
      return self.send_cancel()

    if self.step is not None:
      over = self.turn()
    else:
      self.left -= 1
      over = self.left <= 0
    if over and self.end is None:
      self.next_phase()
    if self.end is not None:
      return self.send_cancel()
    if self.frame % 2:
      return []
    self.alive += 1
    return [spas11(self.phases[-1]["state"], self.command, self.alive, self.checksum)]

  def send_cancel(self) -> list[CanData]:
    if self.cancel <= 0 or self.angle is None:
      return []
    self.cancel -= 1
    if self.cancel == 0:
      self.publish()  # with what the power steering says then
    if self.frame % 2:
      return []
    self.alive += 1
    return [spas11(7, self.angle, self.alive, self.checksum)]
