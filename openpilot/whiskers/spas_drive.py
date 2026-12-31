"""Steering the 2020 Sonata by angle, with parking steering messages (SPAS11), also while it drives (WhiskersPilot). TEST VERSION ONLY: never merged into a
version for driving, and off unless a mode is set over SSH while the car is off. The mode goes away when the car is switched off again.

WhiskersSpasMode
  1  parked: does a hand win, is the wheel free after the cancel (state 7), does it steer again after that, what if the messages just stop
  2  rolling, on an empty lot: engaged at 5 mph, the wheel goes up to 10 degrees to each side and back, again and again. Set the speed with the buttons
  3  openpilot's path, by angle instead of torque
  4  parked: only the messages that stop, for a power steering that doesn't steer again after a cancel
WhiskersSpasMaxMph: 12, 25, 45 or 90 (no cap of its own). The set speed stays 2 mph below it. The usual torque steers until the first handshake, not
after it.

The angle is asked for in state 5, after a handshake that the power steering has to answer step by step. Whoever turns the wheel gets it: state 7. However it
ends, nothing steers after it until the driver engages again, and they are told to take over: nobody has seen yet whether the power steering takes torque after
a cancel. No speed is ever faked. What happened, by speed, is in WhiskersSpasResult.
Each step is locked until the one before it went well, WhiskersSpasPassed: 2 needs the parked test, 3 needs 2, and each cap needs steering near the one before.
A step that is locked says so on the screen, and openpilot can't be engaged.
After the power steering has left by itself, or didn't follow, or panda refused messages, everything that rolls is locked until someone has looked and
removed "left" from it.
panda checks by itself: hyundai_spas_tx_allowed in opendbc's safety/modes/hyundai.h.
"""
import math
from types import SimpleNamespace

from opendbc.car import DT_CTRL
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import SPAS_CAPS, allow_spas_test
from opendbc.car.lateral import AngleSteeringLimitsVM, apply_steer_angle_limits_vm
from opendbc.car.vehicle_model import VehicleModel
from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog

MODE, MAX_MPH, RESULT, PASSED = "WhiskersSpasMode", "WhiskersSpasMaxMph", "WhiskersSpasResult", "WhiskersSpasPassed"
PARKED, ROLLING, PATH, PARKED_SILENCE = 1, 2, 3, 4
SPEED_TESTS = (5, 6, 7, 8)           # whiskers/spas_speed.py

SPAS11, MDPS11 = 0x390, 0x381
SENT, BLOCKED = 128, 192             # what panda adds to the bus of a message it sent, or refused

MAX_ANGLE = 420.0                    # degrees, the lock is at about 474
LIMITS = SimpleNamespace(ANGLE_LIMITS=AngleSteeringLimitsVM(MAX_ANGLE, MAX_ANGLE_RATE=2.0), STEER_STEP=2)  # 100 degrees per second, as tried on the car
ANSWERS = ((0, (2, 3, 4, 5)), (3, (3,)), (4, (4,)), (5, (5,)))  # what is sent, and what the power steering has to say then
STEP_MIN, STEP_MAX = round(0.04 / DT_CTRL), round(0.3 / DT_CTRL)
LEFT = round(0.04 / DT_CTRL)         # out of state 5 for longer than that: it doesn't steer any more
CANCEL = round(1.0 / DT_CTRL)
MAX_BEHIND = 20.0                    # degrees between the angle asked for and the wheel's, for 0.3 s. With speed less: what 1 m/s^2 sideways takes
MIN_BEHIND = 3.0
MAX_AHEAD = 5.0                      # degrees more than that are never asked for. panda: 30
MAX_BLOCKED = 3                      # messages that panda refused, in one go at steering
BEHIND = round(0.3 / DT_CTRL)
HANDS_OFF = round(1.0 / DT_CTRL)     # before it steers again
MAX_REFUSED = 2                      # per start of the car
READY = round(5.0 / DT_CTRL)
SILENT = round(0.3 / DT_CTRL)        # without MDPS11
WAITS = round(0.2 / DT_CTRL)         # engaged, rolling, and nothing steers: long enough for carControl to follow, and refused at once where it can't start
RELEASE = round(2.0 / DT_CTRL)       # how long the wheel is watched after a cancel
TURNED = 60.0                        # degrees by the driver's hand in the parked test. Let go, the wheel sprang 27 by itself
MAX_SPRING = 15.0                    # degrees that the wheel may go by itself after the first release while rolling
HOLD_BELOW = 0.5                     # m/s. controlsd steers from 0.3 on
NEEDS = {12: 0, 25: 5, 45: 15, 90: 30}  # mph that it has to have steered at for 5 seconds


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


