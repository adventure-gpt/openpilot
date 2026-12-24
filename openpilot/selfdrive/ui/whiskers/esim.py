"""eSIMs on the 3X (WhiskersPilot): Settings, Network, eSIM. The list, adding one with the carrier's code, switching, renaming and deleting.

The comma four has the same for its small screen (mici/layouts/settings/network/esim_ui.py). Both use CellularManager and common/esim, which talk
to the SIM chip and the carrier's server, never to comma. Nothing is changed unless it was asked for and confirmed on this page.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import raylib_nb as rl

from openpilot.cereal import log
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common import qrcode
from openpilot.common.esim.base import Profile
from openpilot.common.params import Params
from openpilot.selfdrive.ui.onroad.cameraview import CameraView
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.selfdrive.ui.whiskers.esim_text import CODE_START, CodeError, explain, modem_status, profile_lines, profile_name, read_code, server_of
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, gui_app
from openpilot.system.ui.lib.cellular_manager import CellularManager
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog, alert_dialog
from openpilot.system.ui.widgets.keyboard import Keyboard
from openpilot.system.ui.widgets.label import gui_label
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.whiskers import theme

STATUS_HEIGHT = 180
ROW_HEIGHT = 200
BUTTONS_HEIGHT = 130
GAP = 20
ROW_BUTTON = (220, 100)
ICON_ROOM = 110

NAME_LENGTH = 20  # the chip takes 64 bytes, and the keyboard's longest characters have 3
SILENCE = 20.  # seconds without an answer from the chip until the page says so. Right after a switch it is busy for a while
HOLD_SCREEN = 300  # seconds without a touch, instead of 30, while there is a code to scan or type, or something is being done
SCAN_INTERVAL = 0.25  # seconds. On the 3X one look at a picture takes 0.13 to 0.16
MESSAGE_TIME = 3.


def paragraph(rect: rl.Rectangle, text: str, size: int, color: rl.Color = theme.SOFT, alignment: int = TextAlignment.LEFT) -> float:
  """Draws wrapped text from the top of rect and returns where it ends."""
  line_height = round(size * 1.35)
  y = rect.y
  for line in wrap_text(gui_app.font(FontWeight.NORMAL), text, size, int(rect.width)):
    gui_label(rl.Rectangle(rect.x, y, rect.width, line_height), line, size, color, alignment=alignment)
    y += line_height
  return y


class ProfileRow(Widget):
  def __init__(self, profile: Profile, use: Callable[[], None], rename: Callable[[], None], delete: Callable[[], None], enabled: Callable[[], bool]):
    super().__init__()
    self.profile = profile
    self.set_rect(rl.Rectangle(0, 0, 0, ROW_HEIGHT))
    self._check = gui_app.texture("icons/checkmark.png", 56, 56)

    def button(text: str, action: Callable[[], None]) -> Button:
      made = Button(text, action, font_size=35, button_style=ButtonStyle.LIST_ACTION, border_radius=50, text_padding=0)
      made.set_enabled(enabled)
      return made
    self.use = None if profile.enabled else button(tr("USE"), use)
    # the one that came with the device stays as it is
    self.rename = None if profile.is_comma else button(tr("RENAME"), rename)
    self.delete = None if profile.is_comma else button(tr("DELETE"), delete)

  def set_parent_rect(self, parent_rect: rl.Rectangle):
    super().set_parent_rect(parent_rect)
    self._rect.width = parent_rect.width
    for button in (self.use, self.rename, self.delete):
      if button is not None:
        button.set_parent_rect(parent_rect)

  def set_touch_valid_callback(self, touch_callback: Callable[[], bool]) -> None:
    super().set_touch_valid_callback(touch_callback)
    for button in (self.use, self.rename, self.delete):
      if button is not None:
        button.set_touch_valid_callback(touch_callback)

  def _render(self, rect: rl.Rectangle):
    width, height = ROW_BUTTON
    columns = [rl.Rectangle(rect.x + rect.width - (3 - i) * width - (2 - i) * GAP, rect.y + (rect.height - height) / 2, width, height) for i in range(3)]
    if self.profile.enabled:
      rl.draw_texture_v(self._check, rl.Vector2(rect.x + 30, rect.y + (rect.height - self._check.height) / 2), theme.CYAN)
      gui_label(columns[0], tr("IN USE"), 38, theme.CYAN, FontWeight.SEMI_BOLD, alignment=TextAlignment.CENTER)
    for button, column in zip((self.use, self.rename, self.delete), columns, strict=True):
      if button is not None:
        button.render(column)

    title, *details = profile_lines(self.profile)
    x, room = rect.x + ICON_ROOM, columns[0].x - GAP - (rect.x + ICON_ROOM)
    y = rect.y + (rect.height - 68 - 50 * len(details)) / 2
    gui_label(rl.Rectangle(x, y, room, 68), title, 54, theme.TEXT, FontWeight.SEMI_BOLD)
    for i, line in enumerate(details):
      gui_label(rl.Rectangle(x, y + 68 + i * 50, room, 50), line, 38, theme.SOFT)


class ScanCamera(CameraView):
  """The cabin camera's middle, enlarged: a code on a phone is small in the whole picture. The whole picture is searched."""
  ZOOM = 2.

  def __init__(self):
    super().__init__("camerad", VisionStreamType.VISION_STREAM_CABIN)

  def forget(self) -> None:
    """Drop what is left of the last time, or a code that was in front of the camera then would be found again."""
    self.frame = None
    if self.client is not None:
      self.client.recv(timeout_ms=0)

  def _calc_frame_matrix(self, rect: rl.Rectangle) -> np.ndarray:
    matrix = super()._calc_frame_matrix(rect)
    matrix[0, 0] *= self.ZOOM
    matrix[1, 1] *= self.ZOOM
    return matrix


