"""Says that the turn signal has paused the steering, so that nobody takes it for steering (WhiskersPilot), see whiskers/signal_pause.py.

It reports what controlsd really does (carControl.latActive), not what the rule says it should. The outline around the camera turns gray with it,
see WhiskersRoadView._border_status.
"""
from __future__ import annotations

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached

SIGNAL_TAIL = 1.6  # seconds after the signal in which steering may still be paused for it: 1 s, and some room for late messages
AMBER = rl.Color(0xDA, 0x6F, 0x25, 0xFF)
BACKGROUND = rl.Color(0x15, 0x15, 0x15, 0xE6)
TITLE_SIZE, DETAIL_SIZE, PADDING = 64, 40, 30


class SignalPauseBadge(Overlay):
  PARAMS = ("WhiskersSignalPause",)

  def __init__(self, view):
    super().__init__(view)
    self.signal_at = -1e9  # carState's time of the last message with one turn signal
    self.paused = False

  def update(self) -> bool:
    """Whether to say it now. Looked at every frame, also for the outline."""
    sm = ui_state.sm
    self.paused = False
    if not (any(self.on.values()) and ui_state.started and sm.alive['carState'] and sm.alive['carControl'] and sm.alive['selfdriveState']):
      return False
    CS = sm['carState']
    now = sm.logMonoTime['carState'] * 1e-9
    if CS.leftBlinker != CS.rightBlinker:
      self.signal_at = now
    self.paused = bool(sm['selfdriveState'].active and not sm['carControl'].latActive and now - self.signal_at < SIGNAL_TAIL and
                       not (CS.steerFaultTemporary or CS.steerFaultPermanent))
    return self.paused

  def render(self, zones: Zones) -> None:
    if not self.update():
      return
    zone = zones.signal_pause
    title, detail = tr("Steering Paused"), tr("You steer. Speed control stays on.")
    bold, regular = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.NORMAL)

    def fit(font, text: str, size: int) -> tuple[int, rl.Vector2]:
      width = measure_text_cached(font, text, size).x
      if width > zone.width - 2 * PADDING:
        size = int(size * (zone.width - 2 * PADDING) / width)
      return size, measure_text_cached(font, text, size)

    title_size, title_extent = fit(bold, title, TITLE_SIZE)
    detail_size, detail_extent = fit(regular, detail, DETAIL_SIZE)
    rl.draw_rectangle_rounded(zone, 0.3, 10, BACKGROUND)
    rl.draw_rectangle_rounded_lines_ex(zone, 0.3, 10, 8, AMBER)
    middle = zone.x + zone.width / 2
    rl.draw_text_ex(bold, title, rl.Vector2(middle - title_extent.x / 2, zone.y + 14), title_size, 0, AMBER)
    rl.draw_text_ex(regular, detail, rl.Vector2(middle - detail_extent.x / 2, zone.y + zone.height - detail_extent.y - 12), detail_size, 0, rl.WHITE)
