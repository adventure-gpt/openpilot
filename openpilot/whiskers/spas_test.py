"""Does the 2020 Sonata's power steering turn the wheel to an angle asked for with parking steering messages (SPAS11)? One test of a parked car
(WhiskersPilot), in a TEST VERSION ONLY, never merged into a version for driving.

The param WhiskersSpasTest is set over SSH while the car is off, and goes away when it is switched off again. Then, with the engine on: wheel about
straight, lever in Park, parking brake on, seat belt on, doors closed, foot on the brake, hands off the wheel. After three seconds of that it goes by itself
and takes at most 17 seconds.

It goes through the handshake that worked on 2026-12-31 (0, 3, 4, 5) with the angle that the wheel already has, asks for 4 degrees more, slowly and never
more than 1.5 degrees ahead of the wheel, then for the starting angle again, and cancels (7). A wheel 5 degrees from the start ends it.
A fault, a warning light, too much motor output, a hand on the wheel or a foot off the brake ends it for good: it cancels, then is silent.

panda checks by itself (HyundaiSafetyFlags.SPAS_TEST): Park, no wheel turning, foot on the brake, controls off, the angle within 2 degrees of the
wheel's, and states 3 to 5 only after the power steering said it is ready. The 5 degrees in all are checked only here.
"""
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_test
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog

PARAM = "WhiskersSpasTest"
RESULT = "WhiskersSpasTestResult"

SPAS11, MDPS11, SAS11 = 0x390, 0x381, 0x2B0
SENT, BLOCKED = 128, 192             # what panda adds to the bus of a message it sent, or refused

TARGET = 4.0                         # degrees from the start, to the left
REACHED = 0.5                        # this close is there
MAX_ANGLE = 5.0                      # degrees from the start, ends the test
MAX_DRIFT = 1.0                      # the other way, or before anything was asked for
MAX_LEAD = 1.5                       # degrees between what is asked for and the wheel; panda refuses more than 2
RATE = 2.0                           # degrees per second
STRAIGHT = 10.0                      # degrees, to begin
MAX_OUTPUT_IDLE = 2.0                # of the motor, 0 at rest
MAX_OUTPUT = 15.0                    # while turning. The strongest normal request (409) gave 15.1 to 15.3 on the parked car, 2026-12-30
READY = round(3.0 / DT_CTRL)
SILENT = round(0.5 / DT_CTRL)        # without MDPS11 or SAS11
CANCEL = round(0.5 / DT_CTRL)        # of state 7 after a stop
ATTEMPTS = 3                         # only while nothing but state 0 was sent

# name, state, seconds at most, what the power steering has to say at its end
PLAN = (("idle", 0, 2.0, 2), ("ready", 3, 1.0, 3), ("handshake", 4, 1.0, 4), ("hold", 5, 1.0, 5), ("turn", 5, 5.0, 5), ("back", 5, 5.0, 5),
        ("cancel", 7, 1.0, None))
MOVES = ("turn", "back")


def crc8(data: bytes, init: int, xor: int) -> int:
  crc = init
  for byte in data:
    crc ^= byte
    for _ in range(8):
      crc = ((crc << 1) ^ 0x1D) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
  return crc ^ xor


