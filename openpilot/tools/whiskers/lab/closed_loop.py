#!/usr/bin/env python3
"""Does the model make the turn when it does the steering? Closed loop, on recorded video of real intersections.

route_eval.py asks what the model plans while the car goes where a human drove it. Here the model's own steering output
moves a simulated car, through WhiskersPilot's curvature limits and a steering delay, and every recorded picture is
reprojected to where that car really is. So the model has to live with its own errors, turn after turn:

  correct   the route the driver took
  none      no route: how often the scene alone is enough

A turn counts as made when the car stays within reach of the driver's path and ends up on the same road, facing the
same way. Without a route a model may well choose another, equally legal way.

What this is not: the speed is the driver's, other cars don't react, steering is perfect apart from its delay (the
Sonata's motor has a torque limit), and the reprojection treats everything below the horizon as flat road, so it is only
good for a few meters around the driven path.

  WHISKERS_LAB=... python -m openpilot.tools.whiskers.lab.closed_loop --turns 40
Results on comma5k are confidential under its license: they are written to $WHISKERS_LAB/results, keep them there.
"""
import argparse
import json
import math
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.common.transformations.camera import view_frame_from_device_frame
from openpilot.common.transformations.coordinates import LocalCoord
from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE, calib_from_medmodel, calib_from_sbigmodel
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
from openpilot.selfdrive.navigation.odin import encode_nav_instruction
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.renderer import MapRenderer
from openpilot.selfdrive.navigation.route import HEADING_HALF_WINDOW, METERS_PER_DEGREE, RouteTracker
from openpilot.selfdrive.navigation.tiles import RemoteTiles
from openpilot.tools.whiskers.lab.driver import DEFAULT_ACTION_T, OnnxDriver, video_planes, wrap_degrees
from openpilot.tools.whiskers.lab.route_eval import CONTEXT, MODELS, routes_for, video
from openpilot.tools.whiskers.lab.segments import LAB, Segment, fetch, load

CAMERA_HEIGHT = 1.25
CAMERA_AHEAD = 1.5           # meters from the rear axle, which follows the curvature, to the camera
STEER_DELAY = 5              # model frames from the camera to the wheels: what DEFAULT_ACTION_T tells the model to expect
BEFORE, AFTER = 60, 200      # frames of closed loop before the turn starts and at most after it
SETTLE = 40                  # frames to keep going once the driver has finished turning
OFF_PATH, OFF_HEADING = 4.0, 40.0  # farther than this from the driver the pictures mean nothing: it went another way
MADE_OFFSET, MADE_HEADING = 3.0, 15.0  # at the end: in the right road, along it


