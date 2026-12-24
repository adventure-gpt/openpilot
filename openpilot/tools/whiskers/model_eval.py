#!/usr/bin/env python3
"""Compare the driving models on the public test drives that openpilot's own CI uses. Runs on a CPU, in about 15 minutes a part.

  python openpilot/tools/whiskers/model_eval.py drive      # straight and curved road: path and speed against what was driven
  python openpilot/tools/whiskers/model_eval.py turns      # real intersection turns: no route, the right one, the wrong ones
  python openpilot/tools/whiskers/model_eval.py tinygrad   # the built models in modeld's own ModelState against their ONNX

Needs the openpilot build (for tinygrad), onnxruntime, and the network: the drives from openpilotci, map tiles from the public
Protomaps build. In CI: the tests test_model_eval_drive, test_model_eval_turns and test_model_eval_tinygrad.

What it is not: the video is replayed, so the car never goes where the model steers (lab/closed_loop.py does, with comma5k).
"What was driven" is a person's driving, speed from carState and turning from the log's camera odometry.
"""
import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.selfdrive.navigation.odin import encode_nav_instruction
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.renderer import MapRenderer
from openpilot.selfdrive.navigation.route import HEADING_HALF_WINDOW, RouteTracker, cumulative_distance
from openpilot.selfdrive.navigation.tiles import RemoteTiles
from openpilot.tools.lib.framereader import FrameReader
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.lib.openpilotci import get_url
from openpilot.tools.whiskers.lab import find_turns, route_eval
from openpilot.tools.whiskers.lab.driver import DEFAULT_ACTION_T, OnnxDriver, Warp, at_time, plan_of
from openpilot.tools.whiskers.lab.segments import headings
from openpilot.tools.whiskers.maps import latest_build
from openpilot.whiskers.models import ROUTE_MODELS, STOCK

MODELS = Path(__file__).resolve().parents[2] / "selfdrive/modeld/models"
ONNX = {STOCK: MODELS / "driving_supercombo.onnx"} | {name: MODELS / f"{m.file}.onnx" for name, m in ROUTE_MODELS.items()}
# all of them have both road cameras. The first is the one process replay uses
DRIVES = (("98395b7c5b27882e|0000002b--2686b5a2d0", 1), ("8011d605be1cbb77|000000cc--8e8d8ec716", 6),
          ("bc095dc92e101734|000000db--ee9fe46e57", 1))
TURNS = (("d545129f3ca90f28|2022-11-07--20-43-08", 3), ("376bf99325883932|2022-10-27--13-41-22", 1),
         ("17fc16d840fe9d21|2023-04-26--13-28-44", 5))
WARMUP = 100  # frames before a result counts: the models remember several seconds
HORIZONS = (1.0, 2.0, 3.0, 5.0)
TURN_MAX_SPEED = 17.0  # m/s; the lab's 13 leaves out the faster of the three


