"""How long the car has been standing (WhiskersPilot).

The idea and the rules (after a few seconds, not in reverse, not right at the start of a drive) are from StarPilot's onroad_stopped_timer.py
(MIT), and FrogPilot has the same.
"""
from __future__ import annotations

import time

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.whiskers import theme

SHOW_AFTER = 5.0  # s of standing
NOT_BEFORE = 60.0  # s into a drive
FONT_SIZE = 80
BACKGROUND = rl.Color(0, 0, 0, 166)


class StopClock:
  """How long the car has stood, from carState."""

  def __init__(self):
    self._since: float | None = None
    self._seen = 0.0

  def update(self, sm, now: float, drive_started: float) -> float | None:
    """The seconds to show, or None."""
    if now - self._seen > 1.0:  # nobody looked for a while, so what was counted is not known to be one stop
      self._since = None
    self._seen = now
    CS = sm['carState']
    if not (sm.alive['carState'] and sm.valid['carState']) or not CS.standstill or CS.gearShifter in ('park', 'reverse'):
      self._since = None
      return None
    if self._since is None:
      self._since = now
    standing = now - self._since
    return standing if standing >= SHOW_AFTER and now - drive_started >= NOT_BEFORE else None


def clock_text(seconds: float) -> str:
  minutes, seconds = divmod(int(seconds), 60)
  hours, minutes = divmod(minutes, 60)
  return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


class StoppedTimer(Overlay):
  PARAMS = ("WhiskersStoppedTimer",)

  def __init__(self, view):
    super().__init__(view)
    self.clock = StopClock()
    self._font = None

  def render(self, zones: Zones) -> None:
    standing = self.clock.update(ui_state.sm, time.monotonic(), ui_state.started_time)
    if standing is None:
      return
    if self._font is None:
      self._font = gui_app.font(FontWeight.BOLD)
    text = clock_text(standing)
    size = measure_text_cached(self._font, text, FONT_SIZE)
    zone = zones.stopped_timer
    box = rl.Rectangle(zone.x + (zone.width - size.x - 60) / 2, zone.y, size.x + 60, size.y + 12)
    rl.draw_rectangle_rounded(box, 0.5, 10, BACKGROUND)
    rl.draw_text_ex(self._font, text, rl.Vector2(box.x + 30, box.y + 6), FONT_SIZE, 0, theme.TEXT)
