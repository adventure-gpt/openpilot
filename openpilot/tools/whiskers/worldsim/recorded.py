"""A recorded road, driven again: every picture is a real one, seen from where the simulated car is.

What the recording can't change: other cars in the video drive as they did, and are where they were when the recorded car passed. So scenes for added cars
should come from a stretch without traffic (`worldsim windows` finds them), and a run says how near the recorded traffic was. Lane lines, the shape of the
road and the ground's height come from the recorded driving model and motion sensors.
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import threading
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.worldsim.judge import TURNED_OFF
from openpilot.tools.whiskers.worldsim.roads import LANE, Track, even
from openpilot.tools.whiskers.worldsim.shapes import REFLECTED, Light, low_beams
from openpilot.tools.whiskers.worldsim.space import CAMERA_HEIGHT, NARROW, Lens, Planes, Pose, View, to_rgb
from openpilot.whiskers.models import KNAV

try:
  import cv2
except ImportError:  # only pictures need it
  cv2 = None

FPS = 20
CAMERA_AHEAD = 1.6      # m from the rear axle, which follows the steering, to the camera
TURN_NEAR = 20.0        # m before and after a place, in which a driver may have turned off there
BIN = 2.0               # m, of the road's height
SURE = 0.4              # of a lane line
LINE_WIDTHS = (2.6, 4.6)
CACHE_VERSION = 6
COLUMNS = ("t", "frame", "wide_frame", "v", "yaw_rate", "roll", "pitch", "yaw", "height", "left", "right", "left_p", "right_p", "lead_p", "lead_x", "lead_v",
           "set_kph", "long_on", "lat_on", "signal", "curvature", "model_accel", "brake", "gas", "steer_pressed", "delay", "bank")
ROUTE = ("t", "on", "shown", "turn", "distance")  # twice a second: whether the route model steered, had a valid map and turn, which one, and m to it


def folder_of(data: Path, drive: str, minute: int) -> Path:
  """As on the device (drive--minute), or as in the archive (drive/files/minute)."""
  flat = data / f"{drive}--{minute}"
  return flat if flat.is_dir() else data / drive / "files" / str(minute)


def drives_in(data: Path) -> dict[str, list[int]]:
  """Drives with full video, and their minutes."""
  found: dict[str, list[int]] = {}
  for video in [*data.glob("*--*--*/fcamera.hevc"), *data.glob("*--*/files/*/fcamera.hevc")]:
    folder = video.parent
    drive, minute = (folder.parent.parent.name, folder.name) if folder.parent.name == "files" else folder.name.rsplit("--", 1)
    found.setdefault(drive, []).append(int(minute))
  return {d: sorted(m) for d, m in sorted(found.items())}


def read_minute(folder: Path, cache: Path | None) -> dict[str, np.ndarray]:
  """What the simulator needs of a minute's log, one row per picture. Kept, because a log takes seconds to read."""
  log = folder / "rlog.zst"
  if not log.is_file():
    raise FileNotFoundError(f"no rlog.zst in {folder}")
  key = hashlib.sha256(f"{log}|{log.stat().st_size}|{CACHE_VERSION}".encode()).hexdigest()[:20]
  kept = cache / f"{key}.npz" if cache else None
  if kept is not None and kept.is_file():
    with np.load(kept) as f:
      return {k: f[k] for k in f.files}
  out = _read_log(log)
  if kept is not None:
    kept.parent.mkdir(parents=True, exist_ok=True)
    partial = kept.with_name(f"{key}.{threading.get_native_id()}.partial.npz")
    np.savez_compressed(partial, **out)
    partial.replace(kept)
  return out


