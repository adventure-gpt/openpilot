"""Where mapsd (and the 3X map view) get map tiles from (WhiskersPilot).

NavTilesSource = auto | local | http | mapbox

* local: a PMTiles file on the device. NavTilesPath, else the newest *.pmtiles in the navigation media folder
         (/data/media/0/navigation on the device, ~/.comma/navigation on PC). Fully offline. Make one with
         `openpilot/tools/whiskers/maps.py extract` (a region of the Protomaps planet build).
* http:  NavTilesUrl, any HTTP(S) server that serves byte ranges (Caddy/nginx/S3/R2...). Cached on disk.
* mapbox: Mapbox's own tiles, with the token that routes and search use. See mapbox_tiles.py. While there is no connection, the screen
         shows the file on the device.

auto takes local, or http if there is none and a URL is set, and Mapbox for the places that this map doesn't cover, if there is a token and the
WhiskersMapboxMap setting is on. So at home
nothing is downloaded, and past the edge of the offline map the picture goes on. Upstream's source, comma's hosted basemap, is not used: see
policy.comma_servers_allowed().
"""
from __future__ import annotations

import time
from pathlib import Path

from openpilot.common.hardware import PC
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.mapbox_tiles import MapboxTiles, TileOnItsWay
from openpilot.selfdrive.navigation.pmtiles import LocalTiles, PMTiles
from openpilot.selfdrive.navigation.providers import mapbox_token, param_str
from openpilot.whiskers import features


def media_dir() -> Path:
  return Path(Paths.comma_home()) / 'navigation' if PC else Path('/data/media/0/navigation')


class Beyond:
  """A map, and another one for the places that the first doesn't cover. The other one failing is never an error of the first."""

  def __init__(self, first, other):
    self.first, self.other = first, other
    self.min_zoom, self.max_zoom = first.min_zoom, first.max_zoom
    self.failed: set[tuple[int, int, int]] = set()  # tiles that are None because of an error, not because there is nothing

  def get(self, z: int, x: int, y: int) -> bytes | None:
    tile = self.first.get(z, x, y)
    if tile is not None:
      return tile
    try:
      tile = self.other.get(z, x, y)
    except TileOnItsWay:
      raise
    except OSError as e:
      if not self.failed:
        cloudlog.warning(f"beyond the first map: {e}")
      self.failed.add((z, x, y))
      return None
    self.failed.discard((z, x, y))
    return tile

  def prefetch(self, tiles) -> None:
    tiles = list(tiles)
    self.first.prefetch(tiles)
    if missing := [t for t in tiles if self.first.locate(*t) is None]:
      self.other.prefetch(missing)

  def close(self) -> None:
    self.first.close()
    self.other.close()


class WithoutConnection:
  """Mapbox's map, and the one on the device for as long as Mapbox doesn't answer: in a valley without a signal the panel isn't empty.

  Where Mapbox is asked without waiting, the device's map also stands in while an answer takes long. Those tiles are in standing_in until Mapbox's
  is there. With 3 s for each answer the view was only full after 30 s, and with 9 s the road was missing for a third of the time."""

  RETRY = 30.0  # seconds. Each question to a server that can't be reached takes seconds, and a view has up to 30 tiles
  PATIENCE = 1.0  # seconds. With a good signal the answer is here before, and nothing is drawn twice

  def __init__(self, first: MapboxTiles, other: PMTiles, clock=time.monotonic):
    self.first, self.other, self.clock = first, other, clock
    self.min_zoom, self.max_zoom = first.min_zoom, first.max_zoom
    self.again = 0.0
    self.asked: dict[tuple[int, int, int], float] = {}  # when, of the tiles that are on their way
    self.standing_in: set[tuple[int, int, int]] = set()

  def get(self, z: int, x: int, y: int) -> bytes | None:
    try:
      tile = self._get(z, x, y)
    except TileOnItsWay:
      if self.clock() - self.asked.setdefault((z, x, y), self.clock()) < self.PATIENCE:
        raise
      self.standing_in.add((z, x, y))
      held = self.first.held(z, x, y)
      return (held or None) if held is not None else self.other.get(z, x, y)
    self.asked.pop((z, x, y), None)
    self.standing_in.discard((z, x, y))
    return tile

  def arrived(self, z: int, x: int, y: int) -> bool:
    return self.first.arrived(z, x, y)

  def _get(self, z: int, x: int, y: int) -> bytes | None:
    if self.clock() < self.again:
      held = self.first.held(z, x, y)
      return (held or None) if held is not None else self.other.get(z, x, y)
    if self.again:
      self.again = 0.0
      self.first.forget_failures()
    try:
      return self.first.get(z, x, y)
    except TileOnItsWay:
      raise
    except OSError as e:
      cloudlog.warning(f"the map on the device stands in: {e}")
      self.again = self.clock() + self.RETRY
      self.first.forget_failures()
      tile = self.other.get(z, x, y)
      if tile is None:  # not here either
        raise
      return tile

  def prefetch(self, tiles) -> None:
    self.first.prefetch(tiles)

  def close(self) -> None:
    self.first.close()
    self.other.close()


