"""How much of the car's steering is in use (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones


class SteeringBar(Overlay):
  PARAMS = ("WhiskersSteeringBar",)

  def render(self, zones: Zones) -> None:
    pass  # not built yet
