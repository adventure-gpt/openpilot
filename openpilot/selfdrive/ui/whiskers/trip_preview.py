"""The trip preview on the 3X (WhiskersPilot): the whole way on a map, and what will be in the way. Opened from Settings, never by itself."""
from __future__ import annotations

import math
import threading
from collections.abc import Callable

import numpy as np
import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import trip_preview
from openpilot.selfdrive.navigation.renderer import MAJOR, MEDIUM, MINOR, STREET, TRACK, MapRenderer, mercator
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.destination import may_type
from openpilot.selfdrive.ui.whiskers.map_view import (BACKGROUND, PIN_SIZE, ROAD_COLORS, ROUTE_CASING, ROUTE_COLOR, disc_triangles, pack,
                                                      stroke_triangles)
from openpilot.selfdrive.ui.whiskers.nav_text import display_text, format_arrival, format_distance, format_duration
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.label import gui_label
from openpilot.whiskers import theme

MAP_WIDTH = 1180
MARGIN = 50
MAP_MARGIN = 120
MAX_TILES = 40
OTHER_WAY = (96, 112, 134)
RED, AMBER = (229, 72, 77), (245, 166, 35)
STROKES = {MAJOR: 7.0, MEDIUM: 5.0, STREET: 3.0, MINOR: 1.5, TRACK: 1.5}
MAX_LINES = 4  # problems listed


class Overview:
  """All the ways in one north-up picture, over the roads of the offline map when there is one."""

  def __init__(self, lines: list[np.ndarray], width: int, height: int):
    self.lines = [mercator(line) for line in lines]
    self.width, self.height = width, height
    points = np.concatenate(self.lines)
    low, high = points.min(axis=0), points.max(axis=0)
    extent = np.maximum(high - low, 1e-7)
    self.scale = float(min((width - 2 * MAP_MARGIN) / extent[0], (height - 2 * MAP_MARGIN) / extent[1], 4e7))  # pixels per unit
    self.center = (low + high) / 2
    self.roads: list[tuple] = []
    self.version = 0

  def pixels(self, points: np.ndarray) -> np.ndarray:
    return (points - self.center) * self.scale + (self.width / 2, self.height / 2)

  def load_roads(self, open_archive: Callable | None = None) -> None:
    """On a thread. Without a map file the ways are drawn on a plain background."""
    try:
      if open_archive is None:
        from openpilot.selfdrive.navigation.tile_sources import open_tiles
        open_archive = open_tiles
      archive, _ = open_archive()
      try:
        renderer = MapRenderer(archive)
        view = np.array([self.width, self.height]) / self.scale
        # the zoom at which about four tiles go across the picture
        zoom = int(min(max(math.floor(math.log2(4 / float(view.max()))), archive.min_zoom), archive.max_zoom, 15))
        renderer.zoom = zoom
        low = np.floor((self.center - view / 2) * (1 << zoom)).astype(int)
        high = np.floor((self.center + view / 2) * (1 << zoom)).astype(int)
        tiles = [(x, y) for x in range(low[0], high[0] + 1) for y in range(max(low[1], 0), min(high[1], (1 << zoom) - 1) + 1)]
        for x, y in tiles[:MAX_TILES]:
          if (roads := renderer._load_roads(x % (1 << zoom), y)) is not None:
            self.roads.append(roads)
            self.version += 1
      finally:
        archive.close()
    except Exception:
      cloudlog.exception("trip preview: no roads")

  def draw(self, buffer: np.ndarray, chosen: int) -> None:
    buffer[:] = (*BACKGROUND, 255)
    rl.cpu.target(buffer, self.width, self.height, self.width * 4)

    def triangles(points: np.ndarray, color: tuple[int, int, int]) -> None:
      rl.cpu.triangles(points, np.full(len(points), pack(color), dtype=np.uint32), rl.cpu.TRIANGLE_LIST)

    def line(points: np.ndarray, color: tuple[int, int, int], width: float) -> None:
      xy = self.pixels(points)
      triangles(stroke_triangles(xy[:-1], xy[1:], width), color)
      triangles(disc_triangles(xy, width / 2, 8), color)

    try:
      for starts, ends, styles, *_ in list(self.roads):
        a, b = self.pixels(starts), self.pixels(ends)
        for style in (TRACK, MINOR, STREET, MEDIUM, MAJOR):
          if (mask := styles == style).any():
            triangles(stroke_triangles(a[mask], b[mask], STROKES[style], STROKES[style] * 0.3), ROAD_COLORS[style])
      for i, way in enumerate(self.lines):
        if i != chosen and len(way) >= 2:
          line(way, OTHER_WAY, 10)
      if len(self.lines[chosen]) >= 2:
        line(self.lines[chosen], ROUTE_CASING, 22)
        line(self.lines[chosen], ROUTE_COLOR, 14)
    finally:
      rl.cpu.target_raylib()


