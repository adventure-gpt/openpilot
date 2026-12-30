"""How hard the car ahead brakes, by its speed.

The camera reports the speed of the car ahead and how hard it brakes. The braking comes late, and much too low in the first second, while the
speed falls already. A speed that falls evenly for most of a second is braking: on 27 recorded minutes behind cars that was so 8 times, each time in a
real slowdown, in which the car ahead lost 8 to 28 mph in 4 s. Only one of them stayed hard for two seconds. Anything less strict takes the noise of the
speed for braking several times a minute.
"""
from collections import deque

import numpy as np

FRAMES = 16      # of the speed, 0.8 s
HARD = 2.5       # m/s^2, begins
STILL = 1.5      # m/s^2, and goes on until it is less than this
HARDEST = 6.0    # m/s^2, no car on the road loses speed much faster
WITHIN = 2.5     # s behind it
SURE = 0.9       # the camera's probability
JUMP = 1.0       # m/s from one frame to the next: another car, or a guess
JUMP_GAP = 4.0   # m, the same
SLOWEST = 4.0    # m/s of our own: below it the stop is made already


class LeadBraking:
  def __init__(self, dt: float):
    self.dt = dt
    self.seen: deque[tuple[float, float]] = deque(maxlen=FRAMES)
    self.active = False
    steps = np.arange(FRAMES) - (FRAMES - 1) / 2
    self.weights = steps / (steps @ steps) / dt

  def update(self, lead, v_ego: float) -> float:
    """m/s^2 that the car ahead brakes with, 0 where its speed doesn't show hard braking. lead: radarState.leadOne"""
    if not lead.present or lead.modelProb < SURE or not np.isfinite(lead.dRel + lead.vLead):
      self.seen.clear()
    else:
      if self.seen and (abs(lead.vLead - self.seen[-1][1]) > JUMP or abs(lead.dRel - self.seen[-1][0]) > JUMP_GAP):
        self.seen.clear()
      self.seen.append((lead.dRel, lead.vLead))
    if len(self.seen) < FRAMES or v_ego < SLOWEST or lead.dRel > WITHIN * v_ego or lead.vLead > v_ego + 0.5:
      self.active = False
      return 0.0
    braking = -float(self.weights @ np.array([speed for _, speed in self.seen]))
    self.active = braking > (STILL if self.active else HARD)
    return min(braking, HARDEST) if self.active else 0.0