class CiSegment:
  """One of openpilot's CI drives, with what route_eval.py asks of a segment."""

  def __init__(self, route: str, number: int):
    self.name = f"{route[:8]}/{number}"
    try:
      log = list(LogReader(get_url(route, number, "rlog.zst")))
    except Exception:
      log = list(LogReader(get_url(route, number, "rlog.bz2")))
    car, turning, fixes, frames, rpy, device, sensor = [], [], [], {}, None, "unknown", "unknown"
    for m in sorted(log, key=lambda m: m.logMonoTime):
      which = m.which()
      if which == "carState":
        car.append((m.logMonoTime * 1e-9, m.carState.vEgo))
      elif which == "cameraOdometry":
        turning.append((m.cameraOdometry.timestampEof * 1e-9, m.cameraOdometry.rot[2]))
      elif which in ("gpsLocation", "gpsLocationExternal"):
        fix = getattr(m, which)
        if abs(fix.latitude) > 0.1:
          fixes.append((m.logMonoTime * 1e-9, fix.longitude, fix.latitude))
      elif which == "narrowRoadEncodeIdx":
        frames[m.narrowRoadEncodeIdx.segmentId] = m.narrowRoadEncodeIdx.timestampEof * 1e-9
      elif which == "extrinsicsCalibration" and len(m.extrinsicsCalibration.rpyCalib):
        rpy = np.array(m.extrinsicsCalibration.rpyCalib)
      elif which == "deviceState":
        device = str(m.deviceState.deviceType)
      elif which == "narrowRoadCameraState":
        sensor = str(m.narrowRoadCameraState.sensor)
    assert rpy is not None and car and turning and fixes and frames, f"{self.name} lacks something the comparison needs"
    self.t = np.array([frames[i] for i in range(len(frames)) if i in frames])
    car, turning, fixes = (np.array(sorted(x)) for x in (car, turning, fixes))
    self.speed = np.interp(self.t, car[:, 0], car[:, 1])
    self.yaw_rate = np.interp(self.t, turning[:, 0], turning[:, 1])  # device frame: clockwise is positive, as y right
    step = np.diff(self.t, prepend=self.t[0])
    self.heading = np.cumsum(self.yaw_rate * step)
    self.xy = np.cumsum(np.stack((np.cos(self.heading), np.sin(self.heading)), axis=1) * (self.speed * step)[:, None], axis=0)
    self.lonlat = np.stack([np.interp(self.t, fixes[:, 0], fixes[:, i]) for i in (1, 2)], axis=1)
    self.rpy = rpy
    self.urls = {cam: get_url(route, number, f"{cam}camera.hevc") for cam in ("f", "e")}
    self.cameras = DEVICE_CAMERAS.get((device, sensor)) or DEVICE_CAMERAS[("tici", "ar0231")]

  def geodetic(self) -> np.ndarray:
    return self.lonlat

  def future(self, frame: int, times: np.ndarray) -> np.ndarray:
    """Where the car went, seen from where it was at `frame`: x forward, y right, z (left at 0)."""
    query = np.clip(self.t[frame] + times, self.t[0], self.t[-1])
    moved = np.stack([np.interp(query, self.t, self.xy[:, i]) for i in (0, 1)], axis=1) - self.xy[frame]
    h = self.heading[frame]
    ahead = moved @ np.array([math.cos(h), math.sin(h)])
    right = moved @ np.array([-math.sin(h), math.cos(h)])
    return np.stack((ahead, right, np.zeros(len(times))), axis=1)

  def nv12(self, first: int, last: int):
    """(narrow, wide) NV12 frames with their size, frame by frame."""
    readers = [FrameReader(self.urls[cam], pix_fmt="nv12", cache_size=4) for cam in ("f", "e")]
    size = (readers[0].w, readers[0].h)
    for i in range(first, last):
      yield size, [r.get(i) for r in readers]

  def video(self, first: int, last: int) -> np.ndarray:
    """The frames as the models see them, (n, 2, 6, 128, 256)."""
    warps, out = None, []
    for (w, h), pair in self.nv12(first, last):
      if warps is None:
        warps = [Warp(self.rpy, cam.intrinsics, wide, w, h) for cam, wide in ((self.cameras.narrow_road, False), (self.cameras.wide_road, True))]
      images = []
      for warp, frame in zip(warps, pair, strict=True):
        frame = np.asarray(frame).reshape(-1)
        uv = frame[w * h:].reshape(h // 2, w)
        images.append(warp(frame[:w * h].reshape(h, w), uv[:, 0::2], uv[:, 1::2]))
      out.append(np.stack(images))
    return np.stack(out)


def renderer() -> MapRenderer:
  return MapRenderer(PMTiles(RemoteTiles(latest_build())))


def along_route(seg: CiSegment, mapper: MapRenderer, convention: tuple[str, bool, float], first: int, last: int):
  """(nav_map, navigation) per frame for a route that is simply the road driven, with nothing to turn at."""
  route = route_eval.simplify(seg.lonlat[first::4], 3.0)
  end = route_eval.offset(route[-1], headings(seg.lonlat, seg.speed, seg.t)[last - 1], route_eval.BRANCH)
  route = np.vstack((route, end))
  tracker, length = RouteTracker(route, convention[2]), float(cumulative_distance(route)[-1])
  out = []
  for f in range(first, last):
    progress = tracker.project(*seg.lonlat[f])
    image, valid = mapper.render(*tracker.pose(progress), route)
    vector = encode_nav_instruction("continue", "straight", length - progress, valid=valid, distance_mode=convention[0],
                                    include_destination=convention[1])
    out.append((image.astype(np.float32) if valid else np.zeros((256, 256), np.float32), vector.copy()))
  return out


def convention(model: OnnxDriver) -> tuple[str, bool, float]:
  """How the model wants its route: distance scale, whether the destination counts, and the map's heading window."""
  return (model.metadata.get("nav_distance_mode", "linear"), model.metadata.get("nav_include_destination") == "1",
          float(model.metadata.get("nav_heading_half_window", HEADING_HALF_WINDOW)))


def frame_errors(seg: CiSegment, frame: int, outputs: dict) -> dict:
  plan = plan_of(outputs)
  truth = seg.future(frame, np.array(HORIZONS))
  lateral = [abs(float(at_time(plan["position"], t)[1] - truth[i, 1])) for i, t in enumerate(HORIZONS)]
  along = [abs(float(at_time(plan["position"], t)[0] - truth[i, 0])) for i, t in enumerate(HORIZONS)]
  speed = float(at_time(plan["velocity"], 4.0)[0] - np.interp(seg.t[frame] + 4.0, seg.t, seg.speed))
  row = {f"y{t:.0f}": v for t, v in zip(HORIZONS, lateral, strict=True)} | {f"x{t:.0f}": v for t, v in zip(HORIZONS, along, strict=True)}
  row |= {"v4": abs(speed), "y3_value": float(at_time(plan["position"], 3.0)[1]), "v4_value": float(at_time(plan["velocity"], 4.0)[0])}
  if "action" in outputs and seg.speed[frame] > 5.0:
    curvature = float(outputs["action"][0, 0]) / max(2.5, seg.speed[frame]) ** 2  # as modeld does
    driven = float(np.interp(seg.t[frame] + DEFAULT_ACTION_T[0], seg.t, seg.yaw_rate)) / seg.speed[frame]
    row["curvature"] = abs(curvature - driven) * 1000  # per km
  return row


def run_model(model: OnnxDriver, video: np.ndarray, nav=None, wanted=None):
  """Outputs for the wanted frames (all after the warmup if None), and the time per frame."""
  model.reset()
  kept, times = {}, []
  for k, image in enumerate(video):
    nav_map, vector = nav[k] if nav is not None else (None, None)
    began = time.perf_counter()
    outputs = model.step(image, DEFAULT_ACTION_T, nav_map=nav_map, navigation=vector)
    times.append(time.perf_counter() - began)
    if (wanted is None and k >= WARMUP) or (wanted is not None and k in wanted):
      kept[k] = outputs
  return kept, float(np.median(times))


def drive(models: dict[str, OnnxDriver], frames: int, out: Path) -> dict:
  mapper = renderer()
  rows: dict[tuple[str, str], list[dict]] = {}
  speeds: dict[str, list[float]] = {name: [] for name in models}
  for route, number in DRIVES:
    seg = CiSegment(route, number)
    last = min(frames, len(seg.t))
    video = seg.video(0, last)
    nav_cache: dict = {}
    mine: dict[tuple[str, str], dict[int, dict]] = {}
    for name, model in models.items():
      for condition in ("none", "route") if model.takes_route else ("none",):
        nav = None
        if condition == "route":
          key = convention(model)
          if key not in nav_cache:
            nav_cache[key] = along_route(seg, mapper, key, 0, last)
          nav = nav_cache[key]
        outputs, seconds = run_model(model, video, nav)
        speeds[name].append(seconds)
        mine[name, condition] = {k: frame_errors(seg, k, v) for k, v in outputs.items() if k < len(video) - 1}
        rows.setdefault((name, condition), []).extend(mine[name, condition].values())
        print(f"{seg.name} {name} {condition}: {seconds * 1e3:.0f} ms a frame", flush=True)
    base = mine.get(("knav", "route"))
    for per_frame in mine.values():  # how differently each drives from the current route model
      if base:
        for k, row in per_frame.items():
          row["dy3_knav"] = abs(row["y3_value"] - base[k]["y3_value"])
          row["dv4_knav"] = abs(row["v4_value"] - base[k]["v4_value"])
    print(flush=True)

  columns = ["y1", "y2", "y3", "y5", "x3", "x5", "v4", "curvature", "dy3_knav", "dv4_knav"]
  summary = {f"{name}|{condition}": {c: round(float(np.mean([r[c] for r in values if c in r])), 3) for c in columns if any(c in r for r in values)}
             for (name, condition), values in rows.items()}
  print("\nMean error against what was driven (m, m/s, curvature per km), and difference from the current route model (knav|route)")
  print(f"{'model|route':22s} " + " ".join(f"{c:>9s}" for c in columns))
  for key, s in summary.items():
    print(f"{key:22s} " + " ".join(f"{s.get(c, float('nan')):9.3f}" for c in columns))
  stock = np.median(speeds[STOCK]) if STOCK in speeds else None
  if stock:
    print("\nONNX Runtime on this CPU, time per frame relative to stock: " +
          ", ".join(f"{name} {np.median(v) / stock:.2f}" for name, v in speeds.items()))
  (out / "drive.json").write_text(json.dumps({"summary": summary, "seconds": {k: float(np.median(v)) for k, v in speeds.items()}}, indent=1))
  return summary


def turns(models: dict[str, OnnxDriver], out: Path) -> dict:
  find_turns.MAX_SPEED = TURN_MAX_SPEED
  mapper = renderer()
  rows = []
  for route, number in TURNS:
    seg = CiSegment(route, number)
    found = find_turns.find(seg.t, seg.lonlat, seg.speed)
    usable = [t for t in found if t["frame"] + route_eval.EVAL_AT[0] - route_eval.CONTEXT >= 0]
    print(f"{seg.name}: turns found {[(round(t['frame'] / 20), round(t['change'])) for t in found]}", flush=True)
    for turn in usable[:2]:
      made = route_eval.routes_for(seg, turn, mapper)
      if made is None:
        print(f"{seg.name}: no corner on the map for this turn", flush=True)
        continue
      info, change = made
      first, last = turn["frame"] + route_eval.EVAL_AT[0] - route_eval.CONTEXT, turn["frame"] + 1
      video = seg.video(first, last)
      wanted = {turn["frame"] + e - first: e for e in route_eval.EVAL_AT}
      rendered: dict = {}
      for name, model in models.items():
        for condition in route_eval.CONDITIONS if model.takes_route else ("none",):
          if condition != "none" and condition not in info["routes"]:
            continue
          nav = None
          if condition != "none":
            key = (condition, *convention(model))
            if key not in rendered:
              rendered[key] = [(m, v.copy()) for m, v in route_eval.nav_frames(
                mapper, info, condition, change, range(first, last), *convention(model)[:2], gps_hz=10.0, advance=True,
                heading_window=convention(model)[2])]
            nav = rendered[key]
          outputs, _ = run_model(model, video, nav, set(wanted))
          for k, result in outputs.items():
            rows.append({"model": name, "condition": condition, "at": wanted[k], "segment": seg.name, "change": round(change),
                         **route_eval.measure(seg, first + k, result, change)})
        print(f"{seg.name} {'right' if change > 0 else 'left'} turn, {name}: planned turn toward the driver's side at the start, by route: " +
              ", ".join(f"{r['condition']} {r['yaw']:+.0f}°" for r in rows if r["segment"] == seg.name and r["model"] == name and r["at"] == 0),
              flush=True)

  summary = route_eval.summarize(rows)
  print(f"\n{'model|when|route':34s} {'n':>3s} {'ADE 6s':>7s} {'yaw':>6s} {'driver way':>11s} {'other way':>10s}")
  for key, r in summary.items():
    print(f"{key:34s} {r['n']:3d} {r['ade_m']:7.2f} {r['yaw_deg']:+6.0f} {r['turns_drivers_way']:11.0%} {r['turns_other_way']:10.0%}")
  (out / "turns.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
  return summary


def tinygrad(frames: int, out: Path) -> dict:
  """Each built model through modeld's own ModelState, on real frames, against ONNX Runtime on the same ones."""
  from openpilot.common.transformations.model import get_warp_matrix
  from openpilot.selfdrive.modeld.constants import ModelConstants
  from openpilot.selfdrive.modeld.modeld import ModelState
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
  from openpilot.tools.whiskers.model_timing import installed_models

  class Buffer:
    def __init__(self, data):
      self.data = data

  seg = CiSegment(*DRIVES[1])
  decoded = list(seg.nv12(0, frames))
  w, h = decoded[0][0]
  stride, y_height, _, size = get_nv12_info(w, h)

  def padded(frame: np.ndarray) -> np.ndarray:
    """camerad's layout, which the compiled warp expects."""
    frame = np.asarray(frame).reshape(-1)
    buffer = np.zeros(size, dtype=np.uint8)
    for plane, offset in ((frame[:w * h].reshape(h, w), 0), (frame[w * h:].reshape(h // 2, w), stride * y_height)):
      rows = plane.shape[0]
      buffer[offset:offset + stride * rows].reshape(rows, stride)[:, :w] = plane
    return buffer

  buffers = [[Buffer(padded(f)) for f in pair] for _, pair in decoded]
  transforms = {name: get_warp_matrix(seg.rpy, cam.intrinsics, wide).astype(np.float32) for name, cam, wide in
                (("img", seg.cameras.narrow_road, False), ("big_img", seg.cameras.wide_road, True))}
  video = seg.video(0, frames)
  results = {}
  for name, path in installed_models().items():
    model = ModelState(w, h, False, pkl_path=path, name=name)
    onnx = OnnxDriver(str(ONNX[name]))
    lateral, times = [], []
    for k in range(frames):
      inputs = {"desire_pulse": np.zeros(ModelConstants.DESIRE_LEN, np.float32), "traffic_convention": np.array([1., 0.], np.float32),
                "action_t": np.array(DEFAULT_ACTION_T, np.float32)}
      began = time.perf_counter()
      ours = model.run({"img": buffers[k][0], "big_img": buffers[k][1]}, transforms, inputs)
      times.append(time.perf_counter() - began)
      theirs = onnx.step(video[k], DEFAULT_ACTION_T)
      lateral.append(float(np.abs(plan_of(ours)["position"][:17] - plan_of(theirs)["position"][:17]).max()))
    results[name] = {"frames": frames, "seconds": float(np.median(times[1:])), "worst_plan_difference_m": max(lateral),
                     "median_plan_difference_m": float(np.median(lateral))}
    print(f"{name}: tinygrad {results[name]['seconds'] * 1e3:.0f} ms a frame on this CPU, plan up to 2.5 s differs from ONNX Runtime by " +
          f"{results[name]['median_plan_difference_m']:.3f} m (median), {max(lateral):.3f} m at worst", flush=True)
  if STOCK in results:
    print("Time per frame relative to stock: " + ", ".join(f"{n} {r['seconds'] / results[STOCK]['seconds']:.2f}" for n, r in results.items()))
  (out / "tinygrad.json").write_text(json.dumps(results, indent=1))
  return results


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("part", choices=("drive", "turns", "tinygrad"))
  p.add_argument("--models", nargs="+", default=list(ONNX), choices=list(ONNX))
  p.add_argument("--frames", type=int, help="drive: per drive (default 600, 30 s); tinygrad: default 30")
  p.add_argument("--out", type=Path, default=Path("/tmp/whiskers_model_eval"))
  args = p.parse_args()
  args.out.mkdir(parents=True, exist_ok=True)
  if args.part == "tinygrad":
    tinygrad(args.frames or 30, args.out)
    return 0
  models = {name: OnnxDriver(str(ONNX[name]), providers=["CPUExecutionProvider"]) for name in args.models}
  if args.part == "drive":
    drive(models, args.frames or 600, args.out)
  else:
    turns(models, args.out)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
