"""Pulling off with the car ahead (WhiskersPilot), instead of well after it. Part of Pulling Off in Normal and Aggressive Mode, not in Calm.

On 2026-12-30 (drive 0000001a, 12:05) the car ahead drove off, ours let go of the brake 0.5 s later, rolled after 1.6 s and pulled with all it may after 4.2 s,
16 m behind. The driver pressed the gas at five of six such starts. The lead planner builds the gas with 0.5 m/s^3 only.

It raises the plan for the first meters behind a car that drives away, and only while openpilot has let go of the brake by itself and the driving model wants
to go too, so a light that turned red keeps the car where it is. Never more than cruise allows, never faster than the car ahead, and only with room to stop
behind that car should it stop again. Everything that slows down has its say after this. Never tried in a car.
"""
from __future__ import annotations

from openpilot.common.realtime import DT_MDL

STANDS = 0.3        # m/s, it begins from a standstill only...
OVER = 6.0          # m/s, ...and ends here
LEAD_MOVES = 0.5    # m/s
LEAD_FOR = 0.15     # s, one noisy frame of the camera is no start
LEAD_SLOWS = -0.3   # m/s^2, that car is stopping again
MODEL_GOES = 0.05   # m/s^2, what the model asks for itself, without what Pulling Off adds to it
GAIN = 1.0          # 1/s, for each m/s that the car ahead is faster
LEAD_PULLS = 0.5    # m/s^2 more than the car ahead pulls with, no more: behind one that only creeps or has reached its speed there is no hurry
JERK = 2.5          # m/s^3
JERK_OFF = 3.0
ROOM = 3.5          # m that are left if both stop:
LEAD_STOPS = 4.0    # m/s^2
STOPS = 2.0         # m/s^2
LATE = 0.8          # s, until our own brakes answer


class StartBehind:
  lets_go = False

  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.reset()

  def reset(self) -> None:
    self.starting = False
    self.moves_for = 0.0
    self.out: float | None = None

  def update(self, v_ego: float, lead, model_accel: float, stop: bool, planned: float, cruise: float, most: float, model_stops: bool = True) -> float:
    """The plan, or more. lead: radarState.leadOne. stop: whether anything holds the car. most: m/s^2, 0 for never"""
    if v_ego < STANDS:
      self.starting = True
    elif v_ego > OVER:
      self.starting = False
    moves = lead.present and lead.vLead > LEAD_MOVES and lead.aLeadK > LEAD_SLOWS
    self.moves_for = self.moves_for + self.dt if moves else 0.0
    if stop or planned <= 0.0 or not self.starting or not moves or model_accel < MODEL_GOES:
      self.out = None
      return planned

    room = lead.dRel + lead.vLead ** 2 / (2 * LEAD_STOPS) - v_ego ** 2 / (2 * STOPS) - LATE * v_ego
    wanted = min(most, cruise, max(lead.aLeadK, 0.0) + LEAD_PULLS, GAIN * max(lead.vLead - v_ego, 0.0)) if self.moves_for > LEAD_FOR and room > ROOM else 0.0
    last = planned if self.out is None else self.out
    self.out = min(max(wanted, last - JERK_OFF * self.dt), last + JERK * self.dt)
    if self.out <= planned:
      self.out = None
      return planned
    return self.out
