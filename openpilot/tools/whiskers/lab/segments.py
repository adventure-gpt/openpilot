"""Segments for the lab: comma5k (Hugging Face) or your own drives labelled by openpilot.distill's localizer.

Both have the same layout: <segment>/{fcamera.hevc,ecamera.hevc,rlog.zst,frame_info.safetensors,localizer.safetensors}.
comma5k is under the "comma-av-dataset" license: development use only, and results computed on it are confidential.
Keep them on your machine; do not commit them to this (public) repository.
"""
from __future__ import annotations

import json
import os
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.common.transformations.coordinates import ecef2geodetic
from openpilot.common.transformations.orientation import rot_from_euler, rot_from_quat

LAB = Path(os.environ.get("WHISKERS_LAB", Path.home() / "whiskers-lab"))
REPO = "commaai/comma5k"
# cereal InitData.DeviceType ordinals: neo, tici, tizi, mici
CAMERAS = {"neo": ("neo", "unknown"), "tici": ("tici", "ar0231"), "tizi": ("tizi", "ar0231"), "mici": ("mici", "os04c10")}


def _device_name(ordinal: int) -> str:
  from openpilot.cereal import log
  return {v: k for k, v in log.InitData.DeviceType.schema.enumerants.items()}[ordinal]


@dataclass
class Segment:
  path: Path
  t: np.ndarray                # seconds, per road camera frame
  position: np.ndarray         # ECEF meters
  ecef_from_device: np.ndarray # rotation matrices
  velocity: np.ndarray         # ECEF m/s
  rpy: np.ndarray              # device from calibrated
  device: str
  size: tuple[int, int]
  has_wide: bool

  @property
  def id(self) -> str:
    return self.path.name

  @property
  def speed(self) -> np.ndarray:
    return np.linalg.norm(self.velocity, axis=1)

  @property
  def cameras(self):
    return DEVICE_CAMERAS[CAMERAS[self.device]]

  def geodetic(self) -> np.ndarray:
    """(longitude, latitude) per frame."""
    g = np.array([ecef2geodetic(p) for p in self.position])
    return g[:, [1, 0]]

  def future(self, frame: int, times: np.ndarray) -> np.ndarray:
    """The driven positions at frame + times, in the calibrated frame at `frame` (x forward, y right, z down)."""
    calib_from_ecef = rot_from_euler(self.rpy).T @ self.ecef_from_device[frame].T
    query = np.clip(self.t[frame] + times, self.t[0], self.t[-1])
    points = np.stack([np.interp(query, self.t, self.position[:, i]) for i in range(3)], axis=1)
    return (points - self.position[frame]) @ calib_from_ecef.T


def headings(lonlat: np.ndarray, speed: np.ndarray, t: np.ndarray, minimum: float = 1.0) -> np.ndarray:
  """Unwrapped course over ground in degrees clockwise from north, held while nearly stopped."""
  from openpilot.selfdrive.navigation.route import local_meters
  xy = local_meters(lonlat, lonlat[0])
  k = 5
  delta = np.zeros_like(xy)
  delta[k:-k] = xy[2 * k:] - xy[:-2 * k]
  course = np.degrees(np.arctan2(delta[:, 0], delta[:, 1]))
  good = (speed > minimum) & (np.hypot(*delta.T) > 0.3)
  if not good.any():
    return np.zeros(len(t))
  index = np.maximum.accumulate(np.where(good, np.arange(len(t)), -1))
  index[index < 0] = np.flatnonzero(good)[0]
  return np.degrees(np.unwrap(np.radians(course[index])))


def load(path: Path) -> Segment:
  from safetensors.numpy import load_file
  loc, info = load_file(path / "localizer.safetensors"), load_file(path / "frame_info.safetensors")
  states = loc["frame_states"]
  return Segment(path, loc["frame_t"].astype(np.float64), states[:, 0:3], rot_from_quat(states[:, 3:7]), states[:, 7:10], np.ravel(loc["rpy"])[-3:],
                 _device_name(int(np.ravel(info["device_type"])[0])),
                 (int(np.ravel(info["fcamera/width"])[0]), int(np.ravel(info["fcamera/height"])[0])), "ecamera/index" in info)


# comma5k access

def comma5k_ids() -> list[str]:
  cache = LAB / "comma5k_ids.json"
  if not cache.is_file():
    from huggingface_hub import HfApi
    names = HfApi().list_repo_files(REPO, repo_type="dataset")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(sorted({n.split('/')[1] for n in names if n.startswith("data/") and n.endswith("localizer.safetensors")})))
  return json.loads(cache.read_text())


def remote_tensors(session, segment: str, file: str, names: list[str]) -> dict[str, np.ndarray]:
  """Read a few tensors of a remote safetensors file with byte ranges instead of downloading all of it."""
  url = f"https://huggingface.co/datasets/{REPO}/resolve/main/data/{segment}/{file}"

  def read(start, length):
    r = session.get(url, headers={"Range": f"bytes={start}-{start + length - 1}"}, timeout=60)
    r.raise_for_status()
    return r.content

  head = read(0, 16384)
  size = struct.unpack("<Q", head[:8])[0]
  if size + 8 > len(head):
    head = read(0, size + 8)
  header = json.loads(head[8:8 + size])
  types = {"F64": np.float64, "F32": np.float32, "I64": np.int64, "I32": np.int32}
  out = {}
  for name in names:
    begin, end = header[name]["data_offsets"]
    out[name] = np.frombuffer(read(8 + size + begin, end - begin), types[header[name]["dtype"]]).reshape(header[name]["shape"])
  return out


def fetch(segment: str, files=("localizer.safetensors", "frame_info.safetensors", "fcamera.hevc", "ecamera.hevc")) -> Path:
  from huggingface_hub import hf_hub_download
  for file in files:
    hf_hub_download(REPO, f"data/{segment}/{file}", repo_type="dataset", local_dir=LAB / "comma5k")
  return LAB / "comma5k" / "data" / segment
