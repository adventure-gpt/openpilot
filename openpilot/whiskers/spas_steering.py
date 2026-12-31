"""Steering the 2020 Sonata by angle: parking steering messages (SPAS11) instead of torque (WhiskersPilot). On by default, WhiskersSpasSteering.

The angle of openpilot's path is asked for in state 5, after a handshake that the power steering has to answer step by step. The usual torque steers whenever
angle steering doesn't: before the handshake, in a tight turn without the driver's gas, with the driver's hand on the wheel, after the power steering has
said no. So a power steering that takes no angle, or none at speed, leaves a car that steers as it always did.

State 7 lets go. The power steering stays at 7 then, and refuses a new request (0): shown in Park, 2026-12-31. The parking steering of an older Hyundai fork
answers 7 with 3, "get ready again", and goes on with 4 and 5. That is what is done here. If this one doesn't take that, torque steers until the car is
switched off. Nobody had tried torque after a 7 either, so it is watched: the car says whether it takes it (CF_Mdps_ToiActive). If not, openpilot
disengages and tells the driver.

It is only asked while the speed that the power steering hears, the engine computer's 0x366, is 0: it took the angle then, and refused it at 3 km/h and
more (every try of 2026-12-31). So while the car stands, engaged, or in the first moment of driving off. Once taken it goes on as fast as the power
steering lets it. After the driver's hand it begins again at the next stop.

It has the strength for turns that torque can't make. So it begins only with the wheel near the middle, and goes past TURN_ANGLE only after the driver has
held the gas for GO_SECONDS, as Try Tight Turns does (route_turn.py), not long ago and with the turn signal on toward that side: that says that the way is
clear, and that the turn is meant. Without it torque steers on, as it always did. Pause Steering on Signal ends it below its speed, as it does torque.

No speed is ever faked. panda checks by itself: hyundai_spas_tx_allowed in opendbc's safety/modes/hyundai.h. What happened, by speed: WhiskersSpasResult.
"""
import math
from types import SimpleNamespace

from opendbc.car import DT_CTRL
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_test
from opendbc.car.lateral import AngleSteeringLimitsVM, apply_steer_angle_limits_vm
from opendbc.car.vehicle_model import VehicleModel
from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.route_turn import GO_SECONDS

ON, RESULT = "WhiskersSpasSteering", "WhiskersSpasResult"

SPAS11, MDPS11, EMS_366 = 0x390, 0x381, 0x366
SENT, BLOCKED = 128, 192             # what panda adds to the bus of a message it sent, or refused

MAX_ANGLE = 420.0                    # degrees, the lock is at about 474
LIMITS = SimpleNamespace(ANGLE_LIMITS=AngleSteeringLimitsVM(MAX_ANGLE, MAX_ANGLE_RATE=2.0), STEER_STEP=2)  # 100 degrees per second, as tried on the car
# what is sent, and what the power steering has to say then
FIRST = ((0, (2, 3, 4, 5)), (3, (3,)), (4, (4,)), (5, (5,)))
AGAIN = ((3, (3,)), (4, (4,)), (5, (5,)))  # from 7
FAILED = ((2, (2,)), (3, (3,)), (4, (4,)), (5, (5,)))  # from 6 and 8, as the fork
STEP_MIN, ASK_MAX = round(0.03 / DT_CTRL), round(0.3 / DT_CTRL)  # the whole handshake took 0.16 s on the car. Nothing steers meanwhile
LEFT = round(0.04 / DT_CTRL)         # out of state 5 for longer than that: it doesn't steer any more
CANCEL_MIN, CANCEL_MAX = round(0.1 / DT_CTRL), round(1.0 / DT_CTRL)
MAX_BEHIND = 20.0                    # degrees between the angle asked for and the wheel's, for 0.3 s. With speed less: what 0.5 m/s^2 sideways takes
MIN_BEHIND = 3.0
BEHIND_ACCEL = 0.5
MAX_AHEAD = 5.0                      # degrees more than that are never asked for. panda: 30
BEHIND = round(0.3 / DT_CTRL)
MAX_BLOCKED = 3                      # messages that panda refused, in one go at steering
HANDS_OFF = round(1.0 / DT_CTRL)     # before it steers again
MAX_REFUSED = 3                      # per start of the car. Torque after that
WAIT_AFTER_REFUSED = round(5.0 / DT_CTRL)
TRY_FASTER = round(60.0 / DT_CTRL)   # after that it may be asked at any speed again
MAX_DROPPED = 2                      # after it has let go that often while rolling, it stays below that speed until the car is switched off
AFTER_PAUSE = round(0.2 / DT_CTRL)
SILENT = round(0.3 / DT_CTRL)        # without MDPS11
ASK_BELOW = 3.5                      # m/s, whatever 0x366 says
HEARD_AGE = round(0.1 / DT_CTRL)     # 0x366 comes every 10 ms
TURN_ANGLE = 90.0                    # degrees at the wheel. Faster than some 20 mph no bend needs more
GO = round(GO_SECONDS / DT_CTRL)
GO_LASTS = round(10.0 / DT_CTRL)     # until the turn begins
GO_BELOW = 9.0                       # m/s, 20 mph: gas given above it was for the road
HOLD_BELOW = 0.5                     # m/s. controlsd steers from 0.3 on
NO_TORQUE = round(0.5 / DT_CTRL)     # torque asked for, and the car says it doesn't take it
TELL = round(2.0 / DT_CTRL)
WARN = round(1.0 / DT_CTRL)
WARN_ABOVE = 2.0                     # m/s
STRAIGHT_ACCEL = 0.5                 # m/s^2 sideways. Where it is straight, angle steering may begin, and end without a word
STRAIGHT_ANGLE = 25.0                # degrees of the wheel, a bend of 90 m: for walking pace, where even a tight turn takes little sideways


