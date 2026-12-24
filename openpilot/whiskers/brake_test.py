"""One stop at 6 m/s^2, to see whether the car really brakes that hard (WhiskersPilot). For one drive, off by default.

Turned on while parked (Settings, Developer), it waits for the Set button. Pressed between 20 and 30 mph on an empty, straight
road, the car goes to 25 mph, holds it for three seconds, brakes once as hard as Stronger Emergency Braking allows, and is held
where it stopped until the driver goes on. Before and after that, plannerd drives as always.

It runs in plannerd and only takes the place of the planner's target. Everything behind that is what every drive uses:
controlsd, the Hyundai car controller, panda and its limit, the brakes. The setting has to be on, because that is what moves the
limit from 3.5 to 6 m/s^2 for all of them. This test never moves it.

The steps are those of upstream's longitudinal maneuvers. What they don't have is an end: here gas, brake, any button, a hand
on the wheel or anything else that takes control away from WhiskersPilot ends the test for good, and once it has braked it
doesn't do so again. The param goes off the moment it first takes over the car, so a crash or a restart can't repeat it.
"""
from collections import deque

import numpy as np

from opendbc.car.interfaces import ACCEL_MAX, ACCEL_MIN
from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.controls.lib.drive_helpers import should_stop
from openpilot.tools.longitudinal_maneuvers.maneuversd import Action, Maneuver
from openpilot.whiskers.hard_brake import MIN_SPEED, braking_limit, can_brake_harder

ButtonType = car.CarState.ButtonEvent.Type
SET = (ButtonType.decelCruise, ButtonType.setCruise)
GO_ON = (*SET, ButtonType.accelCruise, ButtonType.resumeCruise)

ACCEL = -6.0                              # m/s^2
TEST_SPEED = 25 * CV.MPH_TO_MS
START_SPEEDS = (19 * CV.MPH_TO_MS, 31 * CV.MPH_TO_MS)  # "20 to 30 mph" on a speedometer that reads a little high

LEAD_CLEAR = 100.0      # m, the test covers about 85 from Set to the stop
PLANNER_BRAKES = -1.0   # m/s^2, the planner or the model asking for this is slowing for something
MAX_LATERAL_ACCEL = 1.0 # m/s^2, a radius of 125 m at 25 mph: braking this hard is for straight roads
MAX_STEERING_ANGLE = 20.0  # degrees at the steering wheel, more than a straight road needs
STEERING_TIME = 0.3     # s of firm steering before it counts as taking over
ENGAGE_TIME = 5.0       # s to let go of the gas after pressing Set
APPROACH_TIME = 20.0    # s to be steady at the test's speed
BRAKE_TIME = 8.0        # s, a stop takes two to four
MEASURE_TIME = 0.3      # s, a shorter peak in the measured braking doesn't count
NOTICE_TIME = 6.0       # s

BEFORE_BRAKING = ("speedUp", "hold")
RUNNING = (*BEFORE_BRAKING, "brake")


def frames(seconds: float) -> int:
  return round(seconds / DT_MDL)


