"""Turn-by-turn navigation next to the camera view on the 3X (WhiskersPilot)."""
from __future__ import annotations

import math
import time

import numpy as np
import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.navigation import destinations
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE, RouteTracker, nearest_segment, local_meters
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers import large_text
from openpilot.selfdrive.ui.whiskers.map_view import MapView, disc_triangles, pack, stroke_triangles
from openpilot.selfdrive.ui.whiskers.nav_text import (READY_FOR_ROUTE, TimeLeft, display_text, format_distance,
                                                      instruction_title, route_use_status, steers, traffic_note, turn_note)
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, TextAlignmentVertical, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import gui_label
from openpilot.whiskers import theme
from openpilot.whiskers.road_notices import panel_note

BANNER = rl.Color(8, 62, 86, 255)
BANNER_IDLE = rl.Color(22, 31, 56, 255)
FOOTER = rl.Color(9, 14, 30, 255)
WHITE = rl.Color(255, 255, 255, 255)
SOFT = rl.Color(198, 212, 226, 255)
GREEN = theme.GREEN
AMBER = theme.AMBER
LANE_OFF = rl.Color(110, 144, 164, 255)

MARGIN = 36
FOOTER_HEIGHT = 176
LARGE_FOOTER_HEIGHT = 196  # with larger text
NOTE_HEIGHT = 62
IDLE_LINE = 50  # the second line below "Off the route"
ICON_SIZE = 130
MAX_EXTRAPOLATION = 1.5  # seconds past the last fix the marker keeps moving
SNAP_DISTANCE = 30.0  # meters from the route within which the marker sits on it, as in the model's map
PLACE_EVERY = 1.0  # s
PLACE_SIZE, PLACE_LINE = 56, 86
MIN_BEARING_SPEED = 1.5  # m/s; the GPS heading is noise below this


def _arrow(points: list[tuple[float, float]]) -> tuple[np.ndarray, np.ndarray]:
  """A stroke path and its arrow head, in a unit box with y down."""
  path = np.array(points, dtype=np.float64)
  direction = path[-1] - path[-2]
  direction /= np.linalg.norm(direction)
  normal = np.array([-direction[1], direction[0]])
  tip = path[-1] + direction * 0.16
  head = np.array([tip, path[-1] - direction * 0.10 + normal * 0.22, path[-1] - direction * 0.10 - normal * 0.22])
  return path, head


# drawn for a right-hand maneuver; left ones are mirrored
SHAPES = {
  'straight': _arrow([(0.5, 0.95), (0.5, 0.2)]),
  'slight right': _arrow([(0.38, 0.95), (0.38, 0.6), (0.68, 0.26)]),
  'right': _arrow([(0.28, 0.95), (0.28, 0.45), (0.33, 0.36), (0.42, 0.32), (0.74, 0.32)]),
  'sharp right': _arrow([(0.3, 0.95), (0.3, 0.24), (0.36, 0.2), (0.68, 0.62)]),
  'uturn': _arrow([(0.72, 0.95), (0.72, 0.36), (0.66, 0.24), (0.5, 0.18), (0.34, 0.24), (0.28, 0.36), (0.28, 0.66)]),
}


def draw_maneuver(rect: rl.Rectangle, mtype: str, modifier: str, color: rl.Color) -> None:
  size, origin = min(rect.width, rect.height), np.array([rect.x, rect.y])
  packed = pack((color.r, color.g, color.b))

  def fill(points):
    points = np.ascontiguousarray(points, dtype=np.float32)
    rl.cpu.target_raylib()
    rl.cpu.triangles(points, np.full(len(points), packed, dtype=np.uint32), rl.cpu.TRIANGLE_LIST)

  if mtype == 'arrive':
    center = origin + np.array([0.5, 0.38]) * size
    fill(disc_triangles(center[None], size * 0.3, 28))
    fill(np.array([center + (-0.24 * size, 0.18 * size), center + (0.24 * size, 0.18 * size), center + (0, 0.58 * size)]))
    rl.draw_circle_v(rl.Vector2(*center), size * 0.12, BANNER)
    return
  key = modifier.replace('left', 'right') if modifier.replace('left', 'right') in SHAPES else 'straight'
  path, head = (part.copy() for part in SHAPES[key])
  if 'left' in modifier:
    path[:, 0], head[:, 0] = 1 - path[:, 0], 1 - head[:, 0]
  path, head = origin + path * size, origin + head * size
  stroke = size * 0.13
  fill(stroke_triangles(path[:-1], path[1:], stroke))
  fill(disc_triangles(path[:-1], stroke / 2, 16))
  fill(head)


