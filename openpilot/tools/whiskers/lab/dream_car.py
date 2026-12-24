#!/usr/bin/env python3
"""Put a stopped car into ten seconds of your own drive, and let comma's world model continue from there.

  python -m openpilot.tools.whiskers.lab.dream_car $WHISKERS_LAB/drives/<drive>--3 --start 20 --dry-run   # only paint the car in, on any computer
  python -m openpilot.tools.whiskers.lab.dream_car $WHISKERS_LAB/drives/<drive>--3 --start 20             # and dream, on the graphics card

A car is painted onto the road where it would be if it stood still ahead, in every picture the world model is given: the recent ones and the
ones that say where the drive is heading. The model dreams the ten seconds between from the car's recorded motion. The question is whether the
painted car stays in the dream and comes closer, because only then can this simulator rehearse a stopped car. It writes dream_car.png and
dream_car.json to $WHISKERS_LAB/results. The car is a plain box with lamps: it is a test of the idea, not a picture of a real one.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from openpilot.common.transformations.camera import view_frame_from_device_frame
from openpilot.common.transformations.model import get_warp_matrix, medmodel_intrinsics, sbigmodel_intrinsics
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.driver import _sample_index
from openpilot.tools.whiskers.lab.modelrun import camera_of

FUTURE, FPS = 5, 5  # as in openpilot.distill/rl
WIDTH, HEIGHT = 256, 128
CAMERA_HEIGHT = 1.22  # m above the road
CAR_WIDTH, CAR_HEIGHT = 1.8, 1.45  # m
NEAREST = 3.0  # m: nearer than this the box is the whole picture


def project(intrinsics: np.ndarray, distance: float, right: float, down: float) -> tuple[float, float]:
  """A point in the calibrated frame (forward, right, down) to a pixel of the 256x128 view."""
  view = view_frame_from_device_frame @ np.array([distance, right, down])
  u, v, w = np.diag([0.5, 0.5, 1.0]) @ intrinsics @ view
  return float(u / w), float(v / w)


def car_box(intrinsics: np.ndarray, distance: float, offset: float = 0.0) -> tuple[int, int, int, int]:
  left, bottom = project(intrinsics, distance, offset - CAR_WIDTH / 2, CAMERA_HEIGHT)
  right, top = project(intrinsics, distance, offset + CAR_WIDTH / 2, CAMERA_HEIGHT - CAR_HEIGHT)
  return int(round(left)), int(round(top)), int(round(right)), int(round(bottom))


def paint(picture: np.ndarray, intrinsics: np.ndarray, distance: float) -> np.ndarray:
  """The picture with a car standing `distance` meters ahead."""
  out = picture.copy()
  if distance < NEAREST:
    return out
  x0, y0, x1, y1 = car_box(intrinsics, distance)
  w, h = x1 - x0, y1 - y0
  if w < 2 or h < 2:
    return out

  def fill(a, b, c, d, color):
    out[max(y0 + int(b * h), 0):max(y0 + int(d * h + 0.999), 0), max(x0 + int(a * w), 0):max(x0 + int(c * w + 0.999), 0)] = color
  fill(0.02, 0.92, 0.98, 1.00, (15, 15, 15))  # shadow and tires
  fill(0.00, 0.40, 1.00, 0.88, (70, 74, 82))  # body
  fill(0.12, 0.00, 0.88, 0.45, (60, 63, 70))  # cabin
  fill(0.18, 0.08, 0.82, 0.38, (25, 30, 38))  # rear window
  fill(0.04, 0.50, 0.22, 0.62, (200, 30, 25))  # lamps
  fill(0.78, 0.50, 0.96, 0.62, (200, 30, 25))
  fill(0.38, 0.66, 0.62, 0.76, (190, 190, 180))  # plate
  return out


def views(minute: library.Minute, start: float, count: int) -> tuple[np.ndarray, list, np.ndarray, list[tuple[float, float, float]]]:
  """count pictures at 5 Hz from `start` seconds, as the world model takes them (narrow and wide stacked in the last axis), and the car's motion."""
  road, wide = minute.video.get("road"), minute.video.get("wide")
  if road is None or wide is None or minute.log is None:
    raise ValueError("a minute with rlog, fcamera.hevc and ecamera.hevc is needed")
  messages = list(LogReader(str(minute.log), sort_by_time=True))
  cameras = camera_of(messages)
  rpy = next((np.array(m.extrinsicsCalibration.rpyCalib) for m in reversed(messages)
              if m.which() == "extrinsicsCalibration" and len(m.extrinsicsCalibration.rpyCalib) == 3), np.zeros(3))
  both = []
  for path, camera, big in ((road, cameras.narrow_road, False), (wide, cameras.wide_road, True)):
    w, h = library.video_size(path)
    matrix = get_warp_matrix(rpy, np.diag([w / camera.width, h / camera.height, 1.0]) @ camera.intrinsics, big) @ np.diag([2.0, 2.0, 1.0])
    index = _sample_index(matrix, WIDTH, HEIGHT, w, h)
    seen = []
    for i, (_, picture) in enumerate(library.pictures(path, 1 / FPS)):
      if i >= round(start * FPS):
        seen.append(picture.reshape(-1, 3)[index])
      if len(seen) == count:
        break
    if len(seen) < count:
      raise ValueError(f"the minute is too short: {len(seen)} of {count} pictures from {start} s")
    both.append(np.stack(seen))
  zero = library.start_time(messages)
  speed = [((m.logMonoTime - zero) * 1e-9, m.carState.vEgo) for m in messages if m.which() == "carState"]
  turn = [((m.logMonoTime - zero) * 1e-9, m.deviceMotion.angularVelocityDevice.z) for m in messages if m.which() == "deviceMotion"]
  if not speed:
    raise ValueError("no carState in the log")
  times = start + np.arange(count) / FPS
  v = np.interp(times, *zip(*speed, strict=True))
  rate = np.interp(times, *zip(*turn, strict=True)) if turn else np.zeros(count)
  motions = [(float(v[i] / FPS), float(v[i] / FPS * np.sin(rate[i] / FPS / 2)), float(rate[i] / FPS)) for i in range(count)]
  return np.concatenate(both, axis=-1), messages, v, motions