def crc8(data: bytes) -> int:
  crc = 0xFF
  for byte in data:
    crc ^= byte
    for _ in range(8):
      crc = ((crc << 1) ^ 0x1D) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
  return crc ^ 0xFF


def spas11(state: int, angle: float, alive: int) -> CanData:
  raw = round(angle * 10) & 0xFFFF
  data = bytes([state & 0xF, raw & 0xFF, raw >> 8, 1 << 4, alive & 0xFF])
  return CanData(SPAS11, data + bytes([crc8(data + b"\0"), 0]), 0)


def create(CP, params):
  """For card, before anything reads CarParams. None if it's switched off, or for any other car"""
  if not params.get(ON, return_default=True) or not allow_spas_test(CP, 90):
    return None
  cloudlog.event("spas steering on")
  return SpasSteering(CP, lambda result: params.put(RESULT, result))


class SpasSteering:
  def __init__(self, CP, save=lambda result: None):
    self.save = save
    self.VM, self.VM_limits = VehicleModel(CP), VehicleModel(CP)
    self.state = "off"               # off, ask, steer, cancel
    self.frame = self.alive = self.since = self.step = self.left = self.behind = self.blocked = 0
    self.answers = FIRST
    self.stat = self.lamp = -1
    self.silence = SILENT
    self.heard, self.heard_age = -1, HEARD_AGE  # km/h in 0x366
    self.command = 0.0
    self.hands_off = 0
    self.gas = 0                     # steps that the driver has held it
    self.go_left = 0                 # steps for which that, held long enough, still counts
    self.turning = 0                 # the side of a tight turn that may be driven: 1 left, -1 right
    self.refused = self.wait = 0
    self.max_speed = math.inf        # m/s, lower after the power steering said no or left by itself while rolling
    self.used = False
    self.tried_here = False          # refused at this stop: once is enough
    self.ended = False               # and whether the torque is taken after it isn't known yet
    self.dropped_times = self.faster = 0
    self.not_paused = 0
    self.no_torque = self.tell = self.warn = self.asked = 0
    self.counts = {"sent": 0, "blocked": 0, "fromOthers": 0}
    self.events: list[dict] = []
    self.speeds: dict[str, dict] = {}

  # *** what the car says ***

  def read(self, can) -> None:
    self.silence += 1
    self.heard_age += 1
    for address, dat, src in can:
      if address == MDPS11 and src == 0 and len(dat) == 8:
        v = int.from_bytes(dat, "little")
        self.stat, self.lamp = v >> 7 & 0xF, v & 3
        self.silence = 0
      elif address == EMS_366 and src == 0 and len(dat) == 7:
        self.heard, self.heard_age = dat[5], 0
      elif address == SPAS11:
        self.counts[{SENT: "sent", BLOCKED: "blocked"}.get(src, "fromOthers")] += 1
        self.blocked += src == BLOCKED

  def note(self, what: str, CS) -> None:
    self.events = [*self.events, {"t": round(self.frame * DT_CTRL, 2), "what": what, "mph": round(CS.vEgo * CV.MS_TO_MPH, 1), "stat": self.stat,
                                  "angle": round(CS.steeringAngleDeg, 1), "command": round(self.command, 1), "hand": round(CS.steeringTorque),
                                  "heardKph": self.heard if self.heard_age < HEARD_AGE else None, "refusedBefore": self.refused}][-100:]
    cloudlog.event("spas steering", what=what, stat=self.stat, speed=CS.vEgo)
    self.publish()

  def publish(self) -> None:
    self.save({"state": self.state, "stat": self.stat, "refused": self.refused, "counts": self.counts, "speeds": self.speeds, "events": self.events,
               "maxMph": None if math.isinf(self.max_speed) else round(self.max_speed * CV.MS_TO_MPH, 1)})

  def by_speed(self, CS) -> None:
    low = int(CS.vEgo * CV.MS_TO_MPH // 5 * 5)
    s = self.speeds.setdefault(f"{low}-{low + 5}", {"seconds": 0.0, "maxBehind": 0.0, "maxAngle": 0.0, "maxHand": 0.0})
    s["seconds"] = round(s["seconds"] + DT_CTRL, 2)
    for name, value in (("maxBehind", self.command - CS.steeringAngleDeg), ("maxAngle", CS.steeringAngleDeg), ("maxHand", CS.steeringTorque)):
      s[name] = max(s[name], round(abs(float(value)), 1))

  # *** the handshake, steering, and the cancel ***

  def may_be_behind(self, CS) -> float:
    """Degrees that the wheel may be away from the angle asked for"""
    v = max(CS.vEgoRaw, 1.0)
    return max(MIN_BEHIND, min(MAX_BEHIND, math.degrees(self.VM_limits.get_steer_from_curvature(BEHIND_ACCEL / v ** 2, v, 0.0))))

  def go(self, state: str) -> None:
    self.state, self.since, self.step, self.left, self.behind = state, 0, 0, 0, 0
    self.ended = state == "cancel" or (state == "off" and self.ended)
    if state == "ask":
      self.blocked = self.asked = 0
      self.answers = AGAIN if self.stat == 7 else FAILED if self.stat in (6, 8) else FIRST

  def said_no(self, what: str, CS) -> None:
    if what != "pandaRefused" and CS.vEgo > 3.0:  # perhaps only at this speed: try again slower
      self.max_speed = min(self.max_speed, 0.8 * CS.vEgo)
      self.dropped_times += self.state == "steer"
      self.faster = TRY_FASTER
    else:
      self.refused += 1
    self.tried_here = True
    self.note(what, CS)
    self.wait = WAIT_AFTER_REFUSED
    self.go("cancel")

  def machine(self, want: bool, target: float, CS) -> list[CanData]:
    """Every 10 ms. target: degrees at the wheel"""
    self.since += 1
    if self.state == "off" and want:
      self.go("ask")
      self.used = True
      self.note("ask", CS)
    elif self.state in ("ask", "steer") and not want:
      self.note("cancel", CS)
      self.go("cancel")
    elif self.state in ("ask", "steer") and self.blocked >= MAX_BLOCKED:
      self.said_no("pandaRefused", CS)

    may_be_behind = self.may_be_behind(CS)
    if self.state == "ask":
      self.command = CS.steeringAngleDeg
      self.asked += 1
      if self.stat in self.answers[self.step][1] and self.since >= STEP_MIN:
        self.since, self.step = 0, self.step + 1
        if self.step == len(self.answers):
          self.go("steer")
          self.note("steers", CS)
      elif self.asked > ASK_MAX:
        self.said_no(f"refusedAfter{self.answers[self.step][0]}", CS)
    elif self.state == "steer":
      self.left = 0 if self.stat == 5 else self.left + 1
      self.behind = self.behind + 1 if abs(self.command - CS.steeringAngleDeg) > may_be_behind else 0
      if self.left > LEFT:
        self.said_no("epsLeft", CS)
      elif self.behind > BEHIND:
        self.said_no("notFollowing", CS)
    elif self.state == "cancel" and self.since > CANCEL_MIN and (self.stat == 7 or self.since > CANCEL_MAX):
      self.go("off")

    if self.state == "off" or self.frame % 2:
      return []
    self.alive += 1
    if self.state == "cancel":
      return [spas11(7, CS.steeringAngleDeg, self.alive)]
    if self.state == "ask":
      return [spas11(self.answers[self.step][0], self.command, self.alive)]
    self.command = apply_steer_angle_limits_vm(target, self.command, CS.vEgoRaw, CS.steeringAngleDeg, True, LIMITS, self.VM_limits)
    ahead = may_be_behind + MAX_AHEAD
    self.command = max(CS.steeringAngleDeg - ahead, min(CS.steeringAngleDeg + ahead, self.command))
    return [spas11(5, self.command, self.alive)]

  @property
  def owns(self) -> bool:
    """Whether the usual torque has to stay away. panda refuses both together, and for the time of one message after the last state 5"""
    return self.state in ("ask", "steer") or (self.state == "cancel" and self.since < 3)

  @property
  def take_over(self) -> bool:
    """Neither angle nor torque: card makes a steering fault of it, openpilot disengages"""
    return self.tell > 0

  @property
  def dropped(self) -> bool:
    """Angle steering has just ended by itself while rolling, and not on a straight road. Torque takes over from nothing: the driver is told"""
    return self.warn > 0

  def lost_control(self, CS) -> list[CanData]:
    """openpilot's controls don't answer any more: let go"""
    self.frame += 1
    return self.machine(False, 0.0, CS)

  def path(self, CS, curvature: float, vp) -> float:
    self.VM.update_params(max(vp.stiffnessFactor, 0.1), max(vp.steerRatio, 0.1))
    return math.degrees(self.VM.get_steer_from_curvature(-curvature, CS.vEgo, vp.roll)) + vp.angleOffsetDeg

  def update(self, CS, CC, vp, can, torque_taken: bool, paused: bool = False) -> list[CanData]:
    """Every 10 ms. CS: carState, CC: carControl, vp: vehicleParameters or None if it isn't valid, can: (address, data, bus) of this step,
    torque_taken: CF_Mdps_ToiActive, paused: only the steering is on, after braking. panda takes no angle then. Returns what to send"""
    self.frame += 1
    self.read(can)
    self.wait = max(0, self.wait - 1)
    self.not_paused = 0 if paused else self.not_paused + 1
    self.faster = max(0, self.faster - 1)
    if not self.faster and self.dropped_times < MAX_DROPPED:
      self.max_speed = math.inf
    self.tell = max(0, self.tell - 1)
    self.warn = max(0, self.warn - 1)
    self.no_torque = self.no_torque + 1 if self.used and CC.latActive and not self.owns and not torque_taken else 0
    if self.no_torque > NO_TORQUE:
      self.note("noTorque", CS)
      self.ended = False
      self.no_torque, self.tell = 0, TELL
    elif self.ended and torque_taken and CC.latActive and not self.owns:
      self.note("torqueTaken", CS)
      self.ended = False

    self.hands_off = 0 if CS.steeringPressed else self.hands_off + 1
    self.tried_here = self.tried_here and self.heard == 0
    self.gas = self.gas + 1 if CS.gasPressed and not CS.brakePressed else 0
    self.go_left = GO_LASTS if self.gas >= GO else max(0, self.go_left - 1)
    if CS.brakePressed or (CS.vEgo < 0.3 and not self.gas):
      self.go_left = self.turning = 0
    elif CS.vEgo > GO_BELOW:
      self.go_left = self.gas = 0
    slow = CS.vEgo < HOLD_BELOW  # it begins, and holds the wheel, while the car stands, where openpilot's steering is off
    healthy = CS.canValid and vp is not None and self.silence < SILENT and not (self.lamp or CS.steerFaultTemporary or CS.steerFaultPermanent)
    may_steer = (CC.latActive or slow) and CC.enabled and self.not_paused >= AFTER_PAUSE
    want = may_steer and healthy and self.hands_off >= HANDS_OFF and not CS.brakePressed and CS.vEgo < self.max_speed
    target = self.command
    if vp is not None and not slow:
      target = self.path(CS, CC.actuators.curvature, vp)
    elif self.state != "steer":
      target = CS.steeringAngleDeg
    side = 1 if target > 0 else -1
    if self.turning * target < STRAIGHT_ANGLE:
      self.turning = 0               # over
    if self.state == "steer" and want and self.turning != side and abs(target) > TURN_ANGLE:
      signal = CS.leftBlinker if side > 0 else CS.rightBlinker
      if signal and self.go_left:
        self.turning = side          # the signal may go out from here on
      elif signal and self.gas:      # not held for long enough yet
        target = side * TURN_ANGLE
      else:
        self.note("turnWithoutGo", CS)
        want = False
    if self.state == "off":          # nothing steers during the handshake: only where it is straight, and not while the driver moves the car by the gas pedal
      want = want and not self.wait and not self.tried_here and self.refused < MAX_REFUSED and self.heard == 0 and self.heard_age < HEARD_AGE and \
             not CS.gasPressed and CS.vEgo < ASK_BELOW and abs(CS.steeringAngleDeg - target) < 5.0 and abs(CS.steeringAngleDeg) < STRAIGHT_ANGLE and \
             abs(CC.actuators.curvature) * CS.vEgo ** 2 < STRAIGHT_ACCEL
    steered = self.state == "steer"
    sends = self.machine(want, target, CS)
    # with the wheel near the middle and staying there, torque takes over unnoticed. After a stop that is nearly always so, and "Take Control" at every start
    # would be a false alarm
    straight = vp is not None and abs(CC.actuators.curvature) * CS.vEgo ** 2 < STRAIGHT_ACCEL and abs(target) < STRAIGHT_ANGLE and \
               abs(target - CS.steeringAngleDeg) < self.may_be_behind(CS)
    if steered and self.state != "steer" and may_steer and not CS.steeringPressed and not CS.brakePressed and CS.vEgo > WARN_ABOVE and not straight:
      self.warn = WARN               # any end but the driver's
    if self.state == "steer":
      self.by_speed(CS)
      if self.frame % round(10 / DT_CTRL) == 0:
        self.publish()
    return sends
