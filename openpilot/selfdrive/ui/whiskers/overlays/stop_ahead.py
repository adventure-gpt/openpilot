"""The next stop sign or traffic light on the map (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones


class StopAheadSign(Overlay):
  PARAMS = ("WhiskersStopAhead",)

  def render(self, zones: Zones) -> None:
    pass  # not built yet
