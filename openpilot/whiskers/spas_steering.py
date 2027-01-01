"""Steering the 2020 Sonata by angle: parking steering messages (SPAS11) instead of torque (WhiskersPilot). On by default, WhiskersSpasSteering.

The angle of openpilot's path is asked for in state 5, after a handshake that the power steering has to answer step by step. The usual torque steers whenever
angle steering doesn't: before the handshake, in a bend that has begun, with the driver's hand on the wheel, after the power steering has said no. So a power
steering that takes no angle, or none at speed, leaves a car that steers as it always did.

State 7 lets go. The power steering stays at 7 then, and refuses a new request (0): shown in Park, 2026-12-31. The parking steering of an older Hyundai fork
answers 7 with 3, "get ready again", and goes on with 4 and 5. That is what is done here. If this one doesn't take that, torque steers until the car is
switched off. Nobody had tried torque after a 7 either, so it is watched: the car says whether it takes it (CF_Mdps_ToiActive). If not, openpilot
disengages and tells the driver.

The power steering only takes an angle while the engine computer's 0x366 says 0 km/h (it refused at 3 and at 12 to 69 km/h, 2026-12-31). So it is told 0
while the car rolls, from just before it is asked until angle steering ends for whatever reason. The real messages go on, so it hears both in turn. Until home23
each 0 was sent from here, 6 to 10 ms after the real one of every 10 ms, and on two drives it let go of the angle after 0.1 s at most. Since home24 only the
first one comes from here, and panda answers every real one itself, at once. Whether it stays at 5 like that nobody has tried. If it doesn't, torque steers:
it isn't asked again at speed after MAX_ROLLING times, because nothing steers for up to 0.3 s each time. The dash, the brakes and openpilot itself don't read
0x366. panda stops by itself with a 7, the brake, above its speed, and 0.2 s after this process.

Below 40 mph it always steers by angle, on straight road too (Bryan, 2026-12-31). It goes on up to 43 and is taken again below 40, so that it doesn't go back
and forth, and both ways only after half a second of straight road: whoever steers finishes the bend. Only at 45 mph the usual torque takes over in a bend,
too, and the driver is told. panda ends it at 47. Why not faster: two older Hyundai forks hand over at 41 and at 30 mph, one of them because the wheel wobbles
faster than that, and no bend taken faster needs that much steering. Whether it wobbles here, and from what speed on, is measured: wobble.py.

WhiskersSpasOnlyTight (on by default) is for the speeds above ALWAYS_BELOW at which it may still begin. Since home26 there are none, and the setting changes
nothing. Until home25 those were 30 to 41 mph: the usual
torque steers, and the angle is asked for when the driving model's path needs 40 % of what torque can do in the next 4 s. That is low because the model shows a
bend too wide while it is ahead: in the simulator 0.40 to 0.55 of a bend that needed 0.75. That is while the road is still straight, so
it steers before the turn begins. A turn that came without notice stays with torque: nobody hands over in a bend. It goes back to torque once the path has
needed less than 25 % for 1.5 s, on straight road. Every handback is a state 7, so whether the power steering is ready again after it counts at every turn.
Any error in here ends angle steering for the drive, and torque goes on.

A hand on the wheel only pauses it: state 7 at once, and it asks again by itself 0.4 s after the hand is gone, from wherever the wheel is then, slowly at
first. In a bend only if this power steering has been ready again after a 7 before (againWorks, kept between drives): a handshake that fails costs 0.3 s of
steering and the time that torque takes to come back. Not while the wheel is turned further than the path either, as on the way out of a turn: torque
straightens it. Brake and Cancel end it, and nothing is resumed after them. If torque
can hold the rest of the bend, it finishes it, because nothing steers during the handshake.

The wheel only comes back at 120 degrees per second by angle, in corners at 5 to 10 mph a driver does it with 260 to 500. With up to 420 degrees at the wheel
and 100 per second (home24) the car turned up to 34 m too far to the inside in 20 of 28 recorded corners, in a simulation, without a word. So it never turns the
wheel more than 200 degrees, it begins to straighten it as early as the model's path needs, and it tells the driver to steer, before a tighter corner
(too_tight.py) and whenever the wheel can't be where the path wants it. In such a corner the car runs wide without the driver, as with torque, only less.

While it steers, the torque sensor swings 10 times a second, by up to 446 to both sides, and 150 count as a hand: on its first drive both pauses "by a hand"
were that. A hand pushes to one side, so see_hand() takes the mean over one such swing, 80 at most on that drive.

However it begins, what is between the wheel and the path then goes away softly.

It begins with a foot on the gas as without one, also when the driver pulls away from a stop (Bryan, 2026-12-31). Torque steers until the handshake begins.
So a tap on the gas at a red light makes it steer along the path, too. The brake or a hand ends that.

Torque can't be there already when angle steering ends in a bend by itself: panda never lets both through, and torque rises from 0 by 3 or 4 of 384 every 10 ms.
So what would end it without need is kept away (vehicleParameters may be missing for a second), the 7 goes out in the same step, torque begins in the next one
if the power steering has already left, and the driver is told at once. too_tight.py warns of a bend that torque won't be able to finish, before it begins.

panda checks by itself: hyundai_spas_tx_allowed and hyundai_false_speed_allowed in opendbc's safety/modes/hyundai.h.
What happened, by speed: WhiskersSpasResult.
"""
import math
from collections import deque
from types import SimpleNamespace