class Pose:
  """The car's place on the map between GPS fixes: on the route when near it, as in the model's map."""

  def __init__(self):
    self.fix: tuple[float, float, float, float] | None = None  # longitude, latitude, bearing, speed
    self.fix_time = 0.0
    self.bearing: float | None = None
    self.tracker: RouteTracker | None = None

  def set_route(self, coordinates: np.ndarray) -> None:
    self.tracker = RouteTracker(coordinates) if len(coordinates) >= 2 else None

  def update_fix(self, longitude: float, latitude: float, bearing: float, speed: float, now: float) -> None:
    if speed < MIN_BEARING_SPEED and self.fix is not None:
      bearing = self.fix[2]
    self.fix, self.fix_time = (longitude, latitude, bearing, speed), now

  def at(self, now: float) -> tuple[float, float, float, float] | None:
    """(longitude, latitude, bearing, speed), or None before the first fix."""
    if self.fix is None:
      return None
    longitude, latitude, bearing, speed = self.fix
    travelled = speed * min(max(now - self.fix_time, 0.0), MAX_EXTRAPOLATION)
    longitude += travelled * math.sin(math.radians(bearing)) / (METERS_PER_DEGREE * math.cos(math.radians(latitude)))
    latitude += travelled * math.cos(math.radians(bearing)) / METERS_PER_DEGREE
    if self.tracker is not None:
      point = local_meters([longitude, latitude], self.tracker.route[0])
      if nearest_segment(self.tracker.path[:-1], self.tracker.path[1:], point)[2] < SNAP_DISTANCE:
        longitude, latitude, bearing = self.tracker.snap(longitude, latitude)
    if self.bearing is None:
      self.bearing = bearing
    self.bearing = (self.bearing + 0.25 * ((bearing - self.bearing + 180) % 360 - 180)) % 360
    return longitude, latitude, self.bearing, speed


