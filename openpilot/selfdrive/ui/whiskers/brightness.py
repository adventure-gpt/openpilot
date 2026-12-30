"""The screen's brightness by day and by night, each with its own setting (WhiskersPilot).

Without a choice it is openpilot's automatic one, which follows the road camera's exposure. A chosen level replaces it for as long as it is day, or night:
decided as for the calm night screen, by the headlights and the camera, so a bridge or a lit junction doesn't change it. Only while the car is on; the
screen of a parked car has its own brightness.

No raylib here. ui_state.py asks it for the level, in percent of the backlight. Below 30 the display can't go, so the picture is darkened instead.
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.selfdrive.ui.whiskers.night import Darkness
from openpilot.whiskers import features

DAY, NIGHT = "WhiskersDayBrightness", "WhiskersNightBrightness"
SETTINGS_EVERY = 1.0  # s


class Brightness:
  def __init__(self, params: Params | None = None):
    self._params = params or Params()
    self._read_at: float | None = None
    self._darkness = Darkness()
    self._chosen = {DAY: 0, NIGHT: 0}
    self.changed = False  # a setting was, just now: show it at once, without the usual slow change

  def update(self, lights: str, light: float, automatic: float, now: float) -> float:
    dark = self._darkness.update(lights, light, now)
    self.changed = False
    if self._read_at is None or now - self._read_at >= SETTINGS_EVERY:
      chosen = {param: int(features.value(self._params, param)) for param in self._chosen}
      self.changed = self._read_at is not None and chosen != self._chosen
      self._chosen, self._read_at = chosen, now
    return float(self._chosen[NIGHT if dark else DAY] or automatic)
