import numpy as np
from openpilot.cereal import log
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL

PLAN_GATE = [-0.5, 1.0]  # m/s the plan runs ahead of holding the current speed: no boost at 0.5 behind, full boost at 1 ahead
# WhiskersPilot: behind a car that stands the model already plans to drive off with it while it still brakes, and the bias took most of that braking away:
# -0.32 became -0.10, and the car crept up at 2 mph from 8.6 to 6.5 m (0x3f 0:36.8). So there it is not added to braking
STANDS_LEAD = [0.5, 1.0]   # m/s of the car ahead: none of the bias at the first, all of it at the second
STANDS_BRAKES = [-0.2, 0.0]  # m/s^2 that the model asks for, the same
STANDS_EGO = [2.5, 4.0]    # m/s of our own, the same


def get_accel_boost(personality=log.LongitudinalPersonality.standard):
  # extra accel on top of the model's in m/s^2, and the extra fraction of the model's accel when speeding up
  if personality==log.LongitudinalPersonality.relaxed:
    return 0.0, 0.0
  elif personality==log.LongitudinalPersonality.standard:
    return 0.15, 0.1
  elif personality==log.LongitudinalPersonality.aggressive:
    return 0.3, 0.2
  else:
    raise NotImplementedError("Longitudinal personality not supported")


class AccelBoost:
  def __init__(self, dt=DT_MDL):
    self.plan_ahead_filter = FirstOrderFilter(0.0, 0.3, dt, initialized=False)  # smooths 1-3 frame blips in the plan
    self.bias_filter = FirstOrderFilter(0.0, 1.0, dt)  # the bias drops at once when the plan slows and comes back over ~1 s

  def reset(self):
    self.plan_ahead_filter.initialized = False
    self.bias_filter.x = 0.0

  def update(self, sm, output_a_target_e2e, curve_offset, boost=None, lead=None):
    # WhiskersPilot: boost, from driving_mode.py. lead: radarState.leadOne
    bias, gain = boost if boost is not None else get_accel_boost(sm['selfdriveState'].personality)
    pos = sm['modelV2'].position
    # m/s the plan's average speed over the next 10 s (distance / time) runs ahead of the current speed
    plan_ahead = pos.x[-1] / pos.t[-1] - max(sm['carState'].vEgo, 1.0) if len(pos.x) else PLAN_GATE[0]
    self.plan_ahead_filter.update(plan_ahead)
    gate = np.interp(self.plan_ahead_filter.x, PLAN_GATE, [0.0, 1.0]) if curve_offset == 0.0 else 0.0  # clear road ahead, none while slowing for a curve
    self.bias_filter.x = min(self.bias_filter.x, bias * gate)  # drop at once when a slowdown shows up in the plan
    self.bias_filter.update(bias * gate)  # come back slowly once it clears

    gas_boost = gate * gain * max(output_a_target_e2e, 0.0)  # boost gas only while the road ahead is clear, braking is left to the model
    share = 1.0
    if lead is not None and lead.present:
      share = max(np.interp(lead.vLead, STANDS_LEAD, [0.0, 1.0]), np.interp(output_a_target_e2e, STANDS_BRAKES, [0.0, 1.0]),
                  np.interp(sm['carState'].vEgo, STANDS_EGO, [0.0, 1.0]))
    return output_a_target_e2e + gas_boost + share * self.bias_filter.x
