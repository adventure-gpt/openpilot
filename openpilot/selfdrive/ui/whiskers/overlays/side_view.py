"""The side window from the cabin camera while the driver signals (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones


class SideView(Overlay):
  PARAMS = ("WhiskersSideView",)

  def render(self, zones: Zones) -> None:
    pass  # not built yet
