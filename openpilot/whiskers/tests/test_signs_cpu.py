"""The network for signs and lights on the processor (signs_cpu.c) against the .onnx files it is made from. Compiled here, not taken from the build: CI's
computers share a cache, and a comparison that is skipped proves nothing."""
import os
import platform
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from openpilot.selfdrive.modeld.helpers import MODELS_DIR
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
from openpilot.whiskers import signs_cpu, signsd
from openpilot.whiskers.road_signs import INPUT_H, INPUT_W, LOW, PARTS, Eye

ONNX = [str(MODELS_DIR / f"road_signs_{n + 1}.onnx") for n in range(PARTS)]
MARCH = {"x86_64": ["-march=haswell"], "aarch64": ["-march=armv8.2-a+fp16"]}


def picture(rng: np.random.Generator, width: int, height: int) -> np.ndarray:
  """A camera's buffer with patches of all sizes and a little noise: noise alone finds nothing, and as much of it as that is in no real picture"""
  size = get_nv12_info(width, height)[3]
  stride, y_height, *_ = get_nv12_info(width, height)
  out = rng.integers(112, 144, size, dtype=np.uint8)
  luma = out[:stride * y_height].reshape(y_height, stride)
  for _ in range(400):
    y, x, h, w = rng.integers(0, height), rng.integers(0, width), *rng.integers(4, 120, 2)
    luma[y:y + h, x:x + w] = luma[y:y + h, x:x + w] // 4 + rng.integers(0, 224, dtype=np.uint8)
  return out


