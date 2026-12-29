"""Choosing a destination on the 3X: search with the on-screen keyboard, or scan a QR code to use a phone (WhiskersPilot)."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.common.qrcode import make_texture
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import destinations
from openpilot.selfdrive.navigation.geocode import GeocodeError, search
from openpilot.selfdrive.ui.onroad.alert_renderer import critical_alert
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers import drive_start
from openpilot.selfdrive.ui.whiskers.nav_text import display_text, format_distance
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.keyboard import Keyboard
from openpilot.system.ui.widgets.label import gui_label
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.whiskers import theme

MARGIN = 60
ROW_HEIGHT = 170
LOOK_EVERY = 0.5  # s, for what the phone has set
MAX_TYPING_SPEED = 0.5  # m/s: the keyboard is for when the car is stopped; the phone page has no such limit


def may_type() -> bool:
  if ui_state.is_offroad():
    return True
  sm = ui_state.sm
  if not drive_start.car_tells_speed(sm) and drive_start.gps_speed(sm) >= drive_start.SURE_SPEED:
    return False
  return sm['carState'].vEgo < MAX_TYPING_SPEED


def uncover_road() -> None:
  """Every frame, in the screen's main loop: what was opened here closes when the car moves off or an alert needs the whole screen. The search's
  callback isn't called, so nothing is searched for or set."""
  if ui_state.started and isinstance(gui_app.get_active_widget(), COVERS) and (critical_alert() or not may_type()):
    gui_app.pop_widget()


class PlaceRow(Widget):
  def __init__(self, place: dict, distance: float | None, on_select: Callable[[dict], None], note: str = ''):
    super().__init__()
    self.place, self.distance, self.note = place, distance, note
    self.set_rect(rl.Rectangle(0, 0, 0, ROW_HEIGHT))
    self.set_click_callback(lambda: on_select(place))

  def set_parent_rect(self, parent_rect: rl.Rectangle):
    super().set_parent_rect(parent_rect)
    self._rect.width = parent_rect.width

  def _render(self, rect: rl.Rectangle):
    if self.is_pressed:
      rl.draw_rectangle_rounded(rect, 0.15, 10, theme.RAISED)
    right = 260 if self.distance is not None else 0
    width = rect.width - 60 - right
    details = display_text(self.note or self.place.get('place_details') or '')  # the note is shown, not saved with the place
    gui_label(rl.Rectangle(rect.x + 30, rect.y + (22 if details else 50), width, 70), display_text(destinations.label(self.place)), 56, rl.WHITE,
              FontWeight.SEMI_BOLD)
    if details:
      gui_label(rl.Rectangle(rect.x + 30, rect.y + 94, width, 54), details, 42, theme.AMBER if self.note else theme.SOFT)
    if self.distance is not None:
      gui_label(rl.Rectangle(rect.x + rect.width - right - 30, rect.y, right, rect.height), format_distance(self.distance, ui_state.is_metric), 46,
                theme.SOFT, alignment=TextAlignment.RIGHT)


class ResultsDialog(Widget):
  """Search results; the request runs on a thread."""

  def __init__(self, query: str, on_select: Callable[[dict], None], params: Params | None = None, search_fn=search):
    super().__init__()
    self.query = query
    self._on_select = on_select
    self._params = params or Params()
    self._search = search_fn
    self.message = tr("Searching...")
    self._found: list | None = None
    self._scroller: Scroller | None = None
    self._cancel = Button(lambda: tr("Cancel"), click_callback=gui_app.pop_widget)
    threading.Thread(target=self._run, daemon=True).start()

  def _run(self):
    try:
      self._found = self._search(self.query, destinations.last_position(self._params), self._params)
      self.message = "" if self._found else tr("Nothing found. Try adding a city.")
    except GeocodeError as e:
      self.message = tr("Search failed. Check the internet connection.") + f" ({e})"
    except Exception:
      cloudlog.exception("destination search failed")
      self.message = tr("Search failed.")

  def _select(self, place: dict):
    gui_app.pop_widget()
    self._on_select(place)

  def _render(self, rect: rl.Rectangle):
    if self._scroller is None and self._found:
      rows = [PlaceRow(destinations.make_place(p.latitude, p.longitude, p.name, p.details), p.distance, self._select, p.note) for p in self._found]
      self._scroller = Scroller(rows, line_separator=True, spacing=0)
    rl.draw_rectangle_rec(rect, theme.PANEL)
    x, width = rect.x + MARGIN, rect.width - 2 * MARGIN
    gui_label(rl.Rectangle(x, rect.y + 40, width - 440, 120), display_text(self.query), 76, rl.WHITE, FontWeight.BOLD)
    self._cancel.render(rl.Rectangle(x + width - 400, rect.y + 40, 400, 120))
    body = rl.Rectangle(x, rect.y + 200, width, rect.height - 240)
    if self._scroller is not None:
      self._scroller.render(body)
    else:
      font = gui_app.font(FontWeight.NORMAL)
      for i, line in enumerate(wrap_text(font, display_text(self.message), 56, int(width))):
        gui_label(rl.Rectangle(x, body.y + i * 70, width, 70), line, 56, theme.SOFT)


