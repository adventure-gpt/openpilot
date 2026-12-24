"""The distance to the car ahead, and whether radar or camera says so (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones


class LeadMarker(Overlay):
  PARAMS = ("WhiskersLeadMarker",)

  def render(self, zones: Zones) -> None:
    pass  # not built yet