def insert(real: np.ndarray, motions: list, distance: float) -> tuple[np.ndarray, np.ndarray]:
  """The pictures with the car in them, and how far away it is in each. `distance` is at the first picture."""
  travelled = np.concatenate(([0.0], np.cumsum([m[0] for m in motions[1:]])))
  gaps = distance - travelled
  out = real.copy()
  for i, gap in enumerate(gaps):
    out[i, ..., :3] = paint(real[i, ..., :3], medmodel_intrinsics, float(gap))
    out[i, ..., 3:] = paint(real[i, ..., 3:], sbigmodel_intrinsics, float(gap))
  return out, gaps


def kept(dreamed: np.ndarray, painted: np.ndarray, plain: np.ndarray, gaps: np.ndarray) -> list[float]:
  """Per dreamed picture, 0 to 1: how much nearer the dream is to the picture with the car than to the one without, where the car should be."""
  out = []
  for frame, with_car, without, gap in zip(dreamed, painted, plain, gaps, strict=True):
    x0, y0, x1, y1 = car_box(medmodel_intrinsics, float(max(gap, NEAREST)))
    box = (slice(max(y0, 0), min(y1, HEIGHT)), slice(max(x0, 0), min(x1, WIDTH)), slice(0, 3))
    if frame[box].size == 0:
      continue
    near = np.abs(frame[box].astype(float) - with_car[box]).mean()
    far = np.abs(frame[box].astype(float) - without[box]).mean()
    out.append(round(float(far / max(near + far, 1e-6)), 2))
  return out


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("minute", type=Path, help="a folder with rlog, fcamera.hevc and ecamera.hevc")
  p.add_argument("--start", type=float, default=0.0, help="seconds into the minute")
  p.add_argument("--seconds", type=float, default=10.0, help="how long to dream")
  p.add_argument("--beyond", type=float, default=8.0, help="meters the car is still ahead at the end")
  p.add_argument("--steps", type=int, default=15)
  p.add_argument("--history", type=int, default=9, help="real pictures before the dream, for --dry-run (the model says its own)")
  p.add_argument("--dry-run", action="store_true", help="only paint the car in and write the pictures")
  p.add_argument("--out", type=Path, default=library.LAB / "results")
  args = p.parse_args(argv)
  found = library.minutes(args.minute)
  if not found:
    p.error(f"no drive minute in {args.minute}")
  world = None
  if not args.dry_run:
    from openpilot.tools.whiskers.lab.worldmodel_check import WorldModel
    world = WorldModel()
  history = world.history if world else args.history
  frames = round(args.seconds * FPS)
  count = history + frames + FUTURE
  plain, _, speeds, motions = views(found[0], args.start, count)
  distance = float(sum(m[0] for m in motions[1:])) + args.beyond
  painted, gaps = insert(plain, motions, distance)
  args.out.mkdir(parents=True, exist_ok=True)
  summary = {"seconds": args.seconds, "history": history, "car_at_start_of_dream_m": round(float(gaps[history]), 1),
             "car_at_end_m": round(float(gaps[history + frames - 1]), 1), "speed_mph": round(float(speeds[history]) * 2.23694, 1)}
  truth = painted[history:history + frames]
  if world is None:
    right = truth
  else:
    right, usual = world.dream(painted, motions[history:history + frames], args.steps)
    share = kept(right, truth, plain[history:history + frames], gaps[history:history + frames])
    summary |= {"seconds_per_picture": round(usual, 2), "car_kept": share,
                "car_kept_to_the_end": bool(share) and float(np.mean(share[-10:])) > 0.5}
  stack = lambda x: np.vstack((x[..., :3], x[..., 3:]))  # noqa: E731
  sheet = np.vstack([np.hstack((stack(plain[history + i]), stack(truth[i]), stack(right[i]))) for i in range(0, frames, 5)])
  (args.out / "dream_car.jpg").write_bytes(library.jpeg(sheet, sheet.shape[1]))
  library.write_json(args.out / "dream_car.json", summary)
  print(summary)
  print(args.out / "dream_car.jpg")
  if world is not None and not summary["car_kept_to_the_end"]:
    print("Stop here: the world model painted the car away, so it can't rehearse a stopped car this way.")
  return 0


if __name__ == "__main__":
  sys.exit(main())
