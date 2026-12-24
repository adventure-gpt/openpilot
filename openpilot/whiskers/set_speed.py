"""Working the car's own cruise control: its set speed goes down for a curve and back up afterwards (WhiskersPilot).

panda's safety code lets "set speed down" through only with a bit in the safety parameter, and only while the car's cruise is engaged.
card calls allow() once, before anything reads CarParams. From then on that bit is the one place that says whether this is on.
"""
from __future__ import annotations

import math

from opendbc.car.hyundai.values import HyundaiFlags, HyundaiSafetyFlags
from opendbc.car.structs import car
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.whiskers import features

ButtonType = car.CarState.ButtonEvent.Type
SPEED_BUTTONS = (ButtonType.accelCruise, ButtonType.decelCruise)
FLAG = HyundaiSafetyFlags.SET_SPEED_BUTTONS.value


def allow(CP, params: Params) -> None:
  if CP.brand != "hyundai" or CP.flags & HyundaiFlags.CANFD or not CP.safetyConfigs:
    return
  if CP.pcmCruise and not CP.openpilotLongitudinalControl and features.on(params, "WhiskersSetSpeedButtons"):
    CP.safetyConfigs[-1].safetyParam |= FLAG


def presses_set_speed(CP) -> bool:
  return CP.brand == "hyundai" and len(CP.safetyConfigs) > 0 and bool(CP.safetyConfigs[-1].safetyParam & FLAG) and not CP.openpilotLongitudinalControl


def parked_check(CP, panda_states: list, blocked_before: int | None = None) -> list[str]:
  """What is wrong, in the car and parked, before this is tried on the road. blocked_before: safetyTxBlocked a while ago."""
  wrong = []
  if CP.openpilotLongitudinalControl:
    wrong.append("WhiskersPilot controls the speed: turn off its gas and brake first (Settings, Developer)")
  if not presses_set_speed(CP):
    wrong.append("the option isn't on in this drive: turn it on with the car off, then start the car")
  pandas = [ps for ps in panda_states if ps.safetyModel == car.CarParams.SafetyModel.hyundai]
  if not pandas:
    return wrong + ["panda doesn't run the Hyundai safety code: is the harness connected and the car on?"]
  for ps in pandas:
    if not ps.safetyParam & FLAG:
      wrong.append("panda's safety parameter lacks the bit")
    if ps.safetyRxChecksInvalid:
      wrong.append("panda misses messages of the car")
    if blocked_before is not None and ps.safetyTxBlocked > blocked_before:
      wrong.append(f"panda blocked {ps.safetyTxBlocked - blocked_before} messages")
  return wrong


CURVE_LAT_ACCEL = 2.0      # m/s^2, what a curve should feel like
CURVE_LOOKAHEAD = 8.0      # s
MIN_SET_SPEED = 20 * CV.MPH_TO_MS  # the car's cruise can't go lower
SLOWER_BY = 2 * CV.MPH_TO_MS       # a curve has to ask for at least this much less before anything is pressed
SETTLE = 1.0               # s after the driver's own press before the new speed counts as theirs


def curve_speed(model) -> float:
  """The speed at which the sharpest bend that the model plans for feels comfortable, or infinity."""
  slowest = math.inf
  for t, v, yaw_rate in zip(model.velocity.t, model.velocity.x, model.orientationRate.z, strict=False):
    if t < CURVE_LOOKAHEAD and v > 1.0 and abs(yaw_rate) > 1e-3:
      slowest = min(slowest, math.sqrt(CURVE_LAT_ACCEL * v / abs(yaw_rate)))
  return slowest


class SetSpeed:
  """The set speed that the car's cruise control should have now, or 0 to leave it alone. It never goes above what the driver set."""

  def __init__(self, dt: float = DT_CTRL):
    self.dt = dt
    self.reset()

  def reset(self) -> None:
    self.chosen = 0.0       # the driver's own set speed, m/s
    self.lowered = False    # it was brought down for a curve, and has to go back up
    self.settle = SETTLE

  def update(self, CS, model) -> float:
    cruise = CS.cruiseState
    if not cruise.enabled or cruise.speed <= 0:
      self.reset()
      return 0.0
    if any(b.type in SPEED_BUTTONS for b in CS.buttonEvents):  # the driver's: openpilot's own presses aren't read back
      self.chosen, self.lowered, self.settle = 0.0, False, SETTLE
    if not self.chosen:
      self.settle = max(self.settle - self.dt, 0.0)
      if self.settle == 0.0:
        self.chosen = cruise.speed
      return 0.0
    if CS.gasPressed or CS.brakePressed:
      return 0.0
    target = max(curve_speed(model), MIN_SET_SPEED)
    if target < self.chosen - SLOWER_BY:
      self.lowered = True
      return target
    if self.lowered and cruise.speed < self.chosen - 0.1:
      return self.chosen
    self.lowered = False
    return 0.0