def failed_tiles(archive) -> set[tuple[int, int, int]]:
  return getattr(archive, "failed", set())


def standing_in(archive) -> set[tuple[int, int, int]]:
  """The tiles that are from the map on the device, and only until Mapbox's is there."""
  return getattr(archive, "standing_in", set())


def local_archive(params: Params) -> Path | None:
  configured = param_str(params, "NavTilesPath")
  if configured:
    path = Path(configured)
    return path if path.is_file() else None
  folder = media_dir()
  try:
    archives = sorted(folder.glob('*.pmtiles'), key=lambda p: p.stat().st_mtime, reverse=True)
  except OSError:
    return None
  return archives[0] if archives else None


def may_ask_mapbox(params: Params) -> bool:
  """Not when the route provider was chosen so that Mapbox isn't told about the trip: the tiles would say where it goes."""
  return features.on(params, "WhiskersMapboxMap") and param_str(params, "NavRoutingProvider").lower() in ("", "auto", "mapbox")


def candidates(params: Params, wait: bool = True, osm_only: bool = False, driving: bool = False) -> list[tuple[str, object]]:
  """(description, factory) of the tile sources to try, in order. With osm_only never Mapbox's. driving: for the driving model, which gets the map
  on the device first, whatever the screen shows. That is the map it has always driven with, and it needs no signal."""
  choice = param_str(params, "NavTilesSource").lower()
  if (osm_only or driving) and choice == "mapbox":
    choice = "auto"  # that is what the driver wants to look at. What the car needs to know about the road still comes from the map on the device
  url = param_str(params, "NavTilesUrl")
  out: list[tuple[str, object]] = []
  if choice not in ("http", "mapbox"):
    path = local_archive(params)
    if path is not None:
      out.append((f"local:{path}", lambda p=path: PMTiles(LocalTiles(p))))
  if choice not in ("local", "mapbox") and url:
    def http(u=url):
      from openpilot.selfdrive.navigation.tiles import RemoteTiles
      return PMTiles(RemoteTiles(u))
    out.append((f"http:{url}", http))
  if not osm_only and (choice == "mapbox" or (choice in ("", "auto") and may_ask_mapbox(params))) and (token := mapbox_token(params)):
    out.append(("mapbox", lambda t=token: MapboxTiles(t, wait)))
  return out


def open_tiles(params: Params | None = None, osm_only: bool = False, wait: bool = True, driving: bool = False) -> tuple:
  """The first tile source that opens, and its description. With osm_only never Mapbox's, not even beyond the edge of the first. Without wait,
  a tile that Mapbox has yet to send raises TileOnItsWay."""
  params = params if params is not None else Params()
  errors = []
  sources = candidates(params, wait, osm_only, driving)
  for name, factory in sources:
    try:
      archive = factory()
    except Exception as e:
      errors.append(f"{name}: {type(e).__name__}: {e}"[:160])
      continue
    if name != "mapbox" and sources[-1][0] == "mapbox":
      try:
        return Beyond(archive, sources[-1][1]()), f"{name} + mapbox"
      except Exception as e:
        cloudlog.error(f"no Mapbox tiles beyond the first map ({type(e).__name__})")
    if name == "mapbox" and not driving and (path := local_archive(params)) is not None:
      try:
        return WithoutConnection(archive, PMTiles(LocalTiles(path))), f"{name} + local:{path}"
      except Exception as e:
        cloudlog.error(f"the map on the device can't stand in for Mapbox ({type(e).__name__})")
    return archive, name
  raise OSError("no map tile source available" + (f" ({'; '.join(errors)})" if errors else
                                                   " (no .pmtiles file, no NavTilesUrl, no Mapbox token)"))
