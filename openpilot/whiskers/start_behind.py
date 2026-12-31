"""Pulling off with the car ahead (WhiskersPilot), instead of well after it. Part of Pulling Off in Normal and Aggressive Mode, not in Calm.

On 2026-12-30 (drive 0000001a, 12:05) the car ahead drove off, ours let go of the brake 0.5 s later, rolled after 1.6 s and pulled with all it may after 4.2 s,
16 m behind. The driver pressed the gas at five of six such starts. The lead planner builds the gas with 0.5 m/s^3 only.

It raises the plan for the first meters behind a car that drives away, and only while openpilot has let go of the brake by itself and the driving model wants
to go too, so a light that turned red keeps the car where it is. Never more than cruise allows, never faster than the car ahead, and only with room to stop
behind that car should it stop again. Everything that slows down has its say after this. Never tried in a car.

Behind a car that a sensor measures it goes earlier still. On drive 00000021 the driver pressed the gas at nearly every start behind a car: the lead
planner's "stand still" came back for some frames and with it the brake (36:25, 1.2 s lost), and the car doesn't move at all for less than 0.5 m/s^2
(38:32, 2.7 s at 0.2). So when that car rolls and the driving model wants to go too, the lead planner doesn't hold ours any more, and it begins with
what moves it. And below 7 mph this car gives only 65 to 75% of what it is asked for (drives 0000001a, 0000001d and 00000021), so there it asks for more.
The stronger push needs more room than the usual one and ends at 3 m/s: that car may stop again a few seconds later.
"""
from __future__ import annotations

import numpy as np

from openpilot.common.realtime import DT_MDL

STANDS = 0.3        # m/s, it begins from a standstill only...
OVER = 6.0          # m/s, ...and ends here
LEAD_MOVES = 0.5    # m/s
LEAD_FOR = 0.15     # s, one noisy frame of the camera is no start
LEAD_SLOWS = -0.3   # m/s^2, that car is stopping again
ROLLS = 0.25        # m/s, of a car that a sensor measures
ROLLS_FOR = 0.1     # s
MODEL_WANTS = 0.2   # m/s^2, the model has to be sure for that
MOVES_US = 0.6      # m/s^2, less doesn't get the car rolling
MODEL_PULL = 1.2    # m/s^2. The other car's acceleration is known late, what the model asks for counts up to this
PLANNED = -0.2      # m/s^2, the lead planner has a reason to brake below this
MODEL_GOES = 0.05   # m/s^2, what the model asks for itself, without what Pulling Off adds to it
GAIN = 1.5          # 1/s, for each m/s that the car ahead is faster
LEAD_PULLS = 0.5    # m/s^2 more than the car ahead pulls with, no more: behind one that only creeps or has reached its speed there is no hurry
JERK = 2.5          # m/s^3
JERK_OFF = 3.0
ROOM = 3.5          # m that are left if both stop:
LEAD_STOPS = 4.0    # m/s^2
STOPS = 2.0         # m/s^2
LATE = 0.8          # s, until our own brakes answer
WEAK_BP = [3.0, 5.0]  # m/s, up to here the car gives less than it is asked for...
WEAK_V = [0.5, 0.0]   # m/s^2, ...by about this much
MOST = 2.0          # m/s^2, openpilot's limit
EXTRA_ROOM = 7.0    # m, all of the stronger push only with this much room, none of it at ROOM...
EXTRA_BP = [2.5, 3.5]  # m/s, ...and it ends here. Cars that stop again after 3 to 4 s made for hard braking otherwise


class StartBehind:
  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.reset()

  def reset(self) -> None:
    self.starting = False
    self.moves_for = self.rolls_for = 0.0
    self.out: float | None = None
    self.lets_go = False  # whether the plan's "stand still" doesn't count

  def update(self, v_ego: float, lead, model_accel: float, stop: bool, planned: float, cruise: float, most: float, model_stops: bool = True) -> float:
    """The plan, or more. lead: radarState.leadOne. stop: whether anything holds the car, model_stops: the driving model does. most: m/s^2, 0 for never"""
    if v_ego < STANDS:
      self.starting = True
    elif v_ego > OVER:
      self.starting = False
    moves = lead.present and lead.vLead > LEAD_MOVES and lead.aLeadK > LEAD_SLOWS
    self.moves_for = self.moves_for + self.dt if moves else 0.0
    rolls = lead.present and lead.radar and lead.vLead > ROLLS and lead.aLeadK > 0.0
    self.rolls_for = self.rolls_for + self.dt if rolls else 0.0
    self.lets_go = self.starting and v_ego < LEAD_MOVES and self.rolls_for > ROLLS_FOR and not model_stops and model_accel > MODEL_WANTS and \
                   planned > PLANNED and cruise > 0.0 and most > 0.0 and lead.dRel > ROOM and lead.vLead > v_ego
    if not self.lets_go and (stop or planned <= 0.0 or not self.starting or not moves or model_accel < MODEL_GOES):
      self.out = None
      return planned

    usual_most = most
    if most > 0.0:
      most = min(most + float(np.interp(v_ego, WEAK_BP, WEAK_V)), max(most, MOST))
    # until our own brakes answer it still gets faster with what is asked for now
    v_late = v_ego + LATE * max(planned if self.out is None else self.out, 0.0)
    room = lead.dRel + lead.vLead ** 2 / (2 * LEAD_STOPS) - v_late ** 2 / (2 * STOPS) - LATE * (v_ego + v_late) / 2
    pulls = max(lead.aLeadK, min(model_accel, MODEL_PULL) if lead.radar else 0.0, 0.0)
    faster = max(lead.vLead - v_ego, 0.0)
    wanted = 0.0
    if self.moves_for > LEAD_FOR and room > ROOM:
      wanted = min(usual_most, cruise, max(lead.aLeadK, 0.0) + LEAD_PULLS, faster)
      extra = max(min(most, cruise, pulls + LEAD_PULLS, GAIN * faster) - wanted, 0.0)
      wanted += 0.0 * extra * float(np.interp(room, [ROOM, EXTRA_ROOM], [0.0, 1.0]) * np.interp(v_ego, EXTRA_BP, [1.0, 0.0]))
    if self.lets_go:
      wanted = max(wanted, min(MOVES_US, most, cruise))
    last = max(planned, 0.0) if self.out is None else self.out
    self.out = min(max(wanted, last - JERK_OFF * self.dt), last + JERK * self.dt)
    if self.out <= planned:
      self.out = None
      return planned
    return self.out
