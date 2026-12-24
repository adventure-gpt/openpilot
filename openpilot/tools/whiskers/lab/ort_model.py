"""modeld's ModelState on ONNX Runtime, so the whole stack runs in real time on a PC with an NVIDIA GPU.

tinygrad's CPU build takes about 0.5 s per frame on a desktop, far too slow for a closed loop. With
WHISKERS_PC_ONNX=1, modeld uses this class instead (never on comma hardware). Preparation is lab/driver.py's,
which reproduces the compiled warps; outputs agree with the tinygrad build to a few centimeters of plan.
"""
from __future__ import annotations

import numpy as np

from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.modeld.helpers import MODELS_DIR
from openpilot.selfdrive.modeld.nav_inputs import NavInputs
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
from openpilot.tools.whiskers.lab.driver import UV_SCALE, OnnxDriver, _sample_index
from openpilot.whiskers.models import KNAV, ROUTE_MODELS, STOCK


class OrtModelState:
  vision_input_names = ('img', 'big_img')
  chestnut = False

  def __init__(self, cam_w: int, cam_h: int, chestnut: bool, route_model: str | None = None):
    assert not chestnut
    self.name = KNAV if route_model in ROUTE_MODELS else STOCK
    self.driver = OnnxDriver(str(MODELS_DIR / f"{ROUTE_MODELS[route_model].file if route_model in ROUTE_MODELS else 'driving_supercombo'}.onnx"))
    self.width, self.height = cam_w, cam_h
    self.stride, self.y_height, _, _ = get_nv12_info(cam_w, cam_h)
    self.metadata = self.driver.metadata  # modeld reads it from the route model
    self.nav: NavInputs | None = NavInputs(self.driver.inputs, self.driver.metadata) if self.driver.takes_route else None
    self.prev_desire = np.zeros(ModelConstants.DESIRE_LEN, dtype=np.float32)
    self._maps: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}

  def _image(self, key: str, data, transform: np.ndarray) -> np.ndarray:
    cached = self._maps.get(key)
    if cached is None or not np.array_equal(cached[0], transform):
      w, h = MEDMODEL_INPUT_SIZE
      cached = (transform.copy(), _sample_index(transform, w, h, self.width, self.height),
                _sample_index(transform * UV_SCALE, w // 2, h // 2, self.width // 2, self.height // 2))
      self._maps[key] = cached
    flat = np.frombuffer(data, dtype=np.uint8)
    y = flat[:self.stride * self.height].reshape(self.height, self.stride)[:, :self.width]
    offset = self.stride * self.y_height
    uv = flat[offset:offset + self.stride * (self.height // 2)].reshape(self.height // 2, self.stride)[:, :self.width]
    luma = y.ravel()[cached[1]]
    return np.stack((luma[0::2, 0::2], luma[1::2, 0::2], luma[0::2, 1::2], luma[1::2, 1::2],
                     uv[:, 0::2].ravel()[cached[2]], uv[:, 1::2].ravel()[cached[2]]))

  def run(self, bufs, transforms, inputs, after_enqueue=None):
    images = np.stack([self._image(k, bufs[k].data, transforms[k]) for k in self.vision_input_names])
    inputs['desire_pulse'][0] = 0
    pulse = np.where(inputs['desire_pulse'] - self.prev_desire > .99, inputs['desire_pulse'], 0)
    self.prev_desire[:] = inputs['desire_pulse']
    outputs = self.driver.step(images, tuple(inputs['action_t']), tuple(inputs['traffic_convention']), inputs.get('nav_map'), inputs.get('navigation'),
                               desire=pulse)
    if after_enqueue is not None:
      after_enqueue()
    return outputs

  def reset(self) -> None:
    self.driver.reset()
    self.prev_desire[:] = 0
    if self.nav is not None:
      self.nav.reset()

  def warmup(self) -> None:
    self.reset()
