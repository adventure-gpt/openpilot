#!/usr/bin/env python3
"""Drives a recorded road again with the real driving model, and a car that answers to what it asks.

  python replay.py JOB.json          one drive, some stretches of it, one version of the software with its settings

A virtual Sonata starts where the real one was. From then on its speed and its place in the lane are its own: the driving model sees every recorded picture
from where the virtual car is (the picture is turned and shifted as the road's surface would look from there), the version's own LongitudinalPlanner and
steering code decide, and sonata_model.py answers. It writes the same signals as a real drive, so the same detectors and scores look at both.

The file has to run inside other versions of the repository, so it needs nothing of the pipeline.

What it can't know:
* Other cars drive as they did. A car ahead is at its recorded place, so following is not tested. A light turns green when the virtual car is where the
  real one was.
* The road is flat in the shifted picture, up to a meter or two: things that stand up lean a little.
* While the real driver steered, signaled or changed lanes the virtual car stays on the recorded line. While WhiskersPilot was off, it drives as recorded.
* After the real driver braked, it goes on by itself for up to HOLD seconds: that is how one sees whether the driver had to. A stop ends after two seconds
  with an invented press of the gas.
* Only the driving model, the planner, the lane guard and the limits on curvature run. The trial says if a change is somewhere else.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import numpy as np

DT = 0.05
WARM = 100  # frames on the recorded line, until the model knows the scene
HOLD = 15.0  # s
MOST_AHEAD = 1.5  # m that a picture is shifted forward
CAMERA_AHEAD = 1.6  # m from where the car turns to the camera
STEER_LAG, STEER_GAIN = 0.12, 0.95  # of the Sonata's answer to a change of curvature, from its drives
STEER_DELAY = 0.39  # s, with the 60 ms from the picture to the wheel
TURNS = 0.012  # 1/m, with the signal on
STOOD, PRESS = 2.0, 2.0  # s
SNAPSHOTS = ("radarState", "selfdriveState", "vehicleParameters", "controlsState")
EXTRA = ("navInstruction", "whiskersNavState", "whiskersRoadConditions", "whiskersMapInfo", "whiskersCarState", "deviceMotion")
SENT = Path("/media/drives")  # minutes that runner.py sent, where the recordings aren't all there
LOOK_EVERY, LOOK_TAKES = 5, 3  # pictures: how often the sign camera looks, and until it knows


def folder_of(data: Path, drive: str, minute: int) -> Path:
  """As on the device (drive--minute), or as in the archive (drive/files/minute)."""
  flat = data / f"{drive}--{minute}"
  sent = SENT / flat.name
  return flat if flat.is_dir() else sent if sent.is_dir() else data / drive / "files" / str(minute)


# *** pictures ***
class Frames:
  """One camera's frames, one after the other over several minutes."""

  def __init__(self, data: Path, drive: str, name: str, w: int, h: int):
    self.data, self.drive, self.name, self.w, self.h = data, drive, name, w, h
    self.size = w * h * 3 // 2
    self.process: subprocess.Popen | None = None
    self.minute, self.at = -1, -1
    self.kept: dict[tuple[int, int], np.ndarray] = {}

  def open(self, minute: int) -> None:
    self.close()
    try:
      from ffmpeg import BIN_DIR

      exe = os.path.join(BIN_DIR, "ffmpeg")
    except ImportError:
      exe = "ffmpeg"
    path = folder_of(self.data, self.drive, minute) / f"{self.name}.hevc"
    # comma's ffmpeg has no pipe output, so a named pipe
    # in a folder of its own: replays side by side can all be process number 1
    self.fifo = os.path.join(tempfile.mkdtemp(prefix="dream_", dir="/dev/shm"), self.name)
    os.mkfifo(self.fifo)
    command = [exe, "-y", "-v", "error", "-threads", "2", "-f", "hevc", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "yuv420p", "file:" + self.fifo]
    self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    opened = threading.Event()
    threading.Thread(target=self.let_go, args=(self.process, self.fifo, opened), daemon=True).start()
    self.file = open(self.fifo, "rb", buffering=0)
    opened.set()
    self.minute, self.at = minute, -1

  @staticmethod
  def let_go(process: subprocess.Popen, fifo: str, opened: threading.Event) -> None:
    """A pipe opens once both ends are there. If the program ends before, as without the video, this is the other end: then the pipe is empty, an error."""
    process.wait()
    while not opened.wait(0.05):
      try:
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
      except OSError:  # this side isn't waiting yet
        continue

  def get(self, minute: int, index: int) -> np.ndarray:
    if (minute, index) in self.kept:
      return self.kept[minute, index]
    if minute != self.minute or index < self.at:
      self.open(minute)
    buffer = np.empty(self.size, np.uint8)
    while self.at < index:
      view, got = memoryview(buffer), 0
      while got < self.size:
        n = self.file.readinto(view[got:])
        if not n:
          raise EOFError(f"{self.name} {minute} ends after {self.at + 1} frames")
        got += n
      self.at += 1
    while len(self.kept) > 3:
      self.kept.pop(next(iter(self.kept)))
    self.kept[minute, index] = buffer
    return buffer

  def close(self) -> None:
    if self.process is not None:
      self.file.close()
      self.process.kill()
      self.process.wait()
      shutil.rmtree(os.path.dirname(self.fifo), ignore_errors=True)
      self.process = None


