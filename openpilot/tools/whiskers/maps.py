#!/usr/bin/env python3
"""Offline maps for WhiskersPilot navigation: cut a region out of the Protomaps planet build and put it on the 3X.

  # 60 km around a point (latitude,longitude), about 100 MB for a metro area
  python openpilot/tools/whiskers/maps.py extract --center 32.75,-117.17 --radius-km 60 --out home.pmtiles
  # or a bounding box: west,south,east,north
  python openpilot/tools/whiskers/maps.py extract --bbox=-117.6,32.5,-116.8,33.3 --out sandiego.pmtiles
  # a router for the device itself, for routes without a connection (offline_router.py). Needs pyvalhalla, and osmium-tool for several states
  python openpilot/tools/whiskers/maps.py router oregon-latest.osm.pbf washington-latest.osm.pbf --out valhalla
  # copy them to the device (SSH must be enabled in Settings -> Developer)
  python openpilot/tools/whiskers/maps.py install home.pmtiles valhalla --host 192.168.1.50

mapsd picks the newest *.pmtiles in /data/media/0/navigation automatically (NavTilesSource=auto). The map data is
OpenStreetMap (ODbL). Speed limits, stop signs and addresses are not in these files: see map_details.py; businesses: map_places.py.
Needs the go-pmtiles CLI (https://github.com/protomaps/go-pmtiles/releases) on PATH, or --pmtiles.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import requests

BUILDS = "https://build.protomaps.com"
DEVICE_DIR = "/data/media/0/navigation"
KEY = Path.home() / ".ssh" / "whiskerspilot_3x"  # used if it exists, else ssh's own choice
MIN_ZOOM, MAX_ZOOM = 12, 15  # the renderers read zoom 15; the overview levels are nearly free
ATTEMPTS = 5  # of a download that breaks off

# the Valhalla for the device: what makes the tiles has to be the same version as what reads them
VALHALLA = "3.9.3"
WHEEL = f"pyvalhalla-{VALHALLA}-cp312-abi3-manylinux_2_28_aarch64.whl"
WHEEL_SHA256 = "ae53672819129a7dbe18c097d5413cb35b289503d9d289816431955c652b1cd8"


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
  # go-pmtiles gives the file its full size first: one that broke off looks finished, so it only gets its name once it was checked
  partial = args.out.with_name(f".{args.out.name}.partial")
  command = [cli, "extract", source, str(partial), "--bbox=" + ",".join(f"{v:.6f}" for v in bbox),
             f"--minzoom={MIN_ZOOM}", f"--maxzoom={MAX_ZOOM}"]
  if args.dry_run:
    subprocess.run([*command, "--dry-run"], check=True)
    return
  try:
    for attempt in range(ATTEMPTS):
      partial.unlink(missing_ok=True)
      if subprocess.run(command).returncode == 0:
        break
      print(f"attempt {attempt + 1} of {ATTEMPTS} broke off", file=sys.stderr)
      time.sleep(3 * (attempt + 1))
    else:
      raise SystemExit("the map could not be downloaded; nothing was written")
    subprocess.run([cli, "verify", str(partial)], check=True)
    verify(partial, ((south + north) / 2, (west + east) / 2))
    partial.replace(args.out)
  finally:
    partial.unlink(missing_ok=True)
  print(f"{args.out} is ready")


def verify(path: Path, center: tuple[float, float]) -> None:
  """Open it with the reader the device uses."""
  from openpilot.selfdrive.navigation.pmtiles import LocalTiles, PMTiles
  from openpilot.selfdrive.navigation.renderer import MapRenderer
  renderer = MapRenderer(PMTiles(LocalTiles(path)))
  try:
    tiles = renderer.view_tiles(center[1], center[0])
    roads = sum(len(t[0]) for t in (renderer.roads(x, y) for x, y in tiles) if t is not None)
    print(f"{path}: {path.stat().st_size / 1e6:.1f} MB, {roads} road segments around the center")
  finally:
    renderer.archive.close()


def valhalla(program: str, *arguments) -> None:
  """Not with `python -m valhalla`: that only finds its programs when the venv's folder is in PATH."""
  import valhalla as package
  subprocess.run([str(Path(package.__file__).parent / "bin" / program), *map(str, arguments)], check=True, stdout=subprocess.DEVNULL)


