"""Run a driving model ONNX over recorded video exactly as modeld would, on a GPU through ONNX Runtime.

Input preparation reproduces the compiled warps (nearest-neighbor, tinygrad_repo/examples/openpilot/compile_warp.py)
and modeld's recurrent state handling: every state_* input is fed the previous frame's next_state_* output.
"""
from __future__ import annotations

import base64
import math
import pickle

import numpy as np

from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE, get_warp_matrix
from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
from openpilot.selfdrive.modeld.parse_model_outputs import Parser

T_IDXS = np.array(ModelConstants.T_IDXS)
UV_SCALE = np.array([[1.0, 1.0, 0.5], [1.0, 1.0, 0.5], [2.0, 2.0, 1.0]])


def _sample_index(matrix: np.ndarray, out_w: int, out_h: int, src_w: int, src_h: int) -> np.ndarray:
  x, y = np.meshgrid(np.arange(out_w), np.arange(out_h))
  p = matrix @ np.stack((x.ravel(), y.ravel(), np.ones(x.size)))
  if not matrix.any():  # modeld runs with an all-zero transform until the first calibration message
    return np.zeros((out_h, out_w), dtype=np.int64)
  sx = np.clip(np.round(p[0] / p[2]), 0, src_w - 1).astype(np.int64)
  sy = np.clip(np.round(p[1] / p[2]), 0, src_h - 1).astype(np.int64)
  return (sy * src_w + sx).reshape(out_h, out_w)


class Warp:
  """One camera's planar YUV420 frames to the model's 6x128x256 input, for a fixed calibration."""

  def __init__(self, rpy: np.ndarray, intrinsics: np.ndarray, wide: bool, width: int, height: int):
    w, h = MEDMODEL_INPUT_SIZE
    matrix = get_warp_matrix(np.asarray(rpy, dtype=np.float64), intrinsics, wide)
    self.y = _sample_index(matrix, w, h, width, height)
    self.uv = _sample_index(matrix * UV_SCALE, w // 2, h // 2, width // 2, height // 2)

  def __call__(self, y: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    luma = y.ravel()[self.y]
    return np.stack((luma[0::2, 0::2], luma[1::2, 0::2], luma[0::2, 1::2], luma[1::2, 1::2], u.ravel()[self.uv], v.ravel()[self.uv]))


def video_planes(path: str, start: int, stop: int):
  """(frame index, y, u, v) for frames [start, stop)."""
  import av
  with av.open(path) as container:
    stream = container.streams.video[0]
    stream.thread_type = "AUTO"
    for i, frame in enumerate(container.decode(stream)):
      if i >= stop:
        return
      if i < start:
        continue
      planes = []
      for k, plane in enumerate(frame.planes):
        w, h = (frame.width, frame.height) if k == 0 else (frame.width // 2, frame.height // 2)
        planes.append(np.frombuffer(plane, dtype=np.uint8).reshape(-1, plane.line_size)[:h, :w].copy())
      yield i, *planes


class OnnxDriver:
  def __init__(self, path: str, providers: list | None = None, threads: int | None = None):
    import onnxruntime as ort
    if hasattr(ort, "preload_dlls"):
      ort.preload_dlls()
    # grow memory as needed instead of doubling: the GPU is usually shared with training or another model
    cuda = ("CUDAExecutionProvider", {"arena_extend_strategy": "kSameAsRequested", "cudnn_conv_algo_search": "HEURISTIC"})
    options = ort.SessionOptions()
    if threads is not None:
      options.intra_op_num_threads, options.inter_op_num_threads = threads, 1
    self.session = ort.InferenceSession(path, options, providers=providers or [cuda, "CPUExecutionProvider"])
    self.metadata = dict(self.session.get_modelmeta().custom_metadata_map)
    self.slices = pickle.loads(base64.b64decode(self.metadata["output_slices"]))
    types = {"tensor(float)": np.float32, "tensor(float16)": np.float16, "tensor(uint8)": np.uint8}
    self.inputs = {i.name: (tuple(i.shape), types[i.type]) for i in self.session.get_inputs()}
    self.output_names = [o.name for o in self.session.get_outputs()]
    self.parser = Parser()
    self.reset()

  @property
  def provider(self) -> str:
    return self.session.get_providers()[0]

  @property
  def takes_route(self) -> bool:
    return "nav_map" in self.inputs

  def reset(self) -> None:
    self.state = {n: np.zeros(shape, dtype) for n, (shape, dtype) in self.inputs.items() if f"next_{n}" in self.output_names}

  def step(self, new_img: np.ndarray, action_t: tuple[float, float], traffic: tuple[float, float] = (1., 0.),
           nav_map: np.ndarray | None = None, navigation: np.ndarray | None = None, desire: np.ndarray | None = None) -> dict[str, np.ndarray]:
    feed = {"new_img": np.ascontiguousarray(new_img)}
    feed["desire"] = np.zeros(self.inputs["desire"][0], np.float32) if desire is None else np.asarray(desire, np.float32)
    feed["traffic_convention"] = np.array([traffic], np.float32)
    feed["action_t"] = np.array([action_t], np.float32)
    for name, value in (("nav_map", nav_map), ("navigation", navigation)):
      if name in self.inputs:
        shape, dtype = self.inputs[name]
        feed[name] = np.zeros(shape, dtype) if value is None else np.asarray(value, dtype).reshape(shape)
    # the recurrent state (several MB) stays on the GPU between frames
    binding = self.session.io_binding()
    for name, value in feed.items():
      binding.bind_cpu_input(name, value)
    for name, value in self.state.items():
      if isinstance(value, np.ndarray):
        binding.bind_cpu_input(name, value)
      else:
        binding.bind_ortvalue_input(name, value)
    device = "cuda" if self.provider == "CUDAExecutionProvider" else "cpu"
    for name in self.output_names:
      binding.bind_output(name, "cpu" if name == "outputs" else device)
    self.session.run_with_iobinding(binding)
    out = dict(zip(self.output_names, binding.get_outputs(), strict=True))
    self.state = {n: out[f"next_{n}"] for n in self.state}
    raw = out["outputs"].numpy()[0]
    return self.parser.parse_outputs({k: raw[np.newaxis, v].copy() for k, v in self.slices.items()})


def plan_of(outputs: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
  plan = outputs["plan"][0]
  return {"position": plan[:, Plan.POSITION], "velocity": plan[:, Plan.VELOCITY], "yaw": plan[:, Plan.T_FROM_CURRENT_EULER][:, 2]}


def at_time(values: np.ndarray, t: float) -> np.ndarray:
  """Interpolate a (33, ...) plan quantity at a time."""
  values = np.asarray(values)
  if values.ndim == 1:
    return np.interp(t, T_IDXS, values)
  return np.array([np.interp(t, T_IDXS, values[:, i]) for i in range(values.shape[1])])


def wrap_degrees(angle):
  return (np.asarray(angle) + 180) % 360 - 180


DEFAULT_ACTION_T = (0.275, 0.875)  # lateral and longitudinal action times modeld passes for a Hyundai

assert math.isclose(T_IDXS[-1], 10.0)
