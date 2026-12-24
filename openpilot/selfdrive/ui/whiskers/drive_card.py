"""The card about the last drive on the 3X home screen: how it went, and the mark for a blind comparison (WhiskersPilot).

Shown in place of the navigation card after a drive, until "Done". Only while parked: the home screen isn't there while driving.
"""
from __future__ import annotations

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FONT_SCALE, FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.label import gui_label
from openpilot.whiskers import blind_test, drive_summary, features, theme

PADDING = 60
BUTTON_HEIGHT = 130
GAP = 30
TEXT_SIZES = (44, 40, 36)  # the largest in which everything fits
LINE_GAP = 14


class DriveCard(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._lines: list[str] = []
    self._ask: str = ""  # the kind of blind comparison that waits for a mark
    self._thanks: list[str] = []
    self._drive: str | None = None
    self.shown = False
    self._done = self._child(Button(lambda: tr("Done"), self._on_done, font_size=48))
    self._up = self._child(Button(lambda: tr("Thumbs Up"), lambda: self._rate(True), button_style=ButtonStyle.PRIMARY, font_size=48))
    self._down = self._child(Button(lambda: tr("Thumbs Down"), lambda: self._rate(False), font_size=48))

  def refresh(self) -> None:
    summary = drive_summary.read(self._params)
    drive = summary.get("drive") if summary is not None else None
    if drive != self._drive:  # another drive since: what was said about the last mark is over
      self._drive, self._thanks = drive, []
    state = blind_test.state(self._params)
    pending = state.get("pending") if isinstance(state.get("pending"), dict) else None
    ask = (features.value(self._params, blind_test.SETTING) != "" and summary is not None and pending is not None
           and pending.get("id") == summary.get("blindId") and summary.get("blind") in blind_test.TESTS)
    self._ask = summary["blind"] if ask else ""
    report = summary is not None and not summary.get("dismissed") and features.on(self._params, "WhiskersDriveSummary")
    self._lines = drive_summary.lines(summary, ui_state.is_metric) if report else []
    self.shown = bool(self._ask or self._lines or self._thanks)

  def _on_done(self) -> None:
    drive_summary.dismiss(self._params)
    if self._ask:  # nobody is asked twice
      state = blind_test.state(self._params)
      state.pop("pending", None)
      self._params.put(blind_test.STATE, state, block=True)
    self._thanks = []
    self.refresh()

  def _rate(self, good: bool) -> None:
    kind = self._ask
    if blind_test.rate(self._params, good):
      self._thanks = [tr("Saved.")] + blind_test.result(self._params, kind)
    self.refresh()

  def _render(self, rect: rl.Rectangle):
    theme.card(rect)
    x, width = rect.x + PADDING, rect.width - 2 * PADDING
    gui_label(rl.Rectangle(x, rect.y + 48, width, 90), tr("Last Drive"), 72, theme.TEXT, FontWeight.BOLD)
    theme.brand_line(x, rect.y + 156, 170, 6)

    bottom = rect.y + rect.height - PADDING - BUTTON_HEIGHT - GAP
    asking = bool(self._ask)
    if asking:
      bottom -= BUTTON_HEIGHT + 110
    font = gui_app.font(FontWeight.NORMAL)
    y = rect.y + 196
    for size in TEXT_SIZES:
      texts = [wrap_text(font, text, size, int(width)) for text in self._thanks or self._lines]
      if y + sum(len(lines) for lines in texts) * size * FONT_SCALE + LINE_GAP * (len(texts) - 1) <= bottom:
        break
    for lines in texts:
      for line in lines:
        if y + size * FONT_SCALE > bottom:
          break
        rl.draw_text_ex(font, line, rl.Vector2(x, y), size, 0, theme.TEXT)
        y += size * FONT_SCALE
      y += LINE_GAP

    if asking:
      top = rect.y + rect.height - PADDING - 2 * BUTTON_HEIGHT - GAP - 80
      gui_label(rl.Rectangle(x, top, width, 70), tr("How did that drive feel?"), 52, theme.CYAN, FontWeight.MEDIUM)
      half = (width - GAP) / 2
      self._up.render(rl.Rectangle(x, top + 80, half, BUTTON_HEIGHT))
      self._down.render(rl.Rectangle(x + half + GAP, top + 80, half, BUTTON_HEIGHT))
    self._done.render(rl.Rectangle(x, rect.y + rect.height - PADDING - BUTTON_HEIGHT, width, BUTTON_HEIGHT))
