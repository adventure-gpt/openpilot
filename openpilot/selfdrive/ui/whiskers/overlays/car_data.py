"""What the car info overlays share: whether a message is current, holding a value so nothing flickers, and drawing text (WhiskersPilot)."""
from __future__ import annotations

import time

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached

PLATE = rl.Color(0, 0, 0, 170)  # behind text, so it reads on snow and at night


def current(service: str):
  """The message, if it is from this drive, still coming and valid."""
  sm = ui_state.sm
  if not ui_state.received_since_started(service) or not sm.alive[service] or not sm.valid[service]:
    return None
  return sm[service]


class Held:
  """The last value, for a moment after it is gone."""

  def __init__(self, seconds: float):
    self.seconds = seconds
    self.value = None
    self.at = 0.0
    self.drive = -1

  def __call__(self, value):
    now = time.monotonic()
    if self.drive != ui_state.started_time:
      self.drive, self.value = ui_state.started_time, None
    if value is not None:
      self.value, self.at = value, now
    elif self.value is not None and now - self.at > self.seconds:
      self.value = None
    return self.value


def text_size(text: str, size: int, weight: FontWeight = FontWeight.BOLD) -> rl.Vector2:
  return measure_text_cached(gui_app.font(weight), text, size)


def text(value: str, x: float, y: float, size: int, color: rl.Color, weight: FontWeight = FontWeight.BOLD) -> None:
  rl.draw_text_ex(gui_app.font(weight), value, rl.Vector2(x, y), size, 0, color)


def centered(value: str, x: float, width: float, y: float, size: int, color: rl.Color, weight: FontWeight = FontWeight.BOLD) -> None:
  """In the middle of the given width, smaller if it wouldn't fit."""
  wide = text_size(value, size, weight).x
  if wide > width:
    size = int(size * width / wide)
    wide = text_size(value, size, weight).x
  text(value, x + (width - wide) / 2, y, size, color, weight)


LIGHT_RED = rl.Color(255, 125, 125, 255)  # for text on a plate, where theme.RED is too dark to read


def plate(rect: rl.Rectangle, color: rl.Color = PLATE) -> None:
  rl.draw_rectangle_rounded(rect, min(1.0, 48 / max(1.0, min(rect.width, rect.height))), 10, color)
