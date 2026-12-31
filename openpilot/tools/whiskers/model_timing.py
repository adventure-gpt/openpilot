#!/usr/bin/env python3
"""Time per frame and memory of every driving model that is built on this device. Run it over SSH while parked:

  cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/tools/whiskers/model_timing.py

Each model runs in its own process through modeld's own ModelState, on made-up pictures at 20 Hz. Nothing is written: no
params, no files, no tinygrad cache. If the screen was off, the big CPU cores are switched on for the run, as they are
while driving, and off again afterwards. It refuses to run while the car is on, and stops if the car comes on.

Where the network for stop signs and lights is built, it is timed too ("signs"), as signsd runs it: on two of the big cores, or on the graphics unit where
that wasn't built. "knav+signs" is the route model with it at work beside it, four times a second: compare it with "knav".

A driving model gets its pictures straight out of their buffers where that is built (whiskers/camera_warp.py), as in modeld. "knav+copies" is the
same model with the copies that upstream makes: the difference is what they cost.

What it can't see: the rest of openpilot also runs while driving (camera, encoders, logging), so real frames are a little
slower than these. A model fits if 99 frames in 100 stay well under 48 ms, where modeld gives a route model up.
"""
import argparse
import json
import os
import resource
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from openpilot.common.hardware import COMMA_HARDWARE, HARDWARE
from openpilot.common.params import Params
from openpilot.selfdrive.modeld.helpers import knav_path, model_path
from openpilot.whiskers import signs_cpu
from openpilot.whiskers.models import ROUTE_MODELS, SLOW_FRAME_SECONDS, STOCK

BIG_CORE = Path("/sys/devices/system/cpu/cpu4/online")
CAMERAS = ((1928, 1208), (1344, 760))  # the 3X's two sensors; the larger is the slower
SKIP = 20  # frames before the timing settles
FRAME = 0.05
SIGNS, BESIDE = "signs", "stock+signs"
COPIES = "copies"


def installed_models() -> dict[str, Path]:
  """The compiled driving models that are really there: an optional one that didn't build is a short note instead."""
  paths = {STOCK: model_path('driving')} | {name: knav_path(name) for name in ROUTE_MODELS} | {SIGNS: model_path('road_signs_1')}
  if paths[SIGNS].is_file() and paths[SIGNS].stat().st_size >= 1024:
    paths |= {f"{name}+{SIGNS}": paths[name] for name in (STOCK, *ROUTE_MODELS)}
  camera = camera_size()
  warp = model_path(f"driving_camera_warp_{camera[0]}x{camera[1]}") if camera is not None else None
  if warp is not None and warp.is_file() and warp.stat().st_size >= 1024:
    paths |= {f"{name}+{COPIES}": paths[name] for name in (STOCK, *ROUTE_MODELS)}
  return {name: path for name, path in paths.items() if path.is_file() and path.stat().st_size >= 1024}


def camera_size() -> tuple[int, int] | None:
  return next(((w, h) for w, h in CAMERAS if model_path(f"driving_warp_{w}x{h}").is_file()), None)


def summarize(times: list[float]) -> dict:
  ms = np.asarray(times) * 1e3
  return {"frames": len(ms), "median_ms": round(float(np.median(ms)), 1), "p99_ms": round(float(np.percentile(ms, 99)), 1),
          "max_ms": round(float(ms.max()), 1), "over_48ms": int((ms > SLOW_FRAME_SECONDS * 1e3).sum())}


