"""Doesn't chase every little change in the speed of the car ahead (WhiskersPilot): WhiskersSteadyFollow, on by default, read when the drive starts.

Over 104 recorded minutes behind other cars above 45 mph the car swayed as much as the one ahead, 0.45 against 0.41 mph, with a change between gas and
brake that can be felt 1.3 times a minute. Drive 00000020, 58:50 to 59:16: the car ahead varied by some 1.5 mph at 60 m, and the plan went from -0.57
to +0.36 to -0.59 m/s^2, because speeding up after it made the next slowdown necessary.

So the car speeds up toward the average speed of the car ahead over the last seconds, and toward the usual distance. That is a limit for the gas alone:
it never brakes, never brakes less, and never asks for more. It lets go when the car ahead really drives off, when we are clearly slower than it is, when
there is much more room than usual, with a turn signal (to pass), and below highway speed.
"""
import numpy as np

AVERAGE = 8.0                         # s
FOR_SPEED, FOR_ROOM = 0.15, 0.01      # m/s^2 for each m/s that the car ahead is faster on average, and for each m of room over the usual
STOP_GAP = 6.0                        # m, next to the time gap: the lead planner's
DRIVES_OFF = (1.4, 2.6)               # m/s faster than its average
BEHIND = (0.6, 1.8)                   # m/s slower than its average: we have to catch up, that isn't sway
ROOM = (0.4, 0.9)                     # s over the usual gap
SPEED = (15.0, 20.0)                  # m/s of our own: no limit, all of it
FREE = 2.0                            # m/s^2, no limit any more
JUMP = 3.0                            # m from one plan to the next: another car


class SteadyFollow:
  def __init__(self, enabled: bool, dt: float):
    self.enabled, self.dt = enabled, dt
    self.reset()

  def reset(self) -> None:
    self.average: float | None = None
    self.at = 0.0

  def update(self, v_ego: float, lead, signal: bool, t_follow: float, planned: float) -> float:
    if not self.enabled:
      return planned
    if not lead.present or not np.isfinite(lead.dRel + lead.vLead):
      self.reset()
      return planned
    if self.average is None or abs(lead.dRel - self.at) > JUMP:
      self.average = lead.vLead
    self.at = lead.dRel
    self.average += self.dt / AVERAGE * (lead.vLead - self.average)
    if signal or planned <= 0.0:
      return planned
    room = lead.dRel - STOP_GAP - t_follow * v_ego
    free = max(np.interp(lead.vLead - self.average, DRIVES_OFF, (0.0, 1.0)), np.interp(room / max(v_ego, 1.0), ROOM, (0.0, 1.0)),
               np.interp(v_ego, SPEED, (1.0, 0.0)), np.interp(self.average - v_ego, BEHIND, (0.0, 1.0)))
    limit = FOR_SPEED * (self.average - v_ego) + FOR_ROOM * room + FREE * free
    return float(min(planned, max(limit, 0.0)))
