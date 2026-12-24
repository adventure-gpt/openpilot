#!/usr/bin/env python3
"""Offline maps for WhiskersPilot navigation: cut a region out of the Protomaps planet build and put it on the 3X.

  # 60 km around a point (latitude,longitude), about 100 MB for a metro area
  python openpilot/tools/whiskers/maps.py extract --center 32.75,-117.17 --radius-km 60 --out home.pmtiles
  # or a bounding box: west,south,east,north
  python openpilot/tools/whiskers/maps.py extract --bbox=-117.6,32.5,-116.8,33.3 --out sandiego.pmtiles
  # copy it to the device (SSH must be enabled in Settings -> Developer)
  python openpilot/tools/whiskers/maps.py install home.pmtiles --host 192.168.1.50

mapsd picks the newest *.pmtiles in /data/media/0/navigation automatically (NavTilesSource=auto). The map data is
OpenStreetMap (ODbL). Speed limits, stop signs and addresses are not in these files: see map_details.py.
Needs the go-pmtiles CLI (https://github.com/protomaps/go-pmtiles/releases) on PATH, or --pmtiles.
"""
import argparse
import datetime
import math
import shutil
import subprocess
import sys
from pathlib import Path

import requests

BUILDS = "https://build.protomaps.com"
DEVICE_DIR = "/data/media/0/navigation"
KEY = Path.home() / ".ssh" / "whiskerspilot_3x"  # used if it exists, else ssh's own choice
MIN_ZOOM, MAX_ZOOM = 12, 15  # the renderers read zoom 15; the overview levels are nearly free


def latest_build(days: int = 10) -> str:
  today = datetime.datetime.now(datetime.UTC).date()
  for age in range(days):
    url = f"{BUILDS}/{today - datetime.timedelta(days=age):%Y%m%d}.pmtiles"
    if requests.head(url, timeout=15).status_code == 200:
      return url
  raise SystemExit(f"no Protomaps build found in the last {days} days; pass --source")


def bbox_around(latitude: float, longitude: float, radius_km: float) -> tuple[float, float, float, float]:
  dlat = radius_km / 111.195
  dlon = dlat / max(math.cos(math.radians(latitude)), 0.01)
  return longitude - dlon, latitude - dlat, longitude + dlon, latitude + dlat


def parse_floats(text: str, count: int, what: str) -> list[float]:
  try:
    values = [float(v) for v in text.split(',')]
  except ValueError:
    values = []
  if len(values) != count:
    raise SystemExit(f"{what}: expected {count} comma-separated numbers, got {text!r}")
  return values


def extract(args) -> None:
  if (args.bbox is None) == (args.center is None):
    raise SystemExit("pass exactly one of --bbox or --center")
  if args.bbox:
    bbox = tuple(parse_floats(args.bbox, 4, "--bbox"))
  else:
    bbox = bbox_around(*parse_floats(args.center, 2, "--center"), args.radius_km)
  west, south, east, north = bbox
  if not (-180 <= west < east <= 180 and -85 <= south < north <= 85):
    raise SystemExit(f"invalid bounding box {bbox} (west,south,east,north)")
  cli = args.pmtiles or shutil.which("pmtiles")
  if not cli:
    raise SystemExit("go-pmtiles not found: install it from https://github.com/protomaps/go-pmtiles/releases or pass --pmtiles")
  source = args.source or latest_build()
  print(f"extracting {bbox} from {source}")
  command = [cli, "extract", source, str(args.out), "--bbox=" + ",".join(f"{v:.6f}" for v in bbox),
             f"--minzoom={MIN_ZOOM}", f"--maxzoom={MAX_ZOOM}"]
  subprocess.run(command + (["--dry-run"] if args.dry_run else []), check=True)
  if not args.dry_run:
    verify(args.out, ((south + north) / 2, (west + east) / 2))


def verify(path: Path, center: tuple[float, float]) -> None:
  """Open it with the reader the device uses."""
  from openpilot.selfdrive.navigation.pmtiles import PMTiles
  from openpilot.selfdrive.navigation.renderer import MapRenderer
  from openpilot.selfdrive.navigation.tile_sources import LocalTiles
  renderer = MapRenderer(PMTiles(LocalTiles(path)))
  try:
    tiles = renderer.view_tiles(center[1], center[0])
    roads = sum(len(t[0]) for t in (renderer.roads(x, y) for x, y in tiles) if t is not None)
    print(f"{path}: {path.stat().st_size / 1e6:.1f} MB, {roads} road segments around the center")
  finally:
    renderer.archive.close()


def install(args) -> None:
  for file in args.files:
    if not file.is_file():
      raise SystemExit(f"{file} does not exist")
  target = f"comma@{args.host}"
  key = ["-i", str(KEY)] if KEY.is_file() else []
  subprocess.run(["ssh", *key, target, f"mkdir -p {DEVICE_DIR}"], check=True)
  for file in args.files:
    partial = f"{DEVICE_DIR}/.{file.name}.partial"
    subprocess.run(["scp", *key, str(file), f"{target}:{partial}"], check=True)
    subprocess.run(["ssh", *key, target, f"mv '{partial}' '{DEVICE_DIR}/{file.name}'"], check=True)
  subprocess.run(["ssh", *key, target, f"ls -la {DEVICE_DIR}"], check=True)
  print("installed; used from the next drive")


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  commands = parser.add_subparsers(dest="command", required=True)
  p = commands.add_parser("extract", help="cut a region out of the planet build")
  p.add_argument("--bbox", help="west,south,east,north")
  p.add_argument("--center", help="latitude,longitude")
  p.add_argument("--radius-km", type=float, default=60)
  p.add_argument("--out", type=Path, default=Path("whiskers.pmtiles"))
  p.add_argument("--source", help="PMTiles URL or file (default: the latest Protomaps build)")
  p.add_argument("--pmtiles", help="path to the go-pmtiles binary")
  p.add_argument("--dry-run", action="store_true", help="only report the size")
  p.set_defaults(run=extract)
  p = commands.add_parser("install", help="copy map and details files to the device over SSH")
  p.add_argument("files", type=Path, nargs="+")
  p.add_argument("--host", required=True)
  p.set_defaults(run=install)
  args = parser.parse_args()
  args.run(args)


if __name__ == "__main__":
  sys.exit(main())
