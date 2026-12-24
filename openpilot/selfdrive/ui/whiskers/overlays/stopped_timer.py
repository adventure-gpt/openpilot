"""How long the car has been standing (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones


class StoppedTimer(Overlay):
  PARAMS = ("WhiskersStoppedTimer",)

  def render(self, zones: Zones) -> None:
    pass  # not built yet
