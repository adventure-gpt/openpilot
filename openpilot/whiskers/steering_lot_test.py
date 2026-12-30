"""How much steering torque does the car take? One session on an empty lot (WhiskersPilot), in a test version only, off by default.

Turned on while the car is off (Settings, Developer), it lasts until the car is switched off again. joystickd then steers instead of the driving model, and
this class tells it what to ask for. The driver presses Set, the car rolls at 6 mph, and the turn signal picks the side:

* torque builds up to the step's level, is held for two seconds and goes away again. Then the other side. Then the next step: 409, 432, 456, 480, 512.
* 409 comes a second time with the faster rise, if Quicker Steering Below 34 mph is on. All other steps rise as usual, so that a fault has one cause.
* signal off, a firm hand on the wheel, too fast or too slow: the torque goes away, and that side is asked for again.
* the first fault, or a motor that stops following the request, ends the series for good: no torque, and the car rolls to a stop. So does the last step.

Following is judged by the power steering's own report of its motor output. On this car's drives that was 0.0375 per unit of request, and the middle value of
a second varied by about 1.0 between places, more than one step adds (0.9). So a step is compared with the first one, both sides together, from 456 on, and a
suspicious step is driven a second time before it ends the series.

panda allows more than the usual torque only with HyundaiSafetyFlags.STEERING_LOT_TEST and below 20 mph. Everything else it checks as always.
"""
from collections import deque
from statistics import median

from opendbc.car.hyundai.values import CarControllerParams, allow_steering_lot_test, steering_lot_test
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog

PARAM = "WhiskersSteeringLotTest"
RESULT = "WhiskersSteeringLotTestResult"

LEVELS = (409, 432, 456, 480, 512)
USUAL_MAX = 384                  # what 1.0 means as a request
RISE, FAST_RISE, FALL = 3, CarControllerParams.STEER_DELTA_UP_LOW_SPEED, 7  # per 10 ms

SPEED = 2.7                      # m/s, 6 mph
SPEEDS = (1.0, 3.8)              # m/s: outside of this no torque
ACCELS = (-1.5, 0.8)             # m/s^2
STOP_ACCEL = -1.0

OUTPUT = 0.0375                  # motor output per unit of request, measured on this car
HOLD = round(2.0 / DT_CTRL)
MEASURE = round(1.5 / DT_CTRL)   # the last part of it
COLLAPSE = round(0.5 / DT_CTRL)
COLLAPSED = 0.7                  # of what the request should give
FOLLOWS = 1 / 3                  # of the gain that is expected since the first step
JUDGE_FROM = 456
SLACK = 3                        # units: this close to the level counts as there
AFTER = round(1.0 / DT_CTRL)     # a fault this soon after torque belongs to it


def allow(CP, params) -> bool:
  """For card, before anything reads CarParams."""
  allowed = params.get_bool(PARAM) and CP.openpilotLongitudinalControl and allow_steering_lot_test(CP)
  if allowed:
    cloudlog.event("steering lot test", most=LEVELS[-1])
  return allowed


def running(CP) -> bool:
  return steering_lot_test(CP)


