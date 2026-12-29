"""Where things are, and how a camera sees them.

The road is flat ground: x north, y east, yaw clockwise, meters and radians. A car's own frame is (forward, right, down) from its camera, as openpilot's
calibrated frame. A View is a virtual camera that looks straight along the car; the driving model's two inputs are views.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cached_property

import numpy as np

from openpilot.common.transformations.camera import view_frame_from_device_frame
from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE, medmodel_intrinsics, sbigmodel_intrinsics
from openpilot.common.transformations.orientation import rot_from_euler

try:
  import cv2
except ImportError:  # only pictures need it
  cv2 = None

CAMERA_HEIGHT = 1.22
HALF_CHROMA = np.array([[1.0, 1.0, 0.5], [1.0, 1.0, 0.5], [2.0, 2.0, 1.0]])  # the same warp for the half-size color planes

Planes = tuple[np.ndarray, np.ndarray, np.ndarray]  # Y, and U and V at half the size


@dataclass(frozen=True)
class Pose:
  """A camera's place on the ground."""
  x: float
  y: float
  yaw: float

  def seen_from(self, other: Pose) -> tuple[float, float, float]:
    """(forward, right, yaw) of this pose in the other's frame."""
    c, s, dx, dy = math.cos(other.yaw), math.sin(other.yaw), self.x - other.x, self.y - other.y
    return c * dx + s * dy, -s * dx + c * dy, wrap(self.yaw - other.yaw)

  def to_local(self, xy: np.ndarray) -> np.ndarray:
    """Points on the ground, (..., 2), as (forward, right)."""
    c, s = math.cos(self.yaw), math.sin(self.yaw)
    d = np.asarray(xy, dtype=np.float64) - (self.x, self.y)
    return np.stack((c * d[..., 0] + s * d[..., 1], -s * d[..., 0] + c * d[..., 1]), axis=-1)

  def ahead(self, forward: float, right: float = 0.0) -> tuple[float, float]:
    c, s = math.cos(self.yaw), math.sin(self.yaw)
    return self.x + c * forward - s * right, self.y + s * forward + c * right


def wrap(angle: float) -> float:
  return (angle + math.pi) % (2 * math.pi) - math.pi


@dataclass(frozen=True)
class View:
  name: str
  intrinsics: tuple[tuple[float, float, float], ...]
  width: int
  height: int
  camera: str  # which of the car's cameras it is made from: "narrow" or "wide"

  @cached_property
  def k(self) -> np.ndarray:
    return np.array(self.intrinsics)

  @cached_property
  def calib_from_view(self) -> np.ndarray:
    return np.linalg.inv(self.k @ view_frame_from_device_frame)

  @property
  def horizon(self) -> int:
    """The first row that looks down on the road."""
    return int(np.clip(math.ceil(self.k[1, 2]), 0, self.height))

  def project(self, points: np.ndarray) -> np.ndarray:
    """(..., 3) points (forward, right, down), all in front of the camera, to pixels."""
    z = points[..., 0]
    return np.stack((self.k[0, 2] + self.k[0, 0] * points[..., 1] / z, self.k[1, 2] + self.k[1, 1] * points[..., 2] / z), axis=-1)


def view(name: str, intrinsics: np.ndarray, width: int, height: int, camera: str) -> View:
  return View(name, tuple(tuple(float(v) for v in row) for row in intrinsics), width, height, camera)


NARROW = view("narrow", medmodel_intrinsics, *MEDMODEL_INPUT_SIZE, "narrow")
WIDE = view("wide", sbigmodel_intrinsics, *MEDMODEL_INPUT_SIZE, "wide")
MODEL_VIEWS = (NARROW, WIDE)
SCREEN = view("screen", np.array([[1400.0, 0, 480], [0, 1400.0, 236], [0, 0, 1]]), 960, 540, "narrow")  # for people to look at
ROOM = view("room", np.array([[330.0, 0, 320], [0, 330.0, 110], [0, 0, 1]]), 640, 270, "wide")