def locked(mode: int, cap: int, passed: dict) -> list[str]:
  """What has to be shown before this step"""
  if mode == 8:                      # 30 mph with a false speed: only where 10 mph has shown that it does something
    return [] if cap == 45 and passed.get("lowSpeedAt10") in ("holds", "takesItAndDrops") else ["10 mph first"]
  if mode in (PARKED, PARKED_SILENCE, *SPEED_TESTS):
    return [] if cap == 12 or mode != 7 else ["cap"]
  parked, clean = passed.get("parked", {}), passed.get("cleanMph", 0)
  checks = {
    "handWins": parked.get("hand", {}).get("won", False) and parked.get("letGoAfter", 1.0) <= 0.3,
    "freeAfterCancel": parked.get("afterCancel", {}).get("turned", 0) > TURNED,
    "steersAgain": parked.get("steersAgain", False),
    "releases": len(parked.get("releases", [])) == 2,
    "freeWhenMessagesStop": parked.get("messagesStopped", {}).get("turned", 0) > TURNED,
    "lookAtWhyItLeft": "left" not in passed,
    "rolling": mode == ROLLING or ("rollingRelease" in passed and clean >= 5),
    "releaseTooFar": abs(passed.get("rollingRelease", {}).get("travel", 0.0)) <= MAX_SPRING,
    "onlyOnALot": mode == PATH or cap <= 25,
    "slowerFirst": clean >= NEEDS[cap],
  }
  return [name for name, good in checks.items() if not good]


class Locked:
  """A test was asked for that may not run: it says so, and nothing can be engaged, instead of a car that drives as usual"""
  mode = 0
  used = owns = False
  take_over = True                   # card makes a steering fault of it, which doesn't let openpilot engage
  max_set_kph = start_kph = None

  def __init__(self, why: list[str], say):
    self.why, self.say, self.frame = why, say, 0

  def update(self, CS, CC, vp, can) -> list[CanData]:
    if self.frame % 10 == 0:
      self.say("Test Locked", ", ".join(self.why)[:60])
    self.frame += 1
    return []

  def lost_control(self, CS) -> list[CanData]:
    return []

  def bus(self, panda_states) -> None:
    pass


def create(CP, params, say=lambda one, two: None):
  """For card, before anything reads CarParams. None unless a mode is set"""
  mode, cap = params.get(MODE), params.get(MAX_MPH, return_default=True)
  if not mode:
    return None
  if mode in (ROLLING, PATH):        # this version is only for a parked car
    return Locked(["notInThisVersion"], say)
  passed = params.get(PASSED) or {}
  known = mode in (PARKED, PARKED_SILENCE, *SPEED_TESTS) and cap in SPAS_CAPS
  why = locked(mode, cap, passed) if known else ["modeOrCap"]
  cloudlog.event("spas drive", mode=mode, cap=cap, locked=why)
  if why:
    params.put(RESULT, {**(params.get(RESULT) or {}), "locked": {"mode": mode, "capMph": cap, "missing": why}})
    return Locked(why, say)
  if not allow_spas_test(CP, cap):
    return Locked(["car"], say)
  results = params.get(RESULT) or {}  # the last one of each mode
  if mode in SPEED_TESTS:
    from openpilot.whiskers.spas_speed import LowSpeedTest, SpeedTest
    Test = LowSpeedTest if mode in (7, 8) else SpeedTest
  else:
    Test = SpasDrive
  return Test(CP, mode, cap, lambda result: params.put(RESULT, {**results, str(mode): result}), say, passed, lambda p: params.put(PASSED, p))


