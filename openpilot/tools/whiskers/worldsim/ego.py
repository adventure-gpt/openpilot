"""The simulated Sonata: what it does with what WhiskersPilot asks, as measured on the real one."""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

from openpilot.tools.whiskers.worldsim.space import Pose

DT = 0.01
CAMERA_AHEAD = 1.6         # m from the rear axle, which follows the steering, to the camera
# The steering's answer on the operator's own engaged drives of 2026-12-28 (whiskerspilot-latfix, LANE-GUARD.md): 0.39 s from picture to wheel, of which 0.05 s
# are the picture's way through the model here, then a lag, and 5% less than asked
STEER_DELAY, STEER_LAG, STEER_GAIN = 0.34, 0.12, 0.95
MOST_SIDE_ACCEL = 2.96     # m/s^2 at full torque, opendbc's value for this car
GAS_JERK, BRAKE_JERK = 3.0, 5.0  # m/s^3, as in lead_scenarios.py
HILL = 9.81
# What this car gives of the gas it is asked for, by m/s, on five real drives (0000001a to 00000021). From a standstill less than MOVES doesn't move it.
# In place of the pull in sonata_model.py, which comes from other people's drives and gives 109 % at the start
GAS_BP, GAS_SHARE = (1.0, 2.2, 4.0, 6.5, 11.0), (0.74, 0.76, 0.80, 0.85, 0.92)
MOVES = 0.5  # m/s^2


@dataclass(frozen=True)
class Differences:
  """How this car differs from the usual one, and the wind."""
  steer_gain: float = 1.0
  steer_delay: float = 0.0
  steer_lag: float = 1.0
  brake_gain: float = 1.0
  drift: float = 0.0        # m/s^2 sideways, slowly changing: wind and a road that isn't level
  slope: float = 0.0        # m/s^2, uphill positive

  @staticmethod
  def draw(size: float, seed: int) -> Differences:
    if size <= 0:
      return Differences()
    rng = np.random.default_rng(seed)
    n = (np.clip(rng.normal(size=6), -2, 2) * size).tolist()  # not numpy's numbers: they would spread into the car's messages, which refuse them
    return Differences(1 + 0.05 * n[0], 0.05 * n[1], min(max(1 + 0.3 * n[2], 0.4), 2.0), 1 + 0.07 * n[3], 0.12 * n[4], 0.25 * n[5])


class Ego:
  def __init__(self, pose: Pose, v: float, curvature: float, differences: Differences, seed: int = 0, grip: float | None = None):
    from openpilot.tools.whiskers.sonata_model import Brakes, fitted
    self.x, self.y = pose.x - CAMERA_AHEAD * math.cos(pose.yaw), pose.y - CAMERA_AHEAD * math.sin(pose.yaw)
    self.yaw, self.v, self.a, self.curvature = pose.yaw, v, 0.0, curvature
    self.diff, self.grip = differences, grip
    delay = max(round((STEER_DELAY + differences.steer_delay) / DT), 1)
    self.steering = deque([curvature / STEER_GAIN] * delay)
    self.brakes = Brakes(fitted()[0], DT)
    self.command = 0.0
    self.phase = np.random.default_rng(seed + 17).uniform(0, 2 * math.pi)
    self.time = 0.0

  @property
  def pose(self) -> Pose:
    return Pose(self.x + CAMERA_AHEAD * math.cos(self.yaw), self.y + CAMERA_AHEAD * math.sin(self.yaw), self.yaw)

  def step(self, accel: float, curvature: float, gas: bool = False) -> None:
    self.time += DT
    # brakes and engine
    if gas:
      accel = max(accel, 1.4)
    self.command += float(np.clip(accel - self.command, -BRAKE_JERK * DT, GAS_JERK * DT))
    target, lag = self.brakes.step(self.command, self.v)
    if target < 0:
      target *= self.diff.brake_gain
    elif gas:
      pass  # the driver's foot goes as far down as it takes
    else:
      asked = self.brakes.history[-1 - self.brakes.steps(self.brakes.model.regime(self.command))]  # what the target is for: the car answers late
      target = 0.0 if self.v < 0.05 and asked < MOVES else max(asked, 0.0) * float(np.interp(self.v, GAS_BP, GAS_SHARE))
    target -= self.diff.slope if self.v > 0.1 else 0.0
    if self.grip is not None:  # what the tires give: what a bend takes of it isn't there for the brakes
      left = math.sqrt(max(self.grip ** 2 - (self.v ** 2 * self.curvature) ** 2, 0.0))
      target = min(max(target, -left), left)
    self.a += (target - self.a) * DT / (lag + DT)
    before, self.v = self.v, max(self.v + self.a * DT, 0.0)
    if self.v == 0.0:
      self.a = max(self.a, 0.0)
    # steering
    self.steering.append(curvature)
    asked = self.steering.popleft() * STEER_GAIN * self.diff.steer_gain
    if self.v > 1.0:
      most = min(MOST_SIDE_ACCEL, self.grip or MOST_SIDE_ACCEL) / self.v ** 2
      asked = float(np.clip(asked, -most, most))
      asked += self.diff.drift * (0.6 + 0.4 * math.sin(self.phase + self.time * 0.9)) / max(self.v, 5.0) ** 2
    self.curvature += (asked - self.curvature) * DT / (STEER_LAG * self.diff.steer_lag + DT)
    way = (before + self.v) / 2 * DT
    middle = self.yaw + way * self.curvature / 2
    self.x, self.y, self.yaw = self.x + way * math.cos(middle), self.y + way * math.sin(middle), self.yaw + way * self.curvature
