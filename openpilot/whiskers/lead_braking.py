"""How hard the car ahead brakes, by its speed.

The camera reports the speed of the car ahead and how hard it brakes. The braking comes late, and much too low in the first second, while the
speed falls already. A speed that falls evenly for most of a second is braking: on 27 recorded minutes behind cars that was so 8 times, each time in a
real slowdown, in which the car ahead lost 8 to 28 mph in 4 s. Only one of them stayed hard for two seconds. Anything less strict takes the noise of the
speed for braking several times a minute.
"""
from collections import deque
from types import SimpleNamespace
from typing import NamedTuple

import numpy as np

FRAMES = 16      # of the speed, 0.8 s
HARD = 2.5       # m/s^2, begins
STILL = 1.5      # m/s^2, and goes on until it is less than this
HARDEST = 6.0    # m/s^2, no car on the road loses speed much faster
WITHIN = 2.5     # s behind it
SURE = 0.9       # the camera's probability
JUMP = 1.0       # m/s from one frame to the next: another car, or a guess
JUMP_GAP = 4.0   # m, the same
SAME_CAR = 5.0   # m between the sources, or a quarter of the distance
RADAR_TO_CAMERA = 1.52  # m, radard's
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


class Seen(NamedTuple):
  """What the falling speed says about the car ahead, beyond what radarState does"""
  braking: float = 0.0  # m/s^2, 0 when it isn't braking hard
  slower: float = 0.0   # m/s that it is already slower than radarState says, while it brakes hard


NOTHING = Seen()
NOBODY = SimpleNamespace(present=False, modelProb=0.0, dRel=0.0, vLead=0.0)


class SourcesBraking:
  """LeadBraking for the car ahead, and while the car's own camera or radar measures it, for the driving model's view of that car too: the list of the
  car's own camera says how fast it is 0.3 s late."""
  def __init__(self, dt: float):
    self.lead, self.seen = LeadBraking(dt), LeadBraking(dt)

  def update(self, lead, model, v_ego: float) -> Seen:
    braking, seen = self.lead.update(lead, v_ego), NOBODY
    if lead.present and len(model.leadsV3) and len(model.leadsV3[0].x):
      view = model.leadsV3[0]
      gap = view.x[0] - RADAR_TO_CAMERA
      if abs(gap - lead.dRel) < max(0.25 * gap, SAME_CAR):  # as radard decides that they are the same car
        seen = SimpleNamespace(present=True, modelProb=view.prob, dRel=gap, vLead=view.v[0] + (v_ego - model.velocity.x[0] if len(model.velocity.x) else 0.0))
    by_view = self.seen.update(seen, v_ego)
    if not lead.present or not lead.radar or by_view == 0.0:
      return Seen(braking)
    return Seen(max(braking, by_view), max(lead.vLead - seen.vLead, 0.0))
