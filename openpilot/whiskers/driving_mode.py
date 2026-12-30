"""How the car stops and how it pulls off, each with a setting of its own for the Normal and the Aggressive driving mode (WhiskersPilot).

openpilot's driving mode changes the distance, the braking and the pulling off all at once. On 2026-12-29 the operator liked how Aggressive pulls off and
hated how it stops, and the other way around in Normal. Here the two are apart. Relaxed is as gentle as it goes in both.

  stopping     how hard a stop may be, and so how late it begins (approach.py). In Aggressive, unless Firm is chosen, the lead planner is also as smooth as in
               Normal while the car closes in on the one ahead. The distance to other cars stays the driving mode's own.
  pulling off  how much is added to what the driving model asks for (accel_boost.py), how fast the push builds (smooth_stops.py), and how readily it pulls
               off with the car ahead (start_behind.py). Never more than openpilot's limit of 2 m/s^2.

Only for Hyundai with openpilot's gas and brake, as approach.py. Docs: docs/whiskerspilot/APPROACH.md.
"""
from __future__ import annotations

from typing import NamedTuple

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.whiskers import features

Personality = log.LongitudinalPersonality


class Stopping(NamedTuple):
  firm: float   # m/s^2 that a stop at a line may take
  spare: float  # s that are kept behind a car that is stopping
  smooth: bool  # the lead planner's changes of braking are as slow as in Normal


class PullingOff(NamedTuple):
  bias: float   # m/s^2 added on clear road
  gain: float   # and this share of what the model asks for
  jerk: float   # m/s^3
  behind: float  # m/s^2 at most for pulling off with the car ahead (start_behind.py), 0 for never


# firm: the driver's own stops are 1.9 to 2.0 from 13 to 4 mph. With 1.9 the bumper stands 0.6 to 2.5 m before four measured lines on recorded video, with 2.2
# only 0.3 to 1.0 m. On snow: approach.py, SLIPPERY_FOR
STOPPING = (Stopping(1.2, 1.0, True), Stopping(1.9, 0.8, True), Stopping(2.0, 0.6, False))
PULLING_OFF = (PullingOff(0.15, 0.1, 1.5, 0.0), PullingOff(0.3, 0.2, 2.5, 1.5), PullingOff(0.45, 0.3, 3.5, 2.0))
RELAXED = STOPPING[0], PullingOff(0.0, 0.0, 1.5, 0.0)
CLOSING = 0.5  # m/s


class Modes:
  """Read once, when the drive starts"""

  def __init__(self, params: Params):
    def chosen(table, param):
      return table[min(max(int(features.value(params, param)), 0), len(table) - 1)]
    self.modes = {
      Personality.standard: (chosen(STOPPING, "WhiskersStopNormal"), chosen(PULLING_OFF, "WhiskersGoNormal")),
      Personality.aggressive: (chosen(STOPPING, "WhiskersStopAggressive"), chosen(PULLING_OFF, "WhiskersGoAggressive")),
    }

  @staticmethod
  def create(CP, params: Params) -> Modes | None:
    return Modes(params) if CP.brand == "hyundai" and CP.openpilotLongitudinalControl else None

  def stopping(self, personality) -> Stopping:
    return self.modes.get(int(getattr(personality, "raw", personality)), RELAXED)[0]

  def pulling_off(self, personality) -> PullingOff:
    return self.modes.get(int(getattr(personality, "raw", personality)), RELAXED)[1]

  def for_lead(self, personality, radar_state):
    """The driving mode whose smoothness the lead planner takes"""
    closing = any(lead.present and lead.vRel < -CLOSING for lead in (radar_state.leadOne, radar_state.leadTwo))
    return Personality.standard if closing and personality == Personality.aggressive and self.stopping(personality).smooth else personality
