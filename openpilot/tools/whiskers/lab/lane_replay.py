#!/usr/bin/env python3
"""Drives a recorded drive again, with and without Stay Between the Lines and Keep Right Without Lines, and says how close to the lines the car comes,
and where in the road it is without them.

The real driving model looks at the recorded video, and steers a car that may leave the recorded line: every picture is shifted to where that car is.
The car answers a CHANGE of the steering late, like the real one, so with nothing changed it drives what was recorded. While the driver steers,
changes lanes, turns or has it off, the simulated cars sit on the recorded line. Stretches with a turn signal are scored apart.

  python -m openpilot.tools.whiskers.lab.lane_replay run OUT.npz DRIVES/00000003--54b391e488 --minutes 9-11
  python -m openpilot.tools.whiskers.lab.lane_replay run OUT.npz ... --model knav --cars '[{"on": false}, {}, {"LINE_MARGIN": 0.5}]'
  python -m openpilot.tools.whiskers.lab.lane_replay run OUT.npz ... --cars '[{"keep_right": false}, {}]'
  python -m openpilot.tools.whiskers.lab.lane_replay score OUT.npz... [--crossings]
  python -m openpilot.tools.whiskers.lab.lane_replay picture OUT.npz DRIVES/00000003--54b391e488 13:53.0 FOLDER

A drive is its minutes' folders, each with rlog.zst, fcamera.hevc and ecamera.hevc. It needs a graphics card for onnxruntime, or patience.
What it can't show: how the tires answer, and how the driver would have. The video is of your roads: keep it, the results and the pictures to yourself.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np

DT = 0.05
HALF_WIDTH = 0.93     # m, as in lane_guard.py
CAMERA_AHEAD = 1.6    # m from the car's center to the camera
WARMUP = 80           # frames the model needs before what it says counts
DELAY, LAG = 0.33, 0.12  # s; the Sonata's answer, measured on its first drives
GAIN = 0.95              # and how much of the asked change it does
SETTLED = 30          # frames after the driver lets go, before anything is scored
TURN = 0.02           # 1/m; from here it is a turn at a junction, which the model wouldn't take here without the route
BOTH = [{"on": False}, {}]

COLUMNS = ("frame", "v", "y", "heading", "model", "added", "asked", "recorded_asked", "left", "right", "left_prob", "right_prob",
           "recorded_left", "recorded_right", "recorded_left_prob", "recorded_right_prob", "alone", "curvature", "minute", "index", "signal", "kept",
           "recorded_edge_left", "recorded_edge_right")
C = {name: i for i, name in enumerate(COLUMNS)}


class Car:
  """The recorded car, plus what a change of the asked curvature does to it: later, by a delay and a lag."""

  def __init__(self, delay: float = DELAY, lag: float = LAG):
    self.steps, self.lag = round((delay + 0.06) / DT), lag  # 60 ms from the picture to the steering
    self.reset()

  def reset(self) -> None:
    self.y = self.heading = self.curvature = 0.0  # against the recorded line, to the right positive
    self.queue = deque([0.0] * self.steps)

  @property
  def camera(self) -> float:
    return self.y + CAMERA_AHEAD * self.heading

  def update(self, changed: float, v: float) -> None:
    self.queue.append(changed * GAIN)
    self.curvature += (self.queue.popleft() - self.curvature) * DT / (self.lag + DT)
    self.heading += v * self.curvature * DT
    self.y += v * math.sin(self.heading) * DT


class Video:
  """One camera's minute, a frame after the other."""

  def __init__(self, path: Path, size: tuple[int, int], pixels: str = "yuv420p"):
    import av
    self.container = av.open(str(path))
    self.stream = self.container.streams.video[0]
    self.stream.codec_context.thread_type = "AUTO"
    self.frames, self.pixels = self.container.decode(self.stream), pixels
    self.index, self.frame = -1, None

  def get(self, index: int) -> bytes | None:
    while self.index < index:
      self.frame = next(self.frames, None)
      self.index += 1
      if self.frame is None:
        return None
    return self.frame.to_ndarray(format=self.pixels).tobytes()

  def close(self) -> None:
    self.container.close()


def minutes_of(drive: str, wanted: str | None) -> list[tuple[int, Path]]:
  path = Path(drive)
  found = sorted((int(p.name.rsplit("--", 1)[1]), p) for p in path.parent.glob(path.name + "--*") if p.name.rsplit("--", 1)[1].isdigit())
  if wanted:
    first, _, last = wanted.partition("-")
    found = [(n, p) for n, p in found if int(first) <= n <= int(last or first)]
  return found


