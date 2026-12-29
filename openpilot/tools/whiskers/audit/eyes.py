"""The driving model itself on a drive's small pictures (qcamera), for drives whose full video is gone: rollout.py with "eyes" in its variant.

The model sees the road from the place where the virtual car is, so nothing of what the driver did there is in its answer. What is worse than on the
car: the pictures are 526 pixels wide and strongly compressed, and there is no wide camera: its picture is made from the narrow one, and dark outside
of that. stops.py's check against the drives with full video says how much that matters."""

import os
import subprocess

import numpy as np

from ffmpeg import BIN_DIR
from openpilot.cereal import log, messaging
from openpilot.common.transformations.camera import DEVICE_CAMERAS, view_frame_from_device_frame
from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE, calib_from_medmodel, calib_from_sbigmodel
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.modeld.fill_model_msg import PublishState, fill_model_msg
from openpilot.selfdrive.modeld.helpers import MODELS_DIR
from openpilot.selfdrive.modeld.modeld import get_action_from_model
from openpilot.tools.whiskers.lab.driver import OnnxDriver

W, H = 526, 330
N = W * H * 3 // 2
MW, MH = MEDMODEL_INPUT_SIZE
LONG_DELAY = 0.875  # what modeld uses for the Sonata: its own delay and the smoothing


def rays(w, h):
  x, y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
  return np.stack((x.ravel(), y.ravel(), np.ones(w * h, np.float32)))


LUMA, CHROMA = rays(MW, MH), rays(MW // 2, MH // 2)
HALF = np.array([[1.0, 1.0, 0.5], [1.0, 1.0, 0.5], [2.0, 2.0, 1.0]])


def look(plane, matrix, grid, dark):
  """One plane of the picture, from a direction of the model's. dark: what is outside of the picture"""
  h, w = plane.shape
  p = matrix.astype(np.float32) @ grid
  x, y = np.rint(p[0] / p[2]).astype(np.int32), np.rint(p[1] / p[2]).astype(np.int32)
  inside = (x >= 0) & (x < w) & (y >= 0) & (y < h) & (p[2] > 0)
  return np.where(inside, plane[np.clip(y, 0, h - 1), np.clip(x, 0, w - 1)], dark).astype(np.uint8)


class Eyes:
  def __init__(self, folder, route, sensor="ox03c10"):
    self.folder, self.route = folder, next(f for f in sorted(os.listdir(folder)) if f.startswith(route)).rsplit("--", 1)[0]
    camera = DEVICE_CAMERAS[("tizi", sensor)].narrow_road
    self.intrinsics = np.diag([W / camera.width, H / camera.height, 1.0]) @ camera.intrinsics
    self.model = OnnxDriver(str(MODELS_DIR / "driving_supercombo.onnx"), providers=None if os.environ.get("EYES_GPU") else ["CPUExecutionProvider"])
    print("the model runs on", self.model.session.get_providers()[0])
    self.previous, self.published = log.ModelDataV2.Action(), PublishState()
    self.desire = np.zeros(ModelConstants.DESIRE_LEN, np.float32).reshape(self.model.inputs["desire"][0])
    self.process, self.minute, self.at, self.picture = None, None, -1, None

  def frame(self, minute, k):
    if minute != self.minute:
      if self.process is not None:
        self.process.kill()
      self.process = subprocess.Popen(
        [
          os.path.join(BIN_DIR, "ffmpeg"),
          "-v",
          "error",
          "-threads",
          "1",
          "-i",
          f"{self.folder}/{self.route}--{minute}.ts",
          "-an",
          "-vsync",
          "0",
          "-f",
          "rawvideo",
          "-pix_fmt",
          "yuv420p",
          "-",
        ],
        stdout=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
      )
      self.minute, self.at = minute, -1
    while self.at < k:
      raw = self.process.stdout.read(N)
      if len(raw) < N:
        break  # the last picture of the minute stays
      self.picture, self.at = np.frombuffer(raw, np.uint8), self.at + 1
    return self.picture

  def see(self, minute, k, ahead, rpy, height, v, t):
    """modelV2 as modeld would send it, from `ahead` meters past where picture k was taken"""
    raw = self.frame(minute, k)
    y, u, w = raw[: W * H].reshape(H, W), raw[W * H : W * H * 5 // 4].reshape(H // 2, W // 2), raw[W * H * 5 // 4 :].reshape(H // 2, W // 2)
    forward = np.array([[1, 0, ahead / height], [0, 1, 0], [0, 0, 1.0]])
    base = self.intrinsics @ view_frame_from_device_frame @ rot_from_euler(np.asarray(rpy)) @ forward
    pictures = []
    for model_frame in (calib_from_medmodel, calib_from_sbigmodel):
      m = base @ model_frame
      a = look(y, m, LUMA, 0).reshape(MH, MW)
      pictures.append(
        np.stack((a[0::2, 0::2], a[1::2, 0::2], a[0::2, 1::2], a[1::2, 1::2], *(look(c, m * HALF, CHROMA, 128).reshape(MH // 2, MW // 2) for c in (u, w))))
      )
    out = self.model.step(np.stack(pictures), (0.275, LONG_DELAY), desire=self.desire)
    action = get_action_from_model(out, self.previous, 0.275, LONG_DELAY, v)
    self.previous = action
    msg = messaging.new_message("modelV2")
    fill_model_msg(msg, out, action, self.published, 0, 0, 0, 0.0, 0, 0.0, True)
    msg.logMonoTime = t
    return msg
