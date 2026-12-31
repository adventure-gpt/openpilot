"""Your Drives on the 3X (WhiskersPilot): what is recorded on this device, and a player for it.

A layout like home and settings, not a dialog on top of them: when the car is switched on, the main layout replaces it with the road, and hiding it
ends the playback. It never deletes anything.
"""
from __future__ import annotations

import datetime
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

import numpy as np
import raylib_nb as rl

from openpilot.common.realtime import drop_realtime
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.onroad.cameraview import FRAME_COLOR
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.selfdrive.ui.whiskers.home_card import draw_paragraphs
from openpilot.selfdrive.ui.whiskers.map_view import pack
from openpilot.selfdrive.ui.whiskers.nav_text import format_duration
from openpilot.system.loggerd.config import get_available_bytes
from openpilot.system.ui.lib.application import FontWeight, MouseEvent, MousePos, TextAlignment, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.scroll_panel import GuiScrollPanel
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button
from openpilot.system.ui.widgets.label import gui_label
from openpilot.whiskers import theme
from openpilot.whiskers.drives import Drive, Library
from openpilot.whiskers.playback import HEIGHT, WIDTH, Playback, still

MARGIN = 60
COLUMNS = 4
GAP = 30
TILE_HEIGHT = 400
CAPTION_HEIGHT = 122
GRID_TOP = 190
CLOSE_SIZE = 120
TILE_RADIUS = 24
KEPT_THUMBNAILS = 60

STRIP_HEIGHT = 150  # the controls, on the lower edge of the picture
STRIP_COLOR = rl.Color(theme.INK.r, theme.INK.g, theme.INK.b, 200)
SKIP = 10  # seconds
UNATTENDED = 15 * 60  # seconds without a touch until the screen may turn off during a drive: it lives on the car's battery


def in_utc() -> bool:
  """Nothing has told the device where it is."""
  return time.tzname[0] == "UTC"


def format_start(began: float | None, metric: bool, now: datetime.datetime | None = None, short: bool = False) -> tuple[str, str]:
  """Day and time of day. Short is for a tile: the last days by their names only, and UTC is said once above all tiles."""
  if began is None:
    return tr("Unknown date"), ""
  start = datetime.datetime.fromtimestamp(began)
  now = now or datetime.datetime.now()
  clock = f"{start:%H:%M}" if metric else f"{start:%I:%M %p}".lstrip("0")
  if in_utc() and not short:
    clock += " UTC"
  days = (now.date() - start.date()).days
  if days in (0, 1):
    return tr("Yesterday") if days else tr("Today"), clock
  if short and 1 < days < 7:
    return f"{start:%A}", clock
  year = f", {start.year}" if days > 300 else ""  # not from January 1 on for last week's drives: with it the time doesn't fit on a tile
  return (f"{start:%b} {start.day}" if short else f"{start:%a, %b} {start.day}") + year, clock


def format_size(size: int) -> str:
  return f"{size / 1e9:.1f} GB" if size >= 995e6 else f"{size / 1e6:.0f} MB"


def format_position(seconds: float) -> str:
  minutes, seconds = divmod(int(seconds), 60)
  return f"{minutes // 60}:{minutes % 60:02d}:{seconds:02d}" if minutes >= 60 else f"{minutes}:{seconds:02d}"


