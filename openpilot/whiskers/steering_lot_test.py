"""How much steering torque does the car take? About a minute in a parking space (WhiskersPilot), in a test version only, off by default.

Turned on while the car is off (Settings, Developer), it lasts until the car is switched off again. joystickd then steers instead of the driving model, and
this class tells it what to ask for. The car is in Drive, the driver keeps a foot on the brake and presses Set. From there it goes by itself:

* torque builds up to the step's level to the left, is held for two seconds and goes away. Then to the right. Then the next step: 409, 432, 456, 480, 512.
* a firm hand on the wheel takes the torque away at once, and that side is asked for again. So does everything that means that the car no longer stands:
  the foot off the brake, the gas, a wheel that rolls. Then it waits for Set. Steps that passed stay passed.
* the first fault, the power steering's warning light, or a motor that stops following the request ends the series for good.

Nobody has recorded what this power steering does with a request at 0 mph: on all drives WhiskersPilot stopped steering before the car stood. If the motor
does nothing there, the same steps are done rolling: Set without the brake, the car creeps at 1 mph, and after 5 m the torque goes away and it stops. Drive
back, press Set again, and it goes on. The two are judged apart, because the motor may answer them differently.

Following is judged by the power steering's own report of its motor output. On this car's drives that was 0.0375 per unit of request, and the middle value of
a second varied by about 1.0, more than one step adds (0.9). So a step is compared with the first one, both sides together, from 456 on, and a suspicious
step is done a second time before it ends the series.

panda allows more than the usual torque only with HyundaiSafetyFlags.STEERING_LOT_TEST, and in full only up to 3 m/s. Everything else it checks as always: Set
has to be pressed, and rolling with the brake pressed, or pressing it afresh, ends all torque.
"""
from collections import deque
from statistics import median

from opendbc.car.hyundai.values import allow_steering_lot_test, steering_lot_test
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog

PARAM = "WhiskersSteeringLotTest"
RESULT = "WhiskersSteeringLotTestResult"

LEVELS = (409, 432, 456, 480, 512)
USUAL_MAX = 384                  # what 1.0 means as a request
RISE, FALL = 3, 7                # per 10 ms

STANDING, ROLLING = "standing", "rolling"
STANDS = 0.3                     # m/s, and m: more than this isn't standing
ROLL_SPEED = 0.5                 # m/s, 1 mph
ROLL_SPEEDS = (0.2, 0.9)         # m/s: outside of this no torque. 2 mph
ROLL_DISTANCE = 5.0              # m, each time Set is pressed
ACCELS = (-1.5, 0.5)             # m/s^2
STOP_ACCEL = -1.0

OUTPUT = 0.0375                  # motor output per unit of request, measured on this car while driving
HOLD = round(2.0 / DT_CTRL)
MEASURE = round(1.5 / DT_CTRL)   # the last part of it
COLLAPSE = round(0.5 / DT_CTRL)
NOTHING = 0.3                    # of what a request gives while driving: less in the first step means that the motor ignores it
COLLAPSED = 0.7                  # of what the first step makes one expect
FOLLOWS = 1 / 3                  # of the gain that is expected since the first step
JUDGE_FROM = 456
SLACK = 3                        # units: this close to the level counts as there
AFTER = round(1.0 / DT_CTRL)     # a fault this soon after torque belongs to it

START, REST, HAND_PAUSE = round(1.0 / DT_CTRL), round(0.5 / DT_CTRL), round(1.5 / DT_CTRL)
SIDE_SECONDS = 6.0               # a side takes 4: longer means that a hand holds the torque back
TORQUE_SECONDS = 90.0            # in all, of 42 that it takes: the motor may not get hot
ANGLE_LIMIT = 270.0              # degrees: far enough, and well before the end of the steering
ANGLE_ROOM = 60.0                # a side starts only with this much left
TRIES = 3
MOVED = 3.0                      # degrees
PER_NM = 128                     # of steeringTorque


