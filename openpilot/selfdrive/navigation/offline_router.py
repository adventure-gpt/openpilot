"""Routes without a connection: Valhalla on the device itself, with a map of the region (WhiskersPilot).

The router is not part of this repository. It is a folder beside the offline map, `valhalla`, made on a PC with
`openpilot/tools/whiskers/maps.py router` and copied over like a map:

  router.json     which Valhalla made it, and the area it covers
  tiles.tar       the road network of OpenStreetMap, as Valhalla reads it
  python/valhalla Valhalla's own Python package for this kind of processor

Every route is asked of a process of its own (valhalla_worker.py), which ends with the answer: a crash in Valhalla or a broken map can't take
navd with it, and its memory is free again while driving. Nothing leaves the device.
"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from openpilot.selfdrive.navigation.providers import RouteRequest, RoutingError, RoutingProvider, ValhallaRouting, _check_routes
from openpilot.selfdrive.navigation.tile_sources import media_dir

FOLDER = "valhalla"
FORMAT = 1
TIMEOUT = 20.0  # seconds
WORKER = Path(__file__).with_name("valhalla_worker.py")


@dataclass(frozen=True)
class Router:
  folder: Path
  bounds: tuple[float, float, float, float]  # west, south, east, north
  version: str
  made: str

  def covers(self, longitude: float, latitude: float) -> bool:
    west, south, east, north = self.bounds
    return west <= longitude <= east and south <= latitude <= north


def installed(folder: Path | None = None) -> Router | None:
  """The router on this device, or None if there is none that this build can use."""
  folder = folder if folder is not None else media_dir() / FOLDER
  try:
    about = json.loads((folder / "router.json").read_text())
    west, south, east, north = (float(v) for v in about["bounds"])
    if about["format"] != FORMAT or not (folder / "tiles.tar").is_file() or not (folder / "python" / "valhalla").is_dir():
      return None
    return Router(folder, (west, south, east, north), str(about["valhalla"]), str(about["made"]))
  except (OSError, ValueError, KeyError, TypeError):
    return None


class OfflineValhalla(RoutingProvider):
  name = "offline"

  def __init__(self, folder: Path | None = None):
    self.folder = folder

  def routes(self, req: RouteRequest) -> list[list[dict]]:
    router = installed(self.folder)
    if router is None:
      raise RoutingError("no router on this device")
    if not all(router.covers(p[0], p[1]) for p in (req.origin, *req.via, req.destination)):
      raise RoutingError("outside the map of the router on this device")
    try:
      # -I: neither the folder it is started from nor the environment can change what it imports
      done = subprocess.run([sys.executable, "-I", str(WORKER), str(router.folder)], input=json.dumps(ValhallaRouting.body(req)),
                            capture_output=True, text=True, timeout=TIMEOUT)
      data = json.loads(done.stdout)
    except subprocess.TimeoutExpired:
      raise RoutingError("no answer from the router on this device") from None
    except (OSError, ValueError):
      raise RoutingError("the router on this device failed") from None
    if done.returncode != 0 or data.get('code') != 'Ok' or not data.get('routes'):
      raise RoutingError(f"{data.get('error') or 'no route'} from the router on this device")
    return _check_routes(data)
