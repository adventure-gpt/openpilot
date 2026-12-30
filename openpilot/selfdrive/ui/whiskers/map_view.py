"""Heading-up vector map for the 3X navigation panel (WhiskersPilot).

Draws the same Protomaps roads mapsd renders for the model, but for people: larger, colored, at a scale that follows
the speed. Tiles are read on a background thread; each redraw is a handful of numpy transforms and one rl.cpu call
per color, into a second buffer, and only when the pose changes or REDRAW_HZ allows. A whole redraw takes 17 ms on the 3X, too much
for one frame of the screen, so there it is spread over a few, as much in each as the rest of the screen leaves, and shown when it is complete.
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator

import numpy as np
import raylib_nb as rl

from openpilot.common.hardware import COMMA_HARDWARE
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.renderer import EARTH_CIRCUMFERENCE, MAJOR, MEDIUM, MINOR, STREET, TRACK, MapRenderer, mercator
from openpilot.selfdrive.navigation.tile_sources import TileOnItsWay, failed_tiles, standing_in
from openpilot.system.ui.lib.application import gui_app
from openpilot.whiskers import theme

REDRAW_HZ = 10
STEP_SECONDS = 0.005 if COMMA_HARDWARE else math.inf  # of a redraw in one frame of the screen, at most
LEAST_SECONDS = 0.001  # and at least, so that the map keeps up when the rest of the screen takes long
FRAME_SECONDS = 0.043  # own work in a frame. The next one comes 17 ms late after more than 45.3 ms: 24 % did, in recorded drives with a route
RETRY_SECONDS = 10
LOOK_SECONDS = 0.2  # whether a tile that is on its way has arrived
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
      open_archive = lambda: open_tiles(wait=False)  # noqa: E731 - the whole view is asked for at once, not one tile after the other
    self._open_archive = open_archive
    self._lock = threading.Condition()
    self._tiles: OrderedDict[tuple[int, int], tuple | None] = OrderedDict()
    self._wanted: list[tuple[int, int]] = []
    self._later: dict[tuple[int, int], float] = {}  # tiles that couldn't be fetched, are on their way, or are to be replaced, and when to look again
    self._stopped = False
    self._thread: threading.Thread | None = None
    self.zoom = 15
    self.version = 0  # counts the tiles that came, so that the map is drawn again also where the car stands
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
      now = time.monotonic()
      self._wanted = [tile for tile in tiles if (tile not in self._tiles or tile in self._later) and self._later.get(tile, 0.0) <= now]
      if self._wanted:
        self._lock.notify()
      return loaded

  def _look_again(self, tile: tuple[int, int], seconds: float) -> None:
    with self._lock:
      now = time.monotonic()
      self._later = {t: at for t, at in self._later.items() if at > now or t in self._tiles} | {tile: now + seconds}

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
        key = (renderer.zoom, *tile)
        if key in standing_in(renderer.archive) and tile in self._tiles and not renderer.archive.arrived(*key):
          self._look_again(tile, LOOK_SECONDS)  # without reading the one that stands in once more
          continue
        roads = renderer._load_roads(*tile)
        self.error = ''
        if roads is None and key in failed_tiles(renderer.archive):
          self._look_again(tile, RETRY_SECONDS)
          continue
        replaced = key in standing_in(renderer.archive)  # by Mapbox's, when it is there
      except TileOnItsWay:
        self._look_again(tile, LOOK_SECONDS)
        continue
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
        self.version += 1
        self._later.pop(tile, None)
        if replaced:
          self._later[tile] = time.monotonic() + LOOK_SECONDS
        while len(self._tiles) > CACHED_TILES:
          gone, _ = self._tiles.popitem(last=False)
          self._later.pop(gone, None)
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
    self._buffer: np.ndarray | None = None  # what is shown
    self._next: np.ndarray | None = None  # what is being drawn
    self._redraw: Iterator[None] | None = None
    self._drawn_at = -math.inf
    self._took = 0.0  # seconds of the redraw in the last frame
    self._drawn_key: tuple | None = None
    self._scale = METERS_PER_PIXEL[0]
    self._pin_at: tuple[float, float] | None = None  # the end of the route, in the shown map
    self._next_pin: tuple[float, float] | None = None

  @property
  def complete(self) -> bool:
    """Whether what is shown is the last thing that was asked for, and no redraw is under way."""
    return self._buffer is not None and self._redraw is None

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
    key = (round(longitude, 6), round(latitude, 6), round(bearing, 1), width, height, self.loader.version)
    due = now - self._drawn_at >= 1 / REDRAW_HZ
    fresh = self._buffer is None or self._buffer.shape[:2] != (height, width)
    if fresh:
      self._buffer, self._next = np.empty((height, width, 4), dtype=np.uint8), np.empty((height, width, 4), dtype=np.uint8)
    if fresh or (self._redraw is None and due and (key != self._drawn_key or not self.has_roads)):
      assert self._next is not None
      self._redraw = self._steps(self._next, longitude, latitude, bearing, speed)
      self._drawn_at, self._drawn_key = now, key
    seconds, self._took = self._share(), 0.0
    if self._redraw is not None:
      began = time.perf_counter()
      self._advance(math.inf if fresh else seconds)
      self._took = time.perf_counter() - began
    rl.cpu.target_raylib()
    rl.cpu.blit(self._buffer, width, height, width * 4, False, rl.Rectangle(0, 0, width, height),
                rl.Rectangle(rect.x, rect.y, width, height), rl.Vector2(0, 0), 0.0, rl.WHITE, False)
    if self._pin_at is not None:
      pin = gui_app.texture(theme.PIN, *PIN_SIZE)
      rl.draw_texture_v(pin, rl.Vector2(rect.x + self._pin_at[0] - pin.width / 2, rect.y + self._pin_at[1] - pin.height), rl.WHITE)

  def _share(self) -> float:
    """How long to go on with a redraw in this frame: what the rest of the screen leaves, going by the last frame."""
    if math.isinf(STEP_SECONDS):
      return STEP_SECONDS
    rest = gui_app.frame_work - self._took
    return min(STEP_SECONDS, max(LEAST_SECONDS, FRAME_SECONDS - rest))

  def _advance(self, seconds: float) -> None:
    """Goes on with the redraw for about that long. When it is complete, it is what is shown."""
    assert self._next is not None and self._redraw is not None
    height, width = self._next.shape[:2]
    rl.cpu.target(self._next, width, height, width * 4)
    try:
      before = time.perf_counter()
      until = before + seconds
      for _ in self._redraw:
        now = time.perf_counter()
        if now + (now - before) > until:  # another piece like this one doesn't fit
          return
        before = now
    except Exception:
      self._redraw = None
      raise
    finally:
      rl.cpu.target_raylib()
    self._redraw = None
    self._buffer, self._next, self._pin_at = self._next, self._buffer, self._next_pin

  def _steps(self, buffer: np.ndarray, longitude: float, latitude: float, bearing: float, speed: float) -> Iterator[None]:
    """Draws the map into the current target, a piece at a time."""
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

    self._next_pin = None
    buffer[:] = (*BACKGROUND, 255)
    reach = math.hypot(width / 2, height * EGO_FRACTION) / pixels_per_unit
    tiles = self.loader.get(self.visible_tiles(x, y, reach))
    self.has_roads = bool(tiles)
    if tiles:
      starts, ends, styles, levels = (np.concatenate(column) for column in list(zip(*tiles, strict=True))[:4])
      starts, ends = to_pixels(starts), to_pixels(ends)
      keep = on_screen(starts, ends, 40)
      starts, ends, styles, levels = starts[keep], ends[keep], styles[keep], levels[keep]
      yield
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
            yield
    if len(self.route) >= 2:
      route = to_pixels(self.route)
      if on_screen(route[-1:], route[-1:], PIN_SIZE[1])[0]:
        self._next_pin = (float(route[-1, 0]), float(route[-1, 1]))
      keep = on_screen(route[:-1], route[1:], 40)
      a, b = route[:-1][keep], route[1:][keep]
      if len(a):
        stroke = max(ROUTE_METERS / self._scale, 12)
        for extra, color in ((8, ROUTE_CASING), (0, ROUTE_COLOR)):
          self._triangles(stroke_triangles(a, b, stroke + extra), color)
          self._triangles(disc_triangles(np.vstack((a, b[-1:])), (stroke + extra) / 2), color)
          yield
    for size, color in ((1.25, (0, 0, 0)), (1.0, (255, 255, 255))):
      arrow = np.array([(0, -30), (22, 24), (0, 12), (0, -30), (0, 12), (-22, 24)]) * size + ego
      self._triangles(np.ascontiguousarray(arrow, dtype=np.float32), color)

  @staticmethod
  def _triangles(points: np.ndarray, color: tuple[int, int, int]) -> None:
    rl.cpu.triangles(points, np.full(len(points), pack(color), dtype=np.uint32), rl.cpu.TRIANGLE_LIST)

  def close(self) -> None:
    self.loader.close()
