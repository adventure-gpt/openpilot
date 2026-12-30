"""No harder braking behind a car ahead than it takes, while there is road left (WhiskersPilot).

The lead planner takes a slower car for too close when it is still 3 s ahead, and brakes at once: at 71 mph with 0.8 m/s^2 for one that was 11 mph
slower, where 0.3 were enough, and the driver pressed the gas (drive 0000001d, 34:00). Part of Keep Up Speed. This works out the even braking that ends
at the usual distance, or behind that car if it brakes to a stop, and lets the planner ask for that and a little more.

Only for a car that a sensor measures: the camera alone takes a standing car far ahead for a moving one. Only while there is road left, and while little
is needed: the closer and the harder, the more it is the planner's own request again.
"""
import numpy as np

from openpilot.whiskers.hard_brake import required_decel

RESERVE, MORE = 1.15, 0.05  # times what it takes, and m/s^2 on top
KEEPS_BRAKING = 0.1        # m/s^2 that the car ahead is taken to brake with, at least
STOP_GAP = 6.0             # m behind it, if it stops
MARGIN = 4.0               # m, and the usual time gap, if it drives on
HEADWAY = ((2.4, 3.2), (0.0, 1.0))   # s, share: closer than that it is the planner's
NEED = ((1.0, 1.6), (1.0, 0.0))      # m/s^2, share: so is hard braking
SURE = 0.9                 # the camera's probability, next to the sensor
FROM = 5.0                 # m/s
FRAMES = 6                 # that the sensor has to have measured this car
JUMP = 3.0                 # m from one frame to the next: another car
RISES = 3.0                # m/s^3 that the relief may grow with


SURE_SOON = 0.45           # the same for a car that the camera only expects to be ahead in 2 s

CUT_IN_SPEED = 13.0        # m/s
CUT_IN_HEADWAY = (0.6, 2.0)  # s
CUT_IN_BRAKING = ((0.6, 0.9), (1.3, 0.7))  # s, m/s^2: enough to make room behind a car that is no slower
CUT_IN_SLOWER = 0.3        # m/s
CUT_IN_BRAKES = 0.4        # m/s^2
CUT_IN_FRAMES = 3


class CutIn:
  """A car that cuts in close ahead but isn't slower than ours: room is made gently. The lead planner braked with 1.8 at 60 mph for one that was 2 mph faster,
  and lost 4.5 mph (drive 0000001d, 11:41). As soon as that car brakes or is slower, the planner has it all again."""
  def __init__(self, dt: float):
    self.dt = dt
    self.reset()

  def reset(self) -> None:
    self.frames, self.relief = 0, 0.0

  def update(self, v_ego: float, leads: list, after: bool, planned: float) -> float:
    ahead = [lead for lead in leads if lead.present]
    fine = bool(ahead) and not after and v_ego > CUT_IN_SPEED and all(
      lead.modelProb > SURE and lead.vLead > v_ego - CUT_IN_SLOWER and lead.aLeadK > -CUT_IN_BRAKES and
      CUT_IN_HEADWAY[0] < lead.dRel / v_ego < CUT_IN_HEADWAY[1] for lead in ahead)
    self.frames = self.frames + 1 if fine else 0
    allowed = 0.0
    if self.frames >= CUT_IN_FRAMES:
      allowed = max(-planned - float(np.interp(min(lead.dRel for lead in ahead) / v_ego, *CUT_IN_BRAKING)), 0.0)
    self.relief = min(allowed, self.relief + RISES * self.dt)
    return planned + self.relief


class LeadEase:
  def __init__(self, dt: float, delay: float, sure: float = SURE):
    self.dt, self.delay, self.sure = dt, delay, sure
    self.reset()

  def reset(self) -> None:
    self.frames, self.at, self.relief = 0, 0.0, 0.0

  def update(self, v_ego: float, a_ego: float, lead, after: bool, t_follow: float, planned: float) -> float:
    """The lead planner's request, or less braking. after: that car is seen to brake hard, or was (lead_braking.py)"""
    measured = lead.present and lead.radar and lead.modelProb > self.sure and np.isfinite(lead.dRel + lead.vLead + lead.aLeadK)
    self.frames = self.frames + 1 if measured and (self.frames == 0 or abs(lead.dRel - self.at) < JUMP) else 0
    self.at = lead.dRel if measured else 0.0
    allowed = 0.0
    if self.frames >= FRAMES and not after and planned < 0.0 and v_ego > FROM:
      braking = min(lead.aLeadK, -KEEPS_BRAKING)
      stops = required_decel(v_ego, min(a_ego, 0.0), lead.dRel, lead.vLead, braking, self.delay, STOP_GAP)
      room = lead.dRel - MARGIN - t_follow * lead.vLead
      follows = max(v_ego - lead.vLead, 0.0) ** 2 / (2 * room) if room > 1.0 else np.inf
      need = max(stops, follows)
      share = float(np.interp(lead.dRel / v_ego, *HEADWAY) * np.interp(need, *NEED))
      if share > 0.0:
        allowed = share * max(-planned - RESERVE * need - MORE, 0.0)
    self.relief = min(allowed, self.relief + RISES * self.dt)
    return planned + self.relief