def grid(w: int, h: int) -> np.ndarray:
  x, y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
  return np.stack((x.ravel(), y.ravel(), np.ones(w * h, np.float32)))


MW, MH = 512, 256
LUMA, CHROMA = grid(MW, MH), grid(MW // 2, MH // 2)
HALF = np.array([[1.0, 1.0, 0.5], [1.0, 1.0, 0.5], [2.0, 2.0, 1.0]])


def pick(m: np.ndarray, points: np.ndarray, w: int, h: int) -> np.ndarray:
  p = m.astype(np.float32) @ points
  scale = 1 / p[2]
  return np.clip(np.rint(p[1] * scale), 0, h - 1).astype(np.int32) * w + np.clip(np.rint(p[0] * scale), 0, w - 1).astype(np.int32)


def yuv(buffer: np.ndarray, m: np.ndarray, w: int, h: int, to_w: int, to_h: int, luma: np.ndarray, chroma: np.ndarray) -> tuple[np.ndarray, ...]:
  """A YUV picture through a projection."""
  n = w * h
  i = pick(m * HALF, chroma, w // 2, h // 2)
  u, v = buffer[n : n + n // 4][i], buffer[n + n // 4 :][i]
  return buffer[:n][pick(m, luma, w, h)].reshape(to_h, to_w), u.reshape(to_h // 2, to_w // 2), v.reshape(to_h // 2, to_w // 2)


def six(y: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
  return np.stack((y[0::2, 0::2], y[1::2, 0::2], y[0::2, 1::2], y[1::2, 1::2], u, v))


def model_image(buffer: np.ndarray, m: np.ndarray, w: int, h: int) -> np.ndarray:
  """The model's six planes of a YUV picture, through a projection."""
  return six(*yuv(buffer, m, w, h, MW, MH, LUMA, CHROMA))


def moved(ahead: float, aside: float, turned: float, height: float) -> np.ndarray:
  """From a ray of the virtual car's camera to one of the recorded camera, by way of the road's surface. Meters forward and to the right, radians."""
  c, s = math.cos(turned), math.sin(turned)
  return np.array([[c, -s, ahead / height], [s, c, aside / height], [0.0, 0.0, 1.0]])


# *** the recording ***
def read(data: Path, drive: str, minutes: list[int]) -> tuple[list[dict], object, object, dict[str, bytes], list]:
  """One row for each of the model's pictures: (rows, CarParams, cameras, the settings of the drive, GPS messages)."""
  from openpilot.common.transformations.camera import DEVICE_CAMERAS
  from openpilot.tools.lib.logreader import LogReader

  rows: list[dict] = []
  road, wide, settings, positions = {}, {}, {}, []
  cp = sensor = device = None
  now = {
    "v": 0.0, "a": 0.0, "long": False, "lat": False, "enabled": False, "cal": [0.0, 0.0, 0.0], "height": 1.22, "set": 0.0, "pressed": False, "left": False,
    "right": False, "brake": False, "gas": False, "asked": 0.0, "curvature": 0.0, "delay": 0.2, "roll": 0.0,
  }  # fmt: skip
  snapshots: dict[str, tuple[float, object]] = {}
  for minute in minutes:
    path = folder_of(data, drive, minute) / "rlog.zst"
    if not path.is_file():
      raise FileNotFoundError(f"minute {minute} of the recording isn't here, or can't be read")
    for m in LogReader(str(path), sort_by_time=True):
      match which := m.which():
        case "carState":
          c = m.carState
          now |= {"v": c.vEgo, "a": c.aEgo, "set": c.vCruise, "pressed": c.steeringPressed, "left": c.leftBlinker, "right": c.rightBlinker}
          now |= {"brake": c.brakePressed, "gas": c.gasPressed}
        case "carControl":
          now |= {"long": m.carControl.longActive, "lat": m.carControl.latActive, "enabled": m.carControl.enabled}
        case "extrinsicsCalibration":
          now["cal"] = list(m.extrinsicsCalibration.rpyCalib) or now["cal"]
          now["height"] = (list(m.extrinsicsCalibration.height) or [now["height"]])[0]
        case "lateralDelay":
          now["delay"] = m.lateralDelay.lateralDelay
        case "narrowRoadEncodeIdx":
          road[m.narrowRoadEncodeIdx.frameId] = (minute, m.narrowRoadEncodeIdx.segmentId)
        case "wideRoadEncodeIdx":
          wide[m.wideRoadEncodeIdx.frameId] = (minute, m.wideRoadEncodeIdx.segmentId)
        case "deviceState":
          device = str(m.deviceState.deviceType)
        case "narrowRoadCameraState":
          sensor = str(m.narrowRoadCameraState.sensor)
        case "carParams":
          cp = m.carParams
        case "initData":
          settings = {e.key: bytes(e.value) for e in m.initData.params.entries}
        case "gpsLocation" | "gpsLocationExternal":
          positions.append(m)
        case "modelV2":
          x = m.modelV2
          rows.append(
            now
            | {
              "t": m.logMonoTime * 1e-9,
              "frame": x.frameId,
              "frame_wide": x.frameIdExtra,
              "m_accel": x.action.desiredAcceleration,
              "m_curvature": x.action.desiredCurvature,
              "change": x.meta.laneChangeState.raw,
              "change_to": x.meta.laneChangeDirection.raw,
              "snapshots": {k: s for k, (t, s) in snapshots.items() if m.logMonoTime * 1e-9 - t < 3},
            }
          )
      if which in SNAPSHOTS or which in EXTRA:
        snapshots[which] = (m.logMonoTime * 1e-9, m)
      if which == "controlsState":
        now |= {"asked": m.controlsState.desiredCurvature, "curvature": m.controlsState.curvature}
      elif which == "vehicleParameters":
        now["roll"] = m.vehicleParameters.roll
  rows = [r for r in rows if r["frame"] in road and r["frame_wide"] in wide and all(k in r["snapshots"] for k in SNAPSHOTS)]
  for r in rows:
    r["road"], r["wide"] = road[r["frame"]], wide[r["frame_wide"]]
  if cp is None and minutes:
    first = folder_of(data, drive, 0) / "rlog.zst"
    cp = next((m.carParams for m in LogReader(str(first)) if m.which() == "carParams"), None) if first.is_file() else None
  if not rows or cp is None:
    raise SystemExit("nothing to replay: no pictures with logs, or no CarParams")
  return rows, cp, DEVICE_CAMERAS[(device, sensor)], settings, positions


def would_drive(rows: list[dict]) -> np.ndarray:
  """Where the virtual car controls its speed: where the real one did, and on after its driver braked, up to HOLD seconds or until a turn begins."""
  out = np.array([r["long"] for r in rows])
  for i in np.flatnonzero(out[:-1] & ~out[1:]):
    if not any(r["brake"] for r in rows[max(i - 6, 0) : i + 7]):
      continue
    stood = False
    for j in range(i + 1, min(i + 1 + int(HOLD / DT), len(rows))):
      r = rows[j]
      stood |= r["v"] < 0.3
      turns = (r["left"] or r["right"]) and (abs(r["curvature"]) > TURNS or (stood and r["v"] > 0.5))
      if out[j] or r["gas"] or turns or r["t"] - rows[j - 1]["t"] > 0.3:
        break
      out[j] = True
  return out


class Feed:
  """What a SubMaster is for the planner. A service that nobody fills is there, empty and not alive."""

  def __init__(self, messaging):
    self.new = messaging.new_message
    self.data: dict[str, object] = {}
    self.alive: dict[str, bool] = defaultdict(bool)
    self.valid: dict[str, bool] = defaultdict(bool)
    self.updated: dict[str, bool] = defaultdict(bool)
    self.seen: dict[str, bool] = defaultdict(bool)
    self.logMonoTime: dict[str, int] = defaultdict(int)
    self.recv_time: dict[str, float] = defaultdict(float)
    self.recv_frame: dict[str, int] = defaultdict(int)
    self.frame = 0

  def __getitem__(self, name: str):
    if name not in self.data:
      self.data[name] = getattr(self.new(name), name)
    return self.data[name]

  def put(self, name: str, value, t: float, valid: bool = True, updated: bool = True) -> None:
    self.data[name] = value
    self.alive[name] = self.seen[name] = True
    self.valid[name], self.updated[name] = valid, updated
    self.logMonoTime[name], self.recv_time[name], self.recv_frame[name] = int(t * 1e9), t, self.frame

  def gone(self, name: str) -> None:
    self.alive[name] = self.valid[name] = self.updated[name] = False

  def all_checks(self, *_) -> bool:
    return True


def know_new_settings() -> None:
  """Settings that a version adds are in params_keys.h, which is compiled. Without compiling it, their values are kept here instead."""
  from openpilot.common import params

  kept: dict[str, object] = {}
  real = params.Params

  def name(key) -> str:
    return key.decode() if isinstance(key, bytes) else key

  def lenient(method, instead):
    def call(self, key, *arguments, **options):
      try:
        return method(self, key, *arguments, **options)
      except params.UnknownKeyName:
        return instead(name(key), *arguments)

    return call

  real.get = lenient(real.get, lambda key, *_: kept.get(key))
  real.get_bool = lenient(real.get_bool, lambda key, *_: bool(kept.get(key)))
  real.put = lenient(real.put, lambda key, value, *_: kept.__setitem__(key, value))
  real.put_bool = lenient(real.put_bool, lambda key, value, *_: kept.__setitem__(key, bool(value)))


def settings_for(params, recorded: dict[str, bytes], chosen: dict) -> dict:
  """The drive's own settings, then what the trial says. Returns what was set."""
  from openpilot.whiskers.features import FEATURES

  done = {}
  for f in FEATURES:
    value = recorded.get(f.param)
    if value is None or f.param in chosen:
      continue
    try:
      if isinstance(f.default, bool):
        params.put_bool(f.param, value == b"1", block=True)
      else:
        params.put(f.param, type(f.default)(value.decode()), block=True)
      done[f.param] = value.decode()
    except Exception as e:  # a setting that this version doesn't have
      print(f"setting {f.param}: {type(e).__name__}", flush=True)
  for name, value in chosen.items():
    params.put_bool(name, value, block=True) if isinstance(value, bool) else params.put(name, value, block=True)
    done[name] = value
  return done


def map_along(folder: str, rows: list[dict], positions: list, along: np.ndarray, messaging) -> list[tuple[float, bytes]]:
  """What mapinfod of this version would have said, by place along the drive."""
  from openpilot.selfdrive.navigation import mapinfod

  clock = [0.0]
  real, mapinfod.time.monotonic = mapinfod.time.monotonic, lambda: clock[0]
  try:
    info, feed, found, due = mapinfod.MapInfo(Path(folder)), Feed(messaging), [], 0.0
    times = np.array([r["t"] for r in rows])
    for m in positions:
      clock[0] = m.logMonoTime * 1e-9
      feed.put(m.which(), getattr(m, m.which()), clock[0], m.valid)
      if clock[0] >= due and times[0] - 5 <= clock[0] <= times[-1] + 1:
        due = clock[0] + 1
        found.append((float(np.interp(clock[0], times, along)), mapinfod.message(info.update(feed)).to_bytes()))
    return found
  finally:
    mapinfod.time.monotonic = real


class SignCamera:
  """The version's own camera for stop signs and lights (signsd.py): its network and everything that decides, with the road camera's picture from where the
  virtual car is. It looks four times a second and knows the answer three pictures later, as on the 3X. The network runs with onnxruntime, not with the 3X's own
  program, and never pauses. A picture only turns with the car: what stands 20 m away hardly moves for the meter that the place may be off."""

  def __init__(self, w: int, h: int, threads: int):
    from openpilot.selfdrive.modeld.helpers import MODELS_DIR
    from openpilot.tools.whiskers.lab.signs.watch import runner
    from openpilot.whiskers import road_signs, signsd

    self.code, self.w, self.h = signsd, w, h
    self.files = sorted(Path(MODELS_DIR).glob("road_signs_?.onnx"))
    if not self.files:
      raise SystemExit("this version looks for signs, and its network isn't here")
    self.net, self.read, self.eye_of = runner(self.files[0], threads), road_signs.read, road_signs.Eye.of_camera
    self.bars, self.rows = signsd.look_for_bars, road_signs.PICTURE_H
    self.size = road_signs.PICTURE_W, road_signs.PICTURE_H
    self.grids = grid(*self.size), grid(self.size[0] // 2, self.size[1] // 2)
    self.whole = grid(w, h), grid(w // 2, h // 2)
    self.looks = 0
    self.reset()

  def reset(self) -> None:
    eye, self.matrix = self.eye_of(self.w, self.h, 2648.0 if self.w == 1928 else 1522.0 * 3 / 4)
    self.signs = self.code.RoadSigns(eye)
    self.coming: tuple | None = None
    self.letter = None
    self.seen: list = []
    self.frame, self.sent = 0, -math.inf

  def deliver(self, feed: Feed, now: float) -> None:
    """What it said after the last picture."""
    if self.letter is not None:
      feed.put("whiskersRoadSigns", self.letter.whiskersRoadSigns, now, bool(self.letter.valid))
      self.letter = None
    else:
      feed.updated["whiskersRoadSigns"] = False

  def update(self, feed: Feed, now: float, step: int, buffer: np.ndarray, turn: np.ndarray | None) -> None:
    """turn: from the virtual camera's picture to the recorded one, None where they are the same"""
    looked = False
    self.signs.drive(feed, now)
    if self.coming is not None and step >= self.coming[0] + LOOK_TAKES:
      self.frame, when, self.seen = self.coming
      self.coming, looked = None, True
      self.signs.look(feed, self.seen, when)
    if self.coming is None and step % LOOK_EVERY == 0:
      if turn is not None:
        buffer = np.concatenate([p.ravel() for p in yuv(buffer, turn, self.w, self.h, self.w, self.h, *self.whole)])
      y = buffer[: self.w * self.h].reshape(self.h, self.w)
      planes = six(*yuv(buffer, self.matrix, self.w, self.h, *self.size, *self.grids))
      top = y[: math.ceil(self.matrix[1, 1] * self.rows + self.matrix[1, 2])]
      self.coming = step, now, self.bars(self.read(self.net(planes[None].astype(np.float32))), top, self.matrix)
      self.looks += 1
      if self.signs.wants_line(feed):
        self.signs.look_for_line(feed, y[self.h // 2 :], self.h // 2, self.matrix, now)
    if looked or now - self.sent > 0.24:
      self.sent = now
      self.letter = self.code.message(self.signs, self.signs.decide(feed, now), self.seen, self.frame, True, [0.1], "")


def sign_camera(params, w: int, h: int, threads: int) -> SignCamera | None:
  """None for a version without one, or where it is switched off."""
  import importlib.util

  if importlib.util.find_spec("openpilot.whiskers.signsd") is None:
    return None
  from openpilot.whiskers import features

  return SignCamera(w, h, threads) if features.on(params, "WhiskersSignCamera") else None


COLUMNS = (
  "slot", "rec_slot", "v", "a", "a_min", "a_max", "set_speed", "gas", "brake", "steer_pressed", "blinker_l", "blinker_r", "long_on", "lat_on", "enabled",
  "plan_accel", "plan_stop", "plan_source", "plan_lead", "lead", "lead_d", "lead_vrel", "lead_v", "m_accel", "m_stop", "m_curvature", "lane_change",
  "line_l", "line_r", "line_l_p", "line_r_p", "edge_l", "edge_r", "m_v2", "m_v5", "m_x5", "m_lead_p", "m_lead_d", "m_lead_v", "curvature", "curvature_wanted",
  "aside", "turned", "along", "warm", "rec_v", "rec_m_accel", "rec_m_curvature", "added", "window",
)  # fmt: skip


def drive_again(job: dict) -> dict:
  """Runs the job. Returns {"rows": (n, columns), and what it was made with}."""
  from openpilot.cereal import log, messaging
  from openpilot.common.params import Params
  from openpilot.common.transformations.camera import view_frame_from_device_frame
  from openpilot.common.transformations.model import calib_from_medmodel, calib_from_sbigmodel
  from openpilot.common.transformations.orientation import rot_from_euler
  from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
  from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
  from openpilot.selfdrive.modeld import modeld
  from openpilot.selfdrive.modeld.constants import ModelConstants
  from openpilot.selfdrive.modeld.fill_model_msg import PublishState, fill_model_msg
  from openpilot.selfdrive.modeld.helpers import MODELS_DIR
  from openpilot.tools.whiskers.lab.driver import OnnxDriver
  from openpilot.tools.whiskers.sonata_model import Brakes, fitted
  from openpilot.whiskers.models import ROUTE_MODELS

  try:
    from openpilot.whiskers import lane_guard
    from openpilot.whiskers.lane_guard import LaneGuard
  except ImportError:
    LaneGuard = None

  data, drive = Path(job["data"]), job["drive"]
  minutes = sorted({int(m) for m in job["minutes"]})
  rows, cp, cameras, recorded, positions = read(data, drive, minutes)
  w, h = cameras.narrow_road.width, cameras.narrow_road.height
  times, v_rec = np.array([r["t"] for r in rows]), np.array([max(r["v"], 0.0) for r in rows])
  steps = np.clip(np.diff(times, prepend=times[0]), 0, 0.3)
  along = np.cumsum(v_rec * steps)
  drives = would_drive(rows)

  params = Params()
  car = {k: str(x).encode() for k, x in job.get("car", {}).items()}
  used = settings_for(params, recorded | car, job.get("params", {}))
  name = job.get("model") or "driving_supercombo"
  model = OnnxDriver(str(MODELS_DIR / f"{ROUTE_MODELS[name].file if name in ROUTE_MODELS else name}.onnx"))
  print(f"{drive} minutes {minutes[0]} to {minutes[-1]}: {len(rows)} pictures, {model.provider}", flush=True)
  if job.get("need_gpu") and model.provider != "CUDAExecutionProvider":
    raise SystemExit("the graphics card isn't there")
  guard_on = bool(LaneGuard) and used.get("WhiskersLaneGuard", True) not in (False, "0")
  guard_room = {}
  if guard_on and hasattr(lane_guard, "ROOM_PARAM"):
    from openpilot.whiskers import features

    guard_room = {"room": features.on(params, lane_guard.ROOM_PARAM)}
  if job.get("map") and not any(Path(job["map"]).glob("*.details.sqlite")):
    raise SystemExit("the road's map isn't here")
  said = map_along(job["map"], rows, positions, along, messaging) if job.get("map") else []
  signs = sign_camera(params, w, h, int(job.get("threads", 1)))
  said_at = np.array([x for x, _ in said])
  long_time = cp.longitudinalActuatorDelay + modeld.LONG_SMOOTH_SECONDS + 1.5 * DT
  sonata, _ = fitted()
  started = log.LaneChangeState.schema.enumerants["laneChangeStarting"]
  views = Frames(data, drive, "fcamera", w, h), Frames(data, drive, "ecamera", w, h)
  out: list[tuple] = []
  start_time, count = time.monotonic(), 0

  for number, (first_slot, last_slot) in enumerate(job["windows"]):
    begin = int(np.searchsorted(times, first_slot / 10))
    end = min(int(np.searchsorted(times, last_slot / 10)), len(rows)) - 1
    i0 = max(begin - WARM, 0)
    if end - begin < 20:
      continue
    model.reset()
    planner, feed, plant = LongitudinalPlanner(cp), Feed(messaging), Brakes(sonata, DT)
    guard = LaneGuard(True, **guard_room) if guard_on and LaneGuard else None
    if signs is not None:
      signs.reset()
    action, publish = log.ModelDataV2.Action(), PublishState()
    before = np.zeros(ModelConstants.DESIRE_LEN, np.float32)
    j, place, v, a = i0, along[i0], v_rec[i0], rows[i0]["a"]
    y = turned = extra = asked = 0.0
    waiting = deque([0.0] * round(STEER_DELAY / DT))
    set_kph = stood = pressing = 0.0
    step, free = 0, False
    window: list[tuple] = []
    while j < end and step < 1.7 * (end - i0) + 400:
      warm = step < WARM or i0 + step < begin
      if warm:
        j = min(i0 + step, end)
      elif drives[j]:
        if not free:  # it takes over the speed here
          place, v, a, free = along[j], v_rec[j], rows[j]["a"], True
        j = int(np.clip(np.searchsorted(along, place, side="right") - 1, 0, len(rows) - 1))
      else:
        j, free = j + 1, False
      if not free or warm:
        place, v, a = along[j], v_rec[j], rows[j]["a"]
      if j >= end:
        break
      r = rows[j]
      # a picture that can't be read ends the job: a stretch that is cut off must not be compared with a whole one
      pictures = views[0].get(*r["road"]), views[1].get(*r["wide"])

      # what the model sees from the virtual car
      ahead = float(np.clip(place - along[j], 0, MOST_AHEAD))
      camera_aside = y + CAMERA_AHEAD * turned
      base = view_frame_from_device_frame @ rot_from_euler(np.array(r["cal"])) @ moved(ahead, camera_aside, turned, r["height"])
      image = np.stack(
        (
          model_image(pictures[0], cameras.narrow_road.intrinsics @ base @ calib_from_medmodel, w, h),
          model_image(pictures[1], cameras.wide_road.intrinsics @ base @ calib_from_sbigmodel, w, h),
        )
      )
      desire = np.zeros(ModelConstants.DESIRE_LEN, np.float32)
      if r["change"] >= started:
        desire[log.Desire.schema.enumerants["laneChangeLeft" if r["change_to"] == 1 else "laneChangeRight"]] = 1
      pulse, before = np.where(desire - before > 0.99, desire, 0), desire
      lat_time = r["delay"] + modeld.LAT_SMOOTH_SECONDS + 1.5 * DT
      outputs = model.step(image, (lat_time, long_time), desire=pulse.reshape(model.inputs["desire"][0]))
      action = modeld.get_action_from_model(outputs, action, lat_time, long_time, v)
      msg = messaging.new_message("modelV2")
      fill_model_msg(msg, outputs, action, publish, r["frame"], r["frame_wide"], r["frame"], 0.0, 0, 0.0, True)
      now = times[i0] + step * DT
      msg.logMonoTime = int(now * 1e9)
      seen = msg.modelV2

      # the speed
      if 20 < r["set"] < 200:
        set_kph = r["set"]
      elif set_kph == 0:
        set_kph = max(v * 3.6, 40.0)
      controls_speed = free and not warm
      pressed = controls_speed and pressing > 0
      feed.frame += 1
      cs = messaging.new_message("carState").carState
      cs.vEgo, cs.aEgo, cs.vCruise, cs.standstill = float(v), float(a), float(set_kph), bool(v < 0.01)
      cs.leftBlinker, cs.rightBlinker, cs.gasPressed, cs.cruiseState.enabled = bool(r["left"]), bool(r["right"]), bool(pressed), True
      control = r["snapshots"]["controlsState"].as_builder().controlsState
      control.longControlState = "pid" if controls_speed and not pressed else "off"
      control.curvature = float(r["curvature"] + extra)
      radar = r["snapshots"]["radarState"].as_builder().radarState
      for lead in (radar.leadOne, radar.leadTwo):
        if lead.present:
          lead.dRel, lead.vRel = max(lead.dRel - ahead, 0.5), float(lead.vLead - v)
      feed.put("carState", cs, now)
      feed.put("controlsState", control, now)
      feed.put("radarState", radar, now)
      feed.put("modelV2", seen, now)
      for service in ("selfdriveState", "vehicleParameters", *EXTRA):
        if service in r["snapshots"]:
          m = r["snapshots"][service]
          feed.put(service, getattr(m, service), now, m.valid)
        else:
          feed.gone(service)
      if said:
        k = int(np.searchsorted(said_at, place, side="right")) - 1
        if k >= 0:
          m = messaging.log_from_bytes(said[k][1])
          info, on = m.as_builder().whiskersMapInfo, float(place - said_at[k])
          for x in info.stops:
            x.distance = x.distance - on
          for x in info.curves:
            x.start, x.end = x.start - on, x.end - on
          # its reach stays as it was said, up to a second of driving too far, at the far end of what the map tells
          info.nextSpeedLimitDistance = max(info.nextSpeedLimitDistance - on, 0.0)
          feed.put("whiskersMapInfo", info, now, m.valid)
      if signs is not None:
        feed.put("extrinsicsCalibration", messaging.new_message("extrinsicsCalibration").extrinsicsCalibration, now)
        feed["extrinsicsCalibration"].rpyCalib = [float(x) for x in r["cal"]]
        signs.deliver(feed, now)
      planner.update(feed)
      if signs is not None:
        view = view_frame_from_device_frame @ rot_from_euler(np.array(r["cal"]))
        to_ray = cameras.narrow_road.intrinsics @ view
        turn = to_ray @ moved(0.0, 0.0, turned, r["height"]) @ np.linalg.inv(to_ray) if abs(turned) > 0.0002 else None
        signs.update(feed, now, step, pictures[0], turn)
      wanted, stop = float(planner.output_a_target), bool(planner.output_should_stop)

      # the steering
      hands_off = bool(r["lat"] and not (r["pressed"] or r["left"] or r["right"] or r["change"]))
      steers = hands_off and not warm and r["v"] > 0.3
      added = float(guard.update(seen, max(v, 0.1), steers)) if guard is not None else 0.0
      if steers:
        for _ in range(5):
          asked, _limited = clip_curvature(max(v, 0.1), asked, action.desiredCurvature + added, r["roll"])
      else:
        asked = r["asked"]
      waiting.append((asked - rows[min(j + 1, len(rows) - 1)]["asked"]) * STEER_GAIN if steers else 0.0)
      change = waiting.popleft()

      lead = radar.leadOne
      lines, edges, nan = seen.laneLines, seen.roadEdges, math.nan
      near = seen.leadsV3[0]
      window.append(
        (
          int(now * 10),
          int(times[j] * 10),
          v,
          a,
          a,
          a,
          set_kph / 3.6,
          pressed,
          False,
          r["pressed"],
          r["left"],
          r["right"],
          controls_speed or (warm and r["long"]),
          r["lat"],
          r["enabled"] or controls_speed,
          wanted,
          stop,
          planner.mpc.source.raw if hasattr(planner.mpc.source, "raw") else int(planner.mpc.source),
          lead.present,
          lead.present,
          lead.dRel if lead.present else nan,
          lead.vRel if lead.present else nan,
          lead.vLead if lead.present else nan,
          action.desiredAcceleration,
          action.shouldStop,
          action.desiredCurvature,
          r["change"],
          lines[1].y[0],
          lines[2].y[0],
          seen.laneLineProbs[1],
          seen.laneLineProbs[2],
          edges[0].y[0],
          edges[1].y[0],
          seen.velocity.x[14],
          seen.velocity.x[23],
          seen.position.x[23],
          near.prob,
          near.x[0],
          near.v[0],
          r["curvature"] + extra,
          asked,
          camera_aside,
          turned,
          place,
          warm,
          r["v"],
          r["m_accel"],
          r["m_curvature"],
          added * v * v,
          number,
        )
      )

      # the car
      if steers:
        extra += (change - extra) * DT / (STEER_LAG + DT)
        turned += v * extra * DT
        y += v * math.sin(turned) * DT
      else:
        y = turned = extra = 0.0
        waiting = deque([0.0] * len(waiting))
      if controls_speed:
        if pressed:
          pressing -= DT
          goal, lag = 1.4, 0.3
          plant.step(0.0, v)
        else:
          goal, lag = plant.step(min(wanted, -0.5) if stop and v <= 0.3 else wanted, v)
        a += (goal - a) * DT / (lag + DT)
        after = max(v + a * DT, 0.0)
        place += (v + after) / 2 * DT
        v = after
        if v <= 0 and a < 0:
          a = 0.0
        stood = stood + DT if v < 0.1 else 0.0
        if stood > STOOD and pressing <= 0:
          pressing, stood = PRESS, 0.0
      step += 1
    out += window
    count += step
    print(f"window {number}: {step} pictures, {time.monotonic() - start_time:.0f} s", flush=True)
  for view in views:
    view.close()
  repo = str(Path(sys.modules["openpilot.cereal"].__file__ or ".").resolve().parents[2])
  loaded = sorted(
    {os.path.relpath(f, repo).replace(os.sep, "/") for m in list(sys.modules.values()) if (f := getattr(m, "__file__", None)) and f.startswith(repo)}
  )
  if signs is not None:
    loaded += [os.path.relpath(f, repo).replace(os.sep, "/") for f in signs.files]
  return {
    "rows": np.array(out, np.float64).reshape(-1, len(COLUMNS)),
    "about": {
      "drive": drive, "provider": model.provider, "model": name, "settings": used, "seconds": round(time.monotonic() - start_time), "pictures": count,
      "files": loaded, "map": bool(said), "lane_guard": guard is not None if job["windows"] else False,
      "sign_camera": signs.looks if signs is not None else 0, "car": bool(car),
    },
  }  # fmt: skip


def main() -> None:
  job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
  import onnxruntime as ort

  if job.get("providers"):
    ort.preload_dlls = lambda *a, **k: None
  session = ort.InferenceSession

  def as_told(path, chosen=None, **options):
    if chosen is not None:  # the network for signs, which knows what it wants
      return session(path, chosen, **options)
    o = ort.SessionOptions()
    o.intra_op_num_threads, o.inter_op_num_threads = int(job.get("threads", 1)), 1
    if job.get("providers"):
      options["providers"] = job["providers"]
    if "CPUExecutionProvider" in (options.get("providers") or [])[:1]:
      path = str(Path(job["float32"]) / Path(path).name)  # 16-bit numbers go wrong on a processor, see float32.py
      o.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
    return session(path, o, **options)

  ort.InferenceSession = as_told
  know_new_settings()
  from openpilot.common.prefix import OpenpilotPrefix

  with OpenpilotPrefix():
    made = drive_again(job)
  if not len(made["rows"]):
    raise RuntimeError("no picture of these stretches could be replayed")
  out = Path(job["out"])
  partial = out.with_suffix(".partial.npz")
  np.savez_compressed(partial, rows=made["rows"], columns=np.array(COLUMNS), about=json.dumps(made["about"] | {"commit": job.get("commit", "")}))
  os.replace(partial, out)
  print("DONE", flush=True)


if __name__ == "__main__":
  main()