class Thumbnails:
  """A picture from the middle of each drive, made on a thread when its tile is first on the screen."""

  def __init__(self, width: int, height: int):
    self.width, self.height = width, height
    self._changed = threading.Condition()
    self._wanted: list[Drive] = []
    self._made: dict[str, np.ndarray | None] = {}
    self._textures: OrderedDict[str, rl.Texture | None] = OrderedDict()
    self._closed = False
    self._thread: threading.Thread | None = None

  def get(self, drives: list[Drive]) -> dict[str, rl.Texture | None]:
    """The pictures there are for these; None for a drive that has none. The others come later."""
    with self._changed:
      made, self._made = self._made, {}
      for name, picture in made.items():
        self._textures[name] = self._texture(picture) if picture is not None else None
      self._wanted = [drive for drive in drives if drive.name not in self._textures]
      if self._wanted:
        if self._thread is None:
          self._thread = threading.Thread(target=self._run, daemon=True)
          self._thread.start()
        self._changed.notify()
    found = {drive.name: self._textures[drive.name] for drive in drives if drive.name in self._textures}
    for name in found:
      self._textures.move_to_end(name)
    while len(self._textures) > max(KEPT_THUMBNAILS, len(drives)):
      _, texture = self._textures.popitem(last=False)
      if texture is not None:
        rl.unload_texture(texture)
    return found

  def _texture(self, picture: np.ndarray) -> rl.Texture:
    image = rl.Image(picture, picture.shape[1], picture.shape[0], 1, rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8)
    return rl.load_texture_from_image(image)

  def _run(self) -> None:
    drop_realtime()
    while True:
      with self._changed:
        self._changed.wait_for(lambda: self._closed or any(drive.name not in self._made for drive in self._wanted))
        if self._closed:
          return
        drive = next(drive for drive in self._wanted if drive.name not in self._made)
      picture = None
      try:
        picture = self._make(drive)
      except Exception:
        cloudlog.exception("couldn't make a drive's thumbnail")
      with self._changed:
        self._made[drive.name] = picture

  def _make(self, drive: Drive) -> np.ndarray | None:
    middle = drive.duration / 2
    segment = next((s for s in drive.segments if s.end > middle), None)
    if segment is None:
      return None
    full = still(segment, middle - segment.start, self.width, round(self.width * HEIGHT / WIDTH))
    if full is None:
      return None
    top = (full.shape[0] - self.height) // 2
    picture = full[top:top + self.height].copy()
    # the tile's round upper corners
    edge = TILE_RADIUS - 0.5 - np.arange(TILE_RADIUS)
    corner = np.clip(TILE_RADIUS + 0.5 - np.hypot(edge[:, None], edge[None, :]), 0, 1) * 255
    picture[:TILE_RADIUS, :TILE_RADIUS, 3] = corner
    picture[:TILE_RADIUS, -TILE_RADIUS:, 3] = corner[:, ::-1]
    return picture

  def close(self) -> None:
    with self._changed:
      self._closed = True
      self._changed.notify()


class DriveGrid(Widget):
  def __init__(self, on_open: Callable[[Drive], None]):
    super().__init__()
    self.drives: list[Drive] = []
    self._on_open = on_open
    self._scroll = GuiScrollPanel()
    self._pressed: int | None = None
    self._tile_width = (gui_app.width - 2 * MARGIN - (COLUMNS - 1) * GAP) // COLUMNS
    self._thumbnails = Thumbnails(self._tile_width, TILE_HEIGHT - CAPTION_HEIGHT)
    self.set_touch_valid_callback(self._scroll.is_touch_valid)

  def show_event(self):
    super().show_event()
    self._scroll.set_offset(0)

  def tile(self, index: int) -> rl.Rectangle:
    row, column = divmod(index, COLUMNS)
    return rl.Rectangle(self._rect.x + column * (self._tile_width + GAP), self._rect.y + self._scroll.offset + row * (TILE_HEIGHT + GAP),
                        self._tile_width, TILE_HEIGHT)

  def _at(self, pos: MousePos) -> int | None:
    point = rl.Vector2(pos.x, pos.y)
    return next((i for i in self._visible() if rl.check_collision_point_rec(point, self.tile(i))), None)

  def _visible(self) -> range:
    first = max(0, math.floor(-self._scroll.offset / (TILE_HEIGHT + GAP)))
    last = math.ceil((self._rect.height - self._scroll.offset) / (TILE_HEIGHT + GAP))
    return range(first * COLUMNS, max(first * COLUMNS, min(last * COLUMNS, len(self.drives))))

  def _handle_mouse_press(self, mouse_pos: MousePos):
    self._pressed = self._at(mouse_pos)

  def _handle_mouse_release(self, mouse_pos: MousePos):
    index = self._at(mouse_pos)
    if index is not None and index == self._pressed and self.drives[index].segments:
      self._on_open(self.drives[index])

  def _render(self, rect: rl.Rectangle):
    rows = math.ceil(len(self.drives) / COLUMNS)
    self._scroll.update(rect, rl.Rectangle(0, 0, rect.width, rows * (TILE_HEIGHT + GAP)))
    visible = self._visible()
    thumbnails = self._thumbnails.get([self.drives[i] for i in visible])
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), int(rect.height))
    for i in visible:
      self._draw(self.tile(i), self.drives[i], thumbnails, self.is_pressed and self._scroll.is_touch_valid() and i == self._pressed)
    rl.end_scissor_mode()

  @staticmethod
  def _draw(tile: rl.Rectangle, drive: Drive, thumbnails: dict[str, rl.Texture | None], pressed: bool) -> None:
    theme.card(tile, theme.RAISED_PRESSED if pressed else theme.RAISED, TILE_RADIUS)
    picture = rl.Rectangle(tile.x, tile.y, tile.width, tile.height - CAPTION_HEIGHT)
    thumbnail = thumbnails.get(drive.name)
    if thumbnail is not None:
      rl.draw_texture_v(thumbnail, rl.Vector2(tile.x, tile.y), rl.WHITE)
    elif drive.name in thumbnails:
      gui_label(picture, tr("No video"), 40, theme.MUTED, alignment=TextAlignment.CENTER)
    text = rl.Rectangle(tile.x + 24, picture.y + picture.height + 8, tile.width - 48, 58)
    day, clock = format_start(drive.began, ui_state.is_metric, short=True)
    gui_label(text, f"{day}  {clock}".strip(), 42, theme.TEXT, FontWeight.SEMI_BOLD)
    details = f"{format_duration(drive.duration)}  •  {format_size(drive.size)}" if drive.segments else format_size(drive.size)
    gui_label(rl.Rectangle(text.x, text.y + 54, text.width, 48), details, 36, theme.SOFT)


