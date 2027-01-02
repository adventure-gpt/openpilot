"""Closer behind a moving car at low speed (WhiskersPilot): WhiskersCloseFollow, on by default, read when the drive starts.

"At low speeds, I'd like it to follow lead cars closer" (2027-01-02). Recorded behind a car at a steady 17 to 23 mph: the car kept 21.8 m, the operator's own
foot 12.6 m. The distance was the lead planner's: 1.45 s in Normal, 0.35 s from More Room Behind Cars, and 6 m. The driving model doesn't mind: with 1.1 s and
6 m it asked for what the car did, and only pushed back below 0.5 s.

This is the time that the lead planner leaves out of that: LESS up to 18 mph, nothing from 30 mph on, so faster roads stay as they are, and never below LEAST
in all. The 6 m stay, and with them the distance behind a car that stands. It is for a car that the radar measures and that drives on at about our speed. While
ours closes in, while that car brakes hard, when it stands before it was ever followed, on slippery roads and for a car that only the camera sees the usual
distance counts: with the camera alone the last meters of a stop got too short (simulated). docs/whiskerspilot/CLOSE-FOLLOW.md
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

LESS = 0.6                 # s
LEAST = 0.9                # s that are left at least, next to the 6 m
SPEED = (8.0, 13.4)        # m/s of our own: all of it, nothing of it
CLOSING = (0.6, 1.6)       # m/s that our car is faster: the same. Later, and brakes that give less than they are asked for used up the room
BRAKES = (-2.0, -1.0)      # m/s^2 of the car ahead: nothing, all of it
DRIVES = 1.5               # m/s, slower than that the car ahead is no reason to begin. One that was followed until it stands is
NEAR = (10.0, 4.0)         # m and s: cars farther ahead don't count, near or standing
CLOSES_UP = 1.0            # m/s, no faster than this is the distance taken back
LETS_GO = 1.0              # s/s


class CloseFollow:
  def __init__(self, enabled: bool, dt: float):
    self.enabled, self.dt = enabled, dt
    self.reset()

  def reset(self) -> None:
    self.less = 0.0

  def update(self, v_ego: float, leads: Sequence, usual: float, slippery: bool = False) -> float:
    """s less than usual to keep to the car ahead. leads: radarState's, the nearest first, usual: s that are kept without this"""
    if not self.enabled:
      return 0.0
    near = [lead for lead in leads if lead.present and lead.dRel < NEAR[0] + NEAR[1] * v_ego]
    wanted = 0.0
    if near and leads[0].present and leads[0].radar and not slippery and all(np.isfinite(lead.dRel + lead.vLead + lead.aLeadK) for lead in near):
      share = min(float(np.interp(v_ego - lead.vLead, CLOSING, (1.0, 0.0)) * np.interp(lead.aLeadK, BRAKES, (0.0, 1.0))) for lead in near)
      wanted = min(LESS, max(usual - LEAST, 0.0)) * share * float(np.interp(v_ego, SPEED, (1.0, 0.0)))
    if wanted > self.less and min(lead.vLead for lead in near) > DRIVES:
      self.less = min(wanted, self.less + CLOSES_UP / max(v_ego, 1.0) * self.dt)
    elif wanted < self.less:
      self.less = max(wanted, self.less - LETS_GO * self.dt)
    return self.less
