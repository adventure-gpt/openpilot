"""The outside temperature and a low tire (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones


class CarInfo(Overlay):
  PARAMS = ("WhiskersOutsideTemp", "WhiskersTirePressure")

  def render(self, zones: Zones) -> None:
    pass  # not built yet