class SpasDrive:
  def __init__(self, CP, mode: int, cap: int, save=lambda result: None, say=lambda one, two: None,
               passed: dict | None = None, save_passed=lambda passed: None):
    self.mode, self.cap, self.save, self.say = mode, cap * CV.MPH_TO_MS, save, say
    self.passed, self.save_passed = dict(passed or {}), save_passed
    if mode == PARKED:
      self.passed.pop("parked", None)
    self.used = False                # once it has steered by angle, no torque before the car is switched off
    self.waits = 0
    self.release: dict | None = None
    self.releases: list[dict] = []
    self.planned = mode == ROLLING and "rollingRelease" not in self.passed
    self.planned_now = False         # this cancel is the planned one
    # sideways, m/s^2: how far the wheel may be behind
    self.behind_accel = 1.0 if cap <= 25 else 0.5
    self.start_kph = 8 if mode == ROLLING else None
    self.max_set_kph = (cap - 2) * CV.MPH_TO_KPH if cap < 90 and mode in (ROLLING, PATH) else None
    self.VM, self.VM_limits = VehicleModel(CP), VehicleModel(CP)
    self.state = "off"               # off, ask, steer, cancel
    self.frame = self.alive = self.since = self.step = self.left = self.behind = 0
    self.answers = ANSWERS
    self.stat = self.lamp = -1
    self.silence = SILENT
    self.command = 0.0
    self.blocked = 0
    self.quiet = False               # parked test only: in state 5, but nothing is sent
    self.hands_off = 0
    self.refused = 0
    self.tried = self.was_enabled = self.over_cap = False
    self.take_over = False
    self.pattern = 0
    self.end: str | None = None
    self.ready = 0
    self.missing: list[str] = []
    self.script = None
    self.counts = {"sent": 0, "blocked": 0, "fromOthers": 0}
    self.events: list[dict] = []
    self.speeds: dict[str, dict] = {}
    self.parked: dict = {}

  # *** what the car says ***

  def read(self, can) -> None:
    self.silence += 1
    for address, dat, src in can:
      if address == MDPS11 and src == 0 and len(dat) == 8:
        v = int.from_bytes(dat, "little")
        self.stat, self.lamp = v >> 7 & 0xF, v & 3
        self.silence = 0
      elif address == SPAS11:
        self.counts[{SENT: "sent", BLOCKED: "blocked"}.get(src, "fromOthers")] += 1
        self.blocked += src == BLOCKED

  def note(self, what: str, CS) -> None:
    if len(self.events) < 200:
      self.events.append({"t": round(self.frame * DT_CTRL, 2), "what": what, "mph": round(CS.vEgo * CV.MS_TO_MPH, 1), "stat": self.stat,
                          "angle": round(CS.steeringAngleDeg, 1), "command": round(self.command, 1), "hand": round(CS.steeringTorque)})
    cloudlog.event("spas drive", what=what, stat=self.stat, speed=CS.vEgo)
    self.publish()

  def publish(self) -> None:
    self.save({"mode": self.mode, "capMph": round(self.cap * CV.MS_TO_MPH), "state": self.state, "end": self.end, "stat": self.stat, "missing": self.missing,
               "refused": self.refused, "counts": self.counts, "speeds": self.speeds, "parked": self.parked, "releases": self.releases, "events": self.events})
    self.save_passed(self.passed)

  def by_speed(self, CS) -> None:
    low = int(CS.vEgo * CV.MS_TO_MPH // 5 * 5)
    s = self.speeds.setdefault(f"{low}-{low + 5}", {"seconds": 0.0, "maxBehind": 0.0, "maxAngle": 0.0, "maxHand": 0.0})
    s["seconds"] = round(s["seconds"] + DT_CTRL, 2)
    for name, value in (("maxBehind", self.command - CS.steeringAngleDeg), ("maxAngle", CS.steeringAngleDeg), ("maxHand", CS.steeringTorque)):
      s[name] = max(s[name], round(abs(float(value)), 1))
    if s["seconds"] >= 5.0:
      self.passed["cleanMph"] = max(self.passed.get("cleanMph", 0), low)

  def watch_release(self, before: str, CS) -> None:
    """What the wheel does by itself after a cancel. Parked it sprang from -5 to -31.6 degrees in 0.7 s"""
    angle = round(float(CS.steeringAngleDeg), 1)
    if before in ("ask", "steer") and self.state == "cancel":
      self.release = {"from": angle, "to": angle, "maxHand": 0, "mph": round(CS.vEgo * CV.MS_TO_MPH, 1), "n": 0}
    r = self.release
    if r is None:
      return
    r["n"] += 1
    r["maxHand"] = max(r["maxHand"], round(abs(float(CS.steeringTorque))))
    if abs(angle - r["from"]) > abs(r["to"] - r["from"]):
      r["to"] = angle
    if r["n"] >= RELEASE or self.state in ("ask", "steer"):
      del r["n"]
      self.releases, self.release = [*self.releases, r][-50:], None
      if self.planned_now:
        self.planned, self.passed["rollingRelease"] = False, {**r, "travel": round(r["to"] - r["from"], 1)}
      self.planned_now = False
      self.publish()

  def lock(self, CS) -> None:
    """Nothing rolls again before someone has looked"""
    if self.mode in (ROLLING, PATH):
      self.passed["left"] = {"mph": round(CS.vEgo * CV.MS_TO_MPH, 1), "stat": self.stat, "why": self.events[-1]["what"]}
      self.publish()

  # *** the handshake, steering, and the cancel ***

  def go(self, state: str) -> None:
    self.state, self.since, self.step, self.left, self.behind = state, 0, 0, 0, 0
    if state == "ask":
      self.blocked = 0

  def machine(self, want: bool, target: float, CS) -> list[CanData]:
    """Every 10 ms. target: degrees at the wheel"""
    self.since += 1
    if self.state in ("off", "cancel") and want:
      self.go("ask")
      self.used = True
      self.note("ask", CS)
    elif self.state in ("ask", "steer") and not want:
      self.note("cancel", CS)
      self.go("cancel")
    elif self.state in ("ask", "steer") and self.blocked >= MAX_BLOCKED:
      self.note("pandaRefused", CS)
      self.lock(CS)
      self.go("cancel")

    v = max(CS.vEgoRaw, 1.0)
    may_be_behind = max(MIN_BEHIND, min(MAX_BEHIND, math.degrees(self.VM_limits.get_steer_from_curvature(self.behind_accel / v ** 2, v, 0.0))))
    if self.state == "ask":
      self.command = CS.steeringAngleDeg
      if self.stat in self.answers[self.step][1] and self.since >= STEP_MIN:
        self.since, self.step = 0, self.step + 1
        if self.step == len(self.answers):
          self.go("steer")
          self.note("steers", CS)
      elif self.since > STEP_MAX:
        self.refused += 1
        self.note(f"refusedAfter{self.answers[self.step][0]}", CS)
        self.go("cancel")
    elif self.state == "steer":
      self.left = 0 if self.stat == 5 else self.left + 1
      self.behind = self.behind + 1 if abs(self.command - CS.steeringAngleDeg) > may_be_behind else 0
      if self.left > LEFT or self.behind > BEHIND:
        self.note("epsLeft" if self.left > LEFT else "notFollowing", CS)
        self.lock(CS)
        self.go("cancel")
    elif self.state == "cancel" and self.since > CANCEL:
      self.go("off")
      self.publish()

    if self.state == "off" or self.frame % 2 or self.quiet:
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
    """Whether the usual torque has to stay away"""
    return self.used

  def lost_control(self, CS) -> list[CanData]:
    """openpilot's controls don't answer any more: let go"""
    self.frame += 1
    self.quiet = False
    self.tried = self.take_over = self.used
    return self.machine(False, 0.0, CS)

  # *** driving ***

  def path(self, CS, curvature: float, vp) -> float:
    self.VM.update_params(max(vp.stiffnessFactor, 0.1), max(vp.steerRatio, 0.1))
    return math.degrees(self.VM.get_steer_from_curvature(-curvature, CS.vEgo, vp.roll)) + vp.angleOffsetDeg

  def to_and_fro(self, CS, vp) -> float:
    """Straight ahead, and 10 degrees to each side of it, less where that would be more than 0.5 m/s^2 sideways"""
    if self.state != "steer":
      self.pattern = 0
      return CS.steeringAngleDeg
    self.pattern += 1
    v = max(CS.vEgoRaw, 1.0)
    size = min(10.0, math.degrees(self.VM_limits.get_steer_from_curvature(0.5 / v ** 2, v, 0.0)))
    t = self.pattern * DT_CTRL % 8.0
    side = 1.0 if 2.0 <= t < 3.5 else -1.0 if 5.0 <= t < 6.5 else 0.0
    if self.planned:                 # the first time it lets go is on purpose, at a small angle
      size = min(size, 3.0)
    if CS.vEgo > self.cap - 0.7:     # straight ahead before the cap ends it
      side = 0.0
    goal = vp.angleOffsetDeg + side * size
    return self.command + max(-0.4, min(0.4, goal - self.command))  # 20 degrees per second

  def drive(self, CS, CC, vp) -> list[CanData]:
    """vp: None if it isn't valid"""
    if CC.enabled and not self.was_enabled:
      self.tried, self.waits = False, 0
    self.was_enabled = CC.enabled
    self.hands_off = 0 if CS.steeringPressed else self.hands_off + 1
    self.over_cap = CS.vEgo > self.cap - (1.5 if self.over_cap else 0.3)

    # it holds the wheel while the car stands, where openpilot's steering is off
    slow = self.state == "steer" and CS.vEgo < HOLD_BELOW
    active = CC.latActive or (slow and CC.enabled)
    healthy = CS.canValid and vp is not None and self.silence < SILENT and not (self.lamp or CS.steerFaultTemporary or CS.steerFaultPermanent)
    free = self.hands_off >= HANDS_OFF and not CS.brakePressed and not self.over_cap
    want = active and CC.enabled and healthy and free and not self.tried and self.refused < MAX_REFUSED
    if vp is None or slow:
      target = self.command
    else:
      target = self.to_and_fro(CS, vp) if self.mode == ROLLING else self.path(CS, CC.actuators.curvature, vp)
      if self.state in ("off", "cancel"):  # nothing steers during the handshake: only where it is straight
        middle = vp.angleOffsetDeg if self.mode == ROLLING else target
        want = want and abs(CS.steeringAngleDeg - middle) < (15.0 if self.mode == ROLLING else 5.0) and \
               abs(CC.actuators.curvature) * CS.vEgo ** 2 < 0.5
    if self.planned and self.pattern > 300 and self.state == "steer" and want:
      want, self.planned_now = False, True
    before = self.state
    sends = self.machine(want, target, CS)
    if before in ("ask", "steer") and self.state == "cancel" and CC.enabled:
      self.tried = True              # however it ended: not again before the driver engages again
    self.waits = self.waits + 1 if self.used and CC.enabled and self.state not in ("ask", "steer") and CS.vEgo >= HOLD_BELOW else 0
    self.take_over = CC.enabled and (self.tried or self.waits > WAITS)
    if self.state == "steer":
      self.by_speed(CS)
      if self.frame % round(5 / DT_CTRL) == 0:
        self.publish()
    if self.mode == PATH and self.frame % 10 == 0:
      if self.state == "steer" and CS.vEgo > self.cap - 0.7:
        self.say("Steering Ends: Too Fast", "Slow down, or take over now")
      else:
        self.say("Steering by Angle" if self.state == "steer" else "Nothing Steers" if self.used else "Steering by Torque", "Test version")
    if self.mode == ROLLING and self.frame % 10 == 0:
      if self.state == "steer":
        self.say("Steering by Angle", f"{CS.vEgo * CV.MS_TO_MPH:.0f} mph, + and - change the speed")
      else:
        self.say("Angle Steering Test", "It let go: steer yourself. Set for more" if self.tried else "Empty lot, press Set, hands around the wheel")
    return sends

  # *** parked ***

  def bus(self, panda_states) -> None:
    pass

  def lost(self, CS, CC) -> list[str]:
    checks = {"park": str(CS.gearShifter) == "park", "standing": CS.standstill and CS.vEgo < 0.1, "brakePedal": CS.brakePressed,
              "parkingBrake": CS.parkingBrake, "seatBelt": not CS.seatbeltUnlatched, "doors": not CS.doorOpen, "openpilotOff": not CC.enabled,
              "messages": CS.canValid and self.silence < SILENT, "fault": not (CS.steerFaultTemporary or CS.steerFaultPermanent or self.lamp > 0),
              "wheelStraight": self.script is not None or abs(CS.steeringAngleDeg) <= 15.0}
    return [name for name, good in checks.items() if not good]

  def seconds(self, s: float):
    return range(round(s / DT_CTRL))

  def steer_on(self, what: str):
    """Until it steers, or has said no. Yields (want, target)"""
    for _ in self.seconds(3.0):
      yield True, self.CS.steeringAngleDeg
      if self.state != "ask":
        break
    self.parked[what] = self.state == "steer"

  def feel(self, name: str):
    """The driver turns the wheel for 8 seconds"""
    angles, hands, stats = [], [], []
    for i in self.seconds(8.0):
      if i % 10 == 0:
        self.say("Test Active: TURN THE WHEEL", "Gently left and right, a quarter turn. Foot stays on the brake")
      angles.append(self.CS.steeringAngleDeg)
      hands.append(abs(self.CS.steeringTorque))
      if not stats or stats[-1] != self.stat:
        stats.append(self.stat)
      yield
    self.parked[name] = {"turned": round(max(angles) - min(angles), 1), "maxHand": round(max(hands)), "stat": stats}

  def parked_script(self):
    if self.mode == PARKED:
      self.say("Test: Hands Off", "The wheel moves by itself")
      yield from self.steer_on("steers")
      if not self.parked["steers"]:
        return "refused"
      start = self.command
      hand = False
      for i in self.seconds(25.0):
        if i % 10 == 0:
          self.say("Test Active: HOLD THE WHEEL", "Hold firmly against its turning until it gives way")
        yield True, start + 10.0 * math.sin(i * DT_CTRL)  # at most 10 degrees per second
        if self.state != "steer":
          return "epsLeft"
        if self.CS.steeringPressed:
          hand = True
          break
      self.parked["hand"] = {"won": hand, "torque": round(self.CS.steeringTorque), "behind": round(self.command - self.CS.steeringAngleDeg, 1)}
      for i in self.seconds(1.0):
        yield False, 0.0
        if self.stat != 5 and "letGoAfter" not in self.parked:
          self.parked["letGoAfter"] = round(i * DT_CTRL, 2)
      if not hand:
        return "noHand"
      for _ in self.feel("afterCancel"):
        yield False, 0.0
      for i in self.seconds(3.0):
        if i % 10 == 0:
          self.say("Test: HANDS OFF NOW", "The wheel moves by itself")
        yield False, 0.0
      yield from self.steer_on("steersAgain")
      if not self.parked["steersAgain"]:
        return "done"
      # what the wheel does by itself when it is let go, from 5 degrees to each side
      self.parked["releases"] = []
      for side in (5.0, -5.0):
        for _ in self.seconds(20.0):
          self.say("Test: Hands Off", "The wheel moves by itself")
          yield True, self.command + max(-0.4, min(0.4, side - self.command))
          if self.state != "steer":
            return "epsLeft"
          if abs(self.command - side) < 0.1 and abs(self.CS.steeringAngleDeg - side) < 0.5 and self.since > round(1.0 / DT_CTRL):
            break
        for _ in self.seconds(2.5):
          yield False, 0.0
        self.parked["releases"].append(self.releases[-1])
        yield from self.steer_on("steersAgain")
        if not self.parked["steersAgain"]:
          return "done"
    else:
      self.say("Test: Hands Off", "The wheel moves by itself")
      yield from self.steer_on("steers")
      if not self.parked["steers"]:
        return "refused"

    start = self.command
    for i in self.seconds(3.0):
      yield True, start + 5.0 * math.sin(math.pi * i * DT_CTRL / 3.0)
      if self.state != "steer":
        return "epsLeft"
    self.quiet = True
    for _ in self.feel("messagesStopped"):
      self.left = self.behind = 0    # that is what this looks at
      yield True, self.command
    self.quiet = False
    return "done"

  def park(self, CS, CC) -> list[CanData]:
    self.CS = CS
    if self.end is not None:
      if self.frame % 10 == 0:
        self.say("Test Finished" if self.end == "done" else "Test Ended", "Stay in Park, switch the car off")
      return self.machine(False, 0.0, CS)
    missing = self.lost(CS, CC)
    if missing:
      changed = missing != self.missing
      self.missing, self.ready = missing, 0
      if self.script is not None:
        self.finish("interrupted", CS)
      elif changed:
        self.publish()
      if self.end is None and self.frame % 10 == 0:
        self.say("Test Waits For", ", ".join(missing)[:60])
      return self.machine(False, 0.0, CS)
    self.missing = []
    if self.script is None:
      self.ready += 1
      if self.ready < READY:
        if self.ready % 10 == 0:
          self.say("Test Starts Soon: Hands Off", "Foot stays on the brake")
        return []
      self.script = self.parked_script()
    try:
      step = next(self.script)
    except StopIteration as stop:
      self.finish(stop.value, CS)
      return self.machine(False, 0.0, CS)
    return self.machine(*step, CS)

  def finish(self, why: str, CS) -> None:
    self.end, self.quiet = why, False
    if self.mode == PARKED:
      self.passed["parked"] = self.parked
    self.note(why, CS)

  # *** card ***

  def update(self, CS, CC, vp, can) -> list[CanData]:
    """Every 10 ms. CS: carState, CC: carControl, vp: vehicleParameters, can: (address, data, bus) of this step. Returns what to send"""
    self.frame += 1
    self.read(can)
    before = self.state
    if self.mode in (PARKED, PARKED_SILENCE, *SPEED_TESTS):
      sends = self.park(CS, CC)
      self.take_over = self.end is not None  # nothing steers before the car has been switched off
    else:
      sends = self.drive(CS, CC, vp)
    self.watch_release(before, CS)
    return sends
