"""Mapbox Streets v8 vector tiles, with the interface of a PMTiles archive (WhiskersPilot).

For the places that the offline map doesn't cover, or without one. vector_tile.py reads their roads into the same classes as Protomaps', so the
picture for the route model and the panel are drawn alike. A tile is used for half a day, as Mapbox's own headers say, after that it is asked for
again, and an older one only serves while there is no connection. After 30 days it is deleted.

With wait=False nothing here waits for the network, for mapsd, which draws 20 times a second: a tile that isn't here yet raises TileOnItsWay.
"""
from __future__ import annotations

import gzip
import re
import time
import zlib
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import requests

from openpilot.common.hardware import PC
from openpilot.common.hardware.hw import Paths
from openpilot.common.utils import atomic_write
from openpilot.selfdrive.navigation.providers import TIMEOUT, USER_AGENT, why

URL = "https://api.mapbox.com/v4/mapbox.mapbox-streets-v8"
FRESH = 12 * 3600.0             # seconds
KEEP = 30 * 86400.0             # seconds
CACHE_LIMIT = 64 * 1024 * 1024  # bytes
MAX_PREFETCH = 1500             # tiles of one route, about 500 km of it. The rest is fetched on the way
WORKERS = 6
GIVE_UP = 5                     # failures in a row, of fetching ahead


Tile = tuple[int, int, int]


class TileOnItsWay(OSError):
  """Nothing is wrong: try again in a moment."""


class MapboxTiles:
  min_zoom, max_zoom = 0, 16

  def __init__(self, token: str, wait: bool = True, clock=time.time):  # noqa: TID251 - compared with the dates of files
    self.token, self.wait, self.clock = token, wait, clock
    self.pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="mapbox tiles")
    self.fetching: dict[Tile, Future] = {}
    self.failures = 0
    self.cache = Path(Paths.comma_home() if PC else '/data') / 'navigation' / 'tiles-mapbox'
    self.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    self.session = requests.Session()
    self._trim()

  def _path(self, tile: Tile) -> Path:
    return self.cache / "{}-{}-{}".format(*tile)

  def _cached(self, tile: Tile, older: bool = False) -> bytes | None:
    path = self._path(tile)
    try:
      if older or 0 <= self.clock() - path.stat().st_mtime < FRESH:
        return gzip.decompress(path.read_bytes())
    except (OSError, EOFError, zlib.error):
      pass
    return None

  def _fetch(self, tile: Tile) -> bytes:
    """The tile, empty where Mapbox has nothing. Raises OSError, never with the token in its text."""
    try:
      response = self.session.get("{}/{}/{}/{}.mvt".format(URL, *tile), params={'access_token': self.token}, timeout=TIMEOUT,
                                  headers={'User-Agent': USER_AGENT})
    except requests.RequestException as e:
      raise OSError(f"{why(e)} from Mapbox for a map tile") from None
    if response.status_code == 404:
      return b''
    if response.status_code != 200:
      raise OSError(f"HTTP {response.status_code} from Mapbox for a map tile")
    data = response.content
    return gzip.decompress(data) if data[:2] == b'\x1f\x8b' else data

  def _load(self, tile: Tile) -> bytes:
    data = self._cached(tile)
    if data is not None:
      return data
    try:
      data = self._fetch(tile)
    except OSError:
      self.failures += 1
      data = self._cached(tile, older=True)
      if data is None:
        raise
      return data
    self.failures = 0
    with atomic_write(str(self._path(tile)), mode='wb', overwrite=True) as f:
      f.write(gzip.compress(data, 1))
    return data

  def _load_ahead(self, tile: Tile) -> bytes:
    if self.failures >= GIVE_UP:  # no connection, or no access: not a thousand times
      raise OSError("no answer from Mapbox for map tiles")
    return self._load(tile)

  def get(self, z: int, x: int, y: int) -> bytes | None:
    tile = (z, x, y)
    if tile not in self.fetching:
      data = self._cached(tile)
      if data is not None or self.wait:
        return (self._load(tile) if data is None else data) or None
      self.fetching[tile] = self.pool.submit(self._load, tile)
    if not self.wait and not self.fetching[tile].done():
      raise TileOnItsWay("a map tile is on its way from Mapbox")
    return self.fetching.pop(tile).result() or None

  def held(self, z: int, x: int, y: int) -> bytes | None:
    """The tile if it is here, however old it is, without asking for it. Empty where Mapbox has nothing."""
    return self._cached((z, x, y), older=True)

  def prefetch(self, tiles) -> None:
    """Starts to fetch what isn't here yet, in the order given."""
    wanted = [t for t in tiles if t not in self.fetching and self._cached(t) is None][:MAX_PREFETCH]
    self.fetching |= {t: self.pool.submit(self._load_ahead, t) for t in wanted}

  def arrived(self, z: int, x: int, y: int) -> bool:
    """Whether nothing is on its way for this tile any more."""
    return (z, x, y) not in self.fetching or self.fetching[z, x, y].done()

  def forget_failures(self) -> None:
    """So that the next question is a new one, and not the answer from when there was no connection."""
    self.fetching = {tile: f for tile, f in self.fetching.items() if not f.done() or f.exception() is None}

  def _trim(self) -> None:
    files = []
    for path in self.cache.iterdir():
      if not re.fullmatch(r'\d+-\d+-\d+', path.name):
        continue
      try:
        stat = path.stat()
      except OSError:  # mapsd and the screen share the cache
        continue
      if self.clock() - stat.st_mtime > KEEP:
        path.unlink(missing_ok=True)
      else:
        files.append((stat.st_mtime, stat.st_size, path))
    size = sum(f[1] for f in files)
    for _, one, path in sorted(files):
      if size <= CACHE_LIMIT:
        break
      path.unlink(missing_ok=True)
      size -= one

  def close(self) -> None:
    self.pool.shutdown(wait=False, cancel_futures=True)
    self.session.close()