class PreviewDialog(Widget):
  def __init__(self, params: Params | None = None, preview_fn=trip_preview.preview, open_archive: Callable | None = None):
    super().__init__()
    self._params = params or Params()
    self._preview = preview_fn
    self._open_archive = open_archive
    self.message = tr("Looking up the way...")
    self.result: trip_preview.Preview | None = None
    self.overview: Overview | None = None
    self.chosen = 0
    self._buffer: np.ndarray | None = None
    self._drawn: tuple | None = None
    self._close = self._child(Button(lambda: tr("Close"), click_callback=gui_app.pop_widget))
    self._use = self._child(Button(lambda: tr("Use This Way"), click_callback=self.use, button_style=ButtonStyle.PRIMARY))
    self._ways: list[Button] = []
    self.thread = threading.Thread(target=self._run, daemon=True)
    self.thread.start()

  def _run(self) -> None:
    try:
      position = None
      if ui_state.started:
        for service in ('gpsLocationExternal', 'gpsLocation'):
          if ui_state.sm.seen.get(service) and ui_state.sm[service].hasFix:
            position = (ui_state.sm[service].latitude, ui_state.sm[service].longitude)
      result = self._preview(self._params, position)
      self.overview = Overview([option.line for option in result.options], MAP_WIDTH, gui_app.height)
      threading.Thread(target=self.overview.load_roads, args=(self._open_archive,), daemon=True).start()
      self.result, self.message = result, ""
    except trip_preview.PreviewError as e:
      self.message = str(e)
    except Exception as e:
      cloudlog.error(f"trip preview failed ({type(e).__name__})")
      self.message = tr("The preview failed.")

  def select(self, index: int) -> None:
    self.chosen = index

  def use(self) -> None:
    if self.result is not None:
      trip_preview.choose(self._params, self.result.options[self.chosen].via)
      ui_state.update_params()
    gui_app.pop_widget()

  def _update_state(self) -> None:
    if ui_state.started and not may_type():  # the car moved off: back to the road
      gui_app.pop_widget()

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, theme.PANEL)
    x, width = rect.x + MAP_WIDTH + MARGIN, rect.width - MAP_WIDTH - 2 * MARGIN
    if self.result is None or self.overview is None:
      font = gui_app.font(FontWeight.NORMAL)
      for i, text in enumerate(wrap_text(font, display_text(self.message), 56, int(rect.width - 2 * MARGIN - 100))):
        gui_label(rl.Rectangle(rect.x + 100, rect.y + 300 + i * 75, rect.width - 200, 75), text, 56, theme.SOFT)
      self._close.render(rl.Rectangle(rect.x + 100, rect.y + rect.height - 220, 420, 150))
      return
    self._draw_map(rl.Rectangle(rect.x, rect.y, MAP_WIDTH, rect.height))
    self._draw_facts(x, rect.y, width, rect.height)

  def _draw_map(self, rect: rl.Rectangle):
    overview, option = self.overview, self.result.options[self.chosen]
    w, h = overview.width, overview.height
    key = (self.chosen, overview.version)
    if self._buffer is None or key != self._drawn:
      self._buffer = self._buffer if self._buffer is not None else np.empty((h, w, 4), dtype=np.uint8)
      overview.draw(self._buffer, self.chosen)
      self._drawn = key
    rl.cpu.target_raylib()
    rl.cpu.blit(self._buffer, w, h, w * 4, False, rl.Rectangle(0, 0, w, h), rl.Rectangle(rect.x, rect.y, w, h), rl.Vector2(0, 0), 0.0, rl.WHITE, False)

    def at(position) -> rl.Vector2:
      px, py = overview.pixels(mercator(np.array([position])))[0]
      return rl.Vector2(rect.x + float(px), rect.y + float(py))

    start = at(option.line[0])
    rl.draw_circle_v(start, 22, rl.Color(11, 16, 32, 255))
    rl.draw_circle_v(start, 15, rl.WHITE)
    for item in option.road:
      if item.position is not None:
        rl.draw_circle_v(at(item.position), 24, rl.Color(11, 16, 32, 255))
        rl.draw_circle_v(at(item.position), 17, rl.Color(*(RED if item.severe else AMBER), 255))
    for _, spot in option.tight_turns:
      rl.draw_circle_v(at(spot), 24, rl.Color(11, 16, 32, 255))
      rl.draw_circle_v(at(spot), 17, rl.Color(*RED, 255))
    end = at(option.line[-1])
    pin = gui_app.texture(theme.PIN, *PIN_SIZE)
    rl.draw_texture_v(pin, rl.Vector2(end.x - pin.width / 2, end.y - pin.height), rl.WHITE)

  def problem_lines(self, option: trip_preview.Option) -> list[tuple[bool, str]]:
    """(severe, text) of what is in the way, the severe first."""
    metric = ui_state.is_metric
    lines = []
    if option.tight_turns:
      count = len(option.tight_turns)
      first = format_distance(option.tight_turns[0][0], metric)
      lines.append((True, tr("Tight turn in {}: you steer").format(first) if count == 1
                    else tr("{} tight turns you steer, the first in {}").format(count, first)))
    for item in option.road:
      text = f"{item.title} on {item.road}" if item.road else item.title
      if item.along is not None and item.along >= 100:
        text = tr("{}, in {}").format(text, format_distance(item.along, metric))
      lines.append((item.severe, text))
    return sorted(lines, key=lambda line: not line[0])

  def _draw_facts(self, x: float, y: float, width: float, height: float):
    result, metric = self.result, ui_state.is_metric
    option = result.options[self.chosen]
    bold = gui_app.font(FontWeight.BOLD)
    name = wrap_text(bold, display_text(result.name), 60, int(width))
    gui_label(rl.Rectangle(x, y + 30, width, 80), name[0] + ("..." if len(name) > 1 else ""), 60, rl.WHITE, FontWeight.BOLD)
    top = y + 130
    if len(result.options) > 1:
      if not self._ways:
        self._ways = [self._child(Button(lambda i=i: f"{tr(result.options[i].label)}  •  {format_duration(result.options[i].duration)}",
                                         click_callback=lambda i=i: self.select(i), font_size=46, border_radius=20))
                      for i in range(len(result.options))]
      for i, button in enumerate(self._ways):
        button.set_button_style(ButtonStyle.PRIMARY if i == self.chosen else ButtonStyle.NORMAL)
        button.render(rl.Rectangle(x, top, width, 100))
        top += 116
    headline = f"{format_duration(option.duration)}  •  {format_distance(option.distance, metric)}"
    gui_label(rl.Rectangle(x, top + 6, width, 72), headline, 60, rl.WHITE, FontWeight.BOLD)
    extra = [tr("Tolls")] * option.toll + [tr("Ferry")] * option.ferry
    arrival = tr("Arrive {}").format(format_arrival(option.duration, metric))
    gui_label(rl.Rectangle(x, top + 82, width, 56), "  •  ".join([arrival, *extra]), 46, theme.SOFT)
    top += 140
    normal = gui_app.font(FontWeight.NORMAL)
    if option.summary:
      via = wrap_text(normal, display_text(tr("Via {}").format(option.summary)), 40, int(width))
      gui_label(rl.Rectangle(x, top, width, 50), via[0] + ("..." if len(via) > 1 else ""), 40, theme.SOFT)
      top += 56
    top += 14
    buttons_top = y + height - 190
    note_top = buttons_top - 110
    problems = self.problem_lines(option)
    drawn = 0
    for severe, text in problems[:MAX_LINES]:
      lines = wrap_text(normal, display_text(text), 42, int(width - 46))[:2]
      if top + len(lines) * 48 > note_top - 50:
        break
      rl.draw_circle_v(rl.Vector2(x + 14, top + 26), 13, rl.Color(*(RED if severe else AMBER), 255))
      for line in lines:
        gui_label(rl.Rectangle(x + 46, top, width - 46, 52), line, 42, rl.WHITE)
        top += 48
      top += 12
      drawn += 1
    if len(problems) > drawn:
      gui_label(rl.Rectangle(x + 46, top, width - 46, 46), tr("and {} more").format(len(problems) - drawn), 38, theme.SOFT)
    for i, text in enumerate(wrap_text(normal, self.note(), 36, int(width))[:2]):
      gui_label(rl.Rectangle(x, note_top + i * 44, width, 44), text, 36, theme.SOFT)
    buttons = [self._close] + ([self._use] if len(result.options) > 1 else [])
    share = (width - 30 * (len(buttons) - 1)) / len(buttons)
    for i, button in enumerate(buttons):
      button.render(rl.Rectangle(x + i * (share + 30), buttons_top, share, 140))

  def note(self) -> str:
    result = self.result
    option = result.options[self.chosen]
    parts = []
    if result.conditions == "off":
      parts.append(tr("Roadwork and weather are off."))
    elif result.conditions == "unavailable":
      parts.append(tr("Couldn't look up all roadwork and weather."))
    elif not option.problems:
      parts.append(tr("No tight turns, severe weather or roadwork found."))
    if result.forecast:
      degrees, words = result.forecast
      shown = (degrees - 32) / 1.8 if ui_state.is_metric else degrees
      parts.append(display_text(tr("There then: {}°, {}.").format(round(shown), words)))
    if not parts and not option.problems:
      parts.append(tr("No tight turns found."))
    return " ".join(parts)