def allow(CP, params) -> bool:
  """For card, before anything reads CarParams."""
  allowed = params.get_bool(PARAM) and CP.openpilotLongitudinalControl and allow_steering_lot_test(CP)
  if allowed:
    cloudlog.event("steering lot test", most=LEVELS[-1])
  return allowed


def running(CP) -> bool:
  return steering_lot_test(CP)


def warning_light(can) -> bool:
  """Whether the power steering asks for its light in the dash (CF_Mdps_WLmp in MDPS11). It was 0 in all recordings"""
  return any(m.address == 897 and m.src == 0 and len(m.dat) > 0 and m.dat[0] & 0x3 for m in can)


class Series:
  """The steps so far, standing or rolling"""
  def __init__(self):
    self.index = 0
    self.repeated = False
    self.tries = 0                            # sides of this step that ended without a measurement
    self.sides: dict[int, dict] = {}          # +1 left, -1 right
    self.first: float | None = None           # the first step's motor output, both sides together
    self.passed: list[dict] = []
    self.ignored = False                      # the motor doesn't answer at all

  @property
  def level(self) -> int:
    return LEVELS[self.index]


class SteeringLotTest:
  def __init__(self, save=lambda result: None):
    self.series = {STANDING: Series(), ROLLING: Series()}
    self.mode = STANDING
    # why it is over: done, fault, warningLight, ignored, collapsed, notFollowing, notReached, wheelAtLimit, torqueTime
    self.end: str | None = None
    self.stopped: str | None = None           # why it waits for Set: foot, moved, distance, gas, ignored
    self.was_active = False
    self.distance = 0.0
    self.torque_seconds = 0.0
    self.request = 0
    self.since_torque = AFTER
    self.rest = START
    self.hand = False
    self.outputs: deque[float] = deque(maxlen=MEASURE)
    self.hands: deque[float] = deque(maxlen=MEASURE)
    self.side = 0                             # the one that is on now
    self.skip = 0                             # the one to try last
    self.held = 0
    self.side_frames = 0
    self.start_angle = self.top_angle = 0.0
    self.save = save

  @property
  def now(self) -> Series:
    return self.series[self.mode]

  def _save(self) -> None:
    result = {"end": self.end, "stopped": self.stopped, "mode": self.mode, "at": self.now.level, "seconds": round(self.torque_seconds, 1)}
    result |= {mode: {"passed": s.passed, "ignored": s.ignored} for mode, s in self.series.items()}
    if self.side != 0:
      result["last"] = {"side": "left" if self.side > 0 else "right"} | self._measured()
    cloudlog.event("steering lot test result", result=result)
    self.save(result)

  def _finish(self, reason: str) -> None:
    self.end = reason
    self._save()
    self.side = 0

  def _stop(self, reason: str) -> None:
    self.stopped = reason
    self._save()
    self.side = 0

  def _measured(self) -> dict:
    return {"output": round(median(self.outputs), 1) if self.outputs else None, "turned": round(self.top_angle - self.side * self.start_angle, 1),
            "angle": round(self.top_angle), "hand": round(median(self.hands) / PER_NM, 1) if self.hands else None}

  def _side_over(self) -> None:
    self.side, self.rest = 0, REST

  def _side_failed(self, reason: str) -> None:
    self.skip = self.side
    self.now.tries += 1
    if self.now.tries >= TRIES:
      self._finish(reason)
    else:
      self._side_over()

  def _side_done(self) -> None:
    s, side = self.now, self.side
    s.sides[side] = self._measured() | {"output": median(self.outputs)}
    self._side_over()
    if len(s.sides) < 2:
      return
    output = sum(m["output"] for m in s.sides.values()) / 2
    if s.first is None:
      s.first = output
    elif s.level >= JUDGE_FROM and output - s.first < FOLLOWS * s.first * (s.level / LEVELS[0] - 1):
      if s.repeated:
        self._finish("notFollowing")
      else:
        s.repeated, s.sides, s.tries, self.skip = True, {}, 0, 0
      return
    sides = {name: s.sides[i] | {"output": round(s.sides[i]["output"], 1)} for name, i in (("left", 1), ("right", -1))}
    s.passed.append({"torque": s.level, "moved": max(m["turned"] for m in sides.values()) >= MOVED} | sides)
    if s.index == len(LEVELS) - 1:
      self._finish("done")
      return
    s.index, s.repeated, s.sides, s.tries, self.skip = s.index + 1, False, {}, 0, 0
    self._save()

  def _look(self, CS) -> str | None:
    """Why the torque has to go away until Set is pressed again"""
    if CS.gasPressed:
      return "gas"
    if self.now.ignored:
      return "ignored"
    if self.mode == STANDING:
      return "moved" if CS.vEgo > STANDS or self.distance > STANDS else "foot" if not CS.brakePressed else None
    return "distance" if self.distance > ROLL_DISTANCE else None

  def _next_side(self, CS) -> int:
    left = [side for side in (1, -1) if side not in self.now.sides]
    left.sort(key=lambda side: side == self.skip)
    return next((side for side in left if side * CS.steeringAngleDeg < ANGLE_LIMIT - ANGLE_ROOM), 0)

  def _measure(self, CS, sent: float) -> None:
    s, side = self.now, self.side
    self.top_angle = max(self.top_angle, side * CS.steeringAngleDeg)
    self.side_frames += 1
    at_limit = side * CS.steeringAngleDeg >= ANGLE_LIMIT
    if side * sent >= s.level - SLACK:
      self.held += 1
      self.outputs.append(side * CS.steeringTorqueEps)
      self.hands.append(CS.steeringTorque)
      if self.held >= COLLAPSE:
        lately = median(list(self.outputs)[-COLLAPSE:])
        if s.first is None and lately < NOTHING * OUTPUT * s.level:
          s.ignored = True
          if self.mode == ROLLING:
            self._finish("ignored")
          else:
            self._stop("ignored")
        elif s.first is not None and lately < COLLAPSED * s.first * s.level / LEVELS[0]:
          self._finish("collapsed")
        elif self.held >= HOLD or at_limit:
          self._side_done()
        return
    else:
      self.held = 0
      self.outputs.clear()
      self.hands.clear()
    if at_limit:
      self._side_failed("wheelAtLimit")
    elif self.side_frames * DT_CTRL > SIDE_SECONDS:
      self._side_failed("notReached")

  def update(self, CS, active: bool, sent: float, light: bool = False) -> tuple[float, float, bool]:
    """The torque request (1.0 is the usual limit), the acceleration, and whether to steer at all: without, the torque is gone at once. 100 times a second.
    sent: the torque in the last message to the car. light: the power steering's warning light"""
    if sent != 0:
      self.since_torque = 0
      self.torque_seconds += DT_CTRL
    else:
      self.since_torque = min(self.since_torque + 1, AFTER)

    if active and not self.was_active:
      self.mode = STANDING if CS.brakePressed and CS.standstill else ROLLING
      self.stopped, self.distance, self.rest, self.side, self.hand = None, 0.0, START, 0, False
    self.was_active = active
    if active and not CS.standstill:  # vEgo wanders by 0.05 m/s while the car stands
      self.distance += abs(CS.vEgo) * DT_CTRL

    if self.end is None:
      if self.since_torque < AFTER and (CS.steerFaultTemporary or CS.steerFaultPermanent):
        self._finish("fault")
      elif light and (active or self.since_torque < AFTER):
        self._finish("warningLight")
      elif self.torque_seconds > TORQUE_SECONDS:
        self._finish("torqueTime")
    if self.end in ("fault", "warningLight", "collapsed", "ignored") or not active:
      self.request, self.side = 0, 0
      return 0.0, STOP_ACCEL, False

    if self.end is None and self.stopped is None and (reason := self._look(CS)) is not None:
      self._stop(reason)
    if self.stopped is not None:
      self.request = 0
      return 0.0, STOP_ACCEL, False
    accel = STOP_ACCEL if self.mode == STANDING or self.end is not None else min(max(0.6 * (ROLL_SPEED - CS.vEgo), ACCELS[0]), ACCELS[1])
    # also after the last side. A fault here is an old one, as from starting the engine
    if CS.steeringPressed or CS.steerFaultTemporary or CS.steerFaultPermanent:
      self.hand, self.rest, self.side, self.request = CS.steeringPressed, HAND_PAUSE, 0, 0
      return 0.0, accel, False
    if self.mode == ROLLING and not ROLL_SPEEDS[0] < CS.vEgo < ROLL_SPEEDS[1]:
      self.side = 0  # it goes away as usual
    elif self.end is None and self.side == 0 and self.request == 0:
      self.rest = max(self.rest - 1, 0)
      if self.rest == 0 and (side := self._next_side(CS)) != 0:
        self.side, self.hand, self.held, self.side_frames = side, False, 0, 0
        self.start_angle, self.top_angle = CS.steeringAngleDeg, side * CS.steeringAngleDeg
        self.outputs.clear()
        self.hands.clear()

    if self.side != 0:
      self._measure(CS, sent)
      if self.end in ("collapsed", "ignored") or self.stopped is not None:
        self.request = 0
        return 0.0, STOP_ACCEL, False
    if self.side != 0:
      self.request = self.side * min(abs(self.request) + RISE, self.now.level)
    else:
      self.request = max(abs(self.request) - FALL, 0) * (1 if self.request > 0 else -1)
    return self.request / USUAL_MAX, accel, True

  def text(self, CS, active: bool) -> tuple[str, str]:
    s = self.now
    if self.end is not None:
      best = [f"{max(p['torque'] for p in series.passed)} {mode}" for mode, series in self.series.items() if series.passed]
      return {"done": "Steering Test Done", "fault": "Steering Test Over: Steering Fault", "warningLight": "Steering Test Over: Warning Light",
              "ignored": "Steering Test Over: Motor Did Nothing", "collapsed": "Steering Test Over: Motor Output Dropped",
              "notFollowing": "Steering Test Over: Motor Stopped Following", "notReached": "Steering Test Over: Hand on the Wheel",
              "wheelAtLimit": "Steering Test Over: Wheel Turned Far", "torqueTime": "Steering Test Over: Time Is Up"}[self.end], \
             f"Shift to Park, switch the car off. {'Passed: ' + ', '.join(best) if best else 'No step passed'}"
    name = f"Steering Test {s.level}"
    if self.stopped == "ignored" or (not active and self.mode == STANDING and s.ignored):
      return "Motor Does Nothing Standing Still", "With 20 feet of room: foot off the brake, press Set"
    if self.stopped == "distance" or (not active and self.mode == ROLLING):
      return name, "Brake, drive back, let it creep, press Set"
    if self.stopped is not None:
      return name, {"foot": "Foot came off the brake", "moved": "The car moved", "gas": "Gas pressed"}[self.stopped] + ". Brake, then press Set"
    if not active:
      return name, "In Drive, foot on the brake, wheel straight. Press Set"
    keep = "Keep the brake pressed" if self.mode == STANDING else "Foot over the brake"
    if self.side != 0:
      return f"{name}: {'Left' if self.side > 0 else 'Right'}", f"{keep}, thumbs out of the wheel"
    if self.hand:
      return name, "Hold the wheel more loosely"
    if self.mode == ROLLING and CS.vEgo >= ROLL_SPEEDS[1]:
      return name, "Too fast: wait for 1 mph"
    if self.request == 0 and self._next_side(CS) == 0:
      return name, "Turn the wheel to the middle"
    return name, f"{keep}, hands loose"