class BrakeTest:
  """The steps, one planner frame at a time."""

  def __init__(self, CP):
    self.stop_accel = CP.stopAccel
    self.step, self.reason = "ready", "none"
    self.v_ego = self.accel = self.braked = 0.0
    self.stopped = self.fault = False
    self.maneuver: Maneuver | None = None
    self.set_timer = self.notice_timer = self.run_timer = self.steering_timer = 0
    self.measured: deque[float] = deque(maxlen=frames(MEASURE_TIME))

    if not can_brake_harder(CP):
      self.step, self.reason = "unavailable", "noSpeedControl"
    elif braking_limit(CP) > ACCEL:
      self.step, self.reason = "unavailable", "strongBrakingOff"

  @property
  def countdown(self) -> float:
    return max(Maneuver.READY_TIME - self.maneuver.ready_time, 0.0) if self.step == "hold" and self.maneuver is not None else 0.0

  @property
  def should_stop(self) -> bool:
    return self.step == "done" or should_stop(self.v_ego, self.accel)

  def update(self, sm, states: list, fresh: bool = True, slowing: bool = False) -> float | None:
    """The acceleration to ask for, or None while the planner or the driver decides. states: every carState since the last frame, since
    a button shows in only one of them. fresh: what it looks at is still arriving. slowing: see planner_slows."""
    CS = sm['carState']
    self.v_ego = max(CS.vEgo, 0.0)
    self.accel = 0.0
    self.notice_timer = max(self.notice_timer - 1, 0)

    buttons = [b.type.raw for state in states for b in state.buttonEvents if not b.pressed]  # on release, as WhiskersPilot engages
    override = next((name for name, pressed in (
      ("brake", any(state.brakePressed for state in states) or CS.brakePressed),
      ("gas", any(state.gasPressed for state in states) or CS.gasPressed),
      ("cancel", any(b.type.raw == ButtonType.cancel for state in states for b in state.buttonEvents)),
      ("fault", any(state.accFaulted for state in states) or CS.accFaulted),
      # any other button, once it runs. The Set that started it was let go of before
      ("button", self.step in RUNNING and any(b.pressed for state in states for b in state.buttonEvents)),
      ("disengaged", not sm['carControl'].longActive)) if pressed), None)

    if self.step == "ready":
      self._wait_for_set(sm, any(b in SET for b in buttons), override, fresh, slowing)
    elif self.step == "done" and (override is not None or any(b in GO_ON for b in buttons)):
      self._end("finished")
    elif self.step in ("finished", "ended") and self.notice_timer == 0:
      self.step = "off"

    if self.step in RUNNING:
      self._run(sm, override, fresh, slowing)
    if self.step == "done":
      self.accel = self.stop_accel
    return self.accel if self.step in RUNNING or self.step == "done" else None

  def _wait_for_set(self, sm, set_pressed: bool, override: str | None, fresh: bool, slowing: bool) -> None:
    if set_pressed:
      self.set_timer = frames(ENGAGE_TIME)
      self.reason = "none"
    elif self.set_timer > 0:
      self.set_timer -= 1
      if self.set_timer == 0:
        self._not_now("notEngaged")
    elif self.notice_timer == 0:
      self.reason = "none"

    if self.set_timer == 0:
      return
    if override in ("brake", "cancel", "fault"):
      self.set_timer, self.reason = 0, "none"
    elif not START_SPEEDS[0] <= self.v_ego <= START_SPEEDS[1]:
      self._not_now("tooSlow" if self.v_ego < START_SPEEDS[0] else "tooFast")
    elif override is not None:
      self.reason = "gas" if override == "gas" else "none"  # the foot is often still on it, or WhiskersPilot is about to engage
    elif (blocked := self._blocked(sm, fresh, slowing)) is not None:
      self._not_now(blocked)
    else:
      self.step, self.reason, self.set_timer = "speedUp", "none", 0
      self.run_timer = self.steering_timer = 0
      self.maneuver = Maneuver("one stop", [Action([ACCEL], [BRAKE_TIME])], initial_speed=TEST_SPEED)

  @staticmethod
  def _blocked(sm, fresh: bool, slowing: bool) -> str | None:
    """What has to be right until it brakes"""
    CS = sm['carState']
    if not fresh:
      return "handingBack"
    if any(lead.present and lead.dRel < LEAD_CLEAR for lead in (sm['radarState'].leadOne, sm['radarState'].leadTwo)):
      return "carAhead"
    if abs(sm['controlsState'].curvature) * CS.vEgo ** 2 > MAX_LATERAL_ACCEL or abs(CS.steeringAngleDeg) > MAX_STEERING_ANGLE:
      return "curve"
    if CS.leftBlinker or CS.rightBlinker:
      return "signal"
    if sm['controlsState'].forceDecel:
      return "handingBack"
    if slowing:  # last, so that the reasons above say what it is when they can
      return "wouldSlow"
    return None

  def _run(self, sm, override: str | None, fresh: bool, slowing: bool) -> None:
    CS = sm['carState']
    self.steering_timer = self.steering_timer + 1 if CS.steeringPressed else 0
    steered = self.steering_timer >= frames(STEERING_TIME)

    # A driver who touches anything is done with it. Anything else that comes up before it brakes only means not now
    if override is not None or steered:
      self._end("ended", override or "steering")
      return
    if self.step in BEFORE_BRAKING:
      self.run_timer += 1
      if (blocked := self._blocked(sm, fresh, slowing) or ("speedNotReached" if self.run_timer > frames(APPROACH_TIME) else None)) is not None:
        self._not_now(blocked)
        return

    assert self.maneuver is not None
    self.accel = self.maneuver.get_accel(self.v_ego, True, CS.standstill, False)
    if not self.maneuver.active:
      self.step = "hold" if self.maneuver.ready_time > 0 else "speedUp"
      return

    self.step = "brake"
    self.measured.append(-CS.aEgo)
    if len(self.measured) == self.measured.maxlen:
      self.braked = max(self.braked, min(self.measured))
    if CS.standstill:
      self.step, self.stopped = "done", True
    elif self.maneuver.finished:
      self._end("ended", "notStopped")
    elif self.v_ego < MIN_SPEED:
      self.accel = max(self.accel, ACCEL_MIN)  # Stronger Emergency Braking also leaves the last bit to the usual limit

  def _not_now(self, reason: str) -> None:
    self.step, self.reason, self.set_timer, self.notice_timer = "ready", reason, 0, frames(NOTICE_TIME)

  def _end(self, step: str, reason: str = "none") -> None:
    self.step, self.reason, self.notice_timer = step, reason, frames(NOTICE_TIME)
    self.accel = 0.0