class SteeringLotTest:
  def __init__(self, faster: bool = False, save=lambda result: None):
    self.steps = [(level, rise) for level in LEVELS for rise in ((RISE, FAST_RISE) if faster and level == LEVELS[0] else (RISE,))]
    self.index = 0
    self.repeated = False
    self.sides: dict[int, float] = {}         # +1 left, -1 right: motor output of this step
    self.first: float | None = None           # the first step's, both sides together
    self.outputs: deque[float] = deque(maxlen=MEASURE)
    self.request = 0
    self.held = 0
    self.since_torque = AFTER
    self.wait_for_signal_off = False
    self.top_angle = 0.0
    self.end: str | None = None               # why it is over: done, fault, collapsed, notFollowing
    self.passed: list[dict] = []
    self.save = save

  @property
  def step(self) -> tuple[int, int]:
    return self.steps[self.index]

  def _finish(self, reason: str) -> None:
    self.end = reason
    self._save()

  def _save(self) -> None:
    result = {"end": self.end, "at": self.step[0], "faster": self.step[1] == FAST_RISE, "passed": self.passed, "top_angle": round(self.top_angle)}
    cloudlog.event("steering lot test result", result=result)
    self.save(result)

  def _fall(self, at_once: bool = False) -> None:
    self.request = 0 if at_once else max(abs(self.request) - FALL, 0) * (1 if self.request > 0 else -1)

  def _side_done(self, side: int) -> None:
    self.sides[side] = median(self.outputs)
    self.wait_for_signal_off = True
    if len(self.sides) < 2:
      return
    level, rise = self.step
    output = sum(self.sides.values()) / 2
    if self.first is None:
      self.first = output
    elif level >= JUDGE_FROM and output - self.first < FOLLOWS * OUTPUT * (level - LEVELS[0]):
      if self.repeated:
        self._finish("notFollowing")
        return
      self.repeated, self.sides = True, {}
      return
    self.passed.append({"torque": level, "faster": rise == FAST_RISE, "left": round(self.sides[1], 1), "right": round(self.sides[-1], 1)})
    if self.index == len(self.steps) - 1:
      self._finish("done")
      return
    self.index, self.repeated, self.sides = self.index + 1, False, {}
    self._save()

  def update(self, CS, active: bool, sent: float) -> tuple[float, float]:
    """The torque request (1.0 is the usual limit) and the acceleration, 100 times a second. sent: the torque in the last message to the car"""
    self.since_torque = 0 if abs(sent) > 0 else min(self.since_torque + 1, AFTER)
    if self.end is None and self.since_torque < AFTER and (CS.steerFaultTemporary or CS.steerFaultPermanent):
      self._finish("fault")
    if self.end is not None:
      self._fall(at_once=self.end == "fault" or not active)
      return self.request / USUAL_MAX, STOP_ACCEL

    accel = min(max(0.6 * (SPEED - CS.vEgo), ACCELS[0]), ACCELS[1])
    side = int(CS.leftBlinker) - int(CS.rightBlinker)
    if side == 0:
      self.wait_for_signal_off = False
    level, rise = self.step
    if not active:
      self.request = 0
    steer = active and side != 0 and side not in self.sides and not self.wait_for_signal_off and not CS.steeringPressed and SPEEDS[0] < CS.vEgo < SPEEDS[1]
    target = side * level if steer else 0
    if target != 0 and self.request * target >= 0:
      self.request = max(min(abs(self.request) + rise, level), 0) * side
    else:  # down to zero first, also when the side changes
      self._fall()

    if steer and side * sent >= level - SLACK:
      self.held += 1
      self.outputs.append(side * CS.steeringTorqueEps)
      self.top_angle = max(self.top_angle, side * CS.steeringAngleDeg)
      if self.held >= COLLAPSE and median(list(self.outputs)[-COLLAPSE:]) < COLLAPSED * OUTPUT * level:
        self._finish("collapsed")
      elif self.held >= HOLD:
        self._side_done(side)
        self.held = 0
        self.outputs.clear()
    else:
      self.held = 0
      self.outputs.clear()
    return self.request / USUAL_MAX, accel

  def text(self, CS, active: bool) -> tuple[str, str]:
    level, rise = self.step
    if self.end is not None:
      best = f"Highest that passed: {max(p['torque'] for p in self.passed)}." if self.passed else "No step passed."
      return {"done": "Lot Test Done", "fault": "Lot Test Over: Steering Fault", "collapsed": "Lot Test Over: Motor Output Dropped",
              "notFollowing": "Lot Test Over: Motor Stopped Following"}[self.end], f"Brake, then switch the car off. {best}"
    name = f"Lot Test {level}" + (", Faster" if rise == FAST_RISE else "")
    if not active:
      return name, "Empty lot only. Press Set at 5 to 8 mph"
    if self.wait_for_signal_off:
      return name, "Turn signal off"
    if self.request != 0:
      return f"{name}: {abs(self.request)}", "Foot over the brake, hands loose"
    if CS.vEgo >= SPEEDS[1]:
      return name, "Too fast: wait for 6 mph"
    side = "left" if 1 not in self.sides else "right"
    return name, f"When it is clear, signal {side}" + (" (once more)" if self.repeated else "")
