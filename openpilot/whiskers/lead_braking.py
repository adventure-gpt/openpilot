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
CONFIRMS = 0.6   # m/s^2 of braking by the radar: the view of a car isn't just putting itself right
SLOWEST = 4.0    # m/s of our own: below it the stop is made already

# From there on until we are as slow as it is, the car ahead can only do what a car can. Close behind it the camera model says for seconds that
# the distance stays the same, or that the car drives on
PICKS_UP = 2.0   # m/s^2 that it may gain speed with
SLIP = 1.0       # m/s by which the distance may be corrected upward
OTHER_CAR = 8.0  # m that the distance grows in one frame, or a quarter of it: that is another car
LONGEST = 8.0    # s

# On a fast road the camera takes a car that stands or crawls far ahead for a moving one, by up to 10 m/s on recorded drives, while the distance it gives
# falls as it should. The distance alone is no witness: on 92 recorded minutes over 34 mph it fell like that 43 times, 40 of them behind cars that drove
# on, and then the camera saw them as fast as ours. With these limits it is left with four, each time behind traffic that was 13 to 27 mph slower than we
SHRINK_FRAMES = 14       # 0.7 s
SHRINK_CONFIRM = 3       # frames
SHRINK_ABOVE = 17.0      # m/s of our own, 38 mph
SHRINK_FAR = 25.0        # m, closer than that the camera knows
SHRINK_PROB = 0.5
SHRINK_SEEN = 0.85       # the camera has to see it slower than this share of our speed...
SHRINK_SHARE = 0.6       # ...and by the distance it is slower than this one...
SHRINK_LESS = 4.0        # m/s, ...and so much slower than the camera says
SHRINK_SPREAD = 1.5      # m around the line: a distance that jumps says nothing
SHRINK_DOUBT = 3.0       # m/s that it is taken for faster than by the distance
SHRINK_FADES = 6.0       # m/s^2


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
  nearer: float = 0.0   # m that it is nearer than radarState says
  after: bool = False   # it brakes hard, or did and we are still faster


NOTHING = Seen()


class Followed:
  """Where a car that has braked hard can be, until we are as slow as it is"""
  def __init__(self, dt: float):
    self.dt = dt
    self.on = False
    self.gap = self.speed = self.seen = self.time = 0.0

  def update(self, lead, braking: float, speed: float, v_ego: float) -> Seen:
    """speed: the lowest that a source gives for it"""
    other = lead.present and self.on and lead.dRel - self.seen > max(OTHER_CAR, 0.25 * self.seen)
    if not lead.present or not np.isfinite(lead.dRel + speed) or (other and braking == 0.0):
      self.on = False
      return NOTHING
    if self.on and not other:
      self.speed = max(min(speed, self.speed + PICKS_UP * self.dt), 0.0)
      self.gap = min(lead.dRel, max(self.gap + (self.speed - v_ego + SLIP) * self.dt, 0.0))
      self.time += self.dt
    elif braking > 0.0:
      self.on, self.speed, self.gap, self.time = True, max(speed, 0.0), lead.dRel, 0.0
    self.seen = lead.dRel
    self.on = self.on and (braking > 0.0 or (self.speed < v_ego and self.time < LONGEST and v_ego > 1.0))
    if not self.on:
      return NOTHING
    return Seen(braking, max(lead.vLead - self.speed, 0.0), max(lead.dRel - self.gap, 0.0), True)


class Shrinking:
  """How much slower a far car is than the camera says, by its distance"""
  def __init__(self, dt: float):
    self.dt = dt
    self.places: deque[float] = deque(maxlen=SHRINK_FRAMES)
    self.driven = self.slower = 0.0
    self.frames = 0
    steps = np.arange(SHRINK_FRAMES) - (SHRINK_FRAMES - 1) / 2
    self.steps = steps * dt
    self.weights = steps / (steps @ steps) / dt

  def update(self, lead, v_ego: float) -> float:
    """m/s. Not for a car that a sensor measures"""
    self.driven += v_ego * self.dt
    if not lead.present or lead.radar or lead.modelProb < SHRINK_PROB or not np.isfinite(lead.dRel + lead.vLead):
      self.places.clear()
      self.frames, self.slower = 0, 0.0
      return 0.0
    self.places.append(self.driven + lead.dRel)
    says = 0.0
    if len(self.places) == SHRINK_FRAMES and v_ego > SHRINK_ABOVE and lead.dRel > SHRINK_FAR and lead.vLead < SHRINK_SEEN * v_ego:
      places = np.array(self.places) - self.places[0]
      speed = float(self.weights @ places)
      spread = float(np.std(places - speed * self.steps))
      if speed < SHRINK_SHARE * v_ego and lead.vLead - speed > SHRINK_LESS and spread < SHRINK_SPREAD:
        says = lead.vLead - max(speed, 0.0) - SHRINK_DOUBT
    self.frames = self.frames + 1 if says > 0.0 else 0
    self.slower = max(says if self.frames >= SHRINK_CONFIRM else 0.0, self.slower - SHRINK_FADES * self.dt, 0.0)
    return self.slower


NOBODY = SimpleNamespace(present=False, modelProb=0.0, dRel=0.0, vLead=0.0)


class SourcesBraking:
  """LeadBraking for the car ahead, and while the car's own camera or radar measures it, for the driving model's view of that car too: the list of the
  car's own camera says how fast it is 0.3 s late."""
  def __init__(self, dt: float, late: bool = True):
    """late: whether it is that list and not the radar"""
    self.late = late
    self.lead, self.seen, self.below = LeadBraking(dt), LeadBraking(dt), LeadBraking(dt)
    self.followed = Followed(dt)
    self.shrinking = Shrinking(dt)

  def update(self, lead, model, v_ego: float) -> Seen:
    said = self._by_speed(lead, model, v_ego)
    return said._replace(slower=max(said.slower, min(self.shrinking.update(lead, v_ego), max(lead.vLead, 0.0))))

  def _by_speed(self, lead, model, v_ego: float) -> Seen:
    braking, seen = self.lead.update(lead, v_ego), NOBODY
    if lead.present and len(model.leadsV3) and len(model.leadsV3[0].x):
      view = model.leadsV3[0]
      gap = view.x[0] - RADAR_TO_CAMERA
      if abs(gap - lead.dRel) < max(0.25 * gap, SAME_CAR):  # as radard decides that they are the same car
        seen = SimpleNamespace(present=True, modelProb=view.prob, dRel=gap, vLead=view.v[0] + (v_ego - model.velocity.x[0] if len(model.velocity.x) else 0.0))
    by_view = self.seen.update(seen, v_ego)
    if lead.radar and not self.late:
      # A view that falls to the measured speed is putting itself right: 19.5 to 16.6 m/s in 0.4 s behind a car that drove 17.4, and ours jabbed with
      # 2.4 m/s^2 (drive 00000021, 40:55). It counts when the radar sees that car brake, too, or for what it falls below the measured speed. Not with
      # the list: that car has braked for 0.3 s before the list says so, and then it was hit 9 times instead of 7 in 81 simulated cases
      below = self.below.update(SimpleNamespace(present=seen.present, modelProb=seen.modelProb, dRel=seen.dRel, vLead=min(seen.vLead, lead.vLead)), v_ego)
      if lead.aLeadK > -CONFIRMS:
        by_view = below
    if not lead.present or not lead.radar or by_view == 0.0:
      return self.followed.update(lead, braking, lead.vLead, v_ego)
    return self.followed.update(lead, max(braking, by_view), min(lead.vLead, seen.vLead), v_ego)
