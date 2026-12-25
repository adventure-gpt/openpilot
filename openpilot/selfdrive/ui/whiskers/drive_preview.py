"""Settings, Whiskers, Drive Preview on the 3X (WhiskersPilot): a recorded drive on the real driving screen, without and with navigation.

It isn't a video of the screen. The road view, the path, the speed, the map and all that this fork adds are drawn by the code that draws them
while driving, with this device's settings, from the recording in whiskers/drive_preview.py. So it shows what this version really looks like.

Like Your Drives it is a layout and not a dialog: when the car is switched on, the main layout replaces it with the road, and hiding it ends it.
The driving screen reads everything from ui_state, and only while the preview draws, and only on the thread that draws, ui_state answers with
the recording (Pretending). Nothing else sees any of it, no message is sent and no setting is changed.
"""
from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Generator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import raylib_nb as rl

from openpilot.cereal import log
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common.realtime import drop_realtime
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.tile_sources import LocalTiles
from openpilot.selfdrive.ui.ui_state import UIState, UIStatus, device, ui_state
from openpilot.selfdrive.ui.whiskers.drives import CLOSE_SIZE, MARGIN, UNATTENDED, PictureArea, PlayButton, ScrubBar, format_position
from openpilot.selfdrive.ui.whiskers.home_card import draw_paragraphs
from openpilot.selfdrive.ui.whiskers.map_view import MapView, TileLoader, disc_triangles, pack, stroke_triangles
from openpilot.selfdrive.ui.whiskers.nav_panel import NavigationPanel, Pose
from openpilot.selfdrive.ui.whiskers.onroad import WhiskersRoadView
from openpilot.selfdrive.ui.whiskers.overlays.side_view import SideView
from openpilot.selfdrive.ui.whiskers.overlays.stopped_timer import NOT_BEFORE, StopClock, StoppedTimer
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.label import gui_label
from openpilot.whiskers import theme
from openpilot.whiskers.drive_preview import Recording, RecordedMessages
from openpilot.whiskers.drives import Segment
from openpilot.whiskers.playback import Playback

WITHOUT, WITH = False, True  # navigation
CARD_MOMENT = 14.0  # s into the drive, of the pictures to choose from: at speed, behind another car
JUMP = 10  # pictures; more than that at once isn't a late screen, but another place in the drive

CARD_TOP, CARD_GAP, CARD_PADDING = 258, 40, 24
CONTROLS_HEIGHT = 286
CONTROLS_COLOR = rl.Color(theme.INK.r, theme.INK.g, theme.INK.b, 242)
CONTROLS_SHOWN = 5.0  # s after the last touch, while it plays
ROW_HEIGHT = 120
BADGE = rl.Color(0, 0, 0, 170)
NIGHT_FADE = 1 / 20  # of the calm night screen, in one picture


# ************************** the recording in place of the car **************************

class _Shown:
  """An attribute of ui_state that has another value for the thread that draws the preview, and is untouched for every other."""

  def __set_name__(self, owner, name: str):
    self.name = name

  def __get__(self, state, owner=None):
    if state is None:
      return self
    return Pretending.shown[self.name] if threading.get_ident() == Pretending.thread else state.__dict__[self.name]

  def __set__(self, state, value) -> None:
    state.__dict__[self.name] = value  # the thread that reads the settings goes on writing the real ones


class Pretending(UIState):
  """What ui_state is while the preview draws. Everything that isn't listed here is the device's own, such as miles or kilometers."""
  shown: dict[str, object] = {}
  thread: int | None = None

  sm, started, ignition, status, started_time, _started_frame, light_sensor = (_Shown() for _ in range(7))
  navigation_enabled, nav_destination_set, nav_status, has_longitudinal_control, CP, dm_enabled = (_Shown() for _ in range(6))


@contextlib.contextmanager
def pretending(shown: dict[str, object]) -> Generator[None]:
  Pretending.shown, Pretending.thread = shown, threading.get_ident()
  ui_state.__class__ = Pretending
  try:
    yield
  finally:
    ui_state.__class__ = UIState
    Pretending.shown, Pretending.thread = {}, None


