"""A little more steering torque below 40 mph (WhiskersPilot): WhiskersLowSpeedTorque. The numbers and why no more: opendbc's hyundai/values.py.

card decides once per drive and puts it into CarParams' safety parameter. The steering controller, the car controller and panda all read it from there, so
they can't disagree. Requests stay in the units that the learned steering values are in: 1.0 is the usual 384, and at low speed there is 409 / 384 = 1.065.
"""
from __future__ import annotations

from opendbc.car.hyundai.values import CarControllerParams, HyundaiFlags, allow_low_speed_torque, allow_low_speed_torque_rate, steer_max, steering_lot_test
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

PARAM = "WhiskersLowSpeedTorque"
RATE_PARAM = "WhiskersLowSpeedTorqueRate"  # a third faster to full torque, a switch of its own. Only the car controller and panda know of it


def allow(CP, params) -> bool:
  """For card, before anything reads CarParams. Returns whether more torque is allowed."""
  if features.on(params, RATE_PARAM) and allow_low_speed_torque_rate(CP):
    cloudlog.event("steering torque rises faster at low speed", per_message=CarControllerParams.STEER_DELTA_UP_LOW_SPEED)
  allowed = features.on(params, PARAM) and allow_low_speed_torque(CP)
  if allowed:
    cloudlog.event("more steering torque at low speed", most=CarControllerParams.STEER_MAX_LOW_SPEED[1][0])
  return allowed


class TorqueLimit:
  """The most that may be asked for, 1.0 being the usual limit"""
  def __init__(self, CP):
    self.CP = CP
    self.usual = CarControllerParams(CP).STEER_MAX if CP.brand == "hyundai" and not CP.flags & HyundaiFlags.CANFD else 0
    # not in the lot test: only that test may ask for its steps, never the driving model
    self.raised = bool(self.usual) and not steering_lot_test(CP) and steer_max(CP, self.usual, 0.0) > self.usual

  def at(self, v_ego: float) -> float:
    return steer_max(self.CP, self.usual, v_ego) / self.usual if self.raised else 1.0
