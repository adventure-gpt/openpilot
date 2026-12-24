"""One chime when the car has been well over the speed limit for a few seconds (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.selfdrived.events import Alert


class SpeedChime:
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    return None  # not built yet