def model_input(planes: Planes) -> np.ndarray:
  """A model view's picture in the layout the driving model takes."""
  y, u, v = planes
  return np.stack((y[0::2, 0::2], y[1::2, 0::2], y[0::2, 1::2], y[1::2, 1::2], u, v))


def _warp(plane: np.ndarray, matrix: np.ndarray, width: int, height: int, smooth: bool) -> np.ndarray:
  flags = (cv2.INTER_LINEAR if smooth else cv2.INTER_NEAREST) | cv2.WARP_INVERSE_MAP
  return cv2.warpPerspective(plane, matrix, (width, height), flags=flags, borderMode=cv2.BORDER_REPLICATE)


class Lens:
  """One recorded camera: turns its pictures into views from a car a little off the recorded one's pose.

  What is below the horizon is taken for flat road and moves accordingly; the rest is far away and only turns. So a picture is good for a meter or two
  around the recorded path, and things that stand up near the road lean a little.
  """

  def __init__(self, intrinsics: np.ndarray, rpy: np.ndarray, height: float = CAMERA_HEIGHT):
    self.camera_from_calib = intrinsics @ view_frame_from_device_frame @ rot_from_euler(np.asarray(rpy, dtype=np.float64))
    self.height = height

  @classmethod
  def of(cls, view: View, height: float) -> Lens:
    """A view as if it were a camera, to look at a picture of it from a little further on."""
    lens = cls.__new__(cls)
    lens.camera_from_calib, lens.height = np.linalg.inv(view.calib_from_view), height
    return lens

  def matrix(self, view: View, forward: float, right: float, yaw: float, ground: bool) -> np.ndarray:
    c, s = math.cos(yaw), math.sin(yaw)
    moved = np.array([[c, -s, forward / self.height if ground else 0.0], [s, c, right / self.height if ground else 0.0], [0.0, 0.0, 1.0]])
    return self.camera_from_calib @ moved @ view.calib_from_view

  def look(self, planes: Planes, view: View, forward: float = 0.0, right: float = 0.0, yaw: float = 0.0, smooth: bool = False) -> Planes:
    still = abs(forward) < 1e-6 and abs(right) < 1e-6
    parts = [(0, view.height, True)] if still else [(0, view.horizon, False), (view.horizon, view.height, True)]
    out = []
    for i, plane in enumerate(planes):
      scale = 2 if i else 1
      rows = []
      for top, bottom, ground in parts:
        a, b = -(-top // scale), -(-bottom // scale)
        if b <= a:
          continue
        m = self.matrix(view, forward, right, yaw, ground)
        m = m * HALF_CHROMA if i else m
        rows.append(_warp(plane, m @ np.array([[1.0, 0, 0], [0, 1.0, a], [0, 0, 1.0]]), view.width // scale, b - a, smooth))
      out.append(np.vstack(rows))
    return out[0], out[1], out[2]


# BT.601, video range: what the cameras' video and openpilot's own simulator use
YUV = np.array([[0.257, 0.504, 0.098], [-0.148, -0.291, 0.439], [0.439, -0.368, -0.071]], dtype=np.float32)
YUV_ZERO = (16.0, 128.0, 128.0)


def to_yuv(rgb: np.ndarray) -> Planes:
  h, w = rgb.shape[:2]
  flat = cv2.cvtColor(rgb, cv2.COLOR_RGB2YUV_I420)
  chroma = flat[h:].reshape(2, h // 2, w // 2)
  return flat[:h].copy(), chroma[0].copy(), chroma[1].copy()


def to_rgb(planes: Planes) -> np.ndarray:
  y, u, v = planes
  h, w = y.shape
  return cv2.cvtColor(np.concatenate((y.reshape(-1), u.reshape(-1), v.reshape(-1))).reshape(h * 3 // 2, w), cv2.COLOR_YUV2RGB_I420)
