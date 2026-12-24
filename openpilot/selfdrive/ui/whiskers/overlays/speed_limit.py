"""The speed limit, from the map or from the car's own navigation (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones


class SpeedLimitSign(Overlay):
  PARAMS = ("WhiskersSpeedLimitSign",)

  def render(self, zones: Zones) -> None:
    pass  # not built yet
