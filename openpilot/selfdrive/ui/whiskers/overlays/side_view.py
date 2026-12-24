"""The side window from the cabin camera while the driver signals (WhiskersPilot). It is no blind spot check.

Which part of the cabin camera's picture is the side window, and that the picture's sides are mirrored, is from StarPilot's pip_sidecam.py and
pip_preferences.py (MIT, Copyright (c) 2018, Comma.ai, Inc. and StarPilot's authors). camerad publishes this camera whenever the car is on; only
looking at it happens here. Driver monitoring is neither started nor needed.
"""
from __future__ import annotations

import time

import raylib_nb as rl

from msgq.visionipc import VisionIpcClient
from openpilot.cereal import log
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.selfdrive.ui.onroad.cameraview import FRAME_COLOR
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.whiskers import theme

LEFT, RIGHT = "left", "right"
# of a 1928x1208 frame. The camera looks back into the car, so the car's left window is on the picture's right
FRAME = (1928, 1208)
CENTERS = {LEFT: (1571, 539), RIGHT: (315, 548)}
SIZE = 580
STALE = 0.5  # s
CONNECT_EVERY = 0.2  # s
CAPTION_SIZE = 38
# alerts about the lane change that the signal is for. They are small, and the view is above them
SIGNAL_ALERTS = ("preLaneChange", "laneChange")


def side(sm) -> str | None:
  """The side to show: the driver's own turn signal, and no other alert on the screen."""
  if not all(sm.alive[s] and sm.valid[s] for s in ('carState', 'selfdriveState')):
    return None
  CS, ss = sm['carState'], sm['selfdriveState']
  if CS.leftBlinker == CS.rightBlinker:  # none, or the hazard lights
    return None
  if ss.alertSize != log.SelfdriveState.AlertSize.none and not (ss.alertSize == log.SelfdriveState.AlertSize.small and
                                                                 ss.alertType.startswith(SIGNAL_ALERTS)):
    return None
  # a signal that WhiskersPilot works for the route isn't the driver's. During a lane change it is the driver's that started it
  CC = sm['carControl']
  if sm.alive['carControl'] and (CC.leftBlinker or CC.rightBlinker) and sm['modelV2'].meta.laneChangeState == log.LaneChangeState.off:
    return None
  return LEFT if CS.leftBlinker else RIGHT


def crop(width: int, height: int, which: str) -> tuple[int, int, int]:
  """x, y and size of the square to show, in the frame's pixels. Even numbers: two pixels share their color."""
  sx, sy = width / FRAME[0], height / FRAME[1]
  size = int(min(SIZE * min(sx, sy), width, height)) & ~1
  cx, cy = CENTERS[which]
  x = int(min(max(cx * sx - size / 2, 0), width - size)) & ~1
  y = int(min(max(cy * sy - size / 2, 0), height - size)) & ~1
  return x, y, size


def draw_crop(frame, which: str, target: rl.Rectangle) -> None:
  """The square of the NV12 frame, mirrored as a mirror would show it, without copying it: rows and columns are skipped by where it starts."""
  x, y, size = crop(frame.width, frame.height, which)
  start = y * frame.stride + x
  chroma = frame.uv_offset + (y // 2) * frame.stride + x
  rl.cpu.target_raylib()
  rl.cpu.nv12(memoryview(frame.data)[start:], chroma - start, frame.stride, size, size, target, True, FRAME_COLOR[0], 256, True)


class SideView(Overlay):
  PARAMS = ("WhiskersSideView",)

  def __init__(self, view):
    super().__init__(view)
    self.client: VisionIpcClient | None = None  # made when the setting is on, and then kept: a new one would take another reader's place
    self.frame = None
    self._received = 0.0
    self._tried = 0.0
    self._font = None

  def render(self, zones: Zones) -> None:
    now = time.monotonic()
    if self.client is None:
      self.client = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_CABIN, conflate=True)
    if not self.client.is_connected():
      self.frame = None
      if now - self._tried < CONNECT_EVERY:
        return
      self._tried = now
      if not self.client.connect(False) or not self.client.num_buffers:
        return
    which = side(ui_state.sm)
    if which is None:
      self.frame = None  # so that an old picture never flashes up at the next signal
      return
    buffer = self.client.recv(timeout_ms=0)
    if buffer:
      self.frame, self._received = buffer, now
    if self.frame is None or now - self._received > STALE:
      return

    square = zones.side_view
    if which == RIGHT:
      square = rl.Rectangle(2 * zones.picture.x + zones.picture.width - square.x - square.width, square.y, square.width, square.height)
    draw_crop(self.frame, which, square)
    self._caption(square)
    zones.side_views.append(square)

  def _caption(self, square: rl.Rectangle) -> None:
    if self._font is None:
      self._font = gui_app.font(FontWeight.MEDIUM)
    text = tr("Not a blind spot check")
    size = measure_text_cached(self._font, text, CAPTION_SIZE)
    font_size = CAPTION_SIZE if size.x <= square.width - 24 else int(CAPTION_SIZE * (square.width - 24) / size.x)
    size = measure_text_cached(self._font, text, font_size)
    strip = rl.Rectangle(square.x, square.y + square.height - size.y - 16, square.width, size.y + 16)
    rl.draw_rectangle_rec(strip, rl.Color(0, 0, 0, 190))
    rl.draw_text_ex(self._font, text, rl.Vector2(square.x + (square.width - size.x) / 2, strip.y + 8), font_size, 0, theme.TEXT)
    rl.draw_rectangle_lines_ex(square, 5, theme.CYAN)