def spas11(state: int, angle: float, alive: int) -> CanData:
  raw = round(angle * 10) & 0xFFFF
  data = bytes([state & 0xF, raw & 0xFF, raw >> 8, 1 << 4, alive & 0xFF, 0])  # the 1 is CF_Spas_Mode_Seq
  # the checksum that this car's MDPS11 has, and that the power steering took on 2026-12-31. It leaves itself out
  return CanData(SPAS11, data[:5] + bytes([crc8(data[:5] + data[5:], 0xFF, 0xFF)]) + data[5:], 0)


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
    self.cancel = 0
    self.steered = False
    self.eps: dict[str, int] = {}
    self.angle: float | None = None
    self.silence = {MDPS11: SILENT, SAS11: SILENT}
    self.reset()

  def reset(self) -> None:
    self.running = False
    self.start_angle = 0.0
    self.command = 0.0
    self.reached = False
    self.step = -1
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
              "doors": not CS.doorOpen,
              "straight": self.running or (self.angle is not None and abs(self.angle) < STRAIGHT),
              "handsOff": not CS.steeringPressed, "openpilotOff": not enabled,
              "messages": CS.canValid and max(self.silence.values()) < SILENT}
    return [name for name, good in checks.items() if not good]

  def trouble(self, CS) -> str | None:
    if CS.steerFaultTemporary or CS.steerFaultPermanent:
      return "fault"
    if self.eps.get("warningLight"):
      return "warningLight"
    if self.running and self.angle is not None:
      moving = self.phases[-1]["name"] in (*MOVES, "cancel")
      if not -MAX_DRIFT <= round(self.angle - self.start_angle, 1) <= (MAX_ANGLE if moving else MAX_DRIFT):
        return "wheelMoved"
      if abs(CS.steeringTorqueEps) > (MAX_OUTPUT if moving else MAX_OUTPUT_IDLE):
        return "motorOutput"
    return None

  def finish(self, why: str) -> None:
    if self.steered and why not in ("done", "notReached"):  # those have cancelled already
      self.cancel = CANCEL
    self.end = why
    self.publish()
    self.running = False

  def publish(self) -> None:
    self.save({"end": self.end, "running": self.running, "missing": self.missing, "attempts": self.attempts, "startAngle": self.start_angle,
               "reached": self.reached,
               "eps": self.eps, "angle": self.angle, "phases": self.phases})

  def next_phase(self) -> None:
    if self.step >= 0 and PLAN[self.step][3] not in (None, self.eps["stat"]):
      self.finish("noReaction" if self.step == 0 else "epsLeft")
      return
    self.step += 1
    if self.step == len(PLAN):
      self.finish("done" if self.reached else "notReached")
      return
    name, state, seconds, _ = PLAN[self.step]
    self.left = round(seconds / DT_CTRL)
    self.steered |= state != 0
    self.phases.append({"name": name, "state": state, "sent": 0, "blocked": 0, "fromOthers": 0, "stat": [], "spasFunc": [], "lkasFunc": [],
                        "currMode": [], "angle": [self.angle, self.angle], "output": 0.0})
    self.publish()

  def aim(self, name: str) -> None:
    """The angle to ask for: slowly to the goal of this phase, never far from the wheel"""
    if name in MOVES:
      goal = self.start_angle + (TARGET if name == "turn" else 0.0)
      step = RATE * DT_CTRL
      self.command += min(max(goal - self.command, -step), step)
      self.command = min(max(self.command, self.angle - MAX_LEAD), self.angle + MAX_LEAD)
      self.command = min(max(self.command, self.start_angle), self.start_angle + TARGET)
      if abs(self.angle - goal) <= REACHED:
        self.reached |= name == "turn"
        self.left = 0
    elif name == "cancel":
      self.command = self.angle

  def update(self, CS, can, enabled: bool) -> list[CanData]:
    """Every 10 ms. CS: carState. Returns what to send"""
    self.frame += 1
    self.read(can)
    if self.end is not None:
      if self.cancel <= 0:
        return []
      self.cancel -= 1
      if self.cancel == 0:
        self.publish()
      if self.frame % 2 or max(self.silence.values()) >= SILENT:
        return []
      self.alive += 1
      return [spas11(7, self.angle, self.alive)]

    trouble = self.trouble(CS)
    if self.running and trouble is not None:
      self.finish(trouble)
      return []

    missing = self.lost(CS, enabled) + ([trouble] if trouble is not None else [])  # a fault while the engine starts only makes it wait
    if missing:
      changed = missing != self.missing
      self.missing, self.ready = missing, 0
      if self.running:
        if self.steered or self.attempts >= ATTEMPTS:
          self.finish("interrupted")
          return []
        self.running = False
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
      self.next_phase()

    phase = self.phases[-1]
    for name in ("stat", "spasFunc", "lkasFunc", "currMode"):
      if self.eps[name] not in phase[name]:
        phase[name].append(self.eps[name])
    phase["angle"] = [min(phase["angle"][0], self.angle), max(phase["angle"][1], self.angle)]
    phase["output"] = max(phase["output"], round(abs(CS.steeringTorqueEps), 2))

    # once it steers, the power steering has to keep saying so
    if phase["name"] in MOVES and self.eps["stat"] != 5:
      self.finish("epsLeft")
      return []

    self.aim(phase["name"])
    self.left -= 1
    if self.left <= 0:
      self.next_phase()
      if self.end is not None:
        return []
      self.aim(self.phases[-1]["name"])
    if self.frame % 2:
      return []
    self.alive += 1
    return [spas11(self.phases[-1]["state"], self.command, self.alive)]