def planes_of(data: np.ndarray, matrix: np.ndarray, width: int, height: int) -> np.ndarray:
  """What compile_warp.py makes of it, pixel by pixel"""
  stride, y_height, *_ = get_nv12_info(width, height)
  luma, color = data[:stride * height].reshape(height, stride), data[stride * y_height:][:stride * (height // 2)].reshape(height // 2, stride)

  def at(rows: int, columns: int, m: np.ndarray, h: int, w: int) -> tuple:
    y, x = np.meshgrid(np.arange(rows, dtype=np.float32), np.arange(columns, dtype=np.float32), indexing="ij")
    u, v = m[0, 0] * x + m[0, 1] * y + m[0, 2], m[1, 0] * x + m[1, 1] * y + m[1, 2]
    return np.clip(np.round(v), 0, h - 1).astype(int), np.clip(np.round(u), 0, w - 1).astype(int)
  y = luma[at(2 * INPUT_H, 2 * INPUT_W, matrix, height, width)]
  v, u = at(INPUT_H, INPUT_W, matrix * np.array([[1, 1, .5], [1, 1, .5], [2, 2, 1]], np.float32), height // 2, width // 2)
  return np.stack([y[0::2, 0::2], y[1::2, 0::2], y[0::2, 1::2], y[1::2, 1::2], color[v, 2 * u], color[v, 2 * u + 1]]).astype(np.float32)


@unittest.skipIf(sys.platform == "darwin", "it is only built on Linux")
class TestSignsOnTheProcessor(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    folder = tempfile.TemporaryDirectory()
    cls.addClassCleanup(folder.cleanup)
    cls.library, cls.half, cls.plan = (Path(folder.name) / name for name in ("signs.so", "half.so", "signs.bin"))
    for library, option in ((cls.library, []), (cls.half, ["-DHALF"])):
      subprocess.check_call(["clang", "-O3", *MARCH[platform.machine()], *option, "-ffast-math", "-fno-finite-math-only", "-Wall", "-Werror", "-Wno-psabi",
                             "-shared", "-fPIC", str(signs_cpu.FOLDER / "signs_cpu.c"), "-o", str(library), "-lm", "-lpthread"])
    subprocess.check_call([sys.executable, signs_cpu.__file__, *ONNX, "--output", str(cls.plan)], env=os.environ | {"DEV": "CPU"})
    for name, value in (("LIBRARY", cls.library), ("PLAN", cls.plan)):
      patch = mock.patch.object(signs_cpu, name, value)
      patch.start()
      cls.addClassCleanup(patch.stop)

  def look(self, cores=(), library=None) -> signs_cpu.Look:
    return signs_cpu.Look(self.plan, library or self.library, cores)

  def onnx(self, planes: np.ndarray) -> np.ndarray:
    from tinygrad import Tensor
    from tinygrad.nn.onnx import OnnxRunner
    values = {"planes": Tensor(planes[None])}
    for path in ONNX:
      part = OnnxRunner(path)
      values |= {name: value.realize() for name, value in part({name: values[name] for name in part.graph_inputs}).items()}
    return values["signs"].numpy()[0]

  def test_the_same_as_the_onnx(self):
    rng = np.random.default_rng(1)
    look = self.look((0, 1))
    look.camera(np.eye(3, dtype=np.float32), 1928, 1208, *self.where(1928, 1208))
    data = picture(rng, 1928, 1208)
    look.picture(data)
    ours, theirs = look.run(), self.onnx(planes_of(data, np.eye(3, dtype=np.float32), 1928, 1208))
    peaks = theirs[:2] > 0.0
    self.assertGreater(theirs[:2].max(), 0.05, "nothing in the picture looks like a sign")
    np.testing.assert_array_equal(ours[:2] > 0.0, peaks)
    np.testing.assert_allclose(ours[:2], theirs[:2], atol=2e-3)
    np.testing.assert_allclose(ours[2:6, peaks.any(0)], theirs[2:6, peaks.any(0)], atol=2e-3)
    np.testing.assert_allclose(ours[6:, peaks.any(0)], theirs[6:, peaks.any(0)], atol=1e-2, rtol=2e-3)

  def test_half_precision(self):
    """The 3X calculates with half of the digits. What it finds is the same, and as sure to 0.02. Far below LOW small peaks may merge with others"""
    data, matrix = picture(np.random.default_rng(1), 1928, 1208), np.eye(3, dtype=np.float32)
    outputs = []
    for library in (self.library, self.half):
      look = self.look(library=library)
      look.camera(matrix, 1928, 1208, *self.where(1928, 1208))
      look.picture(data)
      outputs.append(look.run())
    self.assertTrue(np.isfinite(outputs[1]).all())
    (y, x), kind = np.nonzero(outputs[0][:2].max(0) > LOW / 2), outputs[0][:2].argmax(0)
    self.assertGreater(len(y), 0)
    for v, u in zip(y, x, strict=True):
      near = outputs[1][kind[v, u], max(v - 3, 0):v + 4, max(u - 3, 0):u + 4]  # of cells as sure as each other another one may be the peak
      self.assertLess(np.abs(near - outputs[0][kind[v, u], v, u]).min(), 0.02)

  def where(self, width: int, height: int) -> tuple[int, int]:
    stride, y_height, *_ = get_nv12_info(width, height)
    return stride, stride * y_height

  def test_both_cameras(self):
    """The picture as the graphics unit's warp makes it, for both sensors, with one thread and with two"""
    for size in ((1928, 1208), (1344, 760)):
      with self.subTest(size):
        matrix, data = Eye.of_camera(*size, 2648.0)[1], picture(np.random.default_rng(2), *size)
        one, two = self.look(), self.look((0, 1))
        one.set_planes(planes_of(data, matrix, *size))
        two.camera(matrix, *size, *self.where(*size))
        two.picture(data)
        wanted = one.run()
        np.testing.assert_array_equal(two.run(), wanted)
        self.assertGreater(np.count_nonzero(wanted[:2]), 100)

  def test_everything_else_goes_first(self):
    """Both threads as the 3X has them: only when nothing else wants the core, and each on one of its own. camerad has ordinary priority there"""
    def threads() -> set[int]:
      return {int(t) for t in os.listdir("/proc/self/task")}
    mine = sorted(os.sched_getaffinity(0))[:2]
    if len(mine) < 2:
      self.skipTest("one core")
    before = threads()
    with mock.patch.object(signsd, "COMMA_HARDWARE", True), mock.patch.object(signsd, "CORES", tuple(mine)):
      network = signsd.OnProcessor(1928, 1208)
    self.assertEqual(sorted((os.sched_getscheduler(t), *os.sched_getaffinity(t)) for t in threads() - before), [(os.SCHED_IDLE, c) for c in mine])
    self.assertIsNone(network.error)

  def test_in_its_own_thread(self):
    """signsd's part of it: other pictures give other results, in the order they were asked for"""
    matrix = Eye.of_camera(1928, 1208, 2648.0)[1]
    pictures = [picture(np.random.default_rng(n), 1928, 1208) for n in (3, 4)]
    look, wanted = self.look(), []
    for data in pictures:
      look.camera(matrix, 1928, 1208, *self.where(1928, 1208))
      look.picture(data)
      wanted.append(look.run())
    self.assertFalse(np.array_equal(*wanted))
    network = signsd.OnProcessor(1928, 1208)
    for n in (0, 1, 1, 0):
      network.start(pictures[n], matrix)
      self.assertTrue(network.busy)
      end = time.monotonic() + 30
      while (output := network.step()) is None and time.monotonic() < end:
        time.sleep(0.005)
      np.testing.assert_array_equal(output, wanted[n])
      self.assertTrue(not network.busy and len(network.took) == 2 and min(network.took) > 0)

  def test_it_says_what_is_wrong(self):
    with mock.patch.object(signs_cpu, "PLAN", self.library), self.assertRaises(RuntimeError):
      signsd.OnProcessor(1928, 1208)
    network = signsd.OnProcessor(1928, 1208)
    network.start(np.zeros(10, np.uint8), np.eye(3, dtype=np.float32))  # too small for a picture
    with self.assertRaises(RuntimeError):
      network.step(10.0)
    self.assertTrue(signs_cpu.available())
    with mock.patch.object(signs_cpu, "PLAN", Path("/nowhere")):
      self.assertFalse(signs_cpu.available())


if __name__ == "__main__":
  unittest.main()
