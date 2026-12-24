"""Rain and ice, as far as the car knows: the wipers and the outside temperature (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.selfdrived.events import Alert


class RainIce:
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    return None  # not built yet
