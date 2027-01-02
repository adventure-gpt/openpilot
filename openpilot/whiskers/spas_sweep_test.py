"""TEST VERSION ONLY: turns the wheel to the full lock by angle, first left, then right, while the car rolls at about 5 mph (WhiskersPilot).

Only with WhiskersSpasSweepTest (Settings, Developer), read when the car starts. Without it nothing of this runs. With it, angle steering is used for nothing
else on that drive, and whoever engages below 10 mph gets a set speed of 5 mph, whatever the speed limit is.

Each side waits for its own press of Set while WhiskersPilot is engaged: the press that engages doesn't count, and nothing starts or repeats by itself. The
brake, Cancel, a hand on the wheel, or a speed outside the window ends it at once with a state 7, and it isn't resumed. If a side didn't get to its
lock it stays the next one, and waits for Set again.

The handshake, the messages and what the power steering answers are those of spas_steering.py, and panda's limits are unchanged: 450 degrees, 125 per second.
What happened is in WhiskersSpasSweepTestResult, and the messages themselves in the rlog. How to do it: docs/whiskerspilot/SPAS-LOCK-SWEEP-TEST.md
"""
import math
from collections import deque

from opendbc.car import DT_CTRL
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_test
from opendbc.car.structs import car
from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.spas_steering import (AFTER_PAUSE, FALSE_FIRST, NO_TORQUE, PANDA_MPH, SILENT, TELL, WARN, WARN_ABOVE, ZERO_MISSING, SpasSteering,
                                              false_speed)

SWEEP, SWEEP_RESULT = "WhiskersSpasSweepTest", "WhiskersSpasSweepTestResult"

ButtonType = car.CarState.ButtonEvent.Type
SET = (ButtonType.decelCruise, ButtonType.setCruise)

SIDES = ("left", "right")
FULL = 450.0                         # degrees, panda's limit. The lock is at about 474
STEP = 2.5                           # degrees per message, 125 per second, panda's limit too
STEP_GROWS = 0.17                    # of them per message: full speed after 0.3 s
MAX_LEAD = 18.0                      # degrees the command may be ahead of the wheel: below the 20 that count as not following. At full speed it takes 15
START_SPEED = (3 * CV.MPH_TO_MS, 7 * CV.MPH_TO_MS)
RUN_SPEED = (2.2 * CV.MPH_TO_MS, 7.5 * CV.MPH_TO_MS)
MAX_LATERAL_ACCEL = 2.5              # m/s^2, the lock at 5 mph is 1.0
NEAR_CENTER = 45.0                   # degrees, to start
SET_SPEED = 8.0                      # km/h, 5 mph
SLOW_ENGAGE = 10 * CV.MPH_TO_MS
ENGAGED_FOR = round(0.5 / DT_CTRL)
HAND = 150.0                         # STEER_THRESHOLD of this car
SWING = round(0.1 / DT_CTRL)         # the wheel's own 10 Hz swing on the torque sensor, up to 446 on drive 0x42: a hand is the mean over one of them
HANDS_OFF = round(0.3 / DT_CTRL)
START_WITHIN = round(2.0 / DT_CTRL)  # after Set, or it has to be pressed again
STALL = round(0.5 / DT_CTRL)         # without getting on by STALL_MOVE degrees: the wheel goes no farther
STALL_MOVE = 2.0
STALL_LEAD = 8.0
AT_LOCK = 400.0                      # degrees, where a wheel that stops has got to its lock
AT_FULL = 3.0                        # degrees from FULL
RATE_OVER = round(0.1 / DT_CTRL)     # the wheel's speed is measured over that
MAX_SAMPLES = 1200                   # at 20 Hz, one minute


def create(CP, params):
  """For card, in place of spas_steering.create(). None if the test is off, or for any other car"""
  if not params.get_bool(SWEEP) or not allow_spas_test(CP, PANDA_MPH):
    return None
  cloudlog.event("spas sweep test on")

  def finished() -> None:
    params.put_bool(SWEEP, False)
  return SweepTest(CP, lambda result: params.put(SWEEP_RESULT, result), finished)