class PhoneDialog(Widget):
  """The QR code of the phone page. It closes by itself once the phone has set a destination: the map shows it."""

  def __init__(self, params: Params | None = None):
    super().__init__()
    from openpilot.whiskers.navweb import page_url
    self._params = params or Params()
    self._before = destinations.current(self._params)
    self._looked = time.monotonic()
    self.url = page_url(self._params)
    self._texture: rl.Texture | None = make_texture(self.url) if self.url else None
    self._close = Button(lambda: tr("Done"), click_callback=gui_app.pop_widget, button_style=ButtonStyle.PRIMARY)

  def _update_state(self):
    if time.monotonic() - self._looked < LOOK_EVERY:
      return
    self._looked, now = time.monotonic(), destinations.current(self._params)
    if now is not None and now != self._before and gui_app.get_active_widget() is self:
      ui_state.update_params()  # so that the map is there in the next frame
      gui_app.pop_widget()
    self._before = now

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, theme.PANEL)
    size = rect.height - 2 * 110
    left = rl.Rectangle(rect.x + 110, rect.y + 110, rect.width - size - 330, rect.height - 220)
    font = gui_app.font(FontWeight.NORMAL)
    gui_label(rl.Rectangle(left.x, left.y, left.width, 90), tr("Use your phone"), 84, rl.WHITE, FontWeight.BOLD)
    text = (tr("Join the same Wi-Fi network as this device, or its hotspot, then scan the code to search and set destinations from your phone.")
            if self.url else tr("Connect this device to Wi-Fi first (Settings, Network), then open this page again."))
    for i, line in enumerate(wrap_text(font, text, 54, int(left.width))):
      gui_label(rl.Rectangle(left.x, left.y + 140 + i * 72, left.width, 72), line, 54, theme.SOFT)
    self._close.render(rl.Rectangle(left.x, left.y + left.height - 150, 420, 150))
    if self._texture is not None:
      box = rl.Rectangle(rect.x + rect.width - size - 110, rect.y + 110, size, size)
      rl.draw_rectangle_rounded(box, 0.04, 10, rl.WHITE)
      pad = 40
      rl.draw_texture_pro(self._texture, rl.Rectangle(0, 0, self._texture.width, self._texture.height),
                          rl.Rectangle(box.x + pad, box.y + pad, size - 2 * pad, size - 2 * pad), rl.Vector2(0, 0), 0, rl.WHITE)

  def hide_event(self):
    super().hide_event()
    if self._texture is not None:
      rl.unload_texture(self._texture)
      self._texture = None


class SearchKeyboard(Keyboard):
  """The keyboard for a destination, to tell it from the one for a Wi-Fi password."""


COVERS = (SearchKeyboard, ResultsDialog, PhoneDialog)


def open_search(on_select: Callable[[dict], None], title: str = "") -> None:
  keyboard = SearchKeyboard(max_text_size=120, min_text_size=2)
  keyboard.set_title(title or tr("Where to?"), tr("Address, place or coordinates"))

  def done(result: DialogResult):
    if result == DialogResult.CONFIRM and keyboard.text.strip():
      gui_app.push_widget(ResultsDialog(keyboard.text.strip(), on_select))

  keyboard.set_callback(done)
  gui_app.push_widget(keyboard)