def _read_log(path: Path) -> dict[str, np.ndarray]:
  from openpilot.tools.lib.logreader import LogReader
  now = dict.fromkeys(COLUMNS, 0.0) | {"height": CAMERA_HEIGHT, "delay": 0.3}
  rows, ground, narrow, wide, speed, turn, maps, routes = [], [], {}, {}, [], [], [], []
  device, sensor = "tizi", "ar0231"
  for m in LogReader(str(path), sort_by_time=True):
    kind = m.which()
    if kind == "carState":
      c = m.carState
      speed.append((m.logMonoTime * 1e-9, c.vEgo))
      now |= {"set_kph": c.vCruise, "brake": c.brakePressed, "gas": c.gasPressed, "steer_pressed": c.steeringPressed,
              "signal": float(c.rightBlinker) - float(c.leftBlinker)}
    elif kind == "deviceMotion":
      rates = m.deviceMotion.angularVelocityDevice
      turn.append((m.logMonoTime * 1e-9, rates.z, rates.y))
    elif kind == "carControl":
      now |= {"long_on": m.carControl.longActive, "lat_on": m.carControl.latActive}
    elif kind == "controlsState":
      now["curvature"] = m.controlsState.curvature
    elif kind == "vehicleParameters":
      now["bank"] = m.vehicleParameters.roll
    elif kind == "lateralDelay":
      now["delay"] = m.lateralDelay.lateralDelay
    elif kind == "extrinsicsCalibration":
      e = m.extrinsicsCalibration
      if len(e.rpyCalib) == 3:
        now["roll"], now["pitch"], now["yaw"] = e.rpyCalib
      if len(e.height):
        now["height"] = e.height[0]
    elif kind == "narrowRoadEncodeIdx":
      narrow[m.narrowRoadEncodeIdx.frameId] = m.narrowRoadEncodeIdx.segmentId
    elif kind == "wideRoadEncodeIdx":
      wide[m.wideRoadEncodeIdx.frameId] = m.wideRoadEncodeIdx.segmentId
    elif kind == "whiskersMapInfo":
      said = m.whiskersMapInfo.to_dict()
      said.pop("roadName", None)  # nobody needs the street here
      maps.append((m.logMonoTime * 1e-9, json.dumps(said)))
    elif kind == "whiskersModelState":
      state = m.whiskersModelState
      away = 100 * math.expm1(state.navDistanceInput)  # all of our route models want its logarithm
      routes.append((m.logMonoTime * 1e-9, state.activeModel == KNAV, state.routeConditioned, state.navOdinType, away))
    elif kind == "deviceState":
      device = str(m.deviceState.deviceType)
    elif kind == "narrowRoadCameraState":
      sensor = str(m.narrowRoadCameraState.sensor)
    elif kind == "modelV2":
      v = m.modelV2
      lines, lead = v.laneLines, v.leadsV3[0] if len(v.leadsV3) else None
      if len(lines) != 4:
        continue
      rows.append(now | {"t": v.timestampEof * 1e-9, "frame": v.frameId, "wide_frame": v.frameIdExtra, "left": lines[1].y[0], "right": lines[2].y[0],
                         "left_p": v.laneLineProbs[1], "right_p": v.laneLineProbs[2], "model_accel": v.action.desiredAcceleration,
                         "lead_p": lead.prob if lead else 0.0, "lead_x": lead.x[0] if lead else 0.0, "lead_v": lead.v[0] if lead else 0.0})
      ground.append((np.array(lines[1].z) + np.array(lines[2].z)) / 2)
  good = [i for i, r in enumerate(rows) if r["frame"] in narrow and r["wide_frame"] in wide]
  if not good or len(speed) < 10 or len(turn) < 10:
    raise ValueError(f"no complete pictures and motion in {path}")
  for i in good:
    rows[i]["frame"], rows[i]["wide_frame"] = narrow[rows[i]["frame"]], wide[rows[i]["wide_frame"]]
  return {"rows": np.array([[float(rows[i][c]) for c in COLUMNS] for i in good]), "ground": np.array([ground[i] for i in good], dtype=np.float32),
          "speed": np.array(speed), "turn": np.array(turn), "device": np.array([device, sensor]),
          "map_t": np.array([t for t, _ in maps]), "map": np.array([x for _, x in maps], dtype=str),
          "route": np.array(routes, dtype=np.float64).reshape(-1, len(ROUTE))}


