"""TEST VERSION ONLY: turns the wheel of the parked car from lock to lock by angle (WhiskersPilot). THE WHEEL TURNS BY ITSELF.

Switched on with "SPAS Parked Lock Test" (Settings, Developer), read when card starts. Then, with the car running: lever in Park, parking brake on, foot on
the brake, doors closed, seat belt on, wheel about straight, hands off. After five seconds of that it goes by itself: left in steps up to 420 degrees, back
to 0, right up to 420 degrees, back to 0, and state 7 (cancel). The steps, rates and handshake are those of the test that went from lock to lock on
2026-12-31 (branch whiskerspilot-spas-angle-test, started over SSH).

One run each time it is switched on: the setting goes off as the run begins, so nothing repeats, also after a crash. Once it has begun, a hand on the wheel,
letting go of the brake, Cancel, a fault, a warning light or any other lost condition ends it for good with state 7. Waiting, it gives up when the car
drives off or after ten minutes. Once the car leaves Park after the test, card goes back to the usual angle steering.

panda checks by itself (HyundaiSafetyFlags.SPAS_TEST): Park, no road wheel turning, foot on the brake, controls off, states 3 to 5 only after the power
steering said it is ready, the angle starting at the wheel's, small steps, within 450 degrees. State 7 always passes.
What happened is in WhiskersSpasTestResult. How to do it: docs/whiskerspilot/SPAS-PARKED-LOCK-TEST.md
"""
from opendbc.car import DT_CTRL
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_test
from opendbc.car.structs import car
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.spas_steering import BLOCKED, MDPS11, PANDA_MPH, SENT, SPAS11, spas11
from openpilot.whiskers.spas_sweep_test import SWEEP

PARKED, PARKED_RESULT = "WhiskersSpasParkedTest", "WhiskersSpasTestResult"
PARKED_HOLD = "WhiskersSpasParkedHold"
SAS11 = 0x2B0
ButtonType = car.CarState.ButtonEvent.Type

READY = round(5.0 / DT_CTRL)         # all conditions, before it goes
GIVE_UP = round(600.0 / DT_CTRL)     # waiting
DRIVES = 1.0                         # m/s
MAX_START = 45.0                     # degrees from straight. Released after a test, the twisted tires took the wheel to -32
MAX_MOVED = 3.0                      # degrees during the handshake
MAX_OUTPUT = 80.0                    # of the motor: 14 at most in the test of 2026-12-31, a driver who turns the wheel of the standing car up to 94
MAX_RATE = 250.0                     # degrees per second
MAX_BEHIND = 25.0                    # degrees between asked and wheel: it was 4.3 at most, and panda refuses from 30 on
MAX_BLOCKED = 3                      # messages that panda refused, in one phase
SILENT = round(0.5 / DT_CTRL)        # without MDPS11 or SAS11
REACHED = 3.0                        # degrees
MAX_WAIT = round(3.0 / DT_CTRL)      # for the wheel, after the angle asked for has arrived
AT_LOCK = 380.0                      # degrees, where a wheel that goes no farther has got to its lock
CANCEL = round(1.0 / DT_CTRL)

# state, seconds
IDLE = ((0, 0.5), (1, 0.5), (2, 1.0))
HANDSHAKE = ((3, 0.5), (4, 0.5), (5, 1.0))
READY_STATES = (2, 3, 4, 5)
AGAIN = round(0.4 / DT_CTRL)         # after an earlier 7 it only gets ready when it is told 3

# degrees at the wheel, degrees per second, seconds to hold it
FULL = 420.0
LEFT = ((10, 30, 1.0), (30, 30, 1.0), (90, 90, 1.0), (180, 90, 1.0), (360, 90, 1.0), (FULL, 90, 2.0), (0, 90, 1.0))
STEPS = (*(("LEFT", *step) for step in LEFT), *(("RIGHT", -angle, rate, hold) for angle, rate, hold in LEFT))
# gentler on the tires: 10 degrees to the left, held for a minute, and back. Long enough for a fault of the power steering, which takes 5 s
HOLD_STEPS = (("LEFT", 10, 30, 60.0), ("LEFT", 0, 30, 1.0))