class ScrubBar(Widget):
  """Where in the drive it is. The picture follows the finger."""

  RADIUS = 24

  def __init__(self, playback: Playback):
    super().__init__()
    self._playback = playback
    self._dragging = False
    self._resume = False

  def _handle_mouse_press(self, mouse_pos: MousePos):
    self._dragging = True
    self._resume, self._playback.playing = self._playback.playing, False

  def _handle_mouse_event(self, mouse_event: MouseEvent):
    if not self._dragging:
      return
    if mouse_event.left_released:
      self._dragging = False
      if self._resume:
        self._playback.toggle()
      return
    fraction = (mouse_event.pos.x - self._rect.x - self.RADIUS) / (self._rect.width - 2 * self.RADIUS)
    position = min(max(fraction, 0.0), 1.0) * self._playback.duration
    if abs(position - self._playback.position) > 0.04:
      self._playback.seek(position)

  def _render(self, rect: rl.Rectangle):
    x, y, width = rect.x + self.RADIUS, rect.y + rect.height / 2, rect.width - 2 * self.RADIUS
    done = width * min(1.0, self._playback.position / self._playback.duration)
    rl.draw_rectangle_rounded(rl.Rectangle(x, y - 6, width, 12), 1.0, 8, theme.LINE)
    rl.draw_rectangle_rounded(rl.Rectangle(x, y - 6, max(done, 12), 12), 1.0, 8, theme.CYAN)
    rl.draw_circle_v(rl.Vector2(x + done, y), self.RADIUS + 6 if self._dragging else self.RADIUS, theme.CYAN_PRESSED if self._dragging else theme.CYAN)


class PlayButton(Widget):
  def __init__(self, playback: Playback):
    super().__init__()
    self._playback = playback
    self.set_click_callback(playback.toggle)

  def _render(self, rect: rl.Rectangle):
    x, y = rect.x + rect.width / 2, rect.y + rect.height / 2
    rl.draw_circle_v(rl.Vector2(x, y), 54, theme.CYAN_PRESSED if self.is_pressed else theme.CYAN)
    if self._playback.playing:
      for side in (-1, 1):
        rl.draw_rectangle_rec(rl.Rectangle(x + side * 13 - 6, y - 23, 12, 46), theme.ON_CYAN)
    else:
      corners = np.array([(x - 15, y - 26), (x - 15, y + 26), (x + 28, y)], np.float32)
      rl.cpu.target_raylib()
      rl.cpu.triangles(corners, np.full(3, pack((theme.ON_CYAN.r, theme.ON_CYAN.g, theme.ON_CYAN.b)), np.uint32), rl.cpu.TRIANGLE_LIST)