from opendbc.car import DT_CTRL
from opendbc.car.can_definitions import CanData
from opendbc.car.hyundai.values import allow_spas_test
from opendbc.car.lateral import AngleSteeringLimitsVM, apply_steer_angle_limits_vm
from opendbc.car.vehicle_model import VehicleModel
from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.path_load import path_load
from openpilot.whiskers.wobble import Wobble

ON, ONLY_TIGHT, RESULT = "WhiskersSpasSteering", "WhiskersSpasOnlyTight", "WhiskersSpasResult"

SPAS11, MDPS11, EMS_366 = 0x390, 0x381, 0x366
SENT, BLOCKED = 128, 192             # what panda adds to the bus of a message it sent, or refused

MAX_ANGLE = 200.0                    # degrees at the wheel, a bend of 12 m. The lock is at about 474, but from there it doesn't come back in time
RATE = 120.0                         # degrees per second. panda: 125. Tried on the car: 100, and the wheel reached 117 then
LIMITS = SimpleNamespace(ANGLE_LIMITS=AngleSteeringLimitsVM(MAX_ANGLE, MAX_ANGLE_RATE=RATE / 50), STEER_STEP=2)
NOW, AHEAD = 0.2, 1.5                # s of the model's path: where the wheel is asked to be now, and how far it looks for the way back
BACK_RATE = 0.9 * RATE
EARLY = 0.5                          # of what the wheel would come back too late. All of it turned in no less often, and ran wider
MODEL_KEPT = round(0.2 / DT_CTRL)
COMES_ALONG = 70.0                   # degrees per second toward the angle asked for: that is following, too. How fast the motor is while rolling is unknown
COMES_FOR = round(0.1 / DT_CTRL)
OFF_PATH = 2.0                       # times what the wheel may be behind: it can't be where the path wants it
OFF_PATH_FOR = round(0.2 / DT_CTRL)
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
MAX_DROPPED = 2                      # after it has let go that often while rolling, it is only asked at walking pace until the car is switched off
AFTER_PAUSE = round(0.2 / DT_CTRL)
SILENT = round(0.3 / DT_CTRL)        # without MDPS11
MAX_ROLLING = 3                      # times that it said no or let go while rolling, per start of the car. After that it is only asked at walking pace
WALKING = 3.5                        # m/s, 8 mph
ALWAYS_BELOW, ALWAYS_UNTIL = 40 * CV.MPH_TO_MS, 43 * CV.MPH_TO_MS  # by angle whatever the road is. Between the two it stays as it was
TAKE_BELOW, GIVE_ABOVE = ALWAYS_BELOW, ALWAYS_UNTIL  # it may begin, and it ends on a straight road. Between the two whoever steers goes on
GIVE_ALWAYS = 45 * CV.MPH_TO_MS      # also in a bend
PANDA_MPH = 45                       # its name in SPAS_CAPS: 21 m/s, 47 mph
STRAIGHT = 0.5                       # m/s^2 sideways
STRAIGHT_FOR = round(0.5 / DT_CTRL)  # an S-bend is straight for a moment, too
ZERO_MISSING = round(0.03 / DT_CTRL)  # without a 0 from panda: it has to be begun
FALSE_FIRST = round(0.1 / DT_CTRL)   # it hears 0 km/h for that long before it is asked. Torque still steers. panda: 0.5 s for this and the handshake
HOLD_BELOW = 0.5                     # m/s. controlsd steers from 0.3 on
NO_TORQUE = round(0.5 / DT_CTRL)     # torque asked for, and the car says it doesn't take it
TELL = round(2.0 / DT_CTRL)
WARN = round(1.0 / DT_CTRL)
WARN_ABOVE = 2.0                     # m/s
START_LOAD, STOP_LOAD = 0.4, 0.25     # of what torque can do
SURE = 4                             # of the model's messages in a row, 0.2 s
QUIET = round(1.5 / DT_CTRL)         # without a need before it goes back to torque. Also after the model's last message
AFTER_TURN = round(1.0 / DT_CTRL)    # before it is asked for the next turn
FREE = round(0.4 / DT_CTRL)          # no hand on the wheel, before it goes on where the hand paused it
HAND = 150.0                         # STEER_THRESHOLD of this car
SWING = round(0.1 / DT_CTRL)         # the wheel's own swing on the torque sensor
RINGS_FOR = round(0.5 / DT_CTRL)     # and after it has let go
LIGHT_HAND = 100.0                   # of the 150 that count as a hand
SOFT_RATE, SOFT_GROWS = 20.0, 60.0   # degrees per second at first, and more of them every second, in which the wheel comes back to the path
SOFT_FOR = round(1.5 / DT_CTRL)
RESUME_ACCEL = 2.5                   # m/s^2 sideways, as the wheel is. panda refuses angles a little above that
RESUME_OVER = 10.0                   # degrees that the wheel may be turned further than the path
TORQUE_HOLDS = 0.6                   # of what torque can do: it finishes such a bend after a hand
SMOOTH = 0.1                         # s, for small changes of the angle asked for, near the middle
SMOOTH_UP_TO = 3.0                   # degrees. Less and less smoothed until there
SMOOTH_NEAR = (10.0, 15.0)           # degrees at the wheel: all of it below, none above
PARAMETERS_KEPT = round(1.0 / DT_CTRL)  # while it steers
CENTERED = 15.0                      # degrees at the wheel: the turn hasn't begun, or is over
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


