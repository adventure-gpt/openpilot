"""The cards on the 3X home screen (WhiskersPilot): navigation, where the drives are, and pairing with comma. Setup has its own, setup_card.py."""
from __future__ import annotations

import time
from collections.abc import Callable

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.navigation import destinations
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers import large_text
from openpilot.selfdrive.ui.whiskers.destination import PhoneDialog, may_type, open_search
from openpilot.selfdrive.ui.whiskers.nav_text import display_text
from openpilot.system.loggerd.config import get_available_bytes
from openpilot.system.ui.lib.application import FONT_SCALE, FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr, trn
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.label import gui_label
from openpilot.whiskers import features, theme
from openpilot.whiskers.drives import count_drives
from openpilot.whiskers.policy import COMMA_DRIVES, comma_uses_allowed

PADDING = 60
SMALL_PADDING = 44
BUTTON_PADDING = 24
BUTTON_HEIGHT = 150
ROAD_BUTTON_HEIGHT = 190  # in the car, at arm's length
GAP = 30
TITLE, TWO_LINES = 96, 76  # sizes of the title in one line, and of one that needs two
REFRESH_EVERY = 1.0  # s: a destination may come from the phone


def fitting(text: str, normal: int, smallest: int, width: float, weight: FontWeight) -> int:
  """The normal size, or the one of Larger Text, or what fits into the width down to the smallest."""
  size = large_text.size(normal)
  return max(smallest, large_text.fit(size, measure_text_cached(gui_app.font(weight), text, size).x, width))


def title_lines(text: str, width: float, road: bool) -> tuple[list[str], int]:
  """A title in one line, or a long one, such as a street address, in two smaller ones. What is still too long ends in "..."."""
  font = gui_app.font(FontWeight.BOLD)
  size = fitting(text, TITLE, TITLE, width, FontWeight.BOLD) if road else TITLE
  if measure_text_cached(font, text, size).x <= width:
    return [text], size
  first, *rest = wrap_text(font, text, TWO_LINES, int(width))
  return [first, " ".join(rest)] if rest else [first], TWO_LINES


def draw_paragraphs(paragraphs, x: float, y: float, width: float, size: int, bottom: float) -> None:
  """As many lines as fit above the bottom."""
  font = gui_app.font(FontWeight.NORMAL)
  for text in paragraphs:
    for line in wrap_text(font, text, size, int(width)):
      if y + size * FONT_SCALE > bottom:
        return
      rl.draw_text_ex(font, line, rl.Vector2(x, y), size, 0, theme.SOFT)
      y += size * FONT_SCALE
    y += size * 0.7


class NavigationCard(Widget):
  """Large once setup is done, and small beside the setup card until then. Also on the driving screen before the car is driven (onroad.py): with
  on_map it has a way back to the map, which comes by itself once a destination is chosen."""

  def __init__(self, on_map: Callable[[], None] | None = None):
    super().__init__()
    self._params = Params()
    self._on_map = on_map
    self._refreshed = 0.0
    self._seen_set: bool | None = None  # whether ui_state had a destination at the last refresh
    self._just_shown = False
    self._places: dict[str, dict] = {}
    self._current: dict | None = None
    self._pin = gui_app.texture(theme.PIN)
    self._small_pin = gui_app.texture(theme.PIN, 82, 110)
    self._search = self._child(Button(lambda: tr("End Route") if self._current else tr("Search"), self._on_search, button_style=ButtonStyle.PRIMARY,
                                      font_size=50))
    self._phone = self._child(Button(lambda: tr("Use Phone"), lambda: gui_app.push_widget(PhoneDialog(self._params)), font_size=50))
    self._favorites = {slot: self._child(Button(label, lambda s=slot: self._go(self._places[s]), font_size=50)) for slot, label in
                       (('home', lambda: tr("Home")), ('work', lambda: tr("Work")))}
    self._map = self._child(Button(lambda: tr("Show Map"), on_map, font_size=50))
    self.refresh()

  def show_event(self):
    super().show_event()
    self.refresh()
    self._just_shown = True

  def _update_state(self):
    if ui_state.nav_destination_set != self._seen_set or time.monotonic() - self._refreshed >= REFRESH_EVERY:
      self.refresh()

  def refresh(self) -> None:
    self._refreshed, self._seen_set = time.monotonic(), ui_state.nav_destination_set
    self._places = destinations.favorites(self._params)
    self._current = destinations.current(self._params)

  def _go(self, place: dict) -> None:
    destinations.set_destination(self._params, place)
    ui_state.update_params()
    self.refresh()
    if self._on_map is not None:
      self._on_map()

  def _on_search(self) -> None:
    if self._current:
      destinations.clear_destination(self._params)
      ui_state.update_params()
      self.refresh()
    else:
      open_search(self._go)

  def _render(self, rect: rl.Rectangle):
    theme.card(rect)
    small = rect.height < 600
    road = self._on_map is not None  # Larger Text is for the driving screen
    padding, height, gap = (SMALL_PADDING, 112, 20) if small else (PADDING, ROAD_BUTTON_HEIGHT if road else BUTTON_HEIGHT, GAP)
    x, width = rect.x + padding, rect.width - 2 * padding
    pin = self._small_pin if small else self._pin
    title = display_text(destinations.label(self._current)) if self._current else tr("Where to?")
    detail = tr("Starts when you drive off") if self._current else tr("Or just start driving") if road else tr("Directions and route following")
    text_width = width - pin.width - 30
    rows = [[self._search, self._phone]]
    if road and self._current:
      rows.append([self._map])
    favorites = [self._favorites[slot] for slot in destinations.FAVORITE_SLOTS if slot in self._places]
    if favorites and not self._current:
      rows.append(favorites)
    buttons = rect.y + rect.height - padding - len(rows) * height - (len(rows) - 1) * gap
    top = rect.y + padding - 8
    scale = min(1.0, (buttons - 16 - top) / pin.height)  # small and with two rows of buttons there is less room
    rl.draw_texture_ex(pin, rl.Vector2(rect.x + rect.width - padding - pin.width * (1 + scale) / 2, top), 0.0, scale, rl.WHITE)
    if small:
      gui_label(rl.Rectangle(x, rect.y + padding, text_width, 80), title, 60, theme.TEXT, FontWeight.BOLD)
      draw_paragraphs((detail,), x, rect.y + padding + 88, text_width, 36, min(rect.y + padding + 190, buttons))
    else:
      lines, title_size = title_lines(title, text_width, road)
      detail_size = fitting(detail, 48, 40, text_width, FontWeight.NORMAL) if road else 48
      line_height = 110 if len(lines) == 1 else 88
      for i, line in enumerate(lines):
        gui_label(rl.Rectangle(x, rect.y + 48 + i * line_height, text_width, line_height), line, title_size, theme.TEXT, FontWeight.BOLD)
      y = rect.y + 48 + len(lines) * line_height + 16
      theme.brand_line(x, y, 170, 6)
      gui_label(rl.Rectangle(x, y + 30, text_width, 70), detail, detail_size, theme.SOFT)
      if not self._places and not self._current:
        hint = tr("Save Home and Work in Settings, Whiskers, and one tap starts the route.")
        draw_paragraphs((hint,), x, rect.y + 400, width, large_text.size(40) if road else 40, rect.y + rect.height - 260)
    typing = [self._phone] if self._current else [self._phone, self._search]  # would close again at once while the car rolls
    for button in self._children:  # for one frame none: a touch from before the card was covered isn't one now
      button.set_enabled(not self._just_shown and (button not in typing or may_type()))
    self._just_shown = False
    y = buttons
    for row in rows:
      w = (width - (len(row) - 1) * gap) / len(row)
      for i, button in enumerate(row):
        button._label.set_font_size(42 if small else fitting(button._label._text(), 50, 40, w - 2 * BUTTON_PADDING, FontWeight.MEDIUM) if road else 50)
        button.render(rl.Rectangle(x + i * (w + gap), y, w, height))
      y += height + gap