def route_was_on(data: Path, drive: str, at: float, cache: Path | None) -> bool:
  """Whether the route model steered at that second of a drive."""
  known = drives_in(data)
  name = next((d for d in known if d == drive or d.startswith(drive)), None)
  if name is None or int(at // 60) not in known[name]:
    return False  # the run itself says what is wrong
  told = read_minute(folder_of(data, name, int(at // 60)), cache)["route"]
  return bool(len(told)) and bool(told[min(int(at % 60 * 2), len(told) - 1), 1])


class Video:
  """One camera over several minutes, picture after picture. Starts at the nearest key frame, so a late start costs nothing."""

  def __init__(self, data: Path, drive: str, name: str, width: int, height: int):
    self.data, self.drive, self.name, self.w, self.h = data, drive, name, width, height
    self.size = width * height * 3 // 2
    self.process: subprocess.Popen | None = None
    self.minute, self.at = -1, -1
    self.kept: dict[tuple[int, int], np.ndarray] = {}
    self.keep = 3

  def _open(self, minute: int, index: int) -> None:
    from openpilot.tools.whiskers.lab.library import ffmpeg
    self.close()
    data = np.fromfile(folder_of(self.data, self.drive, minute) / f"{self.name}.hevc", dtype=np.uint8)
    header, starts, keys = key_frames(data)
    first = int(keys[keys <= index][-1])
    command = [_ffmpeg(ffmpeg), "-nostdin", "-v", "error", "-threads", "2", "-f", "hevc", "-i", "pipe:0", "-fps_mode", "passthrough",
               "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)

    def feed():
      try:
        assert process.stdin is not None
        process.stdin.write(header)
        view = memoryview(data)[starts[first]:]
        for i in range(0, len(view), 1 << 20):
          process.stdin.write(view[i:i + (1 << 20)])
        process.stdin.close()
      except (BrokenPipeError, OSError, ValueError):
        pass
    threading.Thread(target=feed, daemon=True).start()
    self.process, self.minute, self.at = process, minute, first - 1

  def get(self, minute: int, index: int) -> Planes:
    if (minute, index) not in self.kept:
      if self.process is None or minute != self.minute or index <= self.at:
        self._open(minute, index)
      assert self.process is not None and self.process.stdout is not None
      while self.at < index:
        buffer = np.empty(self.size, dtype=np.uint8)
        view, filled = memoryview(buffer), 0
        while filled < self.size:
          n = self.process.stdout.readinto(view[filled:])  # type: ignore[attr-defined]
          if not n:
            raise EOFError(f"{self.name} of minute {minute} ends at picture {self.at}")
          filled += n
        self.at += 1
      if len(self.kept) >= self.keep:
        self.kept.pop(next(iter(self.kept)))
      self.kept[(minute, index)] = buffer
    flat, n = self.kept[(minute, index)], self.w * self.h
    return (flat[:n].reshape(self.h, self.w), flat[n:n * 5 // 4].reshape(self.h // 2, self.w // 2), flat[n * 5 // 4:].reshape(self.h // 2, self.w // 2))

  def close(self) -> None:
    if self.process is not None:
      self.process.kill()
      self.process.wait()
      for pipe in (self.process.stdin, self.process.stdout):
        if pipe is not None:
          try:
            pipe.close()
          except OSError:
            pass
      self.process = None


def _ffmpeg(system) -> str:
  try:
    from ffmpeg import BIN_DIR
    return str(Path(BIN_DIR) / "ffmpeg")
  except ImportError:
    return system()


def key_frames(data: np.ndarray) -> tuple[bytes, np.ndarray, np.ndarray]:
  """(what comes before the first picture, where every picture starts, which of them can be decoded on their own) of a raw HEVC file."""
  zero = np.flatnonzero((data[:-6] == 0) & (data[1:-5] == 0) & (data[2:-4] == 1))
  kinds = (data[zero + 3] >> 1) & 63
  pictures = kinds < 32
  first = pictures & (data[zero + 5] >= 128)  # the first slice of a picture
  starts = zero[first]
  keys = np.flatnonzero((kinds[first] >= 16) & (kinds[first] < 24))
  if not len(starts) or not len(keys):
    raise ValueError("not a HEVC video")
  return data[:starts[0]].tobytes(), starts, keys


def _shake(rate: np.ndarray, dt: float = 0.01) -> np.ndarray:
  """The camera's pitch from what it was on average within a second, nose up positive: bumps and braking, without the road's own slope."""
  pitch = np.cumsum(rate) * dt
  n = round(1.0 / dt)
  return pitch - np.convolve(np.pad(pitch, n, mode="edge"), np.ones(2 * n + 1) / (2 * n + 1), "valid")


class Recording:
  """The rows of some minutes, with the recorded car's path."""

  def __init__(self, data: Path, drive: str, minutes: list[int], cache: Path | None = None):
    from openpilot.common.transformations.camera import DEVICE_CAMERAS
    self.data, self.drive = Path(data), drive
    parts = [(m, read_minute(folder_of(self.data, drive, m), cache)) for m in minutes]
    rows = np.vstack([p["rows"] for _, p in parts])
    self.rows = {c: rows[:, i] for i, c in enumerate(COLUMNS)}
    self.minute = np.concatenate([np.full(len(p["rows"]), m) for m, p in parts])
    self.ground = np.vstack([p["ground"] for _, p in parts])
    self.cameras = DEVICE_CAMERAS[tuple(parts[0][1]["device"].tolist())]
    speed, turn = np.vstack([p["speed"] for _, p in parts]), np.vstack([p["turn"] for _, p in parts])
    t = self.rows["t"]
    fine = np.arange(t[0], t[-1] + 0.01, 0.01)
    v, w = np.maximum(np.interp(fine, speed[:, 0], speed[:, 1]), 0.0), np.interp(fine, turn[:, 0], turn[:, 1])
    v[v < 0.05] = 0.0
    yaw = np.cumsum(w * (v > 0)) * 0.01
    x, y = np.cumsum(v * np.cos(yaw)) * 0.01 + CAMERA_AHEAD * np.cos(yaw), np.cumsum(v * np.sin(yaw)) * 0.01 + CAMERA_AHEAD * np.sin(yaw)
    self.x, self.y, self.yaw, self.s = (np.interp(t, fine, c) for c in (x, y, yaw, np.cumsum(v) * 0.01))
    self.v = np.interp(t, fine, v)
    self.map_t, self.map = np.concatenate([p["map_t"] for _, p in parts]), [str(x) for _, p in parts for x in p["map"]]
    self.route = np.vstack([p["route"] for _, p in parts])
    self.shake = np.interp(t, fine, _shake(np.interp(fine, turn[:, 0], turn[:, 2])))
    self.bend = self._bends()

  def __len__(self) -> int:
    return len(self.s)

  def pose(self, j: int) -> Pose:
    return Pose(float(self.x[j]), float(self.y[j]), float(self.yaw[j]))

  def index_at(self, minute: int, second: float) -> int:
    here = np.flatnonzero(self.minute == minute)
    if not len(here):
      raise ValueError(f"{self.drive} has no minute {minute}")
    return int(here[min(int(np.searchsorted(self.rows["frame"][here], second * FPS)), len(here) - 1)])

  def driver_steered(self, first: int, last: int) -> bool:
    return bool(((self.rows["steer_pressed"][first:last] > 0) | (self.rows["lat_on"][first:last] == 0)).mean() > 0.05)

  def driver_turned_off(self, s: float) -> bool:
    """Whether the driver turned into another road or a driveway about here, s along the recorded path. The driving model can't know that."""
    first, last = np.searchsorted(self.s, (s - TURN_NEAR, s + TURN_NEAR))
    return bool(last - first > 1 and np.degrees(np.ptp(self.yaw[first:last])) > TURNED_OFF and self.driver_steered(first, last))

  def map_at(self, row: int, further: float) -> dict | None:
    """The map's word for this road when the car was there, for a car that is `further` on: whiskersMapInfo, whose distances are from the car."""
    k, moved = self._told(self.map_t, row, further)
    if k < 0:
      return None
    said = json.loads(self.map[k])
    stops = [x | {"distance": x["distance"] - moved} for x in said.get("stops", [])]
    curves = [x | {"start": x["start"] - moved, "end": x["end"] - moved} for x in said.get("curves", []) if x["end"] > moved]
    out = said | {"stops": stops, "curves": curves}
    if said.get("reach"):
      out["reach"] = max(said["reach"] - moved, 0.0)
    if said.get("nextSpeedLimit"):
      out["nextSpeedLimitDistance"] = said["nextSpeedLimitDistance"] - moved
    return out

  def _told(self, times: np.ndarray, row: int, further: float) -> tuple[int, float]:
    """(which of these messages was the last one when the car was there, m that a car `further` on is past the place where it came), or -1."""
    now = float(self.rows["t"][row])
    k = int(np.searchsorted(times, now, side="right")) - 1
    if k < 0 or now - times[k] > 3.0:
      return -1, 0.0
    return k, float(self.s[row]) + further - float(np.interp(times[k], self.rows["t"], self.s))

  def route_at(self, row: int, further: float) -> tuple[int, float] | None:
    """(Valhalla's number of the next turn, or -1, and the meters to it) that the route model was told there. None without a valid route."""
    k, moved = self._told(self.route[:, 0], row, further)
    if k < 0 or not self.route[k, 2]:
      return None
    return int(self.route[k, 3]), max(float(self.route[k, 4]) - moved, 0.0)

  def _bends(self) -> np.ndarray:
    """How the road curves up and down along its way, 1/m, every BIN meters: the mean of what every picture showed of the same place.

    One picture's guess of the height ahead jumps by decimeters from one picture to the next, and a car standing on it would hop. How the road bends does not
    depend on how the car was pitched just then, so all of them can be averaged."""
    from openpilot.selfdrive.modeld.constants import ModelConstants
    x = np.arange(0, 100 + BIN, BIN)
    z = np.stack([np.interp(x, ModelConstants.X_IDXS, row) for row in self.ground])
    soft = np.exp(-0.5 * (np.arange(-5, 6) * BIN / 6.0) ** 2)
    z = np.apply_along_axis(lambda row: np.convolve(np.pad(row, 5, mode="reflect", reflect_type="odd"), soft / soft.sum(), "valid"), 1, z)
    bend = np.gradient(np.gradient(z, BIN, axis=1), BIN, axis=1)[:, 2:-2]
    where = ((self.s[:, None] + x[None, 2:-2]) / BIN).astype(int)
    weight = np.broadcast_to(np.exp(-x[2:-2] / 30.0), bend.shape)
    n = int(self.s[-1] / BIN) + len(x) + 60
    total, weights = np.bincount(where.ravel(), (bend * weight).ravel(), n), np.bincount(where.ravel(), weight.ravel(), n)
    return total / np.maximum(weights, 1.0)

  def lanes(self) -> Track:
    r = self.rows
    left, right = -r["left"], r["right"]
    sure_left, sure_right, width = r["left_p"] > SURE, r["right_p"] > SURE, left + right
    both = sure_left & sure_right & (width > LINE_WIDTHS[0]) & (width < LINE_WIDTHS[1])
    usual = float(np.median(width[both])) if both.sum() > 20 else LANE
    middle = np.where(both, (right - left) / 2, np.where(sure_right, right - usual / 2, np.where(sure_left, usual / 2 - left, np.nan)))
    known = np.isfinite(middle) & (np.abs(middle) < 1.5)
    index = np.arange(len(middle))
    middle = np.interp(index, index[known], middle[known]) if known.sum() > 5 else np.zeros(len(middle))
    half = np.interp(index, index[both], width[both]) / 2 if both.sum() > 5 else np.full(len(middle), usual / 2)
    s, middle, half, x, y, yaw, sure = even(self.s, middle, half, self.x, self.y, self.yaw, both.astype(float))
    soft = np.hanning(41) / np.hanning(41).sum()  # 20 m
    def smooth(c):
      return np.convolve(np.pad(c, 20, mode="edge"), soft, "valid")
    middle, half = smooth(middle), smooth(half)
    xy = np.stack((x - np.sin(yaw) * middle, y + np.cos(yaw) * middle), axis=1)
    return Track(s, xy, yaw, half, half.copy(), known=sure > 0.5)


class RecordedWorld:
  kind = "recorded"

  def __init__(self, recording: Recording, start: int, look: str = "day"):
    """start: the row where the simulated car begins. look: night darkens the video to what our low beams would reach."""
    self.rec, self.j, self.first = recording, start, start
    self.track = recording.lanes()
    c = recording.cameras
    self.cameras = {"narrow": c.narrow_road, "wide": c.wide_road}
    self.video = {k: Video(recording.data, recording.drive, n, cam.width, cam.height)
                  for (k, cam), n in zip(self.cameras.items(), ("fcamera", "ecamera"), strict=True)}
    self.light = Light(1.0, (15, 16, 22), 700.0, headlights=True) if look == "night" else Light()
    self.beams: dict[str, tuple[np.ndarray, int]] = {}
    self._lit = -1
    self._profile: tuple[int, np.ndarray, np.ndarray] = (-1, np.zeros(1), np.zeros(1))

  @property
  def height(self) -> float:
    return float(np.clip(self.rec.rows["height"][self.j], 1.0, 1.6))

  def ended(self) -> bool:
    return self.j >= len(self.rec) - 2

  def advance(self, pose: Pose, v: float) -> None:
    """The recorded picture to look at: the last one taken from behind the simulated car."""
    n = len(self.rec) - 1
    while self.j < n and pose.seen_from(self.rec.pose(self.j + 1))[0] >= 0.0 and self.rec.s[self.j + 1] > self.rec.s[self.j]:
      self.j += 1
    if self.j < n and self.rec.s[self.j + 1] - self.rec.s[self.j] < 0.02 and v < 0.5:
      self.j += 1  # both stand: time goes on, and a light can change

  def off(self, pose: Pose) -> tuple[float, float, float]:
    """(forward, right, yaw) of the car from where the picture was taken."""
    return pose.seen_from(self.rec.pose(self.j))

  def ground_at(self, forward: float) -> tuple[float, float]:
    """(how far the road is below the camera, how much it falls per meter) ahead. With the camera's shaking, which moves everything in the picture."""
    if self._profile[0] != self.j:
      first = self.rec.s[self.j] / BIN
      falls = np.cumsum(self.rec.bend[int(first):int(first) + round(160 / BIN)]) * BIN
      self._profile = self.j, falls, np.cumsum(falls) * BIN
    _, falls, down = self._profile
    x, shake = np.arange(1, len(falls) + 1) * BIN, float(self.rec.shake[self.j])
    return float(np.interp(forward, x, down)) + self.height + shake * forward, float(np.interp(forward + 2.0, x, falls)) + shake

  def traffic(self) -> float:
    """How near a car was ahead in the recording, m."""
    return float(self.rec.rows["lead_x"][self.j]) if self.rec.rows["lead_p"][self.j] > 0.5 else math.inf

  def planes(self, camera: str) -> Planes:
    column = "frame" if camera == "narrow" else "wide_frame"
    return self.video[camera].get(int(self.rec.minute[self.j]), int(self.rec.rows[column][self.j]))

  def look(self, view: View, pose: Pose, near: float = 0.0) -> Planes:
    r = self.rec.rows
    lens = Lens(self.cameras[view.camera].intrinsics, np.array([r["roll"][self.j], r["pitch"][self.j], r["yaw"][self.j]]), self.height)
    forward, right, yaw = self.off(pose)
    picture = lens.look(self.planes(view.camera), view, forward, right, yaw, smooth=view.name in ("screen", "room"))
    if self.light.headlights:
      return self._night(picture, view)
    if view is NARROW and self.j != self._lit:
      self._judge_light(picture)
    return picture

  def _night(self, planes: Planes, view: View) -> Planes:
    """A picture taken by day, as if only our low beams lit it. What stands up is lit like the ground behind its picture, so tall things come out a
    little darker than they are. Lit red lamps stay, and what is much brighter than around it on the road, as painted lines, throws the light back."""
    y, u, v = (p.astype(np.float32) for p in planes)
    if view.name not in self.beams:
      k, h, w = view.k, view.height, view.width
      row, column = np.mgrid[0:h, 0:w].astype(np.float32)
      forward = np.minimum(self.height * k[1, 1] / np.maximum(row + 0.5 - k[1, 2], 0.25), 2000.0)
      lit = low_beams(forward, (column - k[0, 2]) / k[0, 0] * forward, 0.0)
      self.beams[view.name] = np.where(row < view.horizon, 0.06, np.maximum(lit, 0.06)).astype(np.float32), view.horizon
    beam, horizon = self.beams[view.name]
    level = beam.copy()
    painted = y - cv2.blur(y, (41, 1)) > 22
    painted[:horizon] = False
    level[painted] = np.minimum(level[painted] * REFLECTED, 1.0)
    lamp = cv2.resize(((v > 158) & (cv2.resize(y, (v.shape[1], v.shape[0]), interpolation=cv2.INTER_AREA) > 70)).astype(np.float32), (y.shape[1], y.shape[0]))
    level = np.maximum(level, lamp)
    small = cv2.resize(level, (u.shape[1], u.shape[0]), interpolation=cv2.INTER_AREA)
    noise = np.random.default_rng(self.j).normal(0.0, 2.5, y.shape)
    return (np.clip(16 + (y - 16) * level + noise, 0, 255).astype(np.uint8), np.clip(128 + (u - 128) * small, 0, 255).astype(np.uint8),
            np.clip(128 + (v - 128) * small, 0, 255).astype(np.uint8))

  def _judge_light(self, narrow: Planes) -> None:
    self._lit = self.j
    y = narrow[0]
    road = float(np.median(y[120:240, 176:336]))
    gain = float(np.clip((road - 16) / 78.0, 0.2, 1.5))  # 78: this road's asphalt when lit like the drawn cars' colors
    sky = to_rgb(narrow)[2:30].reshape(-1, 3).mean(axis=0)
    self.light.gain += (gain - self.light.gain) * (1.0 if self.j == self.first else 0.05)
    self.light.haze = tuple(float(c) for c in sky)

  def close(self) -> None:
    for video in self.video.values():
      video.close()


def windows(data: Path, drive: str, minutes: list[int], cache: Path | None, seconds: float, least_speed: float = 12.0, far: float = 90.0) -> list[dict]:
  """Stretches where nothing was ahead, both lines are seen and the recorded car kept its speed: good places to put something in."""
  out = []
  for run in _runs(minutes):
    rec = Recording(data, drive, run, cache)
    r, n = rec.rows, round(seconds * FPS)
    clear = (r["lead_p"] < 0.3) | (r["lead_x"] > far)
    fine = clear & (r["left_p"] > SURE) & (r["right_p"] > SURE) & (rec.v > least_speed) & (r["signal"] == 0)
    score = np.convolve(fine.astype(float), np.ones(n) / n, "valid") if len(fine) >= n else np.zeros(0)
    i = 0
    while i < len(score):
      if score[i] >= 0.93 and clear[i:i + n].all():
        turned = float(np.ptp(np.degrees(rec.yaw[i:i + n])))
        v = rec.v[i:i + n] * 2.23694
        out.append({"drive": drive, "minute": int(rec.minute[i]), "second": round(float(r["frame"][i]) / FPS, 1), "mph": round(float(v.mean()), 1),
                    "least_mph": round(float(v.min()), 1), "turned_deg": round(turned, 1), "lines": round(float(score[i]), 2)})
        i += n
      else:
        i += 5
  return out


def _runs(minutes: list[int]) -> list[list[int]]:
  out: list[list[int]] = []
  for m in minutes:
    if out and m == out[-1][-1] + 1 and len(out[-1]) < 6:
      out[-1].append(m)
    else:
      out.append([m])
  return out