class PictureArea(Widget):
  """The part of the picture that isn't under the controls: a tap plays and pauses."""

  def _render(self, rect: rl.Rectangle):
    pass


class Player(Widget):
  def __init__(self, drive: Drive, on_back: Callable[[], None]):
    super().__init__()
    self.drive = drive
    self.playback = Playback(drive.segments)
    self._new_picture = False
    self._last_touch = self._kept_awake = time.monotonic()
    self._picture_area = self._child(PictureArea())
    self._picture_area.set_click_callback(self.playback.toggle)
    self._play = self._child(PlayButton(self.playback))
    self._scrub = self._child(ScrubBar(self.playback))
    self._back = self._child(Button(lambda: tr("Back"), on_back, font_size=48))
    self._skips = [self._child(Button(text, lambda s=seconds: self.playback.seek(self.playback.position + s), font_size=42))
                   for text, seconds in ((f"– {SKIP} s", -SKIP), (f"+ {SKIP} s", SKIP))]

  def close(self) -> None:
    self.playback.close()

  def _keep_awake(self, now: float) -> None:
    """The screen turns off 30 seconds after the last touch, but not in the middle of a drive that plays."""
    if gui_app.mouse_events:
      self._last_touch = now
    if self.playback.playing and now - self._last_touch < UNATTENDED and now - self._kept_awake > 5:
      device.set_override_interactive_timeout(None)  # overrides nothing, but starts the 30 seconds again
      self._kept_awake = now

  def _render(self, rect: rl.Rectangle):
    now = time.monotonic()
    self._keep_awake(now)
    self._new_picture |= self.playback.update(now)

    width = round(rect.height * WIDTH / HEIGHT)
    self._draw_picture(rl.Rectangle(rect.x, rect.y, width, rect.height))
    strip = rl.Rectangle(rect.x, rect.y + rect.height - STRIP_HEIGHT, width, STRIP_HEIGHT)
    self._picture_area.render(rl.Rectangle(rect.x, rect.y, width, rect.height - STRIP_HEIGHT))
    rl.draw_rectangle_rec(strip, STRIP_COLOR)
    self._play.render(rl.Rectangle(strip.x, strip.y, 170, strip.height))
    position, duration = format_position(self.playback.position), format_position(self.drive.duration)
    times = 330 if len(duration) <= 5 else 400
    self._scrub.render(rl.Rectangle(strip.x + 170, strip.y, strip.width - 170 - times, strip.height))
    gui_label(rl.Rectangle(strip.x + strip.width - times + 20, strip.y, times - 50, strip.height), f"{position} / {duration}", 42, theme.TEXT,
              FontWeight.MEDIUM, TextAlignment.RIGHT)
    self._draw_side(rl.Rectangle(rect.x + width + 40, rect.y + 40, rect.width - width - 80, rect.height - 80))

  def _draw_picture(self, rect: rl.Rectangle) -> None:
    if self.playback.frame is not None:
      curve, saturation = FRAME_COLOR
      rl.cpu.target_raylib()
      rl.cpu.nv12(self.playback.frame, WIDTH * HEIGHT, WIDTH, WIDTH, HEIGHT, rect, False, curve, round(saturation * 256), self._new_picture)
      self._new_picture = False
    else:
      rl.draw_rectangle_rec(rect, rl.BLACK)
      if self.playback.failed:
        gui_label(rect, tr("This recording can't be played."), 54, theme.SOFT, alignment=TextAlignment.CENTER)

  def _draw_side(self, rect: rl.Rectangle) -> None:
    self._back.render(rl.Rectangle(rect.x, rect.y, rect.width, 120))
    day, clock = format_start(self.drive.began, ui_state.is_metric)
    y = rect.y + 170
    gui_label(rl.Rectangle(rect.x, y, rect.width, 60), day, 44, theme.SOFT)
    if clock:
      gui_label(rl.Rectangle(rect.x, y + 58, rect.width, 80), clock, 66 if len(clock) <= 8 else 50, theme.TEXT, FontWeight.BOLD)
    theme.brand_line(rect.x, y + 160, 170, 6)
    gui_label(rl.Rectangle(rect.x, y + 196, rect.width, 56), format_duration(self.drive.duration), 42, theme.TEXT, FontWeight.MEDIUM)
    gui_label(rl.Rectangle(rect.x, y + 252, rect.width, 56), format_size(self.drive.size), 42, theme.TEXT, FontWeight.MEDIUM)
    about = tr("This is the small copy of the road camera. The full resolution is on this device too.") if self.drive.full else \
            tr("This is the small copy of the road camera.")
    draw_paragraphs((about,), rect.x, y + 336, rect.width, 34, rect.y + rect.height - 160)
    width = (rect.width - 20) / 2
    for i, button in enumerate(self._skips):
      button.render(rl.Rectangle(rect.x + i * (width + 20), rect.y + rect.height - 120, width, 120))


