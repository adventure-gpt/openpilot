"""Says what roadinfod found on the way: roadwork and severe weather (WhiskersPilot)."""
from __future__ import annotations

from openpilot.selfdrive.selfdrived.events import Alert


class RoadNotices:
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    return None  # not built yet