class SweepTest(SpasSteering):
  def __init__(self, CP, save=lambda result: None, finished=lambda: None):
    super().__init__(CP, save, torque_begins=False)  # torque never begins above 0 in this test
    self.finished = finished
    self.side = 0                    # of SIDES, 2: both done
    self.pending = 0                 # steps left to start after Set
    self.running: dict | None = None
    self.tests: list[dict] = []
    self.engaged = 0                 # steps
    self.slow_engaged = False
    self.hand_torques: deque[float] = deque(maxlen=SWING)
    self.angles: deque[float] = deque(maxlen=STALL)
    self.no_hand = 0                 # steps
    self.rate_step = 0.0             # degrees per message
    self.hold_at: float | None = None  # where the wheel is held at the end
    self.last_end = ""               # for the screen

  # *** for card ***

  def set_speed(self, kph: float, CS, enabled: bool) -> float:
    """5 mph for whoever engages slowly. Else the car would go to the speed limit with the wheel at its lock. Engaged at speed, the set speed stays"""
    if not enabled:
      self.slow_engaged = CS.vEgo < SLOW_ENGAGE
      return kph
    return min(kph, SET_SPEED) if self.slow_engaged else kph

  @property
  def text(self) -> tuple[str, str]:
    """What the screen says"""
    if self.broken:
      return "Lock Test Failed", "Normal steering. Brake to end"
    if self.side >= len(SIDES):
      return "Lock Test Done", "Both sides. Brake, then steer yourself"
    name = SIDES[self.side].upper()
    if self.running is not None:
      if self.hold_at is not None:
        return f"{name} at {abs(self.hold_at):.0f}°: Holding", "Brake to end"
      return f"Turning {name}", "Hands off. Brake to end"
    if self.pending:
      return f"Lock Test: {name} Starts Now", "Hands off. Brake to end"
    return f"Lock Test: Press Set for {name}", self.not_ready or self.last_end or "Clear all around? Hands off after Set"

  # *** the sweep ***

  def publish(self) -> None:
    self.save({"next": SIDES[self.side] if self.side < len(SIDES) else "done", "state": self.state, "stat": self.stat, "counts": self.counts,
               "tests": self.tests, "events": self.events})

  def end(self, why: str, CS) -> None:
    """The one place where a side ends, whoever ended it"""
    self.pending = 0
    self.last_end = WHY.get(why, f"Ended: {why}")
    if self.running is None:
      return
    self.running |= {"ended": why, "seconds": round(self.running["steps"] * DT_CTRL, 2), "mphAtEnd": round(CS.vEgo * CV.MS_TO_MPH, 1),
                     "angleAtEnd": round(CS.steeringAngleDeg, 1)}
    reached = self.running["reachedLock"]
    self.running = None
    self.side += reached
    if self.side >= len(SIDES):
      self.finished()
    self.note(f"ended {why}", CS)

  def said_no(self, what: str, CS) -> None:
    super().said_no(what, CS)
    self.end(what, CS)

  def next_command(self, target: float, may_be_behind: float, CS) -> float:
    if self.hold_at is not None:
      target = self.hold_at
    self.rate_step = min(STEP, self.rate_step + STEP_GROWS)
    left = target - self.command
    step = min(self.rate_step, max(0.2, 0.12 * abs(left)))  # softly into the end
    command = self.command + max(-step, min(step, left))
    command = max(CS.steeringAngleDeg - MAX_LEAD, min(CS.steeringAngleDeg + MAX_LEAD, command))
    command = max(self.command - STEP, min(self.command + STEP, command))  # never a bigger step, also when the wheel is pushed back
    return max(-FULL, min(FULL, round(command, 1)))

  def measure(self, CS, hand: float) -> None:
    run = self.running
    assert run is not None
    run["steps"] += 1
    steering = self.state == "steer"
    sign = 1 if run["side"] == "left" else -1
    self.angles.append(CS.steeringAngleDeg)
    rate = 0.0
    if len(self.angles) > RATE_OVER:
      rate = (self.angles[-1] - self.angles[-1 - RATE_OVER]) / (RATE_OVER * DT_CTRL)
    for name, value in (("maxAngle", sign * CS.steeringAngleDeg), ("maxRate", sign * rate), ("maxHand", abs(hand)), ("maxTorqueSensor", abs(CS.steeringTorque)),
                        ("maxMph", CS.vEgo * CV.MS_TO_MPH), ("maxBehind", abs(self.command - CS.steeringAngleDeg) if steering else 0.0),
                        ("maxAsked", sign * self.command if steering else 0.0)):
      run[name] = max(run[name], round(float(value), 1))
    run["minMph"] = min(run["minMph"], round(CS.vEgo * CV.MS_TO_MPH, 1))
    if steering and run["steersAfter"] is None:
      run["steersAfter"] = round(run["steps"] * DT_CTRL, 2)
      self.angles.clear()
    if steering and self.hold_at is None:
      full = sign * CS.steeringAngleDeg > FULL - AT_FULL
      stalled = len(self.angles) == STALL and sign * (self.angles[-1] - self.angles[0]) < STALL_MOVE and \
                sign * (self.command - CS.steeringAngleDeg) > STALL_LEAD
      if full or stalled:
        self.hold_at = sign * FULL if full else CS.steeringAngleDeg
        run |= {"reachedLock": sign * CS.steeringAngleDeg > AT_LOCK, "secondsToLock": round(run["steps"] * DT_CTRL, 2),
                "stoppedAt": round(CS.steeringAngleDeg, 1), "reached450": full}
        self.note("full angle" if full else "wheel goes no farther", CS)
    if run["steps"] % 5 == 0 and len(run["samples"]) < MAX_SAMPLES:
      run["samples"].append([round(run["steps"] * DT_CTRL, 2), self.stat, round(self.command, 1) if steering else None, round(CS.steeringAngleDeg, 1),
                             round(rate), round(CS.vEgo * CV.MS_TO_MPH, 1), round(CS.steeringTorque)])

  def begin(self, CS) -> None:
    self.pending = 0
    self.angles.clear()
    self.rate_step, self.hold_at, self.last_end = 0.0, None, ""
    self.running = {"side": SIDES[self.side], "mphAtSet": round(CS.vEgo * CV.MS_TO_MPH, 1), "angleAtSet": round(CS.steeringAngleDeg, 1), "steps": 0,
                    "steersAfter": None, "secondsToLock": None, "stoppedAt": None, "reached450": False, "reachedLock": False, "maxAngle": 0.0, "maxAsked": 0.0,
                    "maxRate": 0.0, "maxBehind": 0.0, "maxHand": 0.0, "maxTorqueSensor": 0.0, "maxMph": 0.0, "minMph": 99.0,
                    "samplesAre": "seconds after Set, MDPS state, asked, wheel, wheel's degrees per second, mph, torque sensor", "samples": []}
    self.tests.append(self.running)
    self.note(f"begin {SIDES[self.side]}", CS)

  def see_hand(self, CS) -> None:
    """The torque sensor as it is: steer() takes the mean over a swing of the wheel by itself"""
    self.sensor = CS.steeringTorque

  def steer(self, CS, CC, vp, can, torque_taken: bool, paused: bool, model, stop: float | None = None,
            delay: float | None = None) -> list[CanData]:
    self.frame += 1
    self.wheel.append(CS.steeringAngleDeg)  # machine() reads it when the power steering lets go
    self.read(can)
    self.tell, self.warn = max(0, self.tell - 1), max(0, self.warn - 1)
    self.no_torque = self.no_torque + 1 if self.used and CC.latActive and not self.owns and not torque_taken else 0
    if self.no_torque > NO_TORQUE:   # as in spas_steering.py: neither angle nor torque
      self.note("noTorque", CS)
      self.no_torque, self.tell = 0, TELL

    self.hand_torques.append(CS.steeringTorque)
    hand = sum(self.hand_torques) / len(self.hand_torques)
    self.no_hand = 0 if abs(hand) > HAND else self.no_hand + 1
    self.not_paused = 0 if paused else self.not_paused + 1
    self.engaged = self.engaged + 1 if CC.enabled and not paused else 0
    self.wheel_accel = abs(self.VM.calc_curvature(math.radians(CS.steeringAngleDeg), CS.vEgo, 0.0)) * CS.vEgo ** 2

    low, high = RUN_SPEED if self.running is not None else START_SPEED
    stop = next((why for why, now in (
      ("brake", CS.brakePressed),
      ("cancel", not CC.enabled or paused),
      ("fault", not CS.canValid or self.silence >= SILENT or self.lamp or CS.steerFaultTemporary or CS.steerFaultPermanent),
      ("notSteering", not CC.latActive or self.not_paused < AFTER_PAUSE),
      ("tooSlow", CS.vEgo < low),
      ("tooFast", CS.vEgo > high or self.wheel_accel > MAX_LATERAL_ACCEL)) if now), None)
    if self.running is None and stop is None and (abs(CS.steeringAngleDeg) > NEAR_CENTER or self.state != "off"):
      stop = "notStraight" if self.state == "off" else "letsGo"
    if self.running is not None and stop is None and not self.no_hand:
      stop = "hand"
    done = self.side >= len(SIDES)
    self.not_ready = NOT_READY.get(stop or ("engaging" if self.engaged < ENGAGED_FOR else ""), "")

    if self.running is not None:
      self.measure(CS, hand)
      if stop is not None:
        self.end(stop, CS)
    elif stop is not None:
      self.pending = 0
    elif not done:
      self.pending = max(0, self.pending - 1)
      if self.engaged > ENGAGED_FOR and any(b.pressed and b.type.raw in SET for b in CS.buttonEvents):
        self.pending = START_WITHIN
      if self.pending and self.no_hand >= HANDS_OFF:
        self.begin(CS)

    want = self.running is not None
    target = math.copysign(FULL, 1 if self.running["side"] == "left" else -1) if self.running is not None else 0.0
    if self.state == "off":
      self.told_zero = self.told_zero + 1 if want else 0
      want = self.told_zero > FALSE_FIRST  # it hears 0 km/h before it is asked
    steered = self.state == "steer"
    sends = self.machine(want, target, CS)
    if steered and self.state != "steer" and stop not in ("brake", "cancel", "hand") and CS.vEgo > WARN_ABOVE:
      self.warn = WARN               # torque begins from nothing, with the wheel far from straight
    if self.state != "off":
      self.told_zero = 0
    if self.real_speed is not None and self.real_speed[5] and (self.told_zero or self.state in ("ask", "steer")) and \
       min(self.since_zero, self.since_begun) > ZERO_MISSING:
      self.since_begun = 0
      sends = [false_speed(self.real_speed), *sends]
    return sends

  def lost_control(self, CS) -> list[CanData]:
    self.end("notSteering", CS)
    return super().lost_control(CS)

  not_ready = ""


NOT_READY = {
  "brake": "Let go of the brake, engage at 5 mph", "cancel": "Engage first: Set at about 5 mph", "fault": "Waiting for the car", "notSteering": "Waiting",
  "tooSlow": "Too slow: 3 to 7 mph", "tooFast": "Too fast: 3 to 7 mph", "notStraight": "Straighten the wheel first", "letsGo": "Wait a second",
  "engaging": "Wait a second"}
WHY = {
  "brake": "Ended by the brake", "cancel": "Ended by Cancel", "hand": "Ended by your hand", "tooSlow": "Ended: below 2 mph", "tooFast": "Ended: too fast",
  "fault": "Ended: the car reported a fault", "pandaRefused": "Ended: panda refused", "epsLeft": "Ended: the power steering let go",
  "notFollowing": "Ended: the wheel didn't follow"}
