"""A mark at the edge of the screen while a car is in the blind spot (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones


class BlindSpotMarks(Overlay):
  PARAMS = ("WhiskersBlindSpotMarks",)

  def render(self, zones: Zones) -> None:
    pass  # not built yet