def planner_slows(planner, model) -> bool:
  """Whether the planner, or the model by itself, wants to slow down or stop for something: a person, a sign, a light, crossing traffic.
  Call it between the planner's update and take_over. Slowing for the set speed alone doesn't count: the set speed is often under the
  test's, and every other reason asks for less than the cruise control does."""
  target = float(planner.output_a_target)
  return bool(planner.output_should_stop or model.action.shouldStop or model.action.desiredAcceleration <= PLANNER_BRAKES or
              (target <= PLANNER_BRAKES and target < float(planner.a_cruise) - 0.05))


def take_over(planner, CS, accel: float, stop: bool, braking: bool) -> None:
  """Puts the test in the planner's place for this frame. The planner does what it does whenever somebody else has the car: it keeps up with
  the car, and goes on from there. braking: the stop has begun, and whichever of the two asks for more braking gets it. The planner's
  should_stop is not taken over: it brakes no harder, and longcontrol would ramp gently to stopAccel instead of doing what is asked."""
  if braking:
    accel = min(accel, float(planner.output_a_target))
  planner.output_a_target, planner.output_should_stop = accel, stop
  planner.v_desired_filter.x = max(CS.vEgo, 0.0)
  planner.a_cruise = float(np.clip(CS.aEgo, ACCEL_MIN, ACCEL_MAX))


class BrakeTestPlanner:
  """plannerd's side: puts the test in the planner's place while it runs, and says what it is doing. If anything here fails, it is left
  out for the rest of the drive and the planner drives as always."""

  def __init__(self, CP, params: Params):
    self.params = params
    self.test = BrakeTest(CP)
    self.turned_off = self.broken = False
    self.sock = messaging.sub_sock('carState')
    self.pm = messaging.PubMaster(['whiskersBrakeTest'])

  def update(self, sm, planner) -> None:
    if self.broken:
      return
    try:
      self._update(sm, planner)
    except Exception:
      self.broken = True
      cloudlog.exception("brake test failed, leaving it out")

  def _update(self, sm, planner) -> None:
    before = self.test.step
    states = [m.carState for m in messaging.drain_sock(self.sock)]
    accel = self.test.update(sm, states, sm.all_alive(['carState', 'carControl', 'controlsState', 'radarState']), planner_slows(planner, sm['modelV2']))

    # off before the first frame it takes over, so that nothing that goes wrong later can bring a second test
    if self.test.step not in ("ready", "unavailable") and not self.turned_off:
      self.params.put_bool("WhiskersBrakeTest", False, block=True)
      self.turned_off = True
    if accel is not None:
      take_over(planner, sm['carState'], accel, self.test.should_stop, self.test.step in ("brake", "done"))
      accel = float(planner.output_a_target)

    if self.test.step != before:
      cloudlog.event("brake_test", step=self.test.step, reason=self.test.reason, braked=self.test.braked, speed=self.test.v_ego)
    if before == "brake" and self.test.step != "brake":
      self.params.put("WhiskersBrakeTestResult", {"asked": -ACCEL, "braked": round(self.test.braked, 1), "stopped": self.test.stopped,
                                                  "fault": self.test.reason == "fault"})
    self.publish(accel or 0.0)

  def publish(self, accel: float) -> None:
    msg = messaging.new_message('whiskersBrakeTest', valid=True)
    state = msg.whiskersBrakeTest
    state.step, state.reason = self.test.step, self.test.reason
    state.accel, state.braked, state.countdown = accel, self.test.braked, self.test.countdown
    self.pm.send('whiskersBrakeTest', msg)


def create(CP, params: Params) -> BrakeTestPlanner | None:
  """None unless the test is turned on, so that nothing of it runs on any other drive."""
  try:
    return BrakeTestPlanner(CP, params) if params.get_bool("WhiskersBrakeTest") else None
  except Exception:
    cloudlog.exception("brake test failed to start")
    return None
