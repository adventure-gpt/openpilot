"""Where mapsd (and the 3X map view) get Protomaps PMTiles from (WhiskersPilot).

NavTilesSource = auto | local | http | comma

* local: a PMTiles file on the device. NavTilesPath, else the newest *.pmtiles in the navigation media folder
         (/data/media/0/navigation on the device, ~/.comma/navigation on PC). Fully offline. Make one with
         `openpilot/tools/whiskers/maps.py extract` (a region of the Protomaps planet build).
* http:  NavTilesUrl, any HTTP(S) server that serves byte ranges (Caddy/nginx/S3/R2...). Cached on disk.
* comma: comma's hosted basemap through the comma API (needs a registered device and comma's servers).

auto tries local, then http (if a URL is set), then comma.
"""
from __future__ import annotations

import os
from pathlib import Path

from openpilot.common.hardware import PC
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.providers import device_registered, param_str


def media_dir() -> Path:
  return Path(Paths.comma_home()) / 'navigation' if PC else Path('/data/media/0/navigation')


class LocalTiles:
  """A PMTiles archive on disk, as a byte-range source."""

  def __init__(self, path: str | os.PathLike):
    self.path = Path(path)
    self.file = open(self.path, 'rb')
    self.size = os.fstat(self.file.fileno()).st_size

  def read(self, offset: int, length: int) -> bytes:
    self.file.seek(offset)
    data = self.file.read(length)
    if len(data) != length:
      raise OSError(f'Truncated read from {self.path}')
    return data

  def prefetch(self, ranges) -> None:
    pass  # everything is local

  def close(self) -> None:
    self.file.close()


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


def candidates(params: Params) -> list[tuple[str, object]]:
  """(description, factory) of the tile sources to try, in order."""
  choice = (param_str(params, "NavTilesSource") or "auto").lower()
  url = param_str(params, "NavTilesUrl")
  out: list[tuple[str, object]] = []
  if choice in ("auto", "local"):
    path = local_archive(params)
    if path is not None:
      out.append((f"local:{path}", lambda p=path: LocalTiles(p)))
  if choice in ("auto", "http") and url:
    def http(u=url):
      from openpilot.selfdrive.navigation.tiles import RemoteTiles
      return RemoteTiles(u)
    out.append((f"http:{url}", http))
  if choice == "comma" or (choice == "auto" and device_registered(params)):
    def comma():
      from openpilot.selfdrive.navigation.tiles import RemoteTiles
      return RemoteTiles()
    out.append(("comma", comma))
  return out


def open_tiles(params: Params | None = None) -> tuple[PMTiles, str]:
  """The first tile source that opens, as a PMTiles archive, and its description."""
  params = params if params is not None else Params()
  errors = []
  for name, factory in candidates(params):
    try:
      return PMTiles(factory()), name
    except Exception as e:
      errors.append(f"{name}: {type(e).__name__}: {e}"[:160])
  raise OSError("no map tile source available" + (f" ({'; '.join(errors)})" if errors else
                                                   " (no local .pmtiles, no NavTilesUrl, device not registered)"))