def measure(name: str, path: Path, camera: tuple[int, int], frames: int, copies: bool = False) -> dict:
  """In a process of its own: load one model the way modeld does and time it."""
  from openpilot.selfdrive.modeld.constants import ModelConstants
  from openpilot.selfdrive.modeld.modeld import ModelState
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
  from openpilot.whiskers.camera_warp import CameraWarp
  if COMMA_HARDWARE:
    from openpilot.common.realtime import config_realtime_process
    config_realtime_process(7, 54)  # modeld's core and priority
  start = time.monotonic()
  ModelState.camera_warp = None if copies else CameraWarp.load(*camera)
  model = ModelState(*camera, False, name)
  loaded = time.monotonic() - start

  class Buffer:
    def __init__(self, data):
      self.data = data

  size = get_nv12_info(*camera)[3]
  rng = np.random.default_rng(0)
  pictures = [{name: Buffer(rng.integers(0, 256, size, dtype=np.uint8)) for name in model.vision_input_names} for _ in range(2)]
  inputs = {"desire_pulse": np.zeros(ModelConstants.DESIRE_LEN, np.float32), "traffic_convention": np.array([1., 0.], np.float32),
            "action_t": np.array([0.3, 0.9], np.float32)}
  if model.nav is not None:  # the route's two inputs, full as on a real route
    inputs["nav_map"] = rng.integers(0, 256, model.nav.nav_map.shape).astype(np.float32)
    inputs["navigation"] = model.nav.navigation.copy()
    inputs["navigation"][0, 10] = inputs["navigation"][0, -1] = 1.
  transforms = dict.fromkeys(model.vision_input_names, np.eye(3, dtype=np.float32))
  times = []
  for i in range(frames + SKIP):
    began = time.perf_counter()
    model.run(pictures[i % 2], transforms, inputs)
    took = time.perf_counter() - began
    times.append(took)
    time.sleep(max(FRAME - took, 0.0))  # at the camera's rate, so the clocks behave as onroad
  from tinygrad.helpers import GlobalCounters
  return {"model": name, "load_s": round(loaded, 1), **summarize(times[SKIP:]),
          "peak_ram_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
          "gpu_buffers_mb": round(GlobalCounters.mem_used / 1e6), "file_mb": round(path.stat().st_size / 1e6)}


def measure_signs(camera: tuple[int, int], frames: int) -> dict:
  """signsd's network as signsd runs it: a new look for every fifth picture of the driving model. The times are those of a whole look on the processor, or on
  the graphics unit those of the pieces, one for each picture"""
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
  from openpilot.whiskers.road_signs import PARTS, Eye
  from openpilot.whiskers.signsd import EVERY, Network, OnProcessor
  if COMMA_HARDWARE:
    from openpilot.common.realtime import config_realtime_process
    config_realtime_process([0, 1, 2, 3], 5)  # signsd's
  start = time.monotonic()
  on_processor = signs_cpu.available()
  network, matrix = (OnProcessor if on_processor else Network)(*camera), Eye.of_camera(*camera, 2648.0)[1]
  picture = np.random.default_rng(0).integers(0, 256, get_nv12_info(*camera)[3], dtype=np.uint8)
  for _ in range(3):
    network(picture, matrix)
  loaded = time.monotonic() - start
  print("ready", flush=True)
  times = []
  for frame in range(max(frames, 2 * EVERY)):
    if on_processor:
      if frame % EVERY == 0:
        network(picture, matrix)
        times.append(sum(network.took))
        time.sleep(max(EVERY * FRAME - times[-1], 0.0))
      continue
    began = time.perf_counter()
    if frame % EVERY == 0:
      network.start(picture, matrix)
    if network.busy:
      network.step()
      times.append(time.perf_counter() - began)
    time.sleep(max(began + FRAME - time.perf_counter(), 0.0))
  from tinygrad.helpers import GlobalCounters
  size = signs_cpu.PLAN.stat().st_size if on_processor else sum(model_path(f'road_signs_{n + 1}').stat().st_size for n in range(PARTS))
  return {"model": SIGNS, "load_s": round(loaded, 1), **summarize(times),
          "peak_ram_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
          "gpu_buffers_mb": round(GlobalCounters.mem_used / 1e6), "file_mb": round(size / 1e6)}