def read_minute(folder: Path):
  """(what the car did, one dict per picture, and the cameras)"""
  from openpilot.common.transformations.camera import DEVICE_CAMERAS
  from openpilot.tools.lib.logreader import LogReader
  now = {"v": 0.0, "asked": 0.0, "curvature": 0.0, "on": False, "hands": False, "signal": 0, "hazards": False,
         "rpy": [0.0] * 3, "height": 1.22, "delay": 0.3, "roll": 0.0}
  rows: list[dict] = []
  narrow, wide = {}, {}
  device = sensor = ""
  for m in LogReader(str(folder / "rlog.zst")):
    which = m.which()
    if which == "carState":
      now |= {"v": m.carState.vEgo, "hands": m.carState.steeringPressed, "signal": m.carState.rightBlinker * 1 - m.carState.leftBlinker * 1,
              "hazards": m.carState.leftBlinker and m.carState.rightBlinker}
    elif which == "controlsState":
      now |= {"asked": m.controlsState.desiredCurvature, "curvature": m.controlsState.curvature}
    elif which == "carControl":
      now["on"] = m.carControl.latActive
    elif which == "extrinsicsCalibration":
      now["rpy"], height = list(m.extrinsicsCalibration.rpyCalib), list(m.extrinsicsCalibration.height)
      now["height"] = height[0] if height else now["height"]
    elif which == "vehicleParameters":
      now["roll"] = m.vehicleParameters.roll
    elif which == "lateralDelay":
      now["delay"] = m.lateralDelay.lateralDelay
    elif which == "narrowRoadEncodeIdx":
      narrow[m.narrowRoadEncodeIdx.frameId] = m.narrowRoadEncodeIdx.segmentId
    elif which == "wideRoadEncodeIdx":
      wide[m.wideRoadEncodeIdx.frameId] = m.wideRoadEncodeIdx.segmentId
    elif which == "deviceState":
      device = str(m.deviceState.deviceType)
    elif which == "narrowRoadCameraState":
      sensor = str(m.narrowRoadCameraState.sensor)
    elif which == "modelV2" and len(m.modelV2.laneLines) == 4:
      v = m.modelV2
      rows.append(now | {"frame": v.frameId, "wide": v.frameIdExtra, "changing": v.meta.laneChangeState.raw > 1,  # not while it only waits
                         "lines": (v.laneLines[1].y[0], v.laneLines[2].y[0]), "probs": (v.laneLineProbs[1], v.laneLineProbs[2]),
                         "edges": (v.roadEdges[0].y[0], v.roadEdges[1].y[0])})
  rows = [r | {"narrow_index": narrow[r["frame"]], "wide_index": wide[r["wide"]]} for r in rows if r["frame"] in narrow and r["wide"] in wide]
  return rows, DEVICE_CAMERAS[(device, sensor)] if rows else None