def build_tiles(extracts: list[Path], work: Path, jobs: int) -> tuple[Path, tuple[float, float, float, float]]:
  """Valhalla's road network of some OpenStreetMap extracts as one file, and the area it covers."""
  try:
    import osmium
    import valhalla as package
  except ImportError:
    raise SystemExit(f"building a router needs: pip install pyvalhalla=={VALHALLA} osmium") from None
  if not package.__version__.startswith(VALHALLA):
    raise SystemExit(f"this makes tiles for Valhalla {VALHALLA}, and {package.__version__} is installed")
  boxes = [osmium.io.Reader(str(e)).header().box() for e in extracts]
  if not all(b.valid() for b in boxes):
    raise SystemExit("an extract doesn't say which area it covers; pass --bbox")
  bounds = (min(b.bottom_left.lon for b in boxes), min(b.bottom_left.lat for b in boxes),
            max(b.top_right.lon for b in boxes), max(b.top_right.lat for b in boxes))
  source = extracts[0]
  if len(extracts) > 1:  # Valhalla would take the roads on the border twice
    if not (tool := shutil.which("osmium")):
      raise SystemExit("several extracts have to be merged first, which needs osmium-tool (apt install osmium-tool)")
    source = work / "merged.osm.pbf"
    subprocess.run([tool, "merge", *map(str, extracts), "-o", str(source), "--no-progress"], check=True)
  tiles, folder, config = work / "tiles.tar", work / "tiles", work / "valhalla.json"
  folder.mkdir()
  tiles.touch()  # get_config wants both to exist
  settings = package.get_config(tile_extract=str(tiles), tile_dir=str(folder))
  tiles.unlink()
  settings["mjolnir"] |= {"concurrency": jobs, "admin": str(work / "admin.sqlite"), "timezone": "", "transit_dir": "", "landmarks": "", "traffic_extract": ""}
  config.write_text(json.dumps(settings))
  valhalla("valhalla_build_admins", "-c", config, source)
  valhalla("valhalla_build_tiles", "-c", config, source)
  subprocess.run([sys.executable, "-m", "valhalla.valhalla_build_extract", "-c", str(config)], check=True)
  return tiles, bounds


def device_wheel(work: Path) -> Path:
  about = requests.get(f"https://pypi.org/pypi/pyvalhalla/{VALHALLA}/json", timeout=30)
  about.raise_for_status()
  url = next(u["url"] for u in about.json()["urls"] if u["filename"] == WHEEL)
  path = work / WHEEL
  path.write_bytes(requests.get(url, timeout=120).content)
  return path


def router(args) -> None:
  """The folder offline_router.py reads: the road network, and Valhalla itself for the device's processor."""
  if args.out.exists():
    raise SystemExit(f"{args.out} exists already")
  with tempfile.TemporaryDirectory(dir=args.out.absolute().parent, prefix=".router-") as name:
    work = Path(name)
    bounds = parse_floats(args.bbox, 4, "--bbox") if args.bbox else None
    if args.tiles:
      if not args.tiles.is_file() or bounds is None:
        raise SystemExit("--tiles needs the file and its --bbox")
      tiles = args.tiles
    elif args.extracts:
      tiles, covered = build_tiles(args.extracts, work, args.jobs)
      bounds = bounds or covered
    else:
      raise SystemExit("pass OpenStreetMap extracts, or --tiles")
    wheel = args.wheel or device_wheel(work)
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != WHEEL_SHA256:
      raise SystemExit(f"{wheel.name} is not the file this was tested with")
    folder = work / "router"
    with zipfile.ZipFile(wheel) as z:  # without the programs that build tiles
      z.extractall(folder / "python", [n for n in z.namelist() if not n.startswith("valhalla/bin/")])
    (shutil.copyfile if args.tiles else shutil.move)(tiles, folder / "tiles.tar")
    about = {"format": 1, "valhalla": VALHALLA, "bounds": [round(v, 4) for v in bounds], "made": datetime.datetime.now(datetime.UTC).date().isoformat(),
             "attribution": "© OpenStreetMap contributors, ODbL"}
    (folder / "router.json").write_text(json.dumps(about, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    folder.rename(args.out)
  print(f"{args.out}: {sum(f.stat().st_size for f in args.out.rglob('*') if f.is_file()) / 1e6:.0f} MB. The device only uses it under the name valhalla")


def install(args) -> None:
  for file in args.files:
    if not file.exists():
      raise SystemExit(f"{file} does not exist")
  target = f"comma@{args.host}"
  key = ["-i", str(KEY)] if KEY.is_file() else []
  subprocess.run(["ssh", *key, target, f"mkdir -p {DEVICE_DIR}"], check=True)
  for file in args.files:
    partial, old, place = f"{DEVICE_DIR}/.{file.name}.partial", f"{DEVICE_DIR}/.{file.name}.old", f"{DEVICE_DIR}/{file.name}"
    subprocess.run(["ssh", *key, target, f"rm -rf '{partial}' '{old}'"], check=True)
    subprocess.run(["scp", *(["-r"] if file.is_dir() else []), *key, str(file), f"{target}:{partial}"], check=True)
    # a folder can't be replaced in one step as a file can
    swap = f"if [ -d '{place}' ]; then mv '{place}' '{old}'; fi; mv '{partial}' '{place}' && rm -rf '{old}'"
    subprocess.run(["ssh", *key, target, swap], check=True)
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
  p = commands.add_parser("router", help="make the folder with which the device finds routes by itself")
  p.add_argument("extracts", type=Path, nargs="*", help="OpenStreetMap extracts, .osm.pbf")
  p.add_argument("--out", type=Path, default=Path("valhalla"))
  p.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
  p.add_argument("--tiles", type=Path, help="a tiles.tar that is already there, made by the same version of Valhalla. Needs --bbox")
  p.add_argument("--bbox", help="west,south,east,north: the area it covers (default: what the extracts say)")
  p.add_argument("--wheel", type=Path, help=f"{WHEEL}, if it was downloaded already")
  p.set_defaults(run=router)
  p = commands.add_parser("install", help="copy maps, details files and the router's folder to the device over SSH")
  p.add_argument("files", type=Path, nargs="+")
  p.add_argument("--host", required=True)
  p.set_defaults(run=install)
  args = parser.parse_args()
  args.run(args)


if __name__ == "__main__":
  sys.exit(main())