def false_speed(dat: bytes) -> CanData:
  """The engine computer's real message, with 0 km/h in it"""
  return CanData(EMS_366, dat[:5] + b"\0" + dat[6:], 0)


def create(CP, params):
  """For card, before anything reads CarParams. None if it's switched off, or for any other car"""
  if not params.get(ON, return_default=True) or not allow_spas_test(CP, PANDA_MPH):
    return None
  cloudlog.event("spas steering on")
  return SpasSteering(CP, lambda result: params.put(RESULT, result), bool(params.get(ONLY_TIGHT, return_default=True)),
                      bool((params.get(RESULT) or {}).get("againWorks")))


class SpasSteering:
  def __init__(self, CP, save=lambda result: None, only_tight=False, again_works=False):
    self.save = save
    self.again_works = again_works   # whether the last request after a 7 was taken
    self.resume = False              # a hand has paused it
    self.free = 0                    # steps without a hand, not even a light one
    self.torques: deque[float] = deque(maxlen=SWING)  # the torque sensor's
    self.sensor = 0.0                # its last value
    self.rings = 0                   # steps
    self.soft = SOFT_FOR             # steps since it began to steer
    self.coming = False              # it is about to be asked
    self.parameters, self.parameters_age = None, 0
    self.ahead: list[tuple[float, float]] = []  # s from NOW on, and the angle of the model's path there, without offset
    self.ahead_age = 0               # steps
    self.off_path = 0                # steps
    self.wheel: deque[float] = deque(maxlen=COMES_FOR + 1)  # degrees, the last 0.1 s
    self.smooth: float | None = None  # degrees, the angle asked for without the jitter of the model's path
    self.gap: float | None = None    # degrees from the path to where the hand left the wheel, and less and less of them
    self.wheel_accel = 0.0           # m/s^2 sideways, as the wheel is
    self.only_tight = only_tight
    self.capacity = max(CP.lateralTuning.torque.latAccelFactor, 1.0)  # m/s^2 sideways at full torque
    self.load = 0.0                  # what the path ahead needs, 1.0 is all that torque can do
    self.tight = 0                   # of the model's messages
    self.quiet = QUIET               # steps
    self.need = False
    self.always = False              # slow enough to steer by angle all the time
    self.broken = 0                  # steps since an error in here
    self.VM, self.VM_limits = VehicleModel(CP), VehicleModel(CP)
    self.state = "off"               # off, ask, steer, cancel
    self.frame = self.alive = self.since = self.step = self.left = self.behind = self.blocked = 0
    self.answers = FIRST
    self.stat = self.lamp = -1
    self.silence = SILENT
    self.command = 0.0
    self.hands_off = 0
    self.refused = self.wait = 0
    self.max_speed = math.inf        # m/s, lower after the power steering said no or left by itself while rolling
    self.used = False
    self.dropped_times = self.faster = self.rolling = 0
    self.straight = 0                # steps
    self.told_zero = 0               # steps for which it has heard 0 km/h before it is asked
    self.since_zero = self.since_begun = ZERO_MISSING + 1  # steps since panda sent a 0, and since it was told to begin
    self.real_speed: bytes | None = None  # the engine computer's message of this step
    self.not_paused = 0
    self.no_torque = self.tell = self.warn = self.asked = 0
    self.counts = {"sent": 0, "blocked": 0, "fromOthers": 0, "falseSpeeds": 0, "falseSpeedsBlocked": 0}
    self.events: list[dict] = []
    self.speeds: dict[str, dict] = {}
    self.wobble: Wobble | None = Wobble()  # None after an error in it

  # *** what the car says ***

  def read(self, can) -> None:
    self.silence += 1
    self.since_zero += 1
    self.since_begun += 1
    self.real_speed = None
    for address, dat, src in can:
      if address == MDPS11 and src == 0 and len(dat) == 8:
        v = int.from_bytes(dat, "little")
        self.stat, self.lamp = v >> 7 & 0xF, v & 3
        self.silence = 0
      elif address == SPAS11:
        self.counts[{SENT: "sent", BLOCKED: "blocked"}.get(src, "fromOthers")] += 1
        self.blocked += src == BLOCKED
      elif address == EMS_366 and src == 0 and len(dat) == 7:
        self.real_speed = bytes(dat)
      elif address == EMS_366 and src in (SENT, BLOCKED):
        self.counts["falseSpeeds" if src == SENT else "falseSpeedsBlocked"] += 1
        self.since_zero = 0 if src == SENT else self.since_zero

  def note(self, what: str, CS, **more) -> None:
    self.events = [*self.events, {"t": round(self.frame * DT_CTRL, 2), "what": what, "mph": round(CS.vEgo * CV.MS_TO_MPH, 1), "stat": self.stat,
                                  "angle": round(CS.steeringAngleDeg, 1), "command": round(self.command, 1), "hand": round(CS.steeringTorque),
                                  "load": round(self.load, 2), **more}][-100:]
    cloudlog.event("spas steering", what=what, stat=self.stat, speed=CS.vEgo, **more)
    self.publish()

  def publish(self) -> None:
    swings = self.wobble.speeds if self.wobble else {}
    speeds = {k: {**s, **swings.get(k, {})} for k, s in self.speeds.items()}
    self.save({"againWorks": self.again_works, "wobble": self.wobble.result() if self.wobble else None,
               "state": self.state, "stat": self.stat, "refused": self.refused, "counts": self.counts, "speeds": speeds, "events": self.events,
               "maxMph": None if math.isinf(self.max_speed) else round(self.max_speed * CV.MS_TO_MPH, 1)})

  def by_speed(self, CS) -> None:
    low = int(max(CS.vEgo, 0.0) * CV.MS_TO_MPH // 5 * 5)
    s = self.speeds.setdefault(f"{low}-{low + 5}", {"seconds": 0.0, "maxBehind": 0.0, "maxAngle": 0.0, "maxHand": 0.0})
    s["seconds"] = round(s["seconds"] + DT_CTRL, 2)
    for name, value in (("maxBehind", self.command - CS.steeringAngleDeg), ("maxAngle", CS.steeringAngleDeg), ("maxHand", CS.steeringTorque)):
      s[name] = max(s[name], round(abs(float(value)), 1))

  def see_wobble(self, CS) -> None:
    """Every step. Only measures: an error in here must not end angle steering"""
    if self.wobble is None:
      return
    try:
      if self.state != "steer":
        if self.wobble.step:
          self.wobble.reset()
      elif found := self.wobble.update(CS.vEgo * CV.MS_TO_MPH, CS.steeringAngleDeg, self.command, self.sensor):
        self.note("wobble", CS, wobble=found)
    except Exception:
      cloudlog.exception("spas wobble failed")
      self.wobble = None

  # *** the handshake, steering, and the cancel ***

  def go(self, state: str) -> None:
    self.state, self.since, self.step, self.left, self.behind = state, 0, 0, 0, 0
    if state == "ask":
      self.blocked = self.asked = 0
      self.answers = AGAIN if self.stat == 7 else FAILED if self.stat in (6, 8) else FIRST

  def said_no(self, what: str, CS) -> None:
    if self.state == "ask" and self.answers is AGAIN:
      self.again_works = False
    if what != "pandaRefused" and CS.vEgo > 3.0:  # perhaps only at this speed: try again slower
      self.max_speed = min(self.max_speed, 0.8 * CS.vEgo)
      self.dropped_times += self.state == "steer"
      self.rolling += 1
      self.faster = TRY_FASTER
      if self.rolling >= MAX_ROLLING or self.dropped_times >= MAX_DROPPED:
        self.max_speed = min(self.max_speed, WALKING)
    else:
      self.refused += 1
    self.note(what, CS)
    self.wait = WAIT_AFTER_REFUSED
    self.go("cancel")

  @staticmethod
  def may_be_behind(CS, VM) -> float:
    v = max(CS.vEgoRaw, 1.0)
    return max(MIN_BEHIND, min(MAX_BEHIND, math.degrees(VM.get_steer_from_curvature(BEHIND_ACCEL / v ** 2, v, 0.0))))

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

    may_be_behind = self.may_be_behind(CS, self.VM_limits)
    if self.state == "ask":
      self.command = CS.steeringAngleDeg
      self.asked += 1
      if self.stat in self.answers[self.step][1] and self.since >= STEP_MIN:
        self.since, self.step = 0, self.step + 1
        if self.step == len(self.answers):
          self.again_works |= self.answers is AGAIN
          self.soft, self.gap = 0, None
          self.resume = False
          self.go("steer")
          self.note("steers", CS)
      elif self.asked > ASK_MAX:
        self.said_no(f"refusedAfter{self.answers[self.step][0]}", CS)
    elif self.state == "steer":
      self.left = 0 if self.stat == 5 else self.left + 1
      behind = self.command - CS.steeringAngleDeg
      comes_along = len(self.wheel) > COMES_FOR and (self.wheel[-1] - self.wheel[0]) * math.copysign(1.0, behind) > COMES_ALONG * COMES_FOR * DT_CTRL
      self.behind = self.behind + 1 if abs(behind) > may_be_behind and not comes_along else 0
      if self.left > LEFT:
        self.said_no("epsLeft", CS)
      elif self.behind > BEHIND:
        self.said_no("notFollowing", CS)
    elif self.state == "cancel" and self.since > CANCEL_MIN and (self.stat == 7 or self.since > CANCEL_MAX):
      self.go("off")

    if self.state == "off" or (self.frame % 2 and not (self.state == "cancel" and self.since == 0)):
      return []
    self.alive += 1
    if self.state == "cancel":
      return [spas11(7, CS.steeringAngleDeg, self.alive)]
    if self.state == "ask":
      return [spas11(self.answers[self.step][0], self.command, self.alive)]
    if self.soft < SOFT_FOR and self.wheel_accel < RESUME_ACCEL:
      # only what the hand or torque left between the wheel and the path goes away softly. The path itself is followed as always: with all of it slowed down,
      # the wheel
      # was still at 88 degrees on the way out of a turn where the path wanted 11
      self.gap = self.command - target if self.gap is None else self.gap
      most = (SOFT_RATE + SOFT_GROWS * self.soft * DT_CTRL) * 2 * DT_CTRL
      self.gap -= max(-most, min(most, self.gap))
      target += self.gap
    else:
      self.gap = None
    self.command = apply_steer_angle_limits_vm(target, self.command, CS.vEgoRaw, CS.steeringAngleDeg, True, LIMITS, self.VM_limits)
    ahead = may_be_behind + MAX_AHEAD
    self.command = max(CS.steeringAngleDeg - ahead, min(CS.steeringAngleDeg + ahead, self.command))
    return [spas11(5, self.command, self.alive)]

  @property
  def wanted(self) -> bool:
    return self.always or self.need or not self.only_tight

  @property
  def owns(self) -> bool:
    """Whether the usual torque has to stay away. panda refuses both together, and for the time of one message after the last state 5"""
    return self.state in ("ask", "steer") or (self.state == "cancel" and self.since < (3 if self.stat == 5 else 1))

  @property
  def by_angle(self) -> bool:
    """It steers, or is about to: for too_tight.py"""
    return not self.broken and (self.state in ("ask", "steer") or self.coming)

  @property
  def cannot_follow(self) -> bool:
    """It steers, but the wheel isn't where the path wants it, in or out of a tight corner: for too_tight.py"""
    return self.state == "steer" and self.off_path > OFF_PATH_FOR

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

  def smoothed(self, target: float) -> float:
    """The path's angle jitters 10 times a second, and that makes the wheel ring (drive 0x42). In a turn, and for a change that is more than that, as it is"""
    if self.state != "steer" or self.smooth is None:
      self.smooth = target
    change = target - self.smooth
    low, high = SMOOTH_NEAR
    tau = SMOOTH * max(0.0, 1.0 - abs(change) / SMOOTH_UP_TO) * max(0.0, min(1.0, (high - abs(target)) / (high - low)))
    self.smooth += change * DT_CTRL / (DT_CTRL + tau)
    return self.smooth

  def back_in_time(self, target: float) -> float:
    """target, or less, so that the wheel can be back in the middle when the model's path is: only what the path itself takes back counts, as the model shows
    bends too wide. Never more than target, and never to the other side"""
    if not self.ahead or self.ahead_age > MODEL_KEPT:
      return target
    side = math.copysign(1.0, target)
    now = side * self.ahead[0][1]
    early = max(now - side * angle - BACK_RATE * t for t, angle in self.ahead) if now > 0.0 else 0.0
    return side * max(0.0, abs(target) - EARLY * max(0.0, early))

  def see_path(self, model) -> None:
    """The angles of the model's path from NOW to AHEAD"""
    t, v = list(model.orientationRate.t), list(model.velocity.x)
    points = [(at, math.degrees(self.VM.get_steer_from_curvature(-rate / speed, speed, 0.0)))
              for at, rate, speed in zip(t, model.orientationRate.z, v, strict=False) if at < AHEAD and speed > 1.0]
    before, after = [p for p in points if p[0] <= NOW], [p for p in points if p[0] > NOW]
    self.ahead = []
    if before and after and all(math.isfinite(angle) for _, angle in points):
      (t0, a0), (t1, a1) = before[-1], after[0]
      self.ahead = [(0.0, a0 + (a1 - a0) * (NOW - t0) / (t1 - t0)), *((at - NOW, angle) for at, angle in after)]
    self.ahead_age = 0

  def look_ahead(self, model) -> None:
    """Every 10 ms. model: modelV2 when there is a new one. Sets need: whether a turn is coming that torque doesn't hold well, or is still under way"""
    self.quiet += 1
    self.ahead_age += 1
    if model is not None:
      self.see_path(model)
      self.load = path_load(model, self.VM, self.capacity)
      self.tight = self.tight + 1 if self.load > START_LOAD else 0
      if self.load > STOP_LOAD:
        self.quiet = 0
      if self.tight >= SURE:
        self.need = True
    if self.quiet > QUIET:
      self.need, self.tight = False, 0

  def see_hand(self, CS) -> None:
    """For every new carState, before anybody reads it: what the torque sensor says without the wheel's own swing. Else it is a hand, and with the turn signal
    a nudge to either side. The limits of the usual torque need the sensor itself, as panda has it: see give_back()"""
    self.sensor = CS.steeringTorque
    self.torques.append(self.sensor)
    self.rings = RINGS_FOR if self.state in ("ask", "steer") else max(0, self.rings - 1)
    if self.rings:
      CS.steeringTorque = sum(self.torques) / len(self.torques)
      CS.steeringPressed = abs(CS.steeringTorque) > HAND

  def give_back(self, CS) -> None:
    CS.steeringTorque = self.sensor

  def update(self, CS, CC, vp, can, torque_taken: bool, paused: bool = False, model=None) -> list[CanData]:
    """See steer(). After any error in it: let go, and torque steers for the rest of the drive"""
    if not self.broken:
      try:
        return self.steer(CS, CC, vp, can, torque_taken, paused, model)
      except Exception:
        cloudlog.exception("spas steering failed")
        self.warn = WARN if self.state == "steer" and not CS.steeringPressed and not CS.brakePressed and CS.vEgo > WARN_ABOVE else 0
        self.tell = 0
        self.state, self.since = "cancel" if self.used else "off", 0
    self.broken += 1
    self.warn = max(0, self.warn - 1)
    self.since += 1
    self.alive += 1
    if self.since > CANCEL_MAX:
      self.state = "off"
    return [spas11(7, CS.steeringAngleDeg, self.alive)] if self.state == "cancel" and self.broken % 2 else []

  def steer(self, CS, CC, vp, can, torque_taken: bool, paused: bool, model) -> list[CanData]:
    """Every 10 ms. CS: carState, CC: carControl, vp: vehicleParameters or None if it isn't valid, can: (address, data, bus) of this step,
    torque_taken: CF_Mdps_ToiActive, paused: only the steering is on, after braking. panda takes no angle then. model: modelV2 when there is a new one.
    Returns what to send"""
    self.frame += 1
    self.read(can)
    self.wait = max(0, self.wait - 1)
    self.not_paused = 0 if paused else self.not_paused + 1
    self.faster = max(0, self.faster - 1)
    if not self.faster and self.dropped_times < MAX_DROPPED and self.rolling < MAX_ROLLING:
      self.max_speed = math.inf
    self.tell = max(0, self.tell - 1)
    self.warn = max(0, self.warn - 1)
    self.no_torque = self.no_torque + 1 if self.used and CC.latActive and not self.owns and not torque_taken else 0
    if self.no_torque > NO_TORQUE:
      self.note("noTorque", CS)
      self.no_torque, self.tell = 0, TELL

    self.always = CS.vEgo < (ALWAYS_UNTIL if self.always else ALWAYS_BELOW)
    self.look_ahead(model)
    if vp is not None:
      self.parameters, self.parameters_age = vp, 0
    elif self.state == "steer" and self.parameters_age < PARAMETERS_KEPT:
      vp, self.parameters_age = self.parameters, self.parameters_age + 1
    self.wheel.append(CS.steeringAngleDeg)
    self.hands_off = 0 if CS.steeringPressed else self.hands_off + 1
    self.free = 0 if CS.steeringPressed or abs(CS.steeringTorque) > LIGHT_HAND else self.free + 1
    self.soft = min(self.soft + 1, SOFT_FOR)
    if self.state in ("ask", "steer") and CS.steeringPressed:
      self.resume = True
    if CS.brakePressed or paused or not CC.enabled or not self.wanted:
      self.resume = False
    if vp is not None:
      self.wheel_accel = abs(self.VM.calc_curvature(math.radians(CS.steeringAngleDeg - vp.angleOffsetDeg), CS.vEgo, 0.0)) * CS.vEgo ** 2
    no_hand = not CS.steeringPressed if self.state in ("ask", "steer") else self.hands_off >= HANDS_OFF or (self.resume and self.free >= FREE)
    slow = self.state == "steer" and CS.vEgo < HOLD_BELOW  # it holds the wheel while the car stands, where openpilot's steering is off
    healthy = CS.canValid and vp is not None and self.silence < SILENT and not (self.lamp or CS.steerFaultTemporary or CS.steerFaultPermanent)
    may_steer = (CC.latActive or slow) and CC.enabled and self.not_paused >= AFTER_PAUSE
    want = may_steer and healthy and no_hand and not CS.brakePressed and CS.vEgo < self.max_speed
    target = wanted_angle = self.command
    if slow:
      self.gap = None                # the wheel is held where it is, and the path counts again from there
    if vp is not None and not slow:
      wanted_angle = self.path(CS, CC.actuators.curvature, vp)
      target = max(-MAX_ANGLE, min(MAX_ANGLE, self.back_in_time(wanted_angle)))
    is_straight = abs(CS.steeringAngleDeg - target) < min(5.0, self.may_be_behind(CS, self.VM_limits)) and \
                  abs(CC.actuators.curvature) * CS.vEgo ** 2 < STRAIGHT
    self.straight = self.straight + 1 if is_straight else 0
    # on the way out of a turn the path runs away from the wheel, and holding the wheel there would keep the car turning: torque straightens it first
    too_far = (CS.steeringAngleDeg - target) * math.copysign(1.0, CS.steeringAngleDeg) > RESUME_OVER
    in_bend = self.resume and self.again_works and self.wheel_accel < RESUME_ACCEL and not too_far and self.load > TORQUE_HOLDS
    centered = vp is not None and abs(CS.steeringAngleDeg - vp.angleOffsetDeg) < CENTERED
    too_fast = CS.vEgo > GIVE_ALWAYS
    if self.state in ("ask", "steer") and want and (too_fast or (CS.vEgo > GIVE_ABOVE and self.straight >= STRAIGHT_FOR)):
      self.note("tooFast" if too_fast and not is_straight else "handedOver", CS)
      self.wait = WAIT_AFTER_REFUSED
      self.go("cancel")
      if too_fast and not is_straight:
        self.warn = WARN             # torque begins from nothing in a bend
      want = False
    elif self.state == "steer" and want and not self.wanted and self.straight >= STRAIGHT_FOR and centered and not slow:
      self.note("turnOver", CS)
      self.wait = AFTER_TURN
      self.go("cancel")
      want = False
    if self.state == "off":          # nothing steers during the handshake: only where it is straight. The gas pedal doesn't matter (until home24 it did)
      want = want and not slow and not self.wait and self.refused < MAX_REFUSED and abs(CS.steeringAngleDeg) < MAX_ANGLE and \
             CS.vEgo < TAKE_BELOW and self.wanted
      self.coming = want and (in_bend or self.straight > 0)
      if CS.vEgo > WALKING:
        want = want and (in_bend or self.straight >= STRAIGHT_FOR)
      else:                          # driving off into a turn, the path is never straight: the wheel still is
        want = want and (in_bend or self.straight >= 1 or centered)
      self.told_zero = self.told_zero + 1 if want else 0
      want = self.told_zero > FALSE_FIRST
    else:
      self.coming = False
    steered = self.state == "steer"
    sends = self.machine(want, target if slow else self.smoothed(target), CS)
    # with the wheel near the middle and staying there, torque takes over unnoticed. After a stop that is nearly always so, and "Take Control" at every start
    # would be a false alarm
    unnoticed = vp is not None and abs(CC.actuators.curvature) * CS.vEgo ** 2 < STRAIGHT and abs(target) < STRAIGHT_ANGLE and \
                abs(target - CS.steeringAngleDeg) < self.may_be_behind(CS, self.VM_limits)
    if steered and self.state != "steer" and may_steer and not CS.steeringPressed and not CS.brakePressed and CS.vEgo > WARN_ABOVE and not unnoticed:
      self.warn = WARN               # any end but the driver's
    off_path = self.state == "steer" and not slow and CS.vEgo > WARN_ABOVE and self.gap is None and \
               abs(wanted_angle - CS.steeringAngleDeg) > OFF_PATH * self.may_be_behind(CS, self.VM_limits)
    self.off_path = self.off_path + 1 if off_path else 0
    if self.off_path == OFF_PATH_FOR + 1:
      self.note("offPath", CS)
    if self.state != "off":
      self.told_zero = 0
    if self.real_speed is not None and self.real_speed[5] and (self.told_zero or self.state in ("ask", "steer")) and \
       min(self.since_zero, self.since_begun) > ZERO_MISSING:
      self.since_begun = 0
      sends = [false_speed(self.real_speed), *sends]
    self.see_wobble(CS)
    if self.state == "steer":
      self.by_speed(CS)
      if self.frame % round(10 / DT_CTRL) == 0:
        self.publish()
    return sends
