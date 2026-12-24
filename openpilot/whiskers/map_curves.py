"""Slows down for curves and ramps on the route that the camera can't see yet (WhiskersPilot)."""
from __future__ import annotations


class MapCurves:
  hold = False

  def __init__(self, CP, dt: float):
    self.dt = dt

  def reset(self) -> None:
    pass

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    return None  # not built yet

  def fill(self, wish) -> None:
    pass