class Driver:
  """One simulated car with a driving model's memory and a guard of its own."""

  def __init__(self, options: dict, model):
    from openpilot.cereal import log
    from openpilot.selfdrive.modeld.fill_model_msg import PublishState
    from openpilot.whiskers.keep_right import KeepRight
    from openpilot.whiskers.lane_guard import LaneGuard
    options = dict(options)
    self.keeper = KeepRight() if options.pop("keep_right", True) else None
    self.guard = LaneGuard(options.pop("on", True), options.pop("room", False))
    self.car = Car(options.pop("delay", DELAY), options.pop("lag", LAG))
    self.constants = {name: tuple(value) if isinstance(value, list) else value for name, value in options.items()}
    model.reset()
    self.state, self.action, self.published = model.state, log.ModelDataV2.Action(), PublishState()
    self.asked = self.driven = 0.0
    self.last: float | None = None
    self.rows: list[tuple] = []

  def look(self, now: dict, v_added, pictures, cameras, model) -> None:
    """One picture. v_added: the curvature that was asked for in the recording, with this picture."""
    from openpilot.cereal import messaging
    from openpilot.common.transformations.model import calib_from_medmodel, calib_from_sbigmodel
    from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
    from openpilot.selfdrive.modeld.fill_model_msg import fill_model_msg
    from openpilot.selfdrive.modeld.modeld import get_action_from_model
    from openpilot.whiskers import lane_guard
    v = max(now["v"], 0.1)
    recorded = seen_from(self.car, now["rpy"], now["height"])
    images = np.stack([model_image(picture, camera.intrinsics @ recorded @ frame, camera.width, camera.height) for picture, camera, frame in
                       zip(pictures, (cameras.narrow_road, cameras.wide_road), (calib_from_medmodel, calib_from_sbigmodel), strict=True)])
    lat_t = now["delay"] + 1.5 * DT
    model.state = self.state
    outputs = model.step(images, (lat_t, 0.5))
    self.state = model.state
    self.action = get_action_from_model(outputs, self.action, lat_t, 0.5, v)
    message = messaging.new_message("modelV2")
    fill_model_msg(message, outputs, self.action, self.published, now["frame"], now["wide"], now["frame"], 0.0, 0, 0.0, True)
    view = message.modelV2.as_reader()

    before = {name: getattr(lane_guard, name) for name in self.constants}
    try:
      for name, value in self.constants.items():
        setattr(lane_guard, name, value)
      added = self.guard.update(view, v, now["alone"] and not now["signal"])
    finally:
      for name, value in before.items():
        setattr(lane_guard, name, value)

    if now["alone"] and self.last is not None:
      self.driven = self.last + self.car.curvature
    else:
      self.driven = now["curvature"]
    kept = self.keeper.update(view, v, self.driven, now["alone"] and not now["signal"]) if self.keeper else 0.0
    self.last = now["curvature"]

    camera, heading = self.car.camera, self.car.heading
    if now["alone"]:
      for _ in range(5):  # controlsd runs five times per picture
        self.asked, _limited = clip_curvature(v, self.asked, self.action.desiredCurvature + added + kept, now["roll"])
      self.car.update(self.asked - v_added, v)
    else:
      self.asked = now["asked"]
      self.car.reset()
    self.rows.append((now["frame"], v, camera, heading, self.action.desiredCurvature, added * max(v, lane_guard.SPEED[0]) ** 2, self.asked, v_added,
                      view.laneLines[1].y[0], view.laneLines[2].y[0], view.laneLineProbs[1], view.laneLineProbs[2], *now["lines"], *now["probs"],
                      now["alone"], now["curvature"], now["minute"], now["index"], now["signal"], kept * max(v, 6.0) ** 2, *now["edges"]))


def seen_from(car: Car, rpy, height: float) -> np.ndarray:
  """From a direction in which this car looks at the road, to where the recorded camera has that piece of road."""
  from openpilot.common.transformations.camera import view_frame_from_device_frame
  from openpilot.common.transformations.orientation import rot_from_euler
  cos, sin = math.cos(car.heading), math.sin(car.heading)
  moved = np.array([[cos, -sin, 0], [sin, cos, car.camera / height], [0, 0, 1.0]])
  return view_frame_from_device_frame @ rot_from_euler(np.array(rpy)) @ moved


_GRIDS: dict[tuple[int, int], np.ndarray] = {}


def sample(plane: np.ndarray, matrix: np.ndarray, out: tuple[int, int], size: tuple[int, int]) -> np.ndarray:
  """The nearest pixels, as the compiled warp takes them."""
  if out not in _GRIDS:
    x, y = np.meshgrid(np.arange(out[0], dtype=np.float32), np.arange(out[1], dtype=np.float32))
    _GRIDS[out] = np.stack((x.ravel(), y.ravel(), np.ones(x.size, np.float32)))
  p = matrix.astype(np.float32) @ _GRIDS[out]
  x = np.clip(np.rint(p[0] / p[2]), 0, size[0] - 1).astype(np.int32)
  y = np.clip(np.rint(p[1] / p[2]), 0, size[1] - 1).astype(np.int32)
  return plane[y * size[0] + x].reshape(out[1], out[0])


