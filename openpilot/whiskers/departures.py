"""A quiet chime when the light turns green or the car ahead leaves, while the car stands (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.selfdrived.events import Alert


class GreenLight:
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    return None  # not built yet


class LeadDeparture:
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    return None  # not built yet