class DrivesLayout(Widget):
  def __init__(self):
    super().__init__()
    self._library = Library()
    self._drives: list[Drive] | None = None
    self._scanning: threading.Thread | None = None
    self._free = 0
    self._player: Player | None = None
    self._grid = self._child(DriveGrid(self._open))
    self._close_icon = gui_app.texture("icons/close2.png", 48, 48)
    self._close = self._child(Button("", font_size=40, border_radius=CLOSE_SIZE // 2, icon=self._close_icon))

  def set_close_callback(self, callback: Callable[[], None]) -> None:
    self._close.set_click_callback(callback)

  def show_event(self):
    super().show_event()
    self._free = get_available_bytes(default=0)
    if self._scanning is None or not self._scanning.is_alive():
      self._scanning = threading.Thread(target=self._scan, daemon=True)
      self._scanning.start()

  def hide_event(self):
    super().hide_event()
    self._back()

  def _scan(self) -> None:
    drop_realtime()
    try:
      self._drives = self._library.scan()
    except Exception:
      cloudlog.exception("couldn't list the drives")
      self._drives = self._drives or []

  def _open(self, drive: Drive) -> None:
    self._player = Player(drive, self._back)

  def _back(self) -> None:
    if self._player is not None:
      self._player.close()
      self._player = None

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, theme.INK)
    if self._player is not None:
      self._player.render(rect)
      return

    self._close.render(rl.Rectangle(rect.x + MARGIN, rect.y + 36, CLOSE_SIZE, CLOSE_SIZE))
    title = rl.Rectangle(rect.x + MARGIN + CLOSE_SIZE + 40, rect.y + 36, 900, CLOSE_SIZE)
    gui_label(title, tr("Your Drives"), 80, theme.TEXT, FontWeight.BOLD)
    facts = ([tr("Times in UTC")] if self._drives and in_utc() else []) + [tr("{} GB free").format(round(self._free / 1e9))]
    gui_label(rl.Rectangle(rect.x + rect.width - MARGIN - 900, title.y, 900, title.height), "  •  ".join(facts), 44,
              theme.SOFT, alignment=TextAlignment.RIGHT)
    body = rl.Rectangle(rect.x + MARGIN, rect.y + GRID_TOP, rect.width - 2 * MARGIN, rect.height - GRID_TOP)
    if self._drives:
      self._grid.drives = self._drives
      self._grid.render(body)
    elif self._drives is None:
      gui_label(body, tr("Loading..."), 54, theme.SOFT, alignment=TextAlignment.CENTER)
    else:
      gui_label(rl.Rectangle(body.x, body.y + 230, body.width, 90), tr("No drives yet"), 72, theme.TEXT, FontWeight.BOLD, TextAlignment.CENTER)
      gui_label(rl.Rectangle(body.x, body.y + 330, body.width, 70), tr("They are here after you have driven."), 48, theme.SOFT,
                alignment=TextAlignment.CENTER)
