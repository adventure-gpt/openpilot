"""camera_warp.py: modeld without its copies of the camera's pictures has to say exactly what it says with them."""
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from msgq.visionipc import VisionIpcServer

from openpilot.cereal import messaging
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.modeld.helpers import knav_path, model_path
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
from openpilot.whiskers import camera_warp
from openpilot.whiskers.camera_warp import CameraWarp
from openpilot.whiskers.models import KNAV, STOCK

CAMERA = 1928, 1208
BUFFERS, PICTURES = 3, 8


def compare(name: str) -> None:
  """In a process of its own: both ways through modeld's ModelState, with pictures that come in the same few buffers in turn, as the camera's do"""
  from openpilot.selfdrive.modeld.modeld import ModelState
  warp, models = CameraWarp.load(*CAMERA), []
  assert warp is not None
  for way in (None, warp):
    ModelState.camera_warp = way
    models.append(ModelState(*CAMERA, False, name))
  copying, direct = models
  assert copying.packed_input.nbytes > 7e6 and direct.packed_input.nbytes < 1e6

  rng = np.random.default_rng(1)
  buffers = [{key: np.zeros(get_nv12_info(*CAMERA)[3], np.uint8) for key in direct.vision_input_names} for _ in range(BUFFERS)]
  before = None
  for i in range(PICTURES):
    now = buffers[i % BUFFERS]
    for data in now.values():
      data[:] = np.repeat(rng.integers(0, 256, len(data) // 64 + 1, dtype=np.uint8), 64)[:len(data)]
    zoom = {key: np.array([[z, .01 * i, 400], [0, z, 300 + 9 * i], [0, 0, 1]], np.float32) for key, z in zip(now, (1.6, 3.1), strict=True)}
    said = []
    for model in models:
      desire = np.zeros(ModelConstants.DESIRE_LEN, np.float32)
      desire[3] = i > 4
      inputs = {"desire_pulse": desire, "traffic_convention": np.array([1, 0], np.float32), "action_t": np.array([.3, .9], np.float32)}
      if model.nav is not None:
        inputs["nav_map"] = np.full(model.nav.nav_map.shape, 20. * i, np.float32)
        inputs["navigation"] = np.full(model.nav.navigation.shape, .1 * i, np.float32)
      said.append(model.run({key: SimpleNamespace(data=data) for key, data in now.items()}, zoom, inputs))
    assert said[0].keys() == said[1].keys()
    for key, value in said[0].items():
      np.testing.assert_array_equal(value, said[1][key], f"{key} of picture {i}")
    assert before is None or not np.array_equal(before, said[1]["plan"]), "the pictures don't reach the model"
    before = said[1]["plan"].copy()
  assert len(warp.blobs) == 2 * BUFFERS, "each buffer is mapped once"
  print("SAME")


def modeld(direct: bool) -> None:
  """The real process, with or without the copies. It says which it was"""
  from openpilot.selfdrive.modeld.modeld import main
  load = CameraWarp.load
  def chosen(width, height):
    warp = load(width, height) if direct else None
    print("copied" if warp is None else "direct", flush=True)
    return warp
  with mock.patch.object(CameraWarp, "load", chosen):
    main(demo=True)


class TestProcess(OpenpilotTestCase):
  """modeld itself, on the camera's own buffers as VisionIpc hands them over"""
  SENT = ("deviceState", "narrowRoadCameraState", "extrinsicsCalibration")

  def setUp(self):
    super().setUp()
    if not model_path(f"driving_warp_{CAMERA[0]}x{CAMERA[1]}").is_file():
      self.skipTest("models not built here")
    Params().put("WhiskersDrivingModel", "stock", block=True)
    stride, height, _, self.size = get_nv12_info(*CAMERA)
    self.pm = messaging.PubMaster(list(self.SENT))
    self.cameras = VisionIpcServer("camerad")
    for stream in (VisionStreamType.VISION_STREAM_NARROW_ROAD, VisionStreamType.VISION_STREAM_WIDE_ROAD):
      self.cameras.create_buffers_with_sizes(stream, BUFFERS, *CAMERA, self.size, stride, stride * height)
    self.cameras.start_listener()

  def answers(self, direct: bool) -> list[str]:
    with tempfile.NamedTemporaryFile("w") as out:
      said_so = Path(out.name)
      child = subprocess.Popen([sys.executable, "-c", f"from {__spec__.name} import modeld; modeld({direct})"], stdout=out, stderr=subprocess.STDOUT)
      try:
        # not wait_for_readers_to_update(): it still counts the process before this one, and then the first pictures come too early
        until = time.monotonic() + 120
        while "models loaded in" not in said_so.read_text() and child.poll() is None and time.monotonic() < until:
          time.sleep(.1)
        time.sleep(2)  # it subscribes right after that
        said, rng = [], np.random.default_rng(2)
        sock = messaging.sub_sock("modelV2", timeout=20000)
        for i in range(PICTURES if child.poll() is None else 0):
          device, camera, calibration = (messaging.new_message(s, valid=True) for s in self.SENT)
          device.deviceState.deviceType, camera.narrowRoadCameraState.sensor, camera.narrowRoadCameraState.frameId = "tizi", "ox03c10", i
          calibration.extrinsicsCalibration.rpyCalib = [0., .01 * i, 0.]
          for service, message in zip(self.SENT, (device, camera, calibration), strict=True):
            self.pm.send(service, message)
          at = 10 ** 9 + i * 50 * 10 ** 6
          for stream in (VisionStreamType.VISION_STREAM_WIDE_ROAD, VisionStreamType.VISION_STREAM_NARROW_ROAD):
            picture = np.repeat(rng.integers(0, 256, self.size // 64 + 1, dtype=np.uint8), 64)[:self.size]
            self.cameras.send(stream, picture.tobytes(), i, at, at)
          answer = messaging.recv_one(sock)
          if answer is None:
            break
          assert answer.modelV2.frameId == i
          said.append(str({k: v for k, v in answer.modelV2.to_dict().items() if k != "modelExecutionTime"}))
      finally:
        child.send_signal(signal.SIGINT)
        try:
          code = child.wait(20)
        except subprocess.TimeoutExpired:
          child.kill()
          code = child.wait()
      words = said_so.read_text()
    if code == -signal.SIGILL:
      self.skipTest("built for the processor of another computer")
    assert len(said) == PICTURES and ("direct" if direct else "copied") in words.splitlines(), words[-3000:]
    return said

  def test_modeld_itself_says_the_same_without_copies(self):
    direct, copied = self.answers(True), self.answers(False)
    assert len(set(direct)) == PICTURES, "the pictures don't reach the model"
    for i in range(PICTURES):
      assert direct[i] == copied[i], f"picture {i}"


class TestCameraWarp(unittest.TestCase):
  def test_modeld_says_the_same_without_copies(self):
    if not model_path(f"driving_warp_{CAMERA[0]}x{CAMERA[1]}").is_file():
      self.skipTest("models not built here")
    for name, path in ((STOCK, model_path("driving")), (KNAV, knav_path())):
      if path.is_file() and path.stat().st_size > 1024:
        child = subprocess.run([sys.executable, "-c", f"from {__spec__.name} import compare; compare({name!r})"], capture_output=True, text=True, check=False)
        if child.returncode == -signal.SIGILL:
          self.skipTest("built for the processor of another computer")  # GitHub's differ, and the build is shared
        assert child.returncode == 0 and child.stdout.strip().endswith("SAME"), child.stderr[-3000:]

  def test_modeld_copies_where_it_is_not_there(self):
    with tempfile.TemporaryDirectory() as folder:
      file = Path(folder) / "warp"
      with mock.patch.object(camera_warp, "model_path", lambda _: file), mock.patch.object(camera_warp.cloudlog, "exception") as said:
        assert CameraWarp.load(*CAMERA) is None
        file.write_text("compile failed")
        assert CameraWarp.load(*CAMERA) is None and not said.called
        file.write_bytes(b"x" * 4096)
        with mock.patch.object(camera_warp, "load_model", side_effect=RuntimeError("not one of ours")):
          assert CameraWarp.load(*CAMERA) is None and said.called


if __name__ == "__main__":
  unittest.main()