def create(CP, params):
  """For card, before anything reads CarParams. None if the test is off, or for any other car. With both tests on, this is the one"""
  if not params.get_bool(PARKED) or not allow_spas_test(CP, PANDA_MPH):
    return None
  params.put_bool(SWEEP, False)
  hold = params.get_bool(PARKED_HOLD)
  cloudlog.event("spas parked test on", hold=hold)
  return ParkedTest(lambda result: params.put(PARKED_RESULT, result), lambda: params.put_bool(PARKED, False), HOLD_STEPS if hold else STEPS)


class ParkedTest:
  # for card, as SpasSteering has them
  by_angle = take_over = dropped = cannot_follow = False
  status, why, state, again_in_seconds = "unknown", "none", "off", 0

  def __init__(self, save=lambda result: None, switch_off=lambda: None, steps=STEPS):
    self.save, self.switch_off = save, switch_off
    self.ended: str | None = None
    self.running = False
    self.missing: list[str] = ["messages"]
    self.ready = self.frame = self.alive = self.cancel = 0
    self.eps: dict[str, int] = {}
    self.angle: float | None = None
    self.silence = {MDPS11: SILENT, SAS11: SILENT}
    self.start_angle = self.command = 0.0
    self.handshake = False
    self.plan: list[tuple[int, int]] = []
    self.steps = list(steps)
    self.step: tuple[str, float, float, float] | None = None
    self.in_phase = self.left = self.waited = self.held = self.blocked = 0
    self.phases: list[dict] = []
    self.reached = {"LEFT": 0.0, "RIGHT": 0.0}  # degrees

  # *** for card ***

  @property
  def owns(self) -> bool:
    return self.running or self.cancel > 0

  @property
  def over(self) -> bool:
    """Ended, and the power steering has been told"""
    return self.ended is not None and self.cancel <= 0

  @property
  def urgent(self) -> bool:
    """The wheel turns, or is about to"""
    return self.ended is None and (self.running or self.ready > 0)

  @property
  def text(self) -> tuple[str, str]:
    """What the screen says"""
    if self.ended == "done":
      return "Parked Lock Test Done", f"Left {self.reached['LEFT']:.0f}°, right {self.reached['RIGHT']:.0f}°. The wheel is yours"
    if self.ended is not None:
      return "Parked Lock Test Ended", f"{WHY.get(self.ended, self.ended)}. Again: Settings, Developer"
    if self.running:
      if self.step is None:
        return "Parked Lock Test: Starting", "The wheel turns by itself. Hands off, hold the brake"
      side, target, _, _ = self.step
      where = f"{side} {abs(target):.0f}°" if target else f"{side} Done, Back to 0°"
      return f"Parked Lock Test: {where}", "The wheel turns by itself. Hands off, hold the brake"
    if self.ready:
      return f"Wheel Turns by Itself in {max(1, round((READY - self.ready) * DT_CTRL + 0.49))}", "Hands off, hold the brake. Touch the wheel to stop"
    return "Parked Lock Test: Armed", MISSING[self.missing[0]] if self.missing else "Hands off, hold the brake"

  def see_hand(self, CS) -> None:
    pass                             # the torque sensor as it is

  def give_back(self, CS) -> None:
    pass

  def tell_torque(self, controller) -> None:
    pass                             # torque is as always

  def update(self, CS, CC, vp, can, torque_taken: bool, paused: bool = False, model=None, stop: float | None = None,
             delay: float | None = None) -> list[CanData]:
    """Every 10 ms. CS: carState, can: (address, data, bus) of this step. Returns what to send"""
    self.frame += 1
    if self.ended is None:
      try:
        self.read(can)
        sends = self.test(CS, CC.enabled)
        if self.ended is None:
          return sends
      except Exception:
        cloudlog.exception("spas parked test failed")
        self.finish("error")
    return self.send_cancel(CS)

  def lost_control(self, CS) -> list[CanData]:
    """openpilot's controls don't answer any more: let go"""
    self.frame += 1
    if self.running:
      self.finish("controls")
    self.ready = 0
    return self.send_cancel(CS)

  # *** what the car says ***

  def read(self, can) -> None:
    for address in self.silence:
      self.silence[address] += 1
    for address, dat, src in can:
      if address == MDPS11 and src == 0 and len(dat) == 8:
        v = int.from_bytes(dat, "little")
        self.eps = {"stat": v >> 7 & 0xF, "spasFunc": v >> 57 & 1, "lkasFunc": v >> 58 & 1, "currMode": v >> 59 & 3, "warningLight": v & 3}
        self.silence[MDPS11] = 0
      elif address == SAS11 and src == 0 and len(dat) >= 2:
        self.angle = int.from_bytes(dat[:2], "little", signed=True) / 10
        self.silence[SAS11] = 0
      elif address == SPAS11 and self.phases:
        self.phases[-1][{SENT: "sent", BLOCKED: "blocked"}.get(src, "fromOthers")] += 1
        self.blocked += src == BLOCKED

  def lost(self, CS, enabled: bool) -> list[str]:
    checks = {"messages": CS.canValid and max(self.silence.values()) < SILENT, "park": str(CS.gearShifter) == "park",
              "standing": CS.standstill and CS.vEgo < 0.1, "openpilotOff": not enabled, "doors": not CS.doorOpen, "seatBelt": not CS.seatbeltUnlatched,
              "parkingBrake": CS.parkingBrake, "brakePedal": CS.brakePressed,
              "wheelStraight": self.running or (self.angle is not None and abs(self.angle) <= MAX_START), "hand": not CS.steeringPressed}
    return [name for name, good in checks.items() if not good]

  def trouble(self, CS) -> str | None:
    if CS.steerFaultTemporary or CS.steerFaultPermanent:
      return "fault"
    if self.eps.get("warningLight"):
      return "warningLight"
    if self.running:
      assert self.angle is not None
      if self.blocked >= MAX_BLOCKED:
        return "pandaRefused"
      if abs(CS.steeringTorqueEps) > MAX_OUTPUT:
        return "motorOutput"
      if abs(CS.steeringRateDeg) > MAX_RATE:
        return "wheelSpeed"
      if self.step is None and abs(self.angle - self.start_angle) > MAX_MOVED:
        return "wheelMoved"
      if self.step is not None and abs(self.angle - self.command) > MAX_BEHIND:
        return "notFollowing"
    return None

  # *** the test ***

  def publish(self) -> None:
    self.save({"end": self.ended, "running": self.running, "missing": self.missing, "startAngle": self.start_angle, "eps": self.eps, "angle": self.angle,
               "reached": self.reached, "phases": self.phases})

  def finish(self, why: str) -> None:
    self.ended = why
    self.cancel = CANCEL if self.running else 0
    self.running = False
    self.switch_off()
    self.publish()
    cloudlog.event("spas parked test ended", why=why)

  def test(self, CS, enabled: bool) -> list[CanData]:
    trouble = self.trouble(CS)
    missing = self.lost(CS, enabled)
    if any(b.pressed and b.type.raw == ButtonType.cancel for b in CS.buttonEvents):
      self.finish("cancel")
    elif self.running and (trouble or missing):  # never goes on by itself
      self.missing = missing
      self.finish(trouble or missing[0])
    elif not self.running:
      self.missing = [trouble, *missing] if trouble else missing
      self.ready = 0 if self.missing else self.ready + 1
      if CS.canValid and CS.vEgo > DRIVES:
        self.finish("droveOff")
      elif self.frame > GIVE_UP and not self.ready:
        self.finish("tooLate")
      elif self.ready >= READY:
        self.begin()
    if not self.running:
      return []

    assert self.angle is not None
    self.in_phase += 1
    phase = self.phases[-1]
    stat = self.eps["stat"]
    if stat not in phase["stat"]:
      phase["stat"].append(stat)
    phase["angle"] = [min(phase["angle"][0], self.angle), max(phase["angle"][1], self.angle)]
    phase["last"] = self.angle
    phase["rate"] = max(phase["rate"], round(abs(CS.steeringRateDeg), 1))
    phase["output"] = max(phase["output"], round(abs(CS.steeringTorqueEps), 2))
    phase["hand"] = max(phase["hand"], round(abs(CS.steeringTorque)))
    if phase["state"] in (3, 4, 5) and stat not in READY_STATES and not (phase["state"] == 3 and stat == 7 and self.in_phase < AGAIN):
      self.finish("epsLeft")
      return []

    if self.turn() if self.step is not None else self.in_phase >= self.left:
      self.next_phase()
    if not self.running or self.frame % 2:
      return []
    self.alive += 1
    return [spas11(self.phases[-1]["state"], self.command, self.alive)]

  def begin(self) -> None:
    assert self.angle is not None
    self.switch_off()  # one run, whatever happens from here on
    self.running = True
    self.start_angle = self.command = self.angle
    if self.eps["stat"] == 7:
      self.ask()
    else:
      self.plan = [(state, round(seconds / DT_CTRL)) for state, seconds in IDLE]
    self.next_phase()

  def ask(self) -> None:
    self.handshake = True
    self.plan = [(state, round(seconds / DT_CTRL)) for state, seconds in HANDSHAKE]

  def next_phase(self) -> None:
    if self.phases and not self.handshake and self.eps["stat"] in READY_STATES:
      self.ask()
    if not self.plan:
      if not self.handshake:
        self.finish("noReaction")
        return
      if not self.steps:
        self.finish("done")
        return
      self.step = self.steps.pop(0)
      self.waited = self.held = 0
      self.plan = [(5, 0)]
    state, self.left = self.plan.pop(0)
    self.in_phase = self.blocked = 0
    self.phases.append({"state": state, "target": self.step and self.step[1], "reached": None, "sent": 0, "blocked": 0, "fromOthers": 0, "stat": [],
                        "angle": [self.angle, self.angle], "last": self.angle, "output": 0.0, "rate": 0.0, "hand": 0})
    self.publish()

  def turn(self) -> bool:
    """Every 10 ms of a step. True when it is over"""
    assert self.step is not None and self.angle is not None
    side, target, rate, hold = self.step
    self.reached[side] = max(self.reached[side], self.angle if side == "LEFT" else -self.angle)
    self.command += max(-rate * DT_CTRL, min(rate * DT_CTRL, target - self.command))
    if abs(self.command - target) > 0.01:
      return False
    self.waited += 1
    at_lock = self.waited > MAX_WAIT and abs(target) == FULL and self.angle * target > 0 and abs(self.angle) > AT_LOCK
    if self.held or abs(self.angle - target) <= REACHED or at_lock:
      if not self.held:
        self.phases[-1]["reached"] = round(self.waited * DT_CTRL, 2)  # seconds after the angle asked for
      self.held += 1
    elif self.waited > MAX_WAIT:
      self.finish("notReached")
    return self.held > round(hold / DT_CTRL)

  def send_cancel(self, CS) -> list[CanData]:
    if self.cancel <= 0:
      return []
    self.cancel -= 1
    if self.cancel == 0:
      self.publish()
    if self.frame % 2:
      return []
    self.alive += 1
    return [spas11(7, CS.steeringAngleDeg, self.alive)]