def status_of(state) -> UIStatus:
  """As ui_state makes it of selfdriveState."""
  if state.state in (log.SelfdriveState.OpenpilotState.preEnabled, log.SelfdriveState.OpenpilotState.overriding):
    return UIStatus.OVERRIDE
  return UIStatus.ENGAGED if state.enabled else UIStatus.DISENGAGED


class RecordedCamera:
  """In place of camerad's streams: the picture of the recording."""

  def __init__(self):
    self.picture: Any = None  # what the camera view uses of a VisionBuf
    self._new = False

  def set(self, frame: np.ndarray, width: int, height: int) -> None:
    self.picture = SimpleNamespace(data=frame, width=width, height=height, stride=width, uv_offset=width * height)
    self._new = True

  def recv(self, timeout_ms: int = 0) -> SimpleNamespace | None:
    new, self._new = self._new, False
    return self.picture if new else None

  @staticmethod
  def is_connected() -> bool:
    return True

  def forget(self) -> None:
    self.picture, self._new = None, False


class RecordedRoadView(WhiskersRoadView):
  """The driving screen itself. Different are only where the picture and the map come from, and that it takes no touches."""

  def __init__(self, open_map: Callable):
    self.camera = RecordedCamera()
    super().__init__()
    self.set_enabled(False)  # the preview's own controls take the touches
    self.wide = False
    self.calm = False  # the calm night screen: chosen here, since this drive is at night and would hide the road from the start
    self.drive_clock = 0.0
    self.clock = lambda: self.drive_clock
    self.navigation = NavigationPanel(MapView(TileLoader(open_map)))
    self.navigation.clock = self.clock
    # the side window is this device's own cabin camera, which has no part in the recording
    self.overlays.overlays = [overlay for overlay in self.overlays.overlays if not isinstance(overlay, SideView)]

  def _make_clients(self, name: str):
    return dict.fromkeys(VisionStreamType, self.camera)

  def _offroad_transition(self):
    pass

  def _switch_stream_if_needed(self, sm):
    # the recording has the camera that the driving screen's own rule chose, so also after a jump into the middle of the drive
    self._stream_type = VisionStreamType.VISION_STREAM_WIDE_ROAD if self.wide else VisionStreamType.VISION_STREAM_NARROW_ROAD

  def _update_night(self):
    level = self.model_renderer.calm + (NIGHT_FADE if self.calm else -5 * NIGHT_FADE)
    self._hud_renderer.calm = self.model_renderer.calm = min(max(level, 0.0), 1.0)

  def jump(self) -> None:
    """The next picture is from another place in the drive: what follows the car from picture to picture starts over."""
    self.frame = None
    self.hidden = False
    self.navigation.pose = Pose()
    self.navigation.pose.set_route(self.navigation._route)
    for overlay in self.overlays.overlays:
      if isinstance(overlay, StoppedTimer):
        overlay.clock = StopClock()


class Stage:
  """The recording, played on the driving screen."""

  def __init__(self, recording: Recording, view: RecordedRoadView):
    self.recording, self.view = recording, view
    self.messages = RecordedMessages(ui_state.sm.services)
    self.navigating = WITHOUT
    self.playback = Playback((Segment(str(recording.video), 0.0, recording.duration),), (recording.width, recording.height))
    self.playback.playing = False
    self._frame: int | None = None  # of the recording, on the screen
    self._shown: tuple[int, bool] | None = None  # that, and with or without navigation

  def close(self) -> None:
    self.playback.close()
    self.view.camera.forget()
    self.view.frame = None

  @property
  def ready(self) -> bool:
    return self._frame is not None

  def update(self, now: float) -> None:
    if self.playback.update(now) and self.playback.frame is not None:
      self._frame = self.recording.frame_at(self.playback.frame_time)
      self.view.camera.set(self.playback.frame, self.recording.width, self.recording.height)

  def draw(self, rect: rl.Rectangle, navigating: bool | None = None) -> None:
    """The driving screen at the current picture."""
    assert self._frame is not None
    navigating = self.navigating if navigating is None else navigating
    wanted = (self._frame, navigating)
    if wanted != self._shown:
      jumped = self._shown is None or navigating != self._shown[1] or not 0 <= self._frame - self._shown[0] <= JUMP
      self.messages.show(self.recording.tracks(navigating), self._frame, jumped)
      if jumped:
        self.view.jump()
        self.view.frame = self.view.camera.picture
      self._shown = wanted
    else:
      self.messages.hold()
    self.view.drive_clock, self.view.wide = self.playback.position, self.recording.wide(self._frame)
    with pretending(self.pretended(navigating)):
      self.view.render(rect)

  def pretended(self, navigating: bool) -> dict[str, object]:
    sm = self.messages
    return {"sm": sm, "started": True, "ignition": True, "status": status_of(sm["selfdriveState"]), "started_time": -NOT_BEFORE, "_started_frame": 0,
            "light_sensor": max(100.0 - sm["wideRoadCameraState"].exposureValPercent, 0.0), "navigation_enabled": navigating,
            "nav_destination_set": navigating, "nav_status": None, "has_longitudinal_control": sm["carParams"].openpilotLongitudinalControl,
            "CP": sm["carParams"], "dm_enabled": False}