class ScanDialog(Widget):
  """Shows the cabin camera until there is an eSIM code in front of it.

  While IsDriverViewEnabled is on, the camera runs and the car can't start driving, so it is on only as long as this is shown.
  """

  def __init__(self, camera: ScanCamera, on_code: Callable[[str], None], on_type: Callable[[], None]):
    super().__init__()
    self._camera = camera
    self._params = Params()
    self._on_code = on_code
    self._scan: threading.Thread | None = None
    self._found: str | None = None
    self._last_scan = 0.
    self._message, self._message_until = "", 0.

    def type_instead() -> None:
      gui_app.pop_widget()
      on_type()
    self._type = Button(lambda: tr("Type the Code"), type_instead)
    self._cancel = Button(lambda: tr("Cancel"), gui_app.pop_widget)

  def show_event(self):
    super().show_event()
    self._camera.forget()
    self._params.put_bool("DisableDriverCameraIR", True, block=True)  # its light would only be a reflection on a phone
    self._params.put_bool("IsDriverViewEnabled", True, block=True)

  def hide_event(self):
    super().hide_event()
    self._params.put_bool("IsDriverViewEnabled", False, block=True)
    self._params.put_bool("DisableDriverCameraIR", False, block=True)
    self._camera.forget()

  def _look(self, gray: np.ndarray) -> None:
    self._found = qrcode.decode(gray)

  def _update_state(self):
    now = time.monotonic()
    if self._scan is not None:
      if self._scan.is_alive():
        return
      self._scan = None
      if self._found is not None:
        self._read(self._found)
        return
    frame = self._camera.frame
    if frame is None or now - self._last_scan < SCAN_INTERVAL:
      return
    self._last_scan = now
    pixels = np.frombuffer(frame.data, dtype=np.uint8, count=frame.height * frame.stride).reshape(frame.height, frame.stride)
    # a copy: the camera uses the buffer again while the thread is still looking at it
    self._scan = threading.Thread(target=self._look, args=(pixels[:, :frame.width].copy(),), daemon=True)
    self._scan.start()

  def _read(self, text: str) -> None:
    self._found = None
    try:
      code = read_code(text)
    except CodeError as e:
      self._message, self._message_until = str(e), time.monotonic() + MESSAGE_TIME
      return
    gui_app.pop_widget()
    self._on_code(code)

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, theme.PANEL)
    height = rect.height - 2 * 90
    view = rl.Rectangle(rect.x + 70, rect.y + 90, round(height * 1928 / 1208), height)
    rl.draw_rectangle_rec(view, theme.INK)
    rl.begin_scissor_mode(int(view.x), int(view.y), int(view.width), int(view.height))
    self._camera.render(view)
    rl.end_scissor_mode()
    if self._camera.frame is None:
      gui_label(view, tr("Starting the camera..."), 60, theme.SOFT, alignment=TextAlignment.CENTER)

    x = view.x + view.width + 60
    side = rl.Rectangle(x, view.y, rect.x + rect.width - 70 - x, view.height)
    gui_label(rl.Rectangle(side.x, side.y, side.width, 90), tr("Scan the QR Code"), 54, theme.TEXT, FontWeight.BOLD)
    body = rl.Rectangle(side.x, side.y + 120, side.width, side.height)
    if time.monotonic() < self._message_until:
      paragraph(body, self._message, 46, theme.AMBER)
    else:
      paragraph(body, tr("Hold the carrier's code in front of the camera next to this screen, 4 to 8 inches (10 to 20 cm) away. " +
                         "On a phone, make the code large and the screen bright."), 46)
    self._cancel.render(rl.Rectangle(side.x, side.y + side.height - BUTTONS_HEIGHT, side.width, BUTTONS_HEIGHT))
    self._type.render(rl.Rectangle(side.x, side.y + side.height - 2 * BUTTONS_HEIGHT - GAP, side.width, BUTTONS_HEIGHT))


