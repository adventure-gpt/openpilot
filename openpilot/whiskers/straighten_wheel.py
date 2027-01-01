"""Straightens the wheel of the parked car by itself (WhiskersPilot). On by default, WhiskersSpasStraighten. THE WHEEL TURNS BY ITSELF.

After a drive, once the lever is in Park: 1.5 seconds with the car standing, the engine running, the doors closed and no hand on the wheel, then the
power steering is asked for angles as in spas_steering.py, and the wheel goes to the middle. No foot on the brake. Only if it is more than 15 degrees off,
and once each time the lever goes to Park. If that hasn't begun after 20 seconds it doesn't any more: nobody expects it then.

It goes 32 degrees past the middle first and then back. Standing tires twist: on all three recorded parked runs (2026-12-31) the wheel, let go in the
middle or 5 degrees short of it, went back by itself to 32 degrees on the side it had come from. Going past the middle by that much straightens the tires,
too, and on the way back to the middle they only twist. That is a thought, not tried in the car yet: "rests" in the result says where the wheel ended up.
On slippery ground, where tires twist less, it should end up a little off, by half of that at most.

It ends at once, with state 7, which lets go, for: a hand, a door (somebody gets out, and may hold on to the wheel), the lever out of Park, Cancel, the
engine off, the car moving, a fault or a warning light, one message that panda refused, a wheel that doesn't follow (a curb), and after 10 seconds.
Nothing of that is tried again until the next time in Park. Only when the car moved, as it does when it settles on the lever after the brake is let go,
it may begin once more.

With the engine off it can't work: panda doesn't allow it, and the power steering isn't expected to have a motor then.

panda checks by itself (HyundaiSafetyFlags.SPAS_STRAIGHTEN): Park, no road wheel turning, engine running, controls off, no hand, and only toward the
middle or within 45 degrees of it. What happened is in WhiskersSpasStraightenResult, with the angle that the wheel came to rest at.
"""
import math
from collections import deque

from opendbc.car import DT_CTRL
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_straighten
from opendbc.car.structs import car
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.spas_steering import AGAIN, BLOCKED, EMS_366, FAILED, FIRST, LEFT, MDPS11, SILENT, SPAS11, STEP_MIN, SWING, spas11

STRAIGHTEN, STRAIGHTEN_RESULT = "WhiskersSpasStraighten", "WhiskersSpasStraightenResult"
ButtonType = car.CarState.ButtonEvent.Type

STILL = round(1.5 / DT_CTRL)         # with everything as it has to be, before it begins
GIVE_UP = round(20.0 / DT_CTRL)      # in Park
TRIES = 2
CROOKED = 15.0                       # degrees from the middle: less is straight enough
MAX_START = 450.0                    # degrees, panda's limit
PAST = 32.0                          # degrees past the middle, for the tires
MAX_OFFSET = 10.0                    # degrees of the wheel when the car goes straight. More is no offset. With PAST it stays within panda's 45
RATE = 90.0                          # degrees per second, as in the parked tests. panda: 125
ACCEL = 180.0                        # degrees per second^2. Without it a start swung the torque sensor to 144 of the 150 that count as a hand
HAND, LIGHT_HAND = 150.0, 100.0      # mean of the torque sensor over 0.1 s, as in spas_steering.py
ENGINE_RUNS = 400.0                  # rpm
PANDA_OFF = round(4.5 / DT_CTRL)     # panda takes up to 3 s to notice that openpilot disengaged, if it wasn't by the brake
ASK_MAX = round(1.0 / DT_CTRL)       # for the whole handshake. 0.16 s on the car
MAX_MOVED = 3.0                      # degrees during the handshake
MAX_TURN = round(10.0 / DT_CTRL)
MAX_AHEAD = 25.0                     # degrees from the wheel, never asked for more. panda: 30
MAX_BEHIND, BEHIND_FOR = 20.0, round(0.3 / DT_CTRL)
MAX_OUTPUT = 80.0                    # of the motor: 18 at most in the parked tests
MAX_WHEEL_RATE = 250.0               # degrees per second
REACHED, ARRIVE = 3.0, round(0.5 / DT_CTRL)
CANCEL_MIN, CANCEL_MAX = round(0.1 / DT_CTRL), round(1.0 / DT_CTRL)
RESTS = round(2.0 / DT_CTRL)         # after the end, for the result


def create(CP, params):
  """For card, after spas_steering.create(), before anything reads CarParams. None if it is off, angle steering is off, or for any other car"""
  if not params.get(STRAIGHTEN, return_default=True) or not allow_spas_straighten(CP):
    return None
  return StraightenWheel(lambda result: params.put(STRAIGHTEN_RESULT, result))


