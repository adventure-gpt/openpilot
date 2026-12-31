"""The driving model's pictures straight out of the camera's buffers (WhiskersPilot).

Upstream copies both camera pictures into one buffer and that buffer to the graphics unit, for one upload to an external graphics card. On the 3X
processor and graphics unit have the same memory: it is 2 x 7.5 MB for nothing with every picture, inside the 50 ms that the route model needs all of.
On 2026-12-30 it was half a millisecond too slow for them, and answered up to 100 ms late (drives 0x20 and 0x23).

Here the warp gets the two buffers where they lie, as dmonitoringmodeld and signsd do it. compile_camera_warp.py only writes it where its pictures are the
same as the other one's. Without the file modeld copies as before.
"""
from __future__ import annotations

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.helpers import load_model, model_path


class CameraWarp:
  """One for all driving models of a process: a buffer is mapped once."""
  def __init__(self, width: int, height: int):
    artifact = load_model(f'driving_camera_warp_{width}x{height}')
    (self.size,), _, self.device = artifact['input_specs']['img']
    self.jit = artifact['run']
    self.blobs: dict = {}

  @classmethod
  def load(cls, width: int, height: int) -> CameraWarp | None:
    """None if it isn't there: it is optional, and a build that failed leaves a short note instead"""
    path = model_path(f'driving_camera_warp_{width}x{height}')
    try:
      return cls(width, height) if path.is_file() and path.stat().st_size > 1024 else None
    except Exception:
      cloudlog.exception("no warp for the camera's own buffers, modeld copies the pictures")
      return None

  def blob(self, data):
    """The camera has a few buffers and uses them in turn. They stay where they are for as long as the client is connected"""
    from tinygrad.tensor import Tensor
    address = np.frombuffer(data, dtype=np.uint8, count=self.size).ctypes.data
    if address not in self.blobs:
      self.blobs[address] = Tensor.from_blob(address, (self.size,), dtype='uint8', device=self.device)
    return self.blobs[address]

  def __call__(self, img, big_img, M_inv):
    """img, big_img: the data of two different buffers. M_inv: both matrices, on the device"""
    return self.jit(img=self.blob(img), big_img=self.blob(big_img), M_inv=M_inv)
