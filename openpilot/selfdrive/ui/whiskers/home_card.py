"""The cards on the 3X home screen (WhiskersPilot): navigation, and where the drives are."""
from __future__ import annotations

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.navigation import destinations
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.destination import PhoneDialog, open_search
from openpilot.selfdrive.ui.whiskers.nav_text import display_text
from openpilot.system.loggerd.config import get_available_bytes
from openpilot.system.ui.lib.application import FONT_SCALE, FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.label import gui_label

PADDING = 70
BUTTON_HEIGHT = 150
GAP = 30


class NavigationCard(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._places: dict[str, dict] = {}
    self._current: dict | None = None
    self._search = self._child(Button(lambda: tr("End Route") if self._current else tr("Search"), self._on_search, button_style=ButtonStyle.PRIMARY))
    self._phone = self._child(Button(lambda: tr("Use Phone"), lambda: gui_app.push_widget(PhoneDialog(self._params))))
    self._favorites = {slot: self._child(Button(label, lambda s=slot: self._go(self._places[s]))) for slot, label in
                       (('home', lambda: tr("Home")), ('work', lambda: tr("Work")))}
    self.refresh()

  def refresh(self) -> None:
    self._places = destinations.favorites(self._params)
    self._current = destinations.current(self._params)

  def _go(self, place: dict) -> None:
    destinations.set_destination(self._params, place)
    ui_state.update_params()
    self.refresh()

  def _on_search(self) -> None:
    if self._current:
      destinations.clear_destination(self._params)
      ui_state.update_params()
      self.refresh()
    else:
      open_search(self._go)

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rounded(rect, 0.025, 10, rl.Color(24, 30, 35, 255))
    x, width = rect.x + PADDING, rect.width - 2 * PADDING
    title = display_text(destinations.label(self._current)) if self._current else tr("Where to?")
    detail = tr("Starts when you drive off") if self._current else tr("Directions and route following")
    gui_label(rl.Rectangle(x, rect.y + 60, width, 110), title, 96, rl.WHITE, FontWeight.BOLD)
    gui_label(rl.Rectangle(x, rect.y + 180, width, 70), detail, 50, rl.Color(190, 198, 204, 255))
    rows = [[self._search, self._phone]]
    favorites = [self._favorites[slot] for slot in destinations.FAVORITE_SLOTS if slot in self._places]
    if favorites and not self._current:
      rows.append(favorites)
    y = rect.y + rect.height - PADDING - len(rows) * BUTTON_HEIGHT - (len(rows) - 1) * GAP
    for row in rows:
      w = (width - GAP) / 2
      for i, button in enumerate(row):
        button.render(rl.Rectangle(x + i * (w + GAP), y, w, BUTTON_HEIGHT))
      y += BUTTON_HEIGHT + GAP


class DrivesCard(Widget):
  """In the place of comma connect and prime: this build keeps the drives to itself."""

  def __init__(self):
    super().__init__()
    self._free = 0
    self.refresh()

  def refresh(self) -> None:
    self._free = get_available_bytes(default=0)

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rounded(rect, 0.03, 10, rl.Color(24, 30, 35, 255))
    x, width = rect.x + PADDING, rect.width - 2 * PADDING
    gui_label(rl.Rectangle(x, rect.y + 60, width, 90), tr("Your Drives"), 75, rl.WHITE, FontWeight.BOLD)
    y = rect.y + 180
    font = gui_app.font(FontWeight.NORMAL)
    for text in (tr("They stay on this device until you copy them to a computer. Nothing is sent to comma."),
                 tr("{} GB free. When it runs low, the oldest drives are deleted.").format(round(self._free / 1e9))):
      for line in wrap_text(font, text, 50, int(width)):
        rl.draw_text_ex(font, line, rl.Vector2(x, y), 50, 0, rl.Color(190, 198, 204, 255))
        y += 50 * FONT_SCALE
      y += 40