class StraightenWheel:
  def __init__(self, save=lambda result: None):
    self.save = save
    self.state = "off"               # off, wait, ask, turn, cancel
    self.drove = False               # the lever was out of Park since the last time
    self.tries = self.in_park = self.still = self.since = self.step = self.alive = self.frame = 0
    self.answers = FIRST
    self.stat = self.lamp = -1
    self.rpm = 0.0
    self.silence = {MDPS11: SILENT, EMS_366: SILENT}
    self.blocked = self.left = self.behind = self.arrived = 0
    self.torques: deque[float] = deque(maxlen=SWING)
    self.panda_off, self.disengaged = False, 0  # steps
    self.offset = 0.0
    self.start = self.command = self.speed = 0.0
    self.goals: list[float] = []
    self.again = False               # it may begin once more
    self.rests = 0
    self.result: dict = {}

  # *** for card ***

  @property
  def owns(self) -> bool:
    return self.state in ("ask", "turn", "cancel")

  @property
  def turns(self) -> bool:
    """For the screen: not before the power steering has taken it"""
    return self.state == "turn"

  def update(self, CS, CC, vp, can, busy: bool, paused: bool = False) -> list[CanData]:
    """Every 10 ms. CS: carState with the torque sensor itself, vp: vehicleParameters or None, can: (address, data, bus) of this step, busy: the usual angle
    steering is doing something, paused: only the steering is on, after braking. Returns what to send"""
    self.frame += 1
    self.since += 1
    try:
      self.read(CS, CC, vp, can, paused)
      self.look(CS, CC, busy, paused)
    except Exception:
      cloudlog.exception("straighten wheel failed")
      self.finish("error", CS)
    return self.sends(CS)

  def lost_control(self, CS) -> list[CanData]:
    """openpilot's controls don't answer any more: let go"""
    self.frame += 1
    self.since += 1
    self.finish("controls", CS)
    return self.sends(CS)

  # *** what the car says ***

  def read(self, CS, CC, vp, can, paused: bool) -> None:
    for address in self.silence:
      self.silence[address] += 1
    for address, dat, src in can:
      if address == MDPS11 and src == 0 and len(dat) == 8:
        v = int.from_bytes(dat, "little")
        self.stat, self.lamp, self.silence[MDPS11] = v >> 7 & 0xF, v & 3, 0
      elif address == EMS_366 and src == 0 and len(dat) == 7:
        self.rpm, self.silence[EMS_366] = int.from_bytes(dat[1:3], "little") / 4, 0
      elif address == SPAS11 and src == BLOCKED:
        self.blocked += 1
    self.torques.append(CS.steeringTorque)
    if vp is not None and math.isfinite(vp.angleOffsetDeg):
      self.offset = vp.angleOffsetDeg if abs(vp.angleOffsetDeg) <= MAX_OFFSET else 0.0
    on = CC.enabled or paused
    self.disengaged = 0 if on else self.disengaged + 1
    if CS.brakePressed and not paused:
      self.panda_off = True          # it ended everything in panda, too
    elif on:
      self.panda_off = False

  @property
  def hand(self) -> float:
    return abs(sum(self.torques)) / len(self.torques)

  def trouble(self, CS, on: bool) -> str | None:
    """What neither begins nor goes on"""
    checks = {"messages": CS.canValid and max(self.silence.values()) < SILENT, "moved": CS.standstill and CS.vEgo < 0.1, "engaged": not on,
              "engineOff": self.rpm > ENGINE_RUNS, "fault": not (CS.steerFaultTemporary or CS.steerFaultPermanent), "warningLight": self.lamp == 0}
    return next((name for name, good in checks.items() if not good), None)

  # *** the steps ***

  def look(self, CS, CC, busy: bool, paused: bool) -> None:
    gear = str(CS.gearShifter)
    self.rest(CS)
    if gear != "park":
      self.drove |= gear != "unknown"
      self.finish("park", CS)
    elif self.drove:
      self.drove = False
      if self.state == "off":
        self.state, self.tries, self.in_park, self.still, self.result = "wait", 0, 0, 0, {}
    self.in_park += 1

    if self.state in ("wait", "ask", "turn"):
      if CS.doorOpen:
        self.finish("door", CS)
      elif any(b.pressed and b.type.raw == ButtonType.cancel for b in CS.buttonEvents):
        self.finish("cancel", CS)
    trouble = self.trouble(CS, CC.enabled or paused)
    if self.state == "wait":
      self.wait(CS, trouble, busy)
    elif self.state in ("ask", "turn"):
      trouble = trouble or self.ends(CS)
      if trouble:
        self.finish(trouble, CS)
      elif self.state == "ask":
        self.ask(CS)
      else:
        self.turn(CS)

  def wait(self, CS, trouble: str | None, busy: bool) -> None:
    ready = not trouble and not busy and self.hand < LIGHT_HAND and abs(CS.steeringAngleDeg) <= MAX_START and \
            (self.panda_off or self.disengaged > PANDA_OFF)
    self.still = self.still + 1 if ready else 0
    if self.in_park > GIVE_UP:
      self.finish(trouble or "tooLate", CS)
    elif self.still >= STILL:
      if abs(CS.steeringAngleDeg - self.offset) <= CROOKED:
        self.finish("straight", CS)
        return
      self.tries += 1
      self.state, self.since, self.step, self.again = "ask", 0, 0, False
      self.answers = AGAIN if self.stat == 7 else FAILED if self.stat in (6, 8) else FIRST
      self.start = self.command = CS.steeringAngleDeg
      self.blocked = self.left = self.behind = self.arrived = 0
      self.speed = 0.0
      self.goals = [self.offset - math.copysign(PAST, self.start - self.offset), self.offset]
      cloudlog.event("straighten wheel", what="begins", angle=self.start, offset=self.offset, stat=self.stat)

  def ends(self, CS) -> str | None:
    """What only matters while it turns the wheel"""
    self.behind = self.behind + 1 if abs(self.command - CS.steeringAngleDeg) > MAX_BEHIND else 0
    if self.hand > HAND:
      return "hand"
    if self.blocked:
      return "pandaRefused"
    if abs(CS.steeringTorqueEps) > MAX_OUTPUT:
      return "motorOutput"
    if abs(CS.steeringRateDeg) > MAX_WHEEL_RATE:
      return "wheelSpeed"
    if self.behind > BEHIND_FOR:
      return "notFollowing"
    return None

  def ask(self, CS) -> None:
    self.command = CS.steeringAngleDeg
    if self.stat in self.answers[self.step][1] and self.since >= (self.step + 1) * STEP_MIN:
      self.step += 1
      if self.step == len(self.answers):
        self.state, self.since = "turn", 0
    elif self.since > ASK_MAX:
      self.finish(f"refusedAfter{self.answers[self.step][0]}", CS)
    if abs(CS.steeringAngleDeg - self.start) > MAX_MOVED:
      self.finish("wheelMoved", CS)

  def turn(self, CS) -> None:
    self.left = 0 if self.stat == 5 else self.left + 1
    if self.left > LEFT:
      self.finish("epsLeft", CS)
      return
    if self.since > MAX_TURN:
      self.finish("timeout", CS)
      return
    to_go = self.goals[0] - self.command
    fastest = math.copysign(min(RATE, math.sqrt(2 * ACCEL * abs(to_go))), to_go)
    self.speed += max(-ACCEL * DT_CTRL, min(ACCEL * DT_CTRL, fastest - self.speed))
    self.command += math.copysign(min(abs(self.speed) * DT_CTRL, abs(to_go)), to_go)
    self.command = max(CS.steeringAngleDeg - MAX_AHEAD, min(CS.steeringAngleDeg + MAX_AHEAD, self.command))
    if abs(self.goals[0] - self.command) < 0.05:
      self.speed = 0.0
      self.arrived += 1
      if abs(CS.steeringAngleDeg - self.goals[0]) <= REACHED or self.arrived > ARRIVE:
        self.goals.pop(0)
        self.arrived = 0
        if not self.goals:
          self.finish("done", CS)

  def finish(self, why: str, CS) -> None:
    """Lets go if it had begun, and it is over for this time in Park"""
    if self.state not in ("wait", "ask", "turn"):
      return
    began = self.state != "wait"
    self.again = began and why == "moved" and self.tries < TRIES
    self.result = {"end": why, "tries": self.tries, "start": round(self.start, 1) if self.tries else None, "offset": round(self.offset, 1),
                   "angle": round(CS.steeringAngleDeg, 1), "seconds": round(self.since * DT_CTRL, 2) if began else 0.0, "stat": self.stat}
    self.state, self.since = "cancel" if began else "off", 0
    self.rests = RESTS
    cloudlog.event("straighten wheel", what="ends", **self.result)
    self.save(self.result)

  def rest(self, CS) -> None:
    """Where the wheel is after it was let go"""
    self.rests = max(0, self.rests - 1)
    if self.rests == 1 and self.state == "off" and self.tries:
      self.result["rests"] = round(CS.steeringAngleDeg, 1)
      cloudlog.event("straighten wheel", what="rests", angle=self.result["rests"])
      self.save(self.result)

  def sends(self, CS) -> list[CanData]:
    if self.state == "cancel" and self.since > CANCEL_MIN and (self.stat == 7 or self.since > CANCEL_MAX):
      self.state, self.still = "wait" if self.again else "off", 0
    first = self.state == "cancel" and self.since == 0
    if not self.owns or (self.frame % 2 and not first):
      return []
    self.alive += 1
    if self.state == "cancel":
      return [spas11(7, CS.steeringAngleDeg, self.alive)]
    return [spas11(5 if self.state == "turn" else self.answers[self.step][0], self.command, self.alive)]
