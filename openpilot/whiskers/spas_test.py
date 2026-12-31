"""Does the 2020 Sonata's power steering react to parking steering messages (SPAS11)? One test of a parked car (WhiskersPilot), in a TEST VERSION ONLY,
never merged into a version for driving.

The param WhiskersSpasTest is set over SSH while the car is off, and goes away when it is switched off again. Then, with the engine on: lever in Park,
parking brake on, seat belt on, doors closed, foot on the brake, hands off the wheel. After three seconds of that it goes by itself and takes about
half a minute.

For each way to compute the checksum it sends the idle states 0, 1 and 2 with the angle that the wheel already has. Only if the power steering answers with
state 2 or higher does it go on through the handshake (3, 4, 5), still with that same angle, so the wheel has no reason to move, and then cancels (7).
The first fault, warning light, movement or motor output ends the test for good. If a condition is lost, it stops sending, and starts over when all is there
again.

panda checks the same by itself (HyundaiSafetyFlags.SPAS_TEST): Park, no wheel turning, foot on the brake, controls off, the angle within 2 degrees of the
wheel's, and states 3 to 5 only after the power steering said it is ready.
"""
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_test
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog

PARAM = "WhiskersSpasTest"
RESULT = "WhiskersSpasTestResult"

SPAS11, MDPS11, SAS11 = 0x390, 0x381, 0x2B0
SENT, BLOCKED = 128, 192             # what panda adds to the bus of a message it sent, or refused

MAX_TURN = 1.0                       # degrees since the start
MAX_OUTPUT = 2.0                     # of the motor, 0 at rest
READY = round(3.0 / DT_CTRL)
SILENT = round(0.5 / DT_CTRL)        # without MDPS11 or SAS11
ATTEMPTS = 3

# seconds of each state
IDLE = ((0, 2.0), (1, 2.0), (2, 4.0))
HANDSHAKE = ((3, 2.0), (4, 2.0), (5, 2.0), (7, 1.0))
READY_STATES = (2, 3, 4, 5)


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
  def __init__(self, save=lambda result: None):
    self.save = save
    self.end: str | None = None
    self.missing: list[str] = []
    self.attempts = 0
    self.ready = 0
    self.frame = 0
    self.alive = 0
    self.eps: dict[str, int] = {}
    self.angle: float | None = None
    self.silence = {MDPS11: SILENT, SAS11: SILENT}
    self.reset()

  def reset(self) -> None:
    self.running = False
    self.start_angle = 0.0
    self.plan: list[tuple[str, int, int]] = []
    self.handshake = False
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
              "doors": not CS.doorOpen, "handsOff": not CS.steeringPressed, "openpilotOff": not enabled,
              "messages": CS.canValid and max(self.silence.values()) < SILENT}
    return [name for name, good in checks.items() if not good]

  def trouble(self, CS) -> str | None:
    if CS.steerFaultTemporary or CS.steerFaultPermanent:
      return "fault"
    if self.eps.get("warningLight"):
      return "warningLight"
    if self.running and self.angle is not None and abs(self.angle - self.start_angle) > MAX_TURN:
      return "wheelMoved"
    if self.running and abs(CS.steeringTorqueEps) > MAX_OUTPUT:
      return "motorOutput"
    return None

  def finish(self, why: str) -> None:
    self.end = why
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
    if not self.plan:
      self.finish("done")
      return
    checksum, state, self.left = self.plan.pop(0)
    self.phases.append({"checksum": checksum, "state": state, "sent": 0, "blocked": 0, "fromOthers": 0, "stat": [], "spasFunc": [], "lkasFunc": [],
                        "currMode": [], "angle": [self.angle, self.angle], "output": 0.0})
    self.publish()

  def update(self, CS, can, enabled: bool) -> list[CanData]:
    """Every 10 ms. CS: carState. Returns what to send"""
    self.frame += 1
    self.read(can)
    if self.end is not None:
      return []

    trouble = self.trouble(CS)
    if trouble is not None:
      self.finish(trouble)
      return []

    missing = self.lost(CS, enabled)
    if missing:
      changed = missing != self.missing
      self.missing, self.ready = missing, 0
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
      self.start_angle = self.angle
      self.plan = [(checksum, state, round(seconds / DT_CTRL)) for checksum in CHECKSUMS for state, seconds in IDLE]
      self.next_phase()

    phase = self.phases[-1]
    for name in ("stat", "spasFunc", "lkasFunc", "currMode"):
      if self.eps[name] not in phase[name]:
        phase[name].append(self.eps[name])
    phase["angle"] = [min(phase["angle"][0], self.angle), max(phase["angle"][1], self.angle)]
    phase["output"] = max(phase["output"], round(abs(CS.steeringTorqueEps), 2))

    # the states that ask for steering end as soon as the power steering isn't ready any more
    if phase["state"] in (3, 4, 5) and self.eps["stat"] not in READY_STATES:
      self.finish("epsLeft")
      return []

    self.left -= 1
    if self.left <= 0:
      self.next_phase()
      if self.end is not None:
        return []
    if self.frame % 2:
      return []
    self.alive += 1
    return [spas11(self.phases[-1]["state"], self.start_angle, self.alive, self.phases[-1]["checksum"])]
