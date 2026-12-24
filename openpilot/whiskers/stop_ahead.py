"""Warns when the map shows a stop ahead and the car isn't slowing down for it (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.selfdrived.events import Alert


class StopAhead:
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    return None  # not built yet
