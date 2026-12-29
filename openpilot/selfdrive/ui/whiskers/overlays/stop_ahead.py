"""The next stop sign, traffic light, yield or railroad crossing on the map, with the distance (WhiskersPilot).

Only what the map says faces us. The map doesn't know a light's color, so the lamps are all drawn unlit. The warning for a stop sign that nobody
slows down for is whiskers/stop_ahead.py's; this only shows what is coming.
"""
from __future__ import annotations

import math
import time

import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.whiskers import theme

SHOW_SECONDS = 10.0          # how far ahead, at the speed of the car...
SHOW_DISTANCE = (80.0, 400.0)  # ...and at least and at most this many meters
PAST = 3.0                   # m behind which it is gone
STALE_SECONDS = 3.0
SIZE = 62.0                  # half the height of a symbol


def next_stop(info, age: float, v_ego: float) -> tuple[str, float] | None:
  """(kind, meters) of what to show, from a message that is this many seconds old."""
  if age > STALE_SECONDS:
    return None
  reach = min(max(v_ego * SHOW_SECONDS, SHOW_DISTANCE[0]), SHOW_DISTANCE[1])
  ahead = [(str(s.kind), s.distance - v_ego * age) for s in (*info.stops, *info.usualStops) if s.facesUs and math.isfinite(s.distance)]
  return min(((kind, d) for kind, d in ahead if -PAST < d <= reach), key=lambda stop: stop[1], default=None)


def label(meters: float, metric: bool) -> str:
  if metric:
    return f"{max(round(meters / 10), 0) * 10} m"
  return f"{max(round(meters * CV.METER_TO_FOOT / 50), 0) * 50} ft"


class StopAheadSign(Overlay):
  PARAMS = ("WhiskersStopAhead",)

  def __init__(self, view):
    super().__init__(view)
    self.font = gui_app.font(FontWeight.BOLD)

  def render(self, zones: Zones) -> None:
    sm = ui_state.sm
    if not sm.valid['whiskersMapInfo'] or not ui_state.received_since_started('whiskersMapInfo'):
      return
    stop = next_stop(sm['whiskersMapInfo'], time.monotonic() - sm.recv_time['whiskersMapInfo'], max(sm['carState'].vEgo, 0.0))
    if stop is None:
      return
    kind, meters = stop
    rect = zones.stop_ahead
    theme.card(rect)
    center = rl.Vector2(rect.x + rect.width / 2, rect.y + 20 + SIZE)
    {'stopSign': self._stop_sign, 'signal': self._light, 'yield': self._yield, 'railroad': self._railroad}[kind](center)
    self._text(label(meters, ui_state.is_metric), center.x, rect.y + rect.height - 30, 46)

  def _text(self, text: str, x: float, y: float, size: int, color=theme.TEXT) -> None:
    measured = measure_text_cached(self.font, text, size)
    rl.draw_text_ex(self.font, text, rl.Vector2(x - measured.x / 2, y - measured.y / 2), size, 0, color)

  def _octagon(self, c, radius: float, color) -> None:
    angles = [math.radians(22.5 + 45 * i) for i in range(9)]  # counterclockwise on the screen, and closed
    points = [c] + [rl.Vector2(c.x + radius * math.cos(a), c.y - radius * math.sin(a)) for a in angles]
    rl.draw_triangle_fan(points, len(points), color)

  def _triangle(self, x: float, top: float, half: float, height: float, color) -> None:
    points = [rl.Vector2(x - half, top), rl.Vector2(x, top + height), rl.Vector2(x + half, top)]  # counterclockwise on the screen
    rl.draw_triangle_fan(points, len(points), color)

  def _stop_sign(self, c) -> None:
    self._octagon(c, SIZE + 4, theme.TEXT)
    self._octagon(c, SIZE - 3, theme.RED)
    self._text("STOP", c.x, c.y, 34)

  def _light(self, c) -> None:
    body = rl.Rectangle(c.x - 28, c.y - SIZE - 2, 56, 2 * SIZE + 4)
    theme.card(body, theme.RAISED, 20)
    rl.draw_rectangle_rounded_lines_ex(body, theme.roundness(body, 20), 10, 3, theme.SOFT)
    for offset in (-40, 0, 40):
      rl.draw_circle(int(c.x), int(c.y + offset), 15, theme.MUTED)

  def _yield(self, c) -> None:
    top, half = c.y - SIZE * 0.7, SIZE
    self._triangle(c.x, top, half, half * 1.7, theme.RED)
    self._triangle(c.x, top + 14, half * 0.62, half * 1.7 - 40, theme.TEXT)

  def _railroad(self, c) -> None:
    rl.draw_circle(int(c.x), int(c.y), SIZE, theme.AMBER)
    reach = SIZE * 0.62
    for side in (-1, 1):
      rl.draw_line_ex(rl.Vector2(c.x - reach, c.y - side * reach), rl.Vector2(c.x + reach, c.y + side * reach), 13, theme.INK)
    for side in (-1, 1):
      self._text("R", c.x + side * SIZE * 0.66, c.y, 34, theme.INK)