MISSING = {
  "messages": "Waiting for the car", "park": "Put the lever in Park", "standing": "The car has to stand still", "openpilotOff": "Disengage first",
  "doors": "Close all doors", "seatBelt": "Seat belt on", "parkingBrake": "Parking brake on", "brakePedal": "Hold the brake pedal",
  "wheelStraight": "Straighten the wheel, then hands off", "hand": "Hands off the wheel", "fault": "Waiting: steering fault",
  "warningLight": "Waiting: steering warning light"}
WHY = {
  "hand": "Your hand on the wheel", "brakePedal": "Brake let go", "parkingBrake": "Parking brake off", "park": "Left Park", "doors": "A door opened",
  "seatBelt": "Seat belt off", "standing": "The car moved", "messages": "No messages from the car", "openpilotOff": "WhiskersPilot engaged",
  "cancel": "Cancel pressed", "fault": "Steering fault", "warningLight": "Steering warning light", "pandaRefused": "panda refused",
  "motorOutput": "Motor too strong", "wheelSpeed": "Wheel too fast", "wheelMoved": "Wheel moved early", "notFollowing": "Wheel didn't follow",
  "notReached": "Wheel didn't get there", "epsLeft": "Power steering let go", "noReaction": "Power steering didn't answer", "error": "Software error",
  "controls": "Controls stopped", "droveOff": "You drove off", "tooLate": "Ten minutes over"}