def beside(command: list[str], env: dict[str, str]) -> subprocess.Popen:
  """signsd's network at work in a process of its own, until it is stopped"""
  other = subprocess.Popen([*command, "--frames", "1000000"], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
  assert other.stdout is not None
  while line := other.stdout.readline():
    if line.strip() == "ready":
      return other
  raise ChildProcessError(f"exit {other.wait()}")


def onroad(params: Params) -> bool:
  return not params.get_bool("IsOffroad")


class Clocks:
  """The CPU as it is while driving, and back as it was. Screen off means hardwared has the big cores switched off."""

  def __init__(self, params: Params, core: Path = BIG_CORE):
    self.params = params
    self.core = core
    self.changed = False

  def __enter__(self):
    if self.core.is_file() and self.core.read_text().strip() == "0":
      self.changed = True
      HARDWARE.set_power_save(False)
    return self

  def __exit__(self, *exc):
    if self.changed and not onroad(self.params):  # if the car came on meanwhile, hardwared has them as it wants them
      HARDWARE.set_power_save(True)


def run(params: Params, frames: int, only: list[str] | None = None) -> list[dict]:
  camera, models = camera_size(), installed_models()
  if only:
    models = {name: path for name, path in models.items() if name in only}
  if camera is None or not models:
    raise SystemExit("no driving model is built here")
  results = []
  # CACHELEVEL=0: tinygrad writes no cache. It compiles afresh, so "load" is slower than modeld's
  env = os.environ | {"CACHELEVEL": "0"}
  with Clocks(params):
    for name, path in models.items():
      if onroad(params):
        print("the car came on: stopping")
        break
      print(f"{name}...", file=sys.stderr, flush=True)
      command = [sys.executable, __file__, "--one", name.partition("+")[0], str(path), *map(str, camera)]
      command += ["--copies"] if name.endswith(COPIES) else []
      try:
        other = beside([sys.executable, __file__, "--one", SIGNS, str(path), *map(str, camera)], env) if name.endswith(f"+{SIGNS}") else None
      except ChildProcessError as e:  # the other results still count
        results.append({"model": name, "error": str(e)})
        continue
      try:
        child = subprocess.run([*command, "--frames", str(frames)], env=env, capture_output=True, text=True, timeout=900)
      finally:
        if other is not None:
          other.kill()
          other.wait()
      if child.returncode != 0:
        results.append({"model": name, "error": (child.stderr.strip().splitlines() or [f"exit {child.returncode}"])[-1]})
      else:
        results.append(json.loads(child.stdout.strip().splitlines()[-1]) | {"model": name})
  return results


def report(results: list[dict]) -> str:
  stock = next((r.get("median_ms") for r in results if r["model"] == STOCK), None)
  columns = ("model", "median_ms", "p99_ms", "max_ms", "over_48ms", "peak_ram_mb", "gpu_buffers_mb", "file_mb", "load_s")
  lines = ["  ".join(f"{c:>14s}" for c in (*columns, "x stock"))]
  for r in results:
    if "error" in r:
      lines.append(f"{r['model']:>14s}  failed: {r['error']}")
      continue
    relative = f"{r['median_ms'] / stock:.2f}" if stock else "-"
    lines.append("  ".join(f"{r[c]!s:>14s}" for c in columns) + f"  {relative:>14s}")
  return "\n".join(lines)


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--frames", type=int, default=400, help="frames to time for each model (400 is 20 seconds)")
  p.add_argument("--models", nargs="+", help="only these, such as stock knav")
  p.add_argument("--json", action="store_true")
  p.add_argument("--one", nargs=4, metavar=("NAME", "PATH", "WIDTH", "HEIGHT"), help=argparse.SUPPRESS)
  p.add_argument("--copies", action="store_true", help=argparse.SUPPRESS)
  args = p.parse_args()
  if args.one:
    name, path, width, height = args.one
    camera = int(width), int(height)
    print(json.dumps(measure_signs(camera, args.frames) if name == SIGNS else measure(name, Path(path), camera, args.frames, args.copies)))
    return 0
  params = Params()
  if onroad(params):
    raise SystemExit("the car is on: park and turn it off first")
  for signum in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):  # a dropped SSH connection still restores the clocks
    signal.signal(signum, lambda s, _: sys.exit(128 + s))
  results = run(params, args.frames, args.models)
  print(json.dumps(results) if args.json else report(results))
  return 0 if results and all("error" not in r for r in results) else 1


if __name__ == "__main__":
  sys.exit(main())