@dataclass
class Task:
  """What CellularManager is busy with."""
  title: str
  finished: Callable[[Exception | None, str], None]


class EsimPanel(Widget):
  def __init__(self, manager: CellularManager | None = None):
    super().__init__()
    self._params = Params()
    self._manager = manager or CellularManager()
    self._manager.on_profiles_updated = self._on_profiles
    self._manager.on_operation_error = self._on_error
    self._rows: list[ProfileRow] = []
    self._scroller = Scroller(self._rows, line_separator=True, spacing=0)
    self._keyboard: Keyboard | None = None
    self._camera: ScanCamera | None = None  # kept, because each one takes a place among the camera's readers for good

    self._visible = False
    self._asked = 0.  # when the chip was first asked and hasn't answered yet
    self._task: Task | None = None
    self._error: tuple[Exception | None, str] | None = None
    self._dialog: Widget | None = None  # the page's own, one at a time
    self._waiting: Widget | None = None  # to be shown when the page is
    self._holding = False
    self._typed = ""  # a code that didn't work, to correct it

    self._scan_button = Button(lambda: tr("Scan a QR Code"), self._on_scan, button_style=ButtonStyle.PRIMARY)
    self._type_button = Button(lambda: tr("Type the Code"), self._type_code)
    self._icons = [gui_app.texture(f"icons_mici/settings/network/cell_strength_{name}.png", 96, 70) for name in ("none", "low", "medium", "high", "full")]

  # *** life ***

  def show_event(self):
    super().show_event()
    self._visible = True
    self._asked = time.monotonic()
    self._manager.refresh_profiles()
    gui_app.add_nav_stack_tick(self._tick)

  def hide_event(self):
    """Also when the screen goes back home by itself. Something that was started goes on, and its result waits."""
    super().hide_event()
    self._visible = False
    self._close_dialog()
    self._hold_screen(False)
    if self._task is None:
      gui_app.remove_nav_stack_tick(self._tick)

  def _tick(self) -> None:
    """Every frame, also under a dialog."""
    self._manager.process_callbacks()
    if self._task is not None and not self._manager.busy:
      task, self._task = self._task, None
      error, self._error = self._error or (None, ""), None
      task.finished(*error)
    if ui_state.ignition:  # nothing may be in front of the road, and the camera has to be free
      self._close_dialog()
    elif self._visible and self._waiting is not None and not self._dialog_open():
      waiting, self._waiting = self._waiting, None
      self._show(waiting)
    self._hold_screen(self._visible and (self._task is not None or self._dialog_open()))
    if not self._visible and self._task is None:
      gui_app.remove_nav_stack_tick(self._tick)

  def _hold_screen(self, hold: bool) -> None:
    if hold != self._holding:
      self._holding = hold
      device.set_override_interactive_timeout(HOLD_SCREEN if hold else None)

  # *** dialogs ***

  def _dialog_open(self) -> bool:
    return self._dialog is not None and gui_app.widget_in_stack(self._dialog)

  def _close_dialog(self) -> None:
    dialog, self._dialog = self._dialog, None
    if dialog is not None and gui_app.widget_in_stack(dialog):
      gui_app.pop_widget(gui_app._nav_stack.index(dialog))  # also from under another one: the camera has to stop

  def _show(self, dialog: Widget) -> None:
    self._dialog = dialog
    gui_app.push_widget(dialog)

  def _ask(self, text: str, button: str, confirmed: Callable[[], None], cancel: str | None = None, danger: bool = False) -> ConfirmDialog:
    dialog = ConfirmDialog(text, button, cancel, callback=lambda result: confirmed() if result == DialogResult.CONFIRM else None)
    if danger:
      dialog._confirm_button.set_button_style(ButtonStyle.DANGER)
    return dialog

  def _ask_text(self, title: str, details: str, text: str, length: int, confirmed: Callable[[str], None]) -> None:
    if self._keyboard is None:
      self._keyboard = Keyboard()
    keyboard = self._keyboard
    keyboard.reset(min_text_size=0)
    keyboard._input_box._max_text_size = length
    keyboard.set_title(title, details)
    keyboard.set_text(text)
    keyboard.set_callback(lambda result: confirmed(keyboard.text) if result == DialogResult.CONFIRM else None)
    self._show(keyboard)

  # *** what the SIM chip says ***

  def _on_profiles(self) -> None:
    self._asked = 0.
    # only when something changed: a new row wouldn't notice that the finger was already on the old one
    if self._manager.profiles != [row.profile for row in self._rows]:
      self._rows = [ProfileRow(profile, lambda p=profile: self._on_use(p), lambda p=profile: self._on_rename(p),
                               lambda p=profile: self._on_delete(p), self._may_change) for profile in self._manager.profiles]
      self._scroller = Scroller(self._rows, line_separator=True, spacing=0)

  def _on_error(self, text: str) -> None:
    self._error = (self._manager.operation_error, text)

  def _start(self, title: str, finished: Callable[[], None]) -> None:
    """After CellularManager was given something to do."""
    def done(error: Exception | None, text: str) -> None:
      if error is None and not text:
        finished()
      else:
        self._waiting = alert_dialog(explain(error, text))
    self._error = None
    self._task = Task(title, done)

  # *** what can be done ***

  def _parked(self) -> bool:
    return ui_state.is_offroad() and not ui_state.ignition

  def _may_change(self) -> bool:
    return self._parked() and self._task is None and not self._manager.busy and self._manager.is_euicc is True

  def _online(self) -> bool:
    return ui_state.sm["deviceState"].networkType != log.DeviceState.NetworkType.none

  def _on_scan(self) -> None:
    if self._ready_to_add():
      if self._camera is None:
        self._camera = ScanCamera()
      self._show(ScanDialog(self._camera, self._confirm_add, self._type_code))

  def _ready_to_add(self) -> bool:
    if not self._online():
      self._show(alert_dialog(tr("There is no internet connection. The eSIM comes from the carrier's server, so connect to Wi-Fi first.")))
      return False
    return self._may_change()

  def _type_code(self) -> None:
    if self._ready_to_add():
      self._ask_text(tr("eSIM Code"), tr("From your carrier, such as LPA:1$rsp.example.com$ABC-123"), self._typed or CODE_START, 200, self._on_typed)

  def _on_typed(self, text: str) -> None:
    self._typed = text
    try:
      code = read_code(text)
    except CodeError as e:
      self._show(self._ask(str(e), tr("Correct It"), self._type_code))
    else:
      self._confirm_add(code)

  def _confirm_add(self, code: str) -> None:
    server = server_of(code)
    text = tr("Install the eSIM from {server}? Most codes work only once.").format(server=server if len(server) <= 60 else server[:57] + "...")
    self._show(self._ask(text, tr("Install"), lambda: self._add(code)))

  def _add(self, code: str) -> None:
    if not self._ready_to_add():
      return
    before = {profile.iccid for profile in self._manager.profiles}
    self._manager.download_profile(code)
    self._start(tr("Installing the eSIM"), lambda: self._added(before))

  def _added(self, before: set[str]) -> None:
    self._typed = ""
    new = [profile for profile in self._manager.profiles if profile.iccid not in before]
    if len(new) == 1 and not new[0].enabled:
      text = tr("{name} is installed. Use it for mobile data now?").format(name=profile_name(new[0]))
      self._waiting = self._ask(text, tr("Use Now"), lambda: self._switch(new[0]), cancel=tr("Later"))
    else:
      self._waiting = alert_dialog(tr("The eSIM is installed."))

  def _on_use(self, profile: Profile) -> None:
    text = tr("Use {name} for mobile data? The mobile connection is gone for about a minute.").format(name=profile_name(profile))
    self._show(self._ask(text, tr("Use"), lambda: self._switch(profile)))

  def _switch(self, profile: Profile) -> None:
    if self._may_change():
      self._manager.switch_profile(profile.iccid)
      self._start(tr("Switching to {name}").format(name=profile_name(profile)), lambda: None)

  def _on_rename(self, profile: Profile) -> None:
    def named(name: str) -> None:
      if self._may_change():
        self._manager.nickname_profile(profile.iccid, name.strip())
        self._start(tr("Saving the name"), lambda: None)
    self._ask_text(tr("Name"), tr("Leave it blank for the carrier's name"), profile.nickname, NAME_LENGTH, named)

  def _on_delete(self, profile: Profile) -> None:
    if profile.enabled:
      self._show(alert_dialog(tr("{name} is in use. Switch to another eSIM first, then delete it.").format(name=profile_name(profile))))
    elif not self._online():
      self._show(alert_dialog(tr("There is no internet connection. The carrier has to be told, so connect to Wi-Fi first.")))
    else:
      text = tr("Delete {name}? To get it back you need a new code from the carrier.").format(name=profile_name(profile))
      self._show(self._ask(text, tr("Delete"), lambda: self._delete(profile), danger=True))

  def _delete(self, profile: Profile) -> None:
    if self._may_change():
      self._manager.delete_profile(profile.iccid)
      self._start(tr("Deleting {name}").format(name=profile_name(profile)), lambda: None)

  # *** drawing ***

  def _note(self) -> str:
    """In the place of the list, as long as there is none."""
    if self._manager.is_euicc is False:
      return tr("This SIM card can't hold eSIMs. For that, the SIM card that came with the device has to be in it.")
    if self._manager.is_euicc:
      return tr("There is no eSIM yet. Add one with the code from your carrier.")
    if time.monotonic() - self._asked > SILENCE:
      return tr("The SIM chip doesn't answer. If this stays, restart the device.")
    return tr("Reading the SIM chip...")

  def _render(self, rect: rl.Rectangle):
    modem = self._manager.modem_state
    word, details = modem_status(modem, self._manager.active_profile, self._params.get_bool("GsmRoaming"))
    lines = wrap_text(gui_app.font(FontWeight.NORMAL), details, 40, int(rect.width - 220))
    status = rl.Rectangle(rect.x, rect.y, rect.width, STATUS_HEIGHT + 50 * (len(lines) - 1))
    theme.card(status, theme.INK)
    icon = self._icons[min(4, 1 + int(modem.get("signal_quality") or 0) // 25) if modem.get("connected") else 0]
    rl.draw_texture_v(icon, rl.Vector2(status.x + 40, status.y + (status.height - icon.height) / 2), rl.WHITE)
    x, width = status.x + 180, status.width - 220
    gui_label(rl.Rectangle(x, status.y + 24, width, 68), tr("Mobile Data: ") + word, 54, theme.TEXT, FontWeight.SEMI_BOLD)
    for i, line in enumerate(lines):
      gui_label(rl.Rectangle(x, status.y + 98 + 50 * i, width, 56), line, 40, theme.SOFT)
    imei = str(modem.get("imei") or "").strip()
    if imei:  # a data plan may ask for it
      gui_label(rl.Rectangle(x, status.y + 24, width, 68), f"IMEI {imei}", 38, theme.SOFT, alignment=TextAlignment.RIGHT)

    bottom = rl.Rectangle(rect.x, rect.y + rect.height - BUTTONS_HEIGHT - 10, rect.width, BUTTONS_HEIGHT)
    top = status.y + status.height + GAP
    body = rl.Rectangle(rect.x, top, rect.width, bottom.y - GAP - top)
    if self._rows:
      self._scroller.render(body)
    else:
      paragraph(rl.Rectangle(body.x + 20, body.y + 60, body.width - 40, body.height), self._note(), 50)

    if self._task is not None:
      dots = "." * (1 + int(time.monotonic() * 2) % 3)
      gui_label(rl.Rectangle(bottom.x + 20, bottom.y, bottom.width - 40, 70), self._task.title + dots, 54, theme.CYAN, FontWeight.SEMI_BOLD)
      gui_label(rl.Rectangle(bottom.x + 20, bottom.y + 72, bottom.width - 40, 56), tr("Leave the device on. This can take a few minutes."), 40, theme.SOFT)
    elif not self._parked():
      gui_label(rl.Rectangle(bottom.x + 20, bottom.y, bottom.width - 40, bottom.height), tr("eSIMs can be changed while the car is off."), 46, theme.SOFT)
    else:
      half = (bottom.width - GAP) / 2
      for button, left in ((self._scan_button, bottom.x), (self._type_button, bottom.x + half + GAP)):
        button.set_enabled(self._may_change)
        button.render(rl.Rectangle(left, bottom.y, half, bottom.height))
