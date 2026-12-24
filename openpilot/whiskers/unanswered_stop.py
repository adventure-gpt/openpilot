"""Brings the car to a stop when nobody answers a take-over alert (WhiskersPilot)."""
from __future__ import annotations


class UnansweredStop:
  hold = False

  def __init__(self, CP, dt: float):
    self.dt = dt

  def reset(self) -> None:
    pass

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    return None  # not built yet

  def fill(self, wish) -> None:
    pass
