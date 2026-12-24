import numpy as np

from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY

MAX_LAT_ACCEL = 2.8
MAX_ACCEL_OFFSET = 0.5
MAX_OFFSET_JERK = 0.5
LOOKAHEAD_TIME = 6.0


def steering_at_limit(lateral_control_state) -> bool:
  """Whether the car's steering motor gives all it can and still falls behind (WhiskersPilot), from comma's branch
  curve-speed-steering-saturation (MIT). Only for torque control: `saturated` also covers limits that slowing down is not the answer to,
  so the output has to be at its end as well."""
  if lateral_control_state.which() != 'torqueState':
    return False
  state = lateral_control_state.torqueState
  return bool(state.active and state.saturated and abs(state.output) >= 1.0 - 1e-3)


class CurveSpeed:
  def __init__(self, dt):
    self.dt = dt
    self.accel_offset = 0.0

  def reset(self):
    self.accel_offset = 0.0

  def update(self, model, roll, steer_saturated=False):
    # WhiskersPilot: from comma's branch curve-speed-steering-saturation (MIT), with its own setting, see steering_at_limit
    target = -MAX_ACCEL_OFFSET if steer_saturated else 0.0
    for t, v, yaw_rate in zip(model.position.t, model.velocity.x, model.orientationRate.z, strict=False):
      # lat_accel = v * yaw_rate - ACCELERATION_DUE_TO_GRAVITY * (roll + predicted_roll)
      lat_accel = v * yaw_rate - ACCELERATION_DUE_TO_GRAVITY * roll
      if t < LOOKAHEAD_TIME and abs(lat_accel) >= MAX_LAT_ACCEL:
        target = -MAX_ACCEL_OFFSET
        break
    max_step = MAX_OFFSET_JERK * self.dt
    self.accel_offset = float(np.clip(target, self.accel_offset - max_step, self.accel_offset + max_step))
    return self.accel_offset