class PairCard(Widget):
  """Above the drives while this device uses comma's account but isn't paired with one yet."""

  def __init__(self, pair: Callable[[], None]):
    super().__init__()
    self._button = self._child(Button(lambda: tr("Pair device"), pair, button_style=ButtonStyle.PRIMARY, font_size=46))

  def _render(self, rect: rl.Rectangle):
    theme.card(rect)
    x, width = rect.x + SMALL_PADDING, rect.width - 2 * SMALL_PADDING
    gui_label(rl.Rectangle(x, rect.y + SMALL_PADDING - 8, width, 80), tr("comma connect"), 60, theme.TEXT, FontWeight.BOLD)
    button = rl.Rectangle(x, rect.y + rect.height - SMALL_PADDING - 112, width, 112)
    draw_paragraphs((tr("Pair this device to use comma connect and prime."),), x, rect.y + SMALL_PADDING + 92, width, 40, button.y)
    self._button.render(button)


def where_drives_go(params: Params) -> str:
  """What becomes of a drive, for the card about them: only what the settings in use really do."""
  uses = comma_uses_allowed(params)
  if COMMA_DRIVES in uses:
    return tr("Tap to watch them. New ones also go to comma connect.")
  if features.on(params, "WhiskersCloud") and params.get("WhiskersCloudUrl") and params.get("WhiskersCloudToken"):
    text = tr("Tap to watch them. They are copied to your own cloud while the car is parked.")
  else:
    text = tr("Tap to watch them. They stay on this device and your own computer.")
  return text if uses else text + " " + tr("Nothing is sent to comma.")


class DrivesCard(Widget):
  """What is recorded, and where it goes. A tap opens the drives, see drives.py."""

  def __init__(self):
    super().__init__()
    self._params = Params()
    self._free = self._count = 0
    self._where = ""
    self._arrow = gui_app.texture("icons/chevron_right.png", 60, 60)
    self.refresh()

  def refresh(self) -> None:
    self._free = get_available_bytes(default=0)
    self._count = count_drives()
    self._where = where_drives_go(self._params)

  def _render(self, rect: rl.Rectangle):
    theme.card(rect, theme.RAISED if self.is_pressed else theme.CARD)
    small = rect.height < 600
    padding = SMALL_PADDING if small else PADDING
    x, width = rect.x + padding, rect.width - 2 * padding
    free = tr("{} GB free").format(round(self._free / 1e9))
    if self._count:
      free = trn("{} drive", "{} drives", self._count).format(self._count) + ", " + free
    rl.draw_texture_v(self._arrow, rl.Vector2(rect.x + rect.width - padding - self._arrow.width, rect.y + padding + 2), theme.CYAN)
    gui_label(rl.Rectangle(x, rect.y + padding - 8, width, 80), tr("Your Drives"), 60 if small else 72, theme.TEXT, FontWeight.BOLD)
    gui_label(rl.Rectangle(x, rect.y + padding + 76, width, 60), free, 40 if small else 48, theme.CYAN, FontWeight.MEDIUM)
    paragraphs = [self._where]
    if not small:
      paragraphs.append(tr("When space runs low, the oldest drives are deleted."))
    draw_paragraphs(paragraphs, x, rect.y + padding + (150 if small else 170), width, 36 if small else 46, rect.y + rect.height - 20)
