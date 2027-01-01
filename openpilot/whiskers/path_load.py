"""How much of the usual steering torque the driving model's path needs (WhiskersPilot), for spas_steering.py and too_tight.py."""
import math

from opendbc.car.vehicle_model import VehicleModel

LOOK_AHEAD = 4.0         # s of the driving model's path
PLAN_MIN = 2.0           # m/s: slower points of the path say nothing about its curvature
FULL_ANGLE = 120.0       # degrees at the wheel that count as all that torque can do. It reports a fault beyond 90 when it is asked for longer


def path_load(model, VM: VehicleModel, capacity: float) -> float:
  """The most that the model's path needs of the steering in the next LOOK_AHEAD s, 1.0 is all that torque can do. capacity: m/s^2 sideways at full torque"""
  load = 0.0
  for t, rate, v in zip(model.orientationRate.t, model.orientationRate.z, model.velocity.x, strict=False):
    if t > LOOK_AHEAD:
      break
    if v >= PLAN_MIN:
      angle = math.degrees(VM.get_steer_from_curvature(rate / v, v, 0.0))
      load = max(load, abs(rate * v) / capacity, abs(angle) / FULL_ANGLE)
  return load if math.isfinite(load) else 0.0


def path_angle(model, VM: VehicleModel) -> float:
  """The most degrees at the wheel that the model's path needs in the next LOOK_AHEAD s"""
  points = zip(model.orientationRate.t, model.orientationRate.z, model.velocity.x, strict=False)
  angle = max((abs(math.degrees(VM.get_steer_from_curvature(rate / v, v, 0.0))) for t, rate, v in points if t <= LOOK_AHEAD and v >= PLAN_MIN), default=0.0)
  return angle if math.isfinite(angle) else 0.0