def route_key(coordinates) -> tuple:
  """Tells a new route from the same one again, which navd sends every ten seconds. To read all points of a long one takes a frame's time."""
  count = len(coordinates)
  some = [coordinates[i] for i in range(0, count, max(1, count // 32))] + ([coordinates[count - 1]] if count else [])
  return count, *((c.longitude, c.latitude) for c in some)


def _label(rect: rl.Rectangle, text: str, normal: int, color: rl.Color, weight: FontWeight = FontWeight.NORMAL, **kwargs) -> None:
  """A label of the panel. With larger text it is larger where that fits, and never smaller than without."""
  size = large_text.size(normal)
  if size != normal:
    size = max(normal, large_text.fit(size, measure_text_cached(gui_app.font(weight), text, size).x, rect.width - 2))
  gui_label(rect, text, size, color, weight, **kwargs)


class NavigationPanel(Widget):
  def __init__(self, map_view: MapView | None = None):
    super().__init__()
    self.map_view = map_view or MapView()
    self.pose = Pose()
    self.clock = time.monotonic  # the drive preview's stands still while it is paused
    self._route = np.empty((0, 2))
    self._route_key: tuple = ()
    self._params = Params()
    self._place = ('', '')  # its name and details
    self._place_at: float | None = None
    self._time_left = TimeLeft()
    self._pin = gui_app.texture(theme.PIN, 164, 220)

  @property
  def routing(self) -> bool:
    sm = ui_state.sm
    return bool(sm.valid['navInstruction'] and sm.alive['navInstruction'])

  def _update_state(self):
    sm = ui_state.sm
    if sm.updated['navRoute'] and (key := route_key(sm['navRoute'].coordinates)) != self._route_key:
      self._route_key = key
      route = np.array([(c.longitude, c.latitude) for c in sm['navRoute'].coordinates], dtype=np.float64).reshape((-1, 2))
      if not np.array_equal(route, self._route):
        self._route = route
        self.pose.set_route(route)
        self.map_view.set_route(route)
    source = latest_gps_source(sm)
    if source is not None and sm.updated[source]:
      gps = sm[source]
      self.pose.update_fix(gps.longitude, gps.latitude, gps.bearingDeg, gps.speed, self.clock())

  def _render(self, rect: rl.Rectangle):
    banner_height, footer_height = self._banner_height(rect), LARGE_FOOTER_HEIGHT if large_text.on() else FOOTER_HEIGHT
    map_rect = rl.Rectangle(rect.x, rect.y + banner_height, rect.width, rect.height - banner_height - footer_height)
    self._draw_map(map_rect)
    self._draw_banner(rl.Rectangle(rect.x, rect.y, rect.width, banner_height))
    self._draw_footer(rl.Rectangle(rect.x, rect.y + rect.height - footer_height, rect.width, footer_height))

  def _banner_height(self, rect) -> int:
    big = large_text.on()
    if not self.routing:
      return (220 if big else 190) + (IDLE_LINE if len(self._idle_lines(rect.width - 2 * MARGIN)) > 1 else 0)
    return (310 if big else 250) + (84 if len(ui_state.sm['navInstruction'].lanes) else 0) + (NOTE_HEIGHT if self._note() else 0)

  @staticmethod
  def _turn_note() -> str:
    sm = ui_state.sm
    return turn_note(sm['whiskersNavState'], sm.alive['whiskersNavState'] and sm.valid['whiskersNavState'], sm['navInstruction'].maneuverDistance)

  def _note(self) -> str:
    """One line under the next maneuver: a turn to steer yourself goes before roadwork and weather, and those before traffic."""
    sm = ui_state.sm
    return self._turn_note() or panel_note(sm['whiskersRoadConditions'], sm.alive['whiskersRoadConditions'] and sm.valid['whiskersRoadConditions'],
                                           ui_state.is_metric) or traffic_note(sm['navInstruction'])

  def _draw_map(self, rect: rl.Rectangle):
    pose = self.pose.at(self.clock())
    if pose is None:
      rl.draw_rectangle_rec(rect, FOOTER)
      waiting = tr("Waiting for GPS")
      if not self.routing and self._idle_text()[0] == waiting:
        self._draw_place(rect)
      else:  # the banner says something else, such as the next turn
        _label(rect, waiting, 50, SOFT, alignment=TextAlignment.CENTER)
      return
    longitude, latitude, bearing, speed = pose
    self.map_view.draw(rect, longitude, latitude, bearing, speed)
    if not self.map_view.has_roads:
      message = tr("No map tiles") if self.map_view.loader.error else tr("Loading map")
      _label(rl.Rectangle(rect.x, rect.y + 20, rect.width, 60), message, 42, SOFT, alignment=TextAlignment.CENTER)

  def _draw_place(self, rect: rl.Rectangle):
    """Before the first fix there is no map to draw: where it will go. The banner says what it is waiting for."""
    now = self.clock()
    if self._place_at is None or now - self._place_at >= PLACE_EVERY:
      self._place_at, self._place = now, self._read_place()
    name, details = self._place
    if not name:
      return
    x, width = rect.x + MARGIN, rect.width - 2 * MARGIN
    font, size = gui_app.font(FontWeight.BOLD), large_text.size(PLACE_SIZE)
    if len(wrap_text(font, name, size, int(width))) > 2:
      size = PLACE_SIZE
    first, *rest = wrap_text(font, name, size, int(width))
    lines = [first, " ".join(rest)] if rest else [first]  # a street address needs two
    y = rect.y + (rect.height - self._pin.height - 24 - len(lines) * PLACE_LINE - 66) / 2
    rl.draw_texture_v(self._pin, rl.Vector2(rect.x + (rect.width - self._pin.width) / 2, y), rl.WHITE)
    y += self._pin.height + 24
    for line in lines:
      gui_label(rl.Rectangle(x, y, width, PLACE_LINE), line, size, WHITE, FontWeight.BOLD, alignment=TextAlignment.CENTER)
      y += PLACE_LINE
    _label(rl.Rectangle(x, y + 6, width, 60), details, 40, SOFT, alignment=TextAlignment.CENTER)

  def _read_place(self) -> tuple[str, str]:
    try:
      place = destinations.current(self._params)
      return display_text(destinations.label(place)), display_text(str(place.get('place_details') or '')) if place else ''
    except Exception:  # not one that this device wrote. The camera beside it matters more
      return '', ''

  def _draw_banner(self, rect: rl.Rectangle):
    ni = ui_state.sm['navInstruction']
    rl.draw_rectangle_rec(rect, BANNER if self.routing else BANNER_IDLE)
    big = large_text.on()
    if not self.routing:
      width, top = rect.width - 2 * MARGIN, rect.y + (128 if big else 106)
      _label(rl.Rectangle(rect.x + MARGIN, rect.y + 30, width, 80 if big else 70), self._idle_text()[0], 58, WHITE, FontWeight.BOLD)
      lines = self._idle_lines(width)
      for i, line in enumerate(lines):
        if len(lines) > 1:  # both in the same size
          gui_label(rl.Rectangle(rect.x + MARGIN, top + i * IDLE_LINE, width, IDLE_LINE), line, 40, SOFT)
        else:
          _label(rl.Rectangle(rect.x + MARGIN, top, width, 60 if big else 50), line, 40, SOFT)
      return
    draw_maneuver(rl.Rectangle(rect.x + MARGIN, rect.y + 42, ICON_SIZE, ICON_SIZE), ni.maneuverType, ni.maneuverModifier, WHITE)
    x = rect.x + MARGIN + ICON_SIZE + 30
    width = rect.x + rect.width - MARGIN - x
    _label(rl.Rectangle(x, rect.y + 26, width, 124 if big else 100), format_distance(ni.maneuverDistance, ui_state.is_metric), 92, WHITE, FontWeight.BOLD)
    font = gui_app.font(FontWeight.SEMI_BOLD)
    title = instruction_title(ni.maneuverType, ni.maneuverModifier, ni.maneuverPrimaryText)
    # the street's name in two lines, at the largest size up to the wanted one that needs no more
    size = large_text.size(50)
    while len(lines := wrap_text(font, title, size, int(width))) > 2 and size > 50:
      size -= 4
    if len(lines) > 2:
      lines = [lines[0], ' '.join(lines[1:])]
    top, line_height = (152, 70) if big else (126, 54)
    for i, line in enumerate(lines):
      gui_label(rl.Rectangle(x, rect.y + top + i * line_height, width, line_height), line, size, WHITE, FontWeight.SEMI_BOLD)
    if len(lines) == 1 and ni.maneuverSecondaryText:
      _label(rl.Rectangle(x, rect.y + (226 if big else 182), width, 62 if big else 48), display_text(ni.maneuverSecondaryText), 40, SOFT)
    if len(ni.lanes):
      self._draw_lanes(rl.Rectangle(x, rect.y + (304 if big else 246), width, 72), ni.lanes)
    if note := self._note():
      y = rect.y + rect.height - NOTE_HEIGHT - 10
      rl.draw_circle_v(rl.Vector2(x + 10, y + NOTE_HEIGHT / 2), 10, AMBER)
      _label(rl.Rectangle(x + 36, y, width - 36, NOTE_HEIGHT), display_text(note), 42, AMBER, FontWeight.SEMI_BOLD)

  def _idle_lines(self, width: float) -> list[str]:
    """What the banner says below its title, in one line or two. Only what is longer still is cut off."""
    detail, font = self._idle_text()[1], gui_app.font(FontWeight.NORMAL)
    lines = wrap_text(font, detail, 40, int(width) - 2) if detail else []
    first, dot, second = detail.partition('. ')
    if len(lines) == 2 and dot and max(measure_text_cached(font, part, 40).x for part in (first + '.', second)) <= width - 2:
      return [first + '.', second]  # a sentence each
    return lines if len(lines) < 3 else [lines[0], ' '.join(lines[1:])]

  def _idle_text(self) -> tuple[str, str]:
    status = ui_state.nav_status
    if not ui_state.nav_destination_set:
      return tr("No destination"), tr("Set one in Settings, Whiskers, or from your phone")
    if latest_gps_source(ui_state.sm) is None:
      return tr("Waiting for GPS"), tr("The route starts with the first fix")
    if status and status.get('state') == 'error':
      return tr("No route"), display_text('; '.join(status.get('errors') or []))
    if status and status.get('state') == 'lost':
      return tr("Off the route"), tr("No new one yet. The old one stays on the map")
    return tr("Finding a route"), ""

  def _draw_lanes(self, rect: rl.Rectangle, lanes):
    size = min(rect.height, rect.width / len(lanes) - 10)
    for i, lane in enumerate(lanes):
      directions = [str(d) for d in lane.directions]
      active = str(lane.activeDirection)
      shown = active if lane.active and active != 'none' else directions[0] if directions else 'straight'
      modifier = {'slightLeft': 'slight left', 'slightRight': 'slight right', 'none': 'straight'}.get(shown, shown)
      draw_maneuver(rl.Rectangle(rect.x + i * (size + 10), rect.y, size, size), 'turn', modifier, WHITE if lane.active else LANE_OFF)

  def _draw_footer(self, rect: rl.Rectangle):
    sm = ui_state.sm
    rl.draw_rectangle_rec(rect, FOOTER)
    inner = rect.width - 2 * MARGIN
    big = large_text.on()
    if self.routing:
      ni = sm['navInstruction']
      arrival = self._time_left.arrival(ni.timeRemaining, ui_state.is_metric)
      rest = f"{self._time_left.left(ni.timeRemaining)}  •  {format_distance(ni.distanceRemaining, ui_state.is_metric)}"
      font = gui_app.font(FontWeight.BOLD)
      size = large_text.size(66)
      if measure_text_cached(font, arrival, size).x + 34 + measure_text_cached(gui_app.font(FontWeight.NORMAL), rest, 48).x > inner - 2:
        size = 66  # a long way to go: all of it matters more than the larger time
      gui_label(rl.Rectangle(rect.x + MARGIN, rect.y + 14, inner, 94 if big else 76), arrival, size, WHITE, FontWeight.BOLD)
      x = measure_text_cached(font, arrival, size).x + 34
      wide = measure_text_cached(gui_app.font(FontWeight.NORMAL), rest, 48).x
      place = rl.Rectangle(rect.x + MARGIN + x, rect.y + (28 if big else 22), inner - x, 76 if big else 66)
      if wide > place.width - 2:  # "10:04 AM  13 h 05 min  •  780 mi": a little smaller rather than "780..."
        gui_label(place, rest, int(48 * (place.width - 2) / wide), SOFT)
      else:
        _label(place, rest, 48, SOFT)
    text, following = route_use_status(sm['whiskersModelState'], sm.alive['whiskersModelState'], steers(sm))
    if not self.routing:
      return
    y = rect.y + (124 if big else 98)
    color = GREEN if following else SOFT if text == READY_FOR_ROUTE else AMBER
    rl.draw_circle_v(rl.Vector2(rect.x + MARGIN + 10, y + 30), 10, color)
    _label(rl.Rectangle(rect.x + MARGIN + 36, y, inner - 36, 60), text, 38, color, FontWeight.MEDIUM,
           alignment_vertical=TextAlignmentVertical.MIDDLE)

  def close(self):
    self.map_view.close()