def model_image(picture: bytes, matrix: np.ndarray, width: int, height: int) -> np.ndarray:
  """The driving model's view of a yuv420p picture, 6x128x256."""
  from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE
  from openpilot.tools.whiskers.lab.driver import UV_SCALE
  w, h = MEDMODEL_INPUT_SIZE
  flat, n = np.frombuffer(picture, np.uint8), width * height
  luma = sample(flat[:n], matrix, (w, h), (width, height))
  chroma = [sample(flat[n + k * n // 4:][:n // 4], matrix * UV_SCALE, (w // 2, h // 2), (width // 2, height // 2)) for k in (0, 1)]
  return np.stack((luma[0::2, 0::2], luma[1::2, 0::2], luma[0::2, 1::2], luma[1::2, 1::2], *chroma))


def run(args) -> int:
  from openpilot.selfdrive.modeld.helpers import MODELS_DIR
  from openpilot.tools.whiskers.lab.driver import OnnxDriver
  from openpilot.whiskers.models import ROUTE_MODELS
  cars = json.loads(args.cars) if args.cars else BOTH
  minutes = minutes_of(args.drive, args.minutes)
  if not minutes:
    print(f"no minutes of {args.drive} here")
    return 1
  name = ROUTE_MODELS[args.model].file if args.model in ROUTE_MODELS else "driving_supercombo"
  model = OnnxDriver(str(MODELS_DIR / f"{name}.onnx"))
  drivers = [Driver(options, model) for options in cars]
  print(f"{args.model} on {model.provider}, {len(minutes)} minutes, {len(cars)} cars", flush=True)
  seen, started = 0, time.monotonic()
  for minute, folder in minutes:
    videos = [folder / f"{camera}camera.hevc" for camera in "fe"]
    rows, cameras = read_minute(folder) if all(v.is_file() for v in videos) else ([], None)
    if cameras is None or not any(r["on"] for r in rows):
      print(f"minute {minute}: never on, or not complete here", flush=True)
      seen = 0
      continue
    skip = max(next(i for i, r in enumerate(rows) if r["on"]) - WARMUP, 0) if seen < WARMUP else 0
    size = (cameras.narrow_road.width, cameras.narrow_road.height)
    narrow, wide = Video(videos[0], size), Video(videos[1], size)
    try:
      for i, now in enumerate(rows[skip:], skip):
        pictures = narrow.get(now["narrow_index"]), wide.get(now["wide_index"])
        if None in pictures:
          break
        seen += 1
        now["alone"] = bool(now["on"] and not (now["hands"] or now["hazards"] or now["changing"]) and seen > WARMUP and abs(now["asked"]) < TURN)
        now["minute"], now["index"] = minute, i
        for driver in drivers:  # what was asked for in the recording with this picture is in the next one's row
          driver.look(now, rows[min(i + 1, len(rows) - 1)]["asked"], pictures, cameras, model)
    finally:
      narrow.close()
      wide.close()
    print(f"minute {minute}: {len(rows) - skip} pictures, {time.monotonic() - started:.0f} s so far", flush=True)
  np.savez_compressed(args.out, rows=np.array([d.rows for d in drivers], np.float32), cars=json.dumps(cars), drive=Path(args.drive).name, model=args.model)
  return 0


def spans(mask: np.ndarray) -> list[tuple[int, int]]:
  edges = np.diff(np.concatenate(([0], mask.astype(int), [0])))
  return list(zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist(), strict=True))


def swings(y: np.ndarray, least: float = 0.05) -> int:
  """Changes of direction that are more than `least` m apart."""
  n, last, way = 0, float(y[0]), 0
  for q in y:
    if way >= 0 and q < last - least:
      n, way, last = n + (way != 0), -1, q
    elif way <= 0 and q > last + least:
      n, way, last = n + (way != 0), 1, q
    elif way:
      last = max(last, q) if way > 0 else min(last, q)
  return n


def gaps(rows: np.ndarray) -> np.ndarray:
  """m between the car's sides and the lines that the camera saw on the recorded drive, [frames, left and right]. nan without a line, negative over it."""
  y = rows[:, C["y"]]
  gap = np.stack((y - rows[:, C["recorded_left"]], rows[:, C["recorded_right"]] - y), axis=1) - HALF_WIDTH
  gap[rows[:, [C["recorded_left_prob"], C["recorded_right_prob"]]] < 0.5] = np.nan
  return gap


def without_lines(rows: np.ndarray, counts: np.ndarray) -> dict:
  """Where in the road the car is where the camera saw no line on the recorded drive, by the road's edges, each a second's middle value."""
  bare = counts & (rows[:, [C["recorded_left_prob"], C["recorded_right_prob"]]].max(axis=1) < 0.3) & (rows[:, C["v"]] > 5)
  room, over = [], []
  for a, b in spans(bare):
    if b - a > SETTLED + 20:
      edges = rows[a:b, [C["recorded_edge_left"], C["recorded_edge_right"]]]
      left, right = np.median(np.lib.stride_tricks.sliding_window_view(edges, 21, axis=0), axis=2).T
      y = rows[a + 10:b - 10, C["y"]]
      room += (right - y - HALF_WIDTH)[SETTLED:].tolist()
      over += ((left + right) / 2 - y + HALF_WIDTH)[SETTLED:].tolist()
  if not room:
    return {}
  return {"seconds": round(len(room) * DT), "room_right_m": [round(float(v), 2) for v in np.percentile(room, (5, 50, 95))],
          "over_the_middle": round(float(np.mean(np.array(over) > 0)), 2)}


def score(rows: np.ndarray, signal: bool = False) -> dict:
  """What one car did while nobody steered, over all the drives in rows ([frames, columns]), without a turn signal or with one."""
  counts = (rows[:, C["alone"]] > 0) & ((rows[:, C["signal"]] != 0) == signal)
  out = {"minutes": 0.0, "crossings": [], "within_15cm_s": 0.0, "within_30cm_s": 0.0}
  middle: dict[str, list] = {"straight": [], "right curves": [], "left curves": []}
  jerk, moved, turned = [], [], 0
  gap = gaps(rows)
  for a, b in spans(counts):
    out["minutes"] += (b - a) * DT / 60
    if b - a <= SETTLED:
      continue
    part, near = rows[a + SETTLED:b], gap[a + SETTLED:b]
    least = np.fmin(near[:, 0], near[:, 1])
    out["within_15cm_s"] += float(np.sum(least < 0.15)) * DT
    out["within_30cm_s"] += float(np.sum(least < 0.30)) * DT
    for side, name in enumerate(("left", "right")):
      for c, d in spans(near[:, side] < 0):
        if d - c >= 3:
          out["crossings"].append({"side": name, "seconds": round((d - c) * DT, 2), "over_m": round(-float(near[c:d, side].min()), 2),
                                   "minute": int(part[c, C["minute"]]), "second": round(float(part[c, C["index"]]) * DT, 1)})
    width = near.sum(axis=1) + 2 * HALF_WIDTH
    bend = np.convolve(part[:, C["recorded_asked"]], np.ones(20) / 20, "same")
    lane = (width > 2.4) & (width < 4.5)
    for name, m in (("straight", np.abs(bend) < 0.0012), ("right curves", (bend > 0.0012) & (bend < 0.02)), ("left curves", (bend < -0.0012) & (bend > -0.02))):
      middle[name] += ((near[:, 1] - near[:, 0]) / 2)[lane & m].tolist()
    jerk += (np.abs(np.diff(part[:, C["asked"]] * part[:, C["v"]] ** 2)) / DT).tolist()
    moved += part[:, C["y"]].tolist()
    turned += swings(part[:, C["y"]])
  out["without_lines"] = without_lines(rows, counts)
  added = np.abs(rows[counts, C["added"]])
  out["left_of_middle_cm"] = {name: (round(float(np.mean(v)) * 100, 1), round(float(np.percentile(np.abs(v), 95)) * 100)) for name, v in middle.items() if v}
  out["jerk_95"] = round(float(np.percentile(jerk, 95)), 2) if jerk else 0.0
  out["swings_a_minute"] = round(turned / max(out["minutes"], 1e-6), 1)
  out["pushes_over_0.2"] = round(float(np.mean(added > 0.2)), 4) if len(added) else 0.0
  out["hardest_push"] = round(float(added.max(initial=0.0)), 2)
  out["moved_cm"] = round(float(np.median(np.abs(moved))) * 100) if moved else 0
  return out


def print_scores(args) -> int:
  results = [np.load(path) for path in args.results]
  cars = json.loads(str(results[0]["cars"]))
  if any(json.loads(str(z["cars"])) != cars for z in results):
    print("these runs compare different cars")
    return 1
  apart = np.zeros((1, len(COLUMNS)), np.float32)  # so that two runs never count as one stretch
  for k, options in enumerate(cars):
    s = score(np.concatenate([part for z in results for part in (z["rows"][k], apart)]), args.signal)
    over = {side: [c for c in s["crossings"] if c["side"] == side] for side in ("left", "right")}
    print(json.dumps(options))
    crossed = ", ".join(f"over the {side} line {len(c)} times, {sum(x['seconds'] for x in c):.1f} s" for side, c in over.items())
    print(f"  {s['minutes']:.1f} min alone | {crossed} | within 15 cm {s['within_15cm_s']:.0f} s, 30 cm {s['within_30cm_s']:.0f} s")
    middle = ", ".join(f"{name} {mean:+.0f} cm, {most} cm" for name, (mean, most) in s["left_of_middle_cm"].items())
    print(f"  left of the middle, and 95% of the time within: {middle}")
    print(f"  jerk {s['jerk_95']} m/s^3 (95%), {s['swings_a_minute']} swings a minute, pushes over 0.2 m/s^2 {s['pushes_over_0.2'] * 100:.1f}% of the time, " +
          f"hardest {s['hardest_push']} m/s^2, {s['moved_cm']} cm from the recorded line")
    if bare := s["without_lines"]:
      print(f"  without lines {bare['seconds']} s: room at the right {bare['room_right_m']} m (5, 50, 95%), its left side over the road's middle " +
            f"{bare['over_the_middle'] * 100:.0f}% of the time")
    if args.crossings:
      for c in sorted(s["crossings"], key=lambda x: -x["over_m"]):
        print(f"    {c['over_m']} m over the {c['side']} line for {c['seconds']} s, minute {c['minute']} +{c['second']} s")
  return 0


def picture(args) -> int:
  """The road camera's picture with where the car's sides go in the next three seconds. White: recorded, red: the first car, green: the last."""
  from PIL import Image, ImageDraw
  from openpilot.common.transformations.camera import view_frame_from_device_frame
  from openpilot.common.transformations.orientation import rot_from_euler
  z = np.load(args.result)
  minute, second = args.at.split(":")
  folder = Path(f"{args.drive}--{int(minute)}")
  rows, cameras = read_minute(folder)
  first = z["rows"][0]
  i = int(np.flatnonzero((first[:, C["minute"]] == int(minute)) & (first[:, C["index"]] >= float(second) / DT))[0])
  now = next(r for r in rows if r["frame"] == int(first[i, C["frame"]]))
  camera = cameras.narrow_road
  video = Video(folder / "fcamera.hevc", (camera.width, camera.height), "rgb24")
  try:
    pixels = video.get(now["narrow_index"])
  finally:
    video.close()
  if pixels is None:
    print("the video ends before that")
    return 1
  image = Image.frombytes("RGB", (camera.width, camera.height), pixels)
  draw = ImageDraw.Draw(image)
  ahead = first[i:i + 60]
  heading = np.concatenate(([0], np.cumsum(ahead[:-1, C["v"]] * ahead[:-1, C["curvature"]] * DT)))
  x = np.concatenate(([0], np.cumsum(ahead[:-1, C["v"]] * np.cos(heading[:-1]) * DT)))
  y = np.concatenate(([0], np.cumsum(ahead[:-1, C["v"]] * np.sin(heading[:-1]) * DT)))
  for color, offset in (((255, 255, 255), np.zeros(len(ahead))), ((255, 60, 60), ahead[:, C["y"]]), ((60, 255, 90), z["rows"][-1][i:i + 60, C["y"]])):
    for side in (-HALF_WIDTH, HALF_WIDTH):
      points = np.stack((x - np.sin(heading) * (offset + side), y + np.cos(heading) * (offset + side), np.full(len(x), now["height"])))
      p = camera.intrinsics @ view_frame_from_device_frame @ rot_from_euler(np.array(now["rpy"])) @ points[:, points[0] > 4]
      draw.line([tuple(q) for q in (p[:2] / p[2]).T], fill=color, width=4)
  Path(args.folder).mkdir(parents=True, exist_ok=True)
  image.save(Path(args.folder) / f"{Path(args.drive).name}_{int(minute)}_{float(second):.1f}.jpg", quality=85)
  return 0


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  commands = parser.add_subparsers(required=True)
  p = commands.add_parser("run", help="drive it again")
  p.add_argument("out")
  p.add_argument("drive", help="a minute's folder without its --number")
  p.add_argument("--minutes", help="such as 9 or 9-11; all of them without it")
  p.add_argument("--model", default="stock", help="stock, or a route model's name. A route model gets no map here")
  p.add_argument("--cars", help="JSON list, one simulated car each: on, keep_right, delay, lag, and lane_guard.py's constants. Without it: guard off, guard on")
  p.set_defaults(do=run)
  p = commands.add_parser("score", help="how close to the lines each car came")
  p.add_argument("results", nargs="+")
  p.add_argument("--crossings", action="store_true", help="say where")
  p.add_argument("--signal", action="store_true", help="the stretches with a turn signal on, instead of those without")
  p.set_defaults(do=print_scores)
  p = commands.add_parser("picture", help="both cars' way on the road camera's picture")
  p.add_argument("result")
  p.add_argument("drive")
  p.add_argument("at", help="minute:second")
  p.add_argument("folder")
  p.set_defaults(do=picture)
  args = parser.parse_args()
  return args.do(args)


if __name__ == "__main__":
  sys.exit(main())