# ************************** the pages **************************

def titles() -> dict[bool, str]:
  return {WITHOUT: tr("Without Navigation"), WITH: tr("With Navigation")}


def screen_picture() -> rl.Texture:
  """What is on the screen now, in half its size."""
  rl.cpu.target_raylib()
  screen = np.asarray(rl.cpu.screen())[::-1]  # its rows are bottom up
  height, width = screen.shape[0] // 2, screen.shape[1] // 2
  quarters = screen[:2 * height, :2 * width].reshape(height, 2, width, 2, -1).astype(np.uint16)
  pixels = np.ascontiguousarray((quarters.sum(axis=(1, 3)) // 4).astype(np.uint8))
  pixels[..., 3] = 255
  return rl.load_texture_from_image(rl.Image(pixels, width, height, 1, rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8))


class PreviewCard(Widget):
  """One of the two to choose from: how it looks, and a tap plays it."""

  def __init__(self, navigating: bool, on_choose: Callable[[bool], None]):
    super().__init__()
    self.navigating = navigating
    self.picture: rl.Texture | None = None
    self.set_click_callback(lambda: on_choose(navigating))

  def forget(self) -> None:
    if self.picture is not None:
      rl.unload_texture(self.picture)
      self.picture = None

  def _render(self, rect: rl.Rectangle):
    theme.card(rect, theme.RAISED_PRESSED if self.is_pressed else theme.RAISED)
    inner = rl.Rectangle(rect.x + CARD_PADDING, rect.y + CARD_PADDING, rect.width - 2 * CARD_PADDING, (rect.width - 2 * CARD_PADDING) / 2)
    if self.picture is not None:
      rl.draw_texture_pro(self.picture, rl.Rectangle(0, 0, self.picture.width, self.picture.height), inner, rl.Vector2(0, 0), 0.0, rl.WHITE)
    else:
      rl.draw_rectangle_rec(inner, theme.INK)
    text = tr("Road, path, speed and the car ahead.") if not self.navigating else \
           tr("The same drive, with a route and map.")
    y = inner.y + inner.height
    center = rl.Vector2(inner.x + 50, y + 64)  # what a tap does, and not over the picture
    rl.draw_circle_v(center, 46, theme.CYAN)
    corners = np.array([(center.x - 13, center.y - 23), (center.x - 13, center.y + 23), (center.x + 26, center.y)], np.float32)
    rl.cpu.target_raylib()
    rl.cpu.triangles(corners, np.full(3, pack((theme.ON_CYAN.r, theme.ON_CYAN.g, theme.ON_CYAN.b)), np.uint32), rl.cpu.TRIANGLE_LIST)
    gui_label(rl.Rectangle(inner.x + 124, y + 6, inner.width - 124, 66), titles()[self.navigating], 52, theme.TEXT, FontWeight.SEMI_BOLD)
    gui_label(rl.Rectangle(inner.x + 124, y + 72, inner.width - 124, 46), text, 34, theme.SOFT)


class ReplayButton(Widget):
  """From the start: an arrow that goes around."""

  def _render(self, rect: rl.Rectangle):
    center = np.array([rect.x + rect.width / 2, rect.y + rect.height / 2])
    rl.draw_circle_v(rl.Vector2(*center), 54, theme.RAISED_PRESSED if self.is_pressed else theme.RAISED)
    angles = np.radians(np.linspace(-50, 230, 29))  # clockwise on the screen, from the upper right around to the upper left
    around = center + 25 * np.column_stack((np.cos(angles), np.sin(angles)))
    around = around[::-1]  # and it points back
    tip, along = around[-1], (around[-1] - around[-2]) / np.linalg.norm(around[-1] - around[-2])
    across = np.array([-along[1], along[0]])
    color = pack((theme.TEXT.r, theme.TEXT.g, theme.TEXT.b))
    rl.cpu.target_raylib()
    for points in (stroke_triangles(around[:-1], around[1:], 7), disc_triangles(around, 3.5),
                   np.ascontiguousarray([tip + 19 * along, tip - 4 * along + 16 * across, tip - 4 * along - 16 * across], np.float32)):
      rl.cpu.triangles(points, np.full(len(points), color, np.uint32), rl.cpu.TRIANGLE_LIST)


class Controls(Widget):
  """Over the lower edge of the driving screen, after a tap on it. It stays when the preview is closed, and lets go of the recording then: its
  buttons and it hold each other, and the screen's process runs without a garbage collector."""

  def __init__(self, on_choose: Callable[[bool], None], on_close: Callable[[], None]):
    super().__init__()
    self._stage: Stage | None = None
    self._scrub: ScrubBar | None = None
    self._play: PlayButton | None = None
    self._replay = self._child(ReplayButton())
    self._replay.set_click_callback(self._from_the_start)
    self._close = self._child(Button(lambda: tr("Close"), on_close, font_size=44))
    self._night = self._child(Button(lambda: tr("Night Screen: On") if self._stage and self._stage.view.calm else tr("Night Screen: Off"),
                                     self._switch_night, font_size=40))
    self._choices = {navigating: self._child(Button(lambda n=navigating: titles()[n], lambda n=navigating: on_choose(n), font_size=40))
                     for navigating in (WITHOUT, WITH)}

  def use(self, stage: Stage | None) -> None:
    self._stage = stage
    self._scrub, self._play = (ScrubBar(stage.playback), PlayButton(stage.playback)) if stage is not None else (None, None)

  def _from_the_start(self) -> None:
    if self._stage is not None:
      self._stage.playback.seek(0.0)
      if not self._stage.playback.playing:
        self._stage.playback.toggle()

  def _switch_night(self) -> None:
    if self._stage is not None:
      self._stage.view.calm = not self._stage.view.calm

  def _render(self, rect: rl.Rectangle):
    stage, scrub, play = self._stage, self._scrub, self._play  # Close lets go of them while this draws
    if stage is None or scrub is None or play is None:
      return
    rl.draw_rectangle_rec(rect, CONTROLS_COLOR)
    left, right, top = rect.x + 40, rect.x + rect.width - 40, rect.y + 20
    scrub.render(rl.Rectangle(left, top, right - left - 290, 100))
    gui_label(rl.Rectangle(right - 270, top, 270, 100), f"{format_position(stage.playback.position)} / {format_position(stage.recording.duration)}", 44,
              theme.TEXT, FontWeight.MEDIUM, TextAlignment.RIGHT)
    row = top + 122
    self._close.render(rl.Rectangle(left, row, 250, ROW_HEIGHT))
    play.render(rl.Rectangle(left + 290, row, 130, ROW_HEIGHT))
    self._replay.render(rl.Rectangle(left + 440, row, 130, ROW_HEIGHT))
    x = right - 2 * 460 - 20
    self._night.render(rl.Rectangle(x - 60 - 400, row, 400, ROW_HEIGHT))
    for navigating, button in self._choices.items():
      button.set_button_style(ButtonStyle.PRIMARY if navigating == stage.navigating else ButtonStyle.NORMAL)
      button.render(rl.Rectangle(x, row, 460, ROW_HEIGHT))
      x += 480


class DrivePreviewLayout(Widget):
  """First the two to choose from, then the driving screen."""

  def __init__(self):
    super().__init__()
    self._make_recording: Callable[[], Recording] = Recording
    self._recording: Recording | None = None  # once it is loaded
    self._loading: threading.Thread | None = None
    self.failed = False
    self.stage: Stage | None = None
    self.playing = False  # rather than choosing
    self._map = Path()
    self._view: RecordedRoadView | None = None  # made once and then kept, as the driving screen itself is
    self._controls = self._child(Controls(self.choose, self.close))
    self._touched = self._kept_awake = 0.0
    self._controls_shown = self._was_playing = False
    self._closed: Callable[[], None] | None = None
    self._cards = [self._child(PreviewCard(navigating, self.choose)) for navigating in (WITHOUT, WITH)]
    self._close_icon = gui_app.texture("icons/close2.png", 48, 48)
    self._close = self._child(Button("", self.close, font_size=40, border_radius=CLOSE_SIZE // 2, icon=self._close_icon))
    self._picture_area = self._child(PictureArea())
    self._picture_area.set_click_callback(self._on_picture)

  def set_close_callback(self, callback: Callable[[], None]) -> None:
    self._closed = callback

  def close(self) -> None:
    if self._closed is not None:
      self._closed()

  def show_event(self):
    super().show_event()
    self.failed, self.playing = False, False
    self._loading = threading.Thread(target=self._load, args=(self._make_recording(),), daemon=True)
    self._loading.start()

  def hide_event(self):
    """Leaving it, or the car was switched on: nothing of it goes on, and the memory is free again."""
    super().hide_event()
    self._stop()
    self._recording = self._loading = None

  def _stop(self) -> None:
    self.playing = False
    self._controls.use(None)
    for card in self._cards:
      card.forget()
    if self.stage is not None:
      self.stage.close()
      self.stage = None

  def _load(self, recording: Recording) -> None:
    drop_realtime()
    try:
      recording.load()
    except Exception:
      cloudlog.exception("the drive preview's recording can't be read")
      loaded = None
    else:
      loaded = recording
    if self._loading is threading.current_thread():  # nobody has closed it in the meantime
      self._recording, self.failed = loaded, loaded is None

  def choose(self, navigating: bool) -> None:
    """From the cards it starts from the beginning. While it plays, the other one goes on from the same moment."""
    stage = self.stage
    if stage is None:
      return
    stage.navigating = navigating
    if not self.playing:
      self.playing = True
      stage.view.calm = False
      stage.playback.seek(0.0)
      stage.playback.playing = True
      self._controls.use(stage)
      self._controls_shown = True
    self._touched = time.monotonic()

  def _on_picture(self) -> None:
    self._controls_shown = not self._controls_shown

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, theme.INK)
    if not self.failed:
      try:
        self._draw(rect)
      except Exception:  # nothing that goes wrong in here may take the 3X's screen with it
        cloudlog.exception("the drive preview failed")
        self.failed = True
    if self.failed:
      self._stop()
      rl.draw_rectangle_rec(rect, theme.INK)
      self._draw_cards(rect)

  def _draw(self, rect: rl.Rectangle) -> None:
    if self.stage is None and self._recording is not None:
      self._open(self._recording)
    if self.stage is not None:
      self.stage.update(time.monotonic())
      if self.stage.playback.failed:
        raise ValueError("there is no picture in the recording")
    if self.playing and self.stage is not None:
      self._draw_drive(rect, self.stage)
    else:
      self._draw_cards(rect)

  def _open(self, recording: Recording) -> None:
    self._map = recording.map
    if self._view is None:
      self._view = RecordedRoadView(lambda: (PMTiles(LocalTiles(self._map)), str(self._map)))
    self.stage = Stage(recording, self._view)
    self.stage.playback.seek(CARD_MOMENT)

  # the driving screen
  def _keep_awake(self, now: float) -> None:
    """The screen turns off 30 seconds after the last touch, but not while this plays."""
    if gui_app.mouse_events:
      self._touched = now
    if self.stage is not None and self.stage.playback.playing and now - self._touched < UNATTENDED and now - self._kept_awake > 5:
      device.set_override_interactive_timeout(None)  # overrides nothing, but starts the 30 seconds again
      self._kept_awake = now

  def _draw_drive(self, rect: rl.Rectangle, stage: Stage) -> None:
    now = time.monotonic()
    self._keep_awake(now)
    stage.draw(rect)
    if self._was_playing and stage.playback.ended:
      self._controls_shown = True  # with what plays it again
    elif stage.playback.playing and now - self._touched >= CONTROLS_SHOWN:
      self._controls_shown = False
    self._was_playing = stage.playback.playing
    shown = self._controls_shown
    self._picture_area.render(rl.Rectangle(rect.x, rect.y, rect.width, rect.height - (CONTROLS_HEIGHT if shown else 0)))
    if shown:
      self._controls.render(rl.Rectangle(rect.x, rect.y + rect.height - CONTROLS_HEIGHT, rect.width, CONTROLS_HEIGHT))
    self._draw_badge(rect.x + 62, rect.y + rect.height - (CONTROLS_HEIGHT + 90 if shown else 210))

  @staticmethod
  def _draw_badge(x: float, y: float) -> None:
    """Always there, so that nobody takes it for the car's own screen."""
    text, size = tr("PREVIEW"), 34
    width = measure_text_cached(gui_app.font(FontWeight.SEMI_BOLD), text, size).x
    box = rl.Rectangle(x, y, width + 48, 60)
    rl.draw_rectangle_rounded(box, 1.0, 10, BADGE)
    rl.draw_rectangle_rounded_lines_ex(box, 1.0, 10, 3, theme.CYAN)
    gui_label(rl.Rectangle(x + 24, y, width + 4, 60), text, size, theme.TEXT, FontWeight.SEMI_BOLD)

  # choosing
  def _draw_cards(self, rect: rl.Rectangle) -> None:
    width = (rect.width - 2 * MARGIN - CARD_GAP) / 2
    if self.stage is not None and self.stage.ready:
      # draws one a frame, over which the page is drawn: the pictures are the driving screen itself, as it is set up now
      card = next((card for card in self._cards if card.picture is None), None)
      if card is not None:
        self.stage.draw(rect, card.navigating)
        map_view = self.stage.view.navigation.map_view
        if not card.navigating or (map_view.has_roads and map_view.complete) or map_view.loader.error:
          card.picture = screen_picture()
        rl.draw_rectangle_rec(rect, theme.INK)

    self._close.render(rl.Rectangle(rect.x + MARGIN, rect.y + 36, CLOSE_SIZE, CLOSE_SIZE))
    title = rl.Rectangle(rect.x + MARGIN + CLOSE_SIZE + 40, rect.y + 36, 1200, CLOSE_SIZE)
    gui_label(title, tr("Drive Preview"), 80, theme.TEXT, FontWeight.BOLD)
    body = rl.Rectangle(rect.x + MARGIN, rect.y + 180, rect.width - 2 * MARGIN, rect.height - 180)
    if self.failed:
      gui_label(rl.Rectangle(body.x, body.y + 240, body.width, 90), tr("The preview can't be shown"), 72, theme.TEXT, FontWeight.BOLD, TextAlignment.CENTER)
      gui_label(rl.Rectangle(body.x, body.y + 340, body.width, 70), tr("Its recording is missing or damaged. The next update brings it back."), 48,
                theme.SOFT, alignment=TextAlignment.CENTER)
      return
    draw_paragraphs((tr("A recorded minute on this device's own driving screen, with your settings. Tap one to play it."),), body.x, body.y, body.width,
                    42, rect.y + CARD_TOP)
    if self.stage is None or any(card.picture is None for card in self._cards):
      gui_label(rl.Rectangle(body.x, rect.y + CARD_TOP, body.width, 400), tr("Loading..."), 54, theme.SOFT, alignment=TextAlignment.CENTER)
      return
    height = (width - 2 * CARD_PADDING) / 2 + CARD_PADDING + 130
    for i, card in enumerate(self._cards):
      card.render(rl.Rectangle(body.x + i * (width + CARD_GAP), rect.y + CARD_TOP, width, height))
    draw_paragraphs((tr("Real: the road, the car's speed, the route and what the driving models make of it. Simulated: that WhiskersPilot is engaged. " +
                        "The drive is comma's public test drive, at night in San Diego in another car. Map data: OpenStreetMap contributors."),),
                    body.x, rect.y + CARD_TOP + height + 24, body.width, 34, rect.y + rect.height)
