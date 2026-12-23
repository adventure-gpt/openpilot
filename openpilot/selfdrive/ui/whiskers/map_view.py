"""Heading-up vector map for the 3X navigation panel (WhiskersPilot).

Draws the same Protomaps roads mapsd renders for the model, but for people: larger, colored, at a scale that follows
the speed. Tiles are read on a background thread; each redraw is a handful of numpy transforms and one rl.cpu call
per color, into a buffer that is only redrawn when the pose changes or REDRAW_HZ allows.
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict

import numpy as np
import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.renderer import EARTH_CIRCUMFERENCE, MAJOR, MEDIUM, MINOR, STREET, TRACK, MapRenderer, mercator
from openpilot.system.ui.lib.application import gui_app
from openpilot.whiskers import theme

REDRAW_HZ = 10
RETRY_SECONDS = 10
CACHED_TILES = 48
MAX_VIEW_TILES = 30
EGO_FRACTION = 0.72  # how far down the view the car sits
METERS_PER_PIXEL = (0.45, 1.6)  # city, highway
SPEED_RANGE = (8.0, 33.0)  # m/s over which the scale changes

BACKGROUND = (11, 16, 32)
CASING = (11, 16, 32)
ROAD_COLORS = {MAJOR: (118, 130, 145), MEDIUM: (88, 98, 111), STREET: (62, 70, 81), MINOR: (45, 52, 61), TRACK: (45, 52, 61)}
ROAD_METERS = {MAJOR: 15.0, MEDIUM: 11.0, STREET: 8.0, MINOR: 4.5, TRACK: 3.5}
ROUTE_COLOR = (34, 211, 238)
PIN_SIZE = (100, 134)
ROUTE_CASING = (6, 66, 84)
ROUTE_METERS = 9.0


def pack(color: tuple[int, int, int]) -> int:
  return color[0] | color[1] << 8 | color[2] << 16 | 0xff000000


def stroke_triangles(starts: np.ndarray, ends: np.ndarray, width: float, extend: float = 0.0) -> np.ndarray:
  """A triangle list of one quad per segment, each end lengthened by `extend` to close the gaps at bends."""
  delta = ends - starts
  length = np.maximum(np.hypot(delta[:, 0], delta[:, 1]), 1e-6)[:, None]
  along = delta / length
  normal = np.column_stack((-along[:, 1], along[:, 0])) * (width / 2)
  a, b = starts - along * extend, ends + along * extend
  corners = np.stack((a + normal, a - normal, b + normal, b + normal, a - normal, b - normal), axis=1)
  return np.ascontiguousarray(corners.reshape(-1, 2), dtype=np.float32)


def disc_triangles(centers: np.ndarray, radius: float, sides: int = 10) -> np.ndarray:
  angles = np.linspace(0, 2 * np.pi, sides + 1)
  rim = np.column_stack((np.cos(angles), np.sin(angles))) * radius
  corners = np.zeros((len(centers), sides, 3, 2))
  corners[:, :, 0] = centers[:, None]
  corners[:, :, 1] = centers[:, None] + rim[:-1]
  corners[:, :, 2] = centers[:, None] + rim[1:]
  return np.ascontiguousarray(corners.reshape(-1, 2), dtype=np.float32)


class TileLoader:
  """Reads road tiles on a thread, so neither disk nor network ever blocks a UI frame."""

  def __init__(self, open_archive=None):
    if open_archive is None:
      from openpilot.selfdrive.navigation.tile_sources import open_tiles
      open_archive = open_tiles
    self._open_archive = open_archive
    self._lock = threading.Condition()
    self._tiles: OrderedDict[tuple[int, int], tuple | None] = OrderedDict()
    self._wanted: list[tuple[int, int]] = []
    self._stopped = False
    self._thread: threading.Thread | None = None
    self.zoom = 15
    self.source = ''
    self.error = ''

  def get(self, tiles: list[tuple[int, int]]) -> list[tuple]:
    """The requested tiles that are loaded; the rest are queued, nearest first."""
    with self._lock:
      if self._thread is None and not self._stopped:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
      loaded = []
      for tile in tiles:
        if tile in self._tiles:
          self._tiles.move_to_end(tile)
          if self._tiles[tile] is not None:
            loaded.append(self._tiles[tile])
      self._wanted = [tile for tile in tiles if tile not in self._tiles]
      if self._wanted:
        self._lock.notify()
      return loaded

  def _run(self) -> None:
    renderer = None
    while True:
      with self._lock:
        while not self._wanted and not self._stopped:
          self._lock.wait()
        if self._stopped:
          break
        tile = self._wanted.pop(0)
      try:
        if renderer is None:
          archive, self.source = self._open_archive()
          renderer = MapRenderer(archive)
          self.zoom = renderer.zoom
        roads = renderer._load_roads(*tile)
        self.error = ''
      except Exception as e:
        cloudlog.exception("map view: failed to load a tile")
        self.error = str(e)[:120]
        if renderer is not None:
          renderer.archive.close()
        renderer = None
        with self._lock:  # back off, but stop promptly
          self._lock.wait_for(lambda: self._stopped, timeout=RETRY_SECONDS)
        continue
      with self._lock:
        self._tiles[tile] = roads
        while len(self._tiles) > CACHED_TILES:
          self._tiles.popitem(last=False)
    if renderer is not None:
      renderer.archive.close()

  def close(self) -> None:
    with self._lock:
      self._stopped = True
      self._lock.notify_all()


class MapView:
  def __init__(self, loader: TileLoader | None = None):
    self.loader = loader or TileLoader()
    self.route = np.empty((0, 2))  # Web Mercator
    self.has_roads = False
    self._buffer: np.ndarray | None = None
    self._drawn_at = -math.inf
    self._drawn_key: tuple | None = None
    self._scale = METERS_PER_PIXEL[0]
    self._pin_at: tuple[float, float] | None = None  # the end of the route, in the last drawn map

  def set_route(self, coordinates: np.ndarray) -> None:
    """(longitude, latitude) rows."""
    self.route = mercator(coordinates) if len(coordinates) else np.empty((0, 2))
    self._drawn_key = None

  def visible_tiles(self, x: float, y: float, reach: float) -> list[tuple[int, int]]:
    """Tiles within reach (Web Mercator units) of a point, nearest first."""
    count = 1 << self.loader.zoom
    low = np.floor((np.array([x, y]) - reach) * count).astype(int)
    high = np.floor((np.array([x, y]) + reach) * count).astype(int)
    tiles = [(i, j) for j in range(max(low[1], 0), min(high[1], count - 1) + 1) for i in range(low[0], high[0] + 1)]
    tiles.sort(key=lambda t: (t[0] + 0.5 - x * count) ** 2 + (t[1] + 0.5 - y * count) ** 2)
    return [(i % count, j) for i, j in tiles[:MAX_VIEW_TILES]]

  def draw(self, rect: rl.Rectangle, longitude: float, latitude: float, bearing: float, speed: float, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    width, height = int(rect.width), int(rect.height)
    if width <= 0 or height <= 0:
      return
    key = (round(longitude, 6), round(latitude, 6), round(bearing, 1), width, height)
    due = now - self._drawn_at >= 1 / REDRAW_HZ
    if self._buffer is None or self._buffer.shape[:2] != (height, width) or (due and (key != self._drawn_key or not self.has_roads)):
      if self._buffer is None or self._buffer.shape[:2] != (height, width):
        self._buffer = np.empty((height, width, 4), dtype=np.uint8)
      self.rasterize(self._buffer, longitude, latitude, bearing, speed)
      self._drawn_at, self._drawn_key = now, key
    rl.cpu.target_raylib()
    rl.cpu.blit(self._buffer, width, height, width * 4, False, rl.Rectangle(0, 0, width, height),
                rl.Rectangle(rect.x, rect.y, width, height), rl.Vector2(0, 0), 0.0, rl.WHITE, False)
    if self._pin_at is not None:
      pin = gui_app.texture(theme.PIN, *PIN_SIZE)
      rl.draw_texture_v(pin, rl.Vector2(rect.x + self._pin_at[0] - pin.width / 2, rect.y + self._pin_at[1] - pin.height), rl.WHITE)

  def rasterize(self, buffer: np.ndarray, longitude: float, latitude: float, bearing: float, speed: float) -> None:
    height, width = buffer.shape[:2]
    wanted_scale = float(np.interp(speed, SPEED_RANGE, METERS_PER_PIXEL))
    self._scale += 0.15 * (wanted_scale - self._scale)
    pixels_per_unit = EARTH_CIRCUMFERENCE * math.cos(math.radians(latitude)) / self._scale
    x, y = mercator(np.array([[longitude, latitude]]))[0]
    c, s = math.cos(math.radians(bearing)), math.sin(math.radians(bearing))
    matrix = np.array([[c, -s], [s, c]]) * pixels_per_unit
    ego = np.array([width / 2, height * EGO_FRACTION])

    def to_pixels(points):
      delta = points - (x, y)
      delta[:, 0] = (delta[:, 0] + 0.5) % 1.0 - 0.5  # across the antimeridian
      return ego + delta @ matrix

    def on_screen(a, b, margin):
      low, high = np.minimum(a, b), np.maximum(a, b)
      return (high[:, 0] > -margin) & (low[:, 0] < width + margin) & (high[:, 1] > -margin) & (low[:, 1] < height + margin)

    self._pin_at = None
    buffer[:] = (*BACKGROUND, 255)
    rl.cpu.target(buffer, width, height, width * 4)
    try:
      reach = math.hypot(width / 2, height * EGO_FRACTION) / pixels_per_unit
      tiles = self.loader.get(self.visible_tiles(x, y, reach))
      self.has_roads = bool(tiles)
      if tiles:
        starts, ends, styles, levels = (np.concatenate(column) for column in list(zip(*tiles, strict=True))[:4])
        starts, ends = to_pixels(starts), to_pixels(ends)
        keep = on_screen(starts, ends, 40)
        starts, ends, styles, levels = starts[keep], ends[keep], styles[keep], levels[keep]
        for level in np.unique(levels):
          for casing in (True, False):  # every casing below every fill, so intersections stay open
            for style in (TRACK, MINOR, STREET, MEDIUM, MAJOR):
              chosen = (levels == level) & (styles == style)
              if not chosen.any():
                continue
              stroke = max(ROAD_METERS[style] / self._scale, 1.5)
              if casing:
                self._triangles(stroke_triangles(starts[chosen], ends[chosen], stroke + 4), CASING)
              else:
                self._triangles(stroke_triangles(starts[chosen], ends[chosen], stroke, stroke * 0.3), ROAD_COLORS[style])
      if len(self.route) >= 2:
        route = to_pixels(self.route)
        if on_screen(route[-1:], route[-1:], PIN_SIZE[1])[0]:
          self._pin_at = (float(route[-1, 0]), float(route[-1, 1]))
        keep = on_screen(route[:-1], route[1:], 40)
        a, b = route[:-1][keep], route[1:][keep]
        if len(a):
          stroke = max(ROUTE_METERS / self._scale, 12)
          for extra, color in ((8, ROUTE_CASING), (0, ROUTE_COLOR)):
            self._triangles(stroke_triangles(a, b, stroke + extra), color)
            self._triangles(disc_triangles(np.vstack((a, b[-1:])), (stroke + extra) / 2), color)
      for size, color in ((1.25, (0, 0, 0)), (1.0, (255, 255, 255))):
        arrow = np.array([(0, -30), (22, 24), (0, 12), (0, -30), (0, 12), (-22, 24)]) * size + ego
        self._triangles(np.ascontiguousarray(arrow, dtype=np.float32), color)
    finally:
      rl.cpu.target_raylib()

  @staticmethod
  def _triangles(points: np.ndarray, color: tuple[int, int, int]) -> None:
    rl.cpu.triangles(points, np.full(len(points), pack(color), dtype=np.uint32), rl.cpu.TRIANGLE_LIST)

  def close(self) -> None:
    self.loader.close()