class Reproject:
  """A recorded camera picture, seen from a car a little off the recorded one's pose, as the model's input."""

  def __init__(self, rpy: np.ndarray, intrinsics: np.ndarray, wide: bool, width: int, height: int):
    w, h = MEDMODEL_INPUT_SIZE
    x, y = np.meshgrid(np.arange(w), np.arange(h))
    pixels = np.stack((x, y, np.ones_like(x)))
    calib_from_model = calib_from_sbigmodel if wide else calib_from_medmodel
    self.size = (width, height)
    self.camera_from_calib = intrinsics @ view_frame_from_device_frame @ rot_from_euler(np.asarray(rpy, dtype=np.float64))
    self.rays = [calib_from_model @ p.reshape(3, -1) for p in (pixels, pixels[:, 0::2, 0::2])]  # luma, chroma

  def _sample(self, plane: np.ndarray, rays: np.ndarray, shape: tuple[int, int], forward: float, right: float, yaw: float, scale: int):
    c, s = math.cos(yaw), math.sin(yaw)
    down = np.maximum(rays[2], 0.0) / CAMERA_HEIGHT  # rays below the horizon meet the road, the rest are far away
    seen = self.camera_from_calib @ np.stack((c * rays[0] - s * rays[1] + forward * down, s * rays[0] + c * rays[1] + right * down, rays[2]))
    z = np.maximum(seen[2], 1e-6)
    width, height = self.size[0] // scale, self.size[1] // scale
    column = np.clip(np.round(seen[0] / z / scale), 0, width - 1).astype(np.int64)
    row = np.clip(np.round(seen[1] / z / scale), 0, height - 1).astype(np.int64)
    return plane.ravel()[row * width + column].reshape(shape)

  def __call__(self, planes, forward: float = 0.0, right: float = 0.0, yaw: float = 0.0) -> np.ndarray:
    """yaw is clockwise, like the other angles here."""
    w, h = MEDMODEL_INPUT_SIZE
    luma = self._sample(planes[0], self.rays[0], (h, w), forward, right, yaw, 1)
    u, v = (self._sample(p, self.rays[1], (h // 2, w // 2), forward, right, yaw, 2) for p in planes[1:])
    return np.stack((luma[0::2, 0::2], luma[1::2, 0::2], luma[0::2, 1::2], luma[1::2, 1::2], u, v))


class Track:
  """The driver's path on flat ground, x north and y east, with headings clockwise from north."""

  def __init__(self, seg: Segment):
    ned_from_ecef = LocalCoord.from_ecef(seg.position[0]).ned2ecef_matrix.T
    self.xy = ((seg.position - seg.position[0]) @ ned_from_ecef.T)[:, :2]
    forward = (ned_from_ecef @ seg.ecef_from_device @ rot_from_euler(seg.rpy))[:, :2, 0]
    self.yaw = np.unwrap(np.arctan2(forward[:, 1], forward[:, 0]))
    velocity = (seg.velocity @ ned_from_ecef.T)[:, :2]
    self.speed = np.maximum((velocity * np.column_stack((np.cos(self.yaw), np.sin(self.yaw)))).sum(axis=1), 0.0)
    self.lonlat = seg.geodetic()

  def relative(self, frame: int, xy: np.ndarray, yaw: float) -> tuple[float, float, float]:
    """(forward, right, yaw) of a pose as seen from the driver's pose at a frame."""
    c, s = math.cos(self.yaw[frame]), math.sin(self.yaw[frame])
    dx, dy = xy - self.xy[frame]
    return c * dx + s * dy, -s * dx + c * dy, yaw - self.yaw[frame]

  def offset(self, frame: int, xy: np.ndarray) -> float:
    """Meters to the right of the driver's path, wherever along it the nearest point is."""
    low = max(frame - 60, 0)
    near = low + int(np.argmin(((self.xy[low:frame + 60] - xy) ** 2).sum(axis=1)))
    return self.relative(near, xy, 0.0)[1]

  def geodetic(self, frame: int, xy: np.ndarray) -> tuple[float, float]:
    (longitude, latitude), (north, east) = self.lonlat[frame], xy - self.xy[frame]
    return longitude + east / METERS_PER_DEGREE / math.cos(math.radians(latitude)), latitude + north / METERS_PER_DEGREE


class Car:
  """The rear axle follows the commanded curvature, through WhiskersPilot's limits and the steering delay."""

  def __init__(self, xy: np.ndarray, yaw: float, curvature: float):
    self.yaw, self.curvature = yaw, curvature
    self.rear = xy - CAMERA_AHEAD * np.array([math.cos(yaw), math.sin(yaw)])
    self.pending = deque([curvature] * STEER_DELAY)

  @property
  def camera(self) -> np.ndarray:
    return self.rear + CAMERA_AHEAD * np.array([math.cos(self.yaw), math.sin(self.yaw)])

  def step(self, wanted: float, speed: float):
    self.pending.append(wanted)
    target = self.pending.popleft()
    for _ in range(round(DT_MDL / DT_CTRL)):
      self.curvature = clip_curvature(speed, self.curvature, target, 0.0)[0]
      self.yaw += speed * self.curvature * DT_CTRL
      self.rear = self.rear + speed * DT_CTRL * np.array([math.cos(self.yaw), math.sin(self.yaw)])


def turn_end(track: Track, start: int, change: float) -> int:
  """The frame a little after the driver has finished turning."""
  stop = min(start + AFTER, len(track.yaw) - 1)
  turned = np.degrees(track.yaw - track.yaw[start]) * math.copysign(1, change)
  for f in range(start, stop - 10):
    if turned[f] > 0.7 * abs(change) and abs(turned[f + 10] - turned[f]) < 1.5:
      return min(f + SETTLE, stop)
  return stop


def prepare(turn: dict):
  seg = load(fetch(turn["segment"]))
  begin, start = turn["frame"] - BEFORE - CONTEXT, turn["frame"] - BEFORE
  if begin < 0 or turn["frame"] + 60 >= len(seg.t):
    return None
  track = Track(seg)
  end = turn_end(track, turn["frame"], turn["change"])
  names = ("fcamera.hevc", "ecamera.hevc" if seg.has_wide else "fcamera.hevc")
  raw = [[planes for _, *planes in video_planes(str(seg.path / n), start, end + 1)] for n in dict.fromkeys(names)]
  if any(len(r) <= end - start for r in raw):
    return None
  return seg, track, begin, start, end, video(seg, begin, start), raw


def drive(model: OnnxDriver, renderer: MapRenderer, prepared, route: np.ndarray | None, corner_m: float, change: float) -> dict:
  seg, track, begin, start, end, context, raw = prepared
  cameras = [Reproject(seg.rpy, seg.cameras.narrow_road.intrinsics, False, *seg.size),
             Reproject(seg.rpy, (seg.cameras.wide_road if seg.has_wide else seg.cameras.narrow_road).intrinsics, True, *seg.size)]
  tracker = RouteTracker(route, float(model.metadata.get("nav_heading_half_window", HEADING_HALF_WINDOW))) if route is not None else None
  mode, include_destination = model.metadata.get("nav_distance_mode", "linear"), model.metadata.get("nav_include_destination") == "1"

  def nav(position):
    if tracker is None:
      return None, None
    progress = tracker.project(*position)
    image, valid = renderer.render(*tracker.pose(progress), route)
    remaining = corner_m - progress
    maneuver = ("turn", "right" if change > 0 else "left", remaining) if remaining > -10 else ("arrive", "", tracker.distance[-1] - progress)
    vector = encode_nav_instruction(*maneuver, valid=valid, distance_mode=mode, include_destination=include_destination)
    return (image.astype(np.float32) if valid else None), vector

  def curvature_of(outputs, speed):  # as modeld's get_action_from_model
    return float(outputs["action"][0, 0]) / max(2.5, speed) ** 2

  model.reset()
  outputs = {}
  for k, image in enumerate(context):  # the seconds before, as they were driven
    nav_map, vector = nav(track.lonlat[begin + k])
    outputs = model.step(image, DEFAULT_ACTION_T, nav_map=nav_map, navigation=vector)
  recent = slice(start - 5, start + 1)
  speed = float(track.speed[start])
  car = Car(track.xy[start], float(track.yaw[start]), float(np.gradient(track.yaw[recent]).mean() / DT_MDL / max(speed, 1.0)))
  wanted, history, reason = car.curvature, [], "end"
  for f in range(start, end + 1):
    forward, right, yaw = track.relative(f, car.camera, car.yaw)
    offset = track.offset(f, car.camera)
    history.append((f, offset, math.degrees(yaw), car.curvature, float(track.speed[f])))
    if abs(offset) > OFF_PATH or abs(math.degrees(yaw)) > OFF_HEADING:
      reason = "left the path"
      break
    image = np.stack([camera(planes[f - start], forward, right, yaw) for camera, planes in zip(cameras, (raw[0], raw[-1]), strict=True)])
    nav_map, vector = nav(track.geodetic(f, car.camera))
    outputs = model.step(image, DEFAULT_ACTION_T, nav_map=nav_map, navigation=vector)
    speed = max(float(track.speed[f]) - 0.5 * forward, 0.0)  # keep pace with the driver
    if speed > 0.3:
      wanted = curvature_of(outputs, speed)
    car.step(wanted, speed)
  h = np.array(history)
  made = reason == "end" and abs(h[-1, 1]) < MADE_OFFSET and abs(h[-1, 2]) < MADE_HEADING
  return {"made": bool(made), "reason": reason, "seconds": round(len(h) * DT_MDL, 1), "offset_max": float(np.abs(h[:, 1]).max()),
          "offset_end": float(h[-1, 1]), "heading_end": float(h[-1, 2]), "history": np.round(h, 4).tolist()}


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--turns", type=int, default=40)
  p.add_argument("--models", nargs="+", default=[f"stock={MODELS / 'driving_supercombo.onnx'}", f"knav={MODELS / 'driving_knav.onnx'}"])
  p.add_argument("--out", default="closed_loop")
  args = p.parse_args()

  models = {name: OnnxDriver(path) for name, path in (m.split("=", 1) for m in args.models)}
  renderer = MapRenderer(PMTiles(RemoteTiles((LAB / "tiles_source.txt").read_text())))
  every = json.loads((LAB / "turns.json").read_text())
  sides = [[t for t in every if t["change"] < 0], [t for t in every if t["change"] > 0]]
  turns = iter([t for pair in zip(*sides, strict=False) for t in pair])  # balanced left/right
  results = LAB / "results"
  results.mkdir(parents=True, exist_ok=True)
  rows, used = [], 0
  with ThreadPoolExecutor(1) as pool:
    queue = deque((t, pool.submit(prepare, t)) for _, t in zip(range(2), turns, strict=False))  # raw video is big: only one ahead
    while queue and used < args.turns:
      turn, future = queue.popleft()
      if (following := next(turns, None)) is not None:
        queue.append((following, pool.submit(prepare, following)))
      try:
        prepared = future.result()
      except Exception as e:
        print("skipping", turn["segment"], type(e).__name__, str(e)[:100], flush=True)
        continue
      found = routes_for(prepared[0], turn, renderer) if prepared is not None else None
      if found is None or "mirrored" not in found[0]["routes"]:  # the same turns as route_eval.py
        continue
      info, change = found
      used += 1
      for name, model in models.items():
        for condition in ("none", "correct") if model.takes_route else ("none",):
          result = drive(model, renderer, prepared, info["routes"].get(condition), info["corner_m"], change)
          rows.append({"model": name, "condition": condition, "segment": turn["segment"], "change": float(wrap_degrees(change)), **result})
      print(f"{used}/{args.turns} {turn['segment'][:8]} {'right' if change > 0 else 'left '} " +
            " ".join(f"{r['model']}:{r['condition']}={'made' if r['made'] else r['reason']}({r['offset_max']:.1f}m)"
                     for r in rows if r["segment"] == turn["segment"]), flush=True)
      (results / f"{args.out}.json").write_text(json.dumps({"models": args.models, "rows": rows}))
  print(f"{'model|route':20s} {'n':>3s} {'made it':>8s} {'offset, median of the largest':>30s}")
  for key in dict.fromkeys((r["model"], r["condition"]) for r in rows):
    chosen = [r for r in rows if (r["model"], r["condition"]) == key]
    made = [r["offset_max"] for r in chosen if r["made"]]
    print(f"{'|'.join(key):20s} {len(chosen):3d} {len(made) / len(chosen):8.0%} {np.median(made) if made else math.nan:28.2f} m")


if __name__ == "__main__":
  main()
