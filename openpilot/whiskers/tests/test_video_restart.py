"""The video encoder that hangs and is started again (video_restart.py, video_stopped.py, loggerd.cc, v4l_encoder.cc)."""
import os
import signal
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

import openpilot.cereal.messaging as messaging
from msgq.visionipc import VisionIpcServer
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import Priority
from openpilot.system.manager.process import NativeProcess, ensure_running
from openpilot.system.manager.process_config import managed_processes
from openpilot.tools.lib.logreader import LogReader
from openpilot.whiskers import notices, processes, safe_start
from openpilot.whiskers.video_restart import MOST, VideoRestart
from openpilot.whiskers.video_stopped import GONE, STOPPED, VideoStopped

CAMERAS = (("fcamera.hevc", "narrowRoadEncodeIdx"), ("ecamera.hevc", "wideRoadEncodeIdx"), ("dcamera.hevc", "cabinEncodeIdx"),
           ("qcamera.ts", "qNarrowRoadEncodeIdx"))


class TestRestart(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.wanted = True
    self.encoderd = NativeProcess("encoderd", ".", ["sleep", "60"], lambda started, params, CP: started and self.wanted)
    self.video, self.params = VideoRestart(), Params()

  def tearDown(self):
    self.encoderd.stop(sig=signal.SIGKILL)
    super().tearDown()

  def round(self, started=True):
    """What manager does"""
    began = time.monotonic()
    self.video.step(started, [self.encoderd])
    ensure_running([self.encoderd], started, self.params, None)
    assert time.monotonic() - began < 1, "manager waited: managerState would be late, and the driving would stop"

  def die(self):
    pid = self.encoderd.proc.pid
    os.kill(pid, signal.SIGKILL)
    while self.encoderd.proc.exitcode is None:
      time.sleep(0.005)
    return pid

  def test_a_dead_one_is_started_again(self):
    self.round()
    pid = self.encoderd.proc.pid
    self.round()
    assert self.encoderd.proc.pid == pid, "a living one is left alone"
    for _ in range(MOST):
      old = self.die()
      self.round()
      assert self.encoderd.proc.is_alive() and self.encoderd.proc.pid != old
    self.die()
    for _ in range(3):
      self.round()
    assert self.encoderd.proc.exitcode is not None, "not forever"
    state = self.encoderd.get_process_state_msg()
    assert state.shouldBeRunning and not state.running, "and the driver can be told"

  def test_the_next_drive_starts_over(self):
    self.round()
    for _ in range(MOST + 1):
      self.die()
      self.round()
    self.round(started=False)
    self.round()
    assert self.encoderd.proc.is_alive()
    self.die()
    self.round()
    assert self.encoderd.proc.is_alive()

  def test_not_at_the_end_of_the_drive(self):
    self.round()
    self.encoderd.stop(block=False)
    proc = self.encoderd.proc
    while proc.exitcode is None:
      time.sleep(0.005)
    self.video.step(True, [self.encoderd])
    assert self.video.restarts == 0 and self.encoderd.proc is proc

  def test_only_encoderd(self):
    other = SimpleNamespace(name="modeld", shutting_down=False, proc=SimpleNamespace(exitcode=1), stop=lambda: self.fail("not this one"))
    self.video.step(True, [other])
    self.video.step(True, [])

  def test_it_is_not_needed_to_drive(self):
    """Without this, selfdrived says "Process Not Running" and lets go of the wheel"""
    assert "encoderd" in processes.NOT_NEEDED_TO_DRIVE and "loggerd" not in processes.NOT_NEEDED_TO_DRIVE
    dead = SimpleNamespace(name="encoderd", shutting_down=False, proc=SimpleNamespace(exitcode=1))
    assert safe_start.dead([dead], processes.NOT_NEEDED_TO_DRIVE) == [], "nor does it count as a failed start"


class TestVideoStopped(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.source, self.shown, self.said = VideoStopped(), "", []
    self.sm = messaging.SubMaster(['managerState'])

  def drive(self, seconds, pid=100, running=True, wanted=True, covered=False) -> float:
    """Seconds that it was on the screen"""
    msg = messaging.new_message('managerState')
    msg.managerState.processes = [{"name": "modeld", "running": False, "shouldBeRunning": True},
                                  {"name": "encoderd", "pid": pid, "running": running, "shouldBeRunning": wanted}]
    self.sm.data['managerState'] = msg.as_reader().managerState
    on = 0
    for i in range(round(seconds * 100)):
      self.sm.updated['managerState'] = i % 50 == 0
      alert = self.source.update(self.sm, None, True, self.shown, False)
      if alert is not None and (not self.said or self.said[-1] != alert.alert_text_1):
        self.said.append(alert.alert_text_1)
      self.shown = alert.alert_type if alert is not None and not covered else ""
      on += bool(self.shown)
    return on / 100

  def test_an_ordinary_drive(self):
    assert self.drive(5, pid=0, running=False, wanted=False) == 0 and self.drive(3600) == 0
    assert self.drive(10, running=False, wanted=False) == 0, "the car was switched off"

  def test_once_for_a_restart(self):
    self.drive(8)
    assert abs(self.drive(600, pid=200) - 6) < 0.1 and self.said == [STOPPED[0]]
    assert self.drive(600, pid=300) == 0, "once in a drive"

  def test_seen_while_it_is_gone(self):
    self.drive(8)
    assert abs(self.drive(2, running=False) + self.drive(600, pid=200) - 6) < 0.1 and self.said == [STOPPED[0]]

  def test_it_does_not_come_back(self):
    self.drive(8)
    assert abs(self.drive(600, running=False) - 12) < 0.1 and self.said == [STOPPED[0], GONE[0]]

  def test_it_waits_for_other_alerts(self):
    self.drive(8)
    assert self.drive(30, pid=200, covered=True) == 0 and abs(self.drive(30, pid=200) - 6) < 0.1

  def test_it_cannot_disengage(self):
    self.drive(8)
    self.drive(1, pid=200)
    alert = self.source.update(self.sm, None, True, "", False)
    assert alert is not None and alert.priority == Priority.LOWER
    assert ("", VideoStopped) in notices.SOURCES


class TestFiles(OpenpilotTestCase):
  """The real loggerd and encoderd, with the encoder of a PC. encoderd is killed in the middle of the second segment"""
  SEGMENT = 5  # s

  def tearDown(self):
    for name in ("encoderd", "loggerd"):
      managed_processes[name].stop()
    super().tearDown()

  def test_the_files_go_on(self):
    Params().put_bool("RecordFront", True, block=True)
    Params().put_bool("RecordAudio", False, block=True)
    os.environ["LOGGERD_TEST"], os.environ["LOGGERD_SEGMENT_LENGTH"] = "1", str(self.SEGMENT)
    self.addCleanup(lambda: [os.environ.pop(name) for name in ("LOGGERD_TEST", "LOGGERD_SEGMENT_LENGTH")])
    w, h = 320, 240
    streams = (VisionStreamType.VISION_STREAM_NARROW_ROAD, VisionStreamType.VISION_STREAM_CABIN, VisionStreamType.VISION_STREAM_WIDE_ROAD)
    server = VisionIpcServer("camerad")
    for stream in streams:
      server.create_buffers_with_sizes(stream, 40, w, h, w * h * 3 // 2, w, w * h)
    server.start_listener()
    managed_processes["loggerd"].start()
    managed_processes["encoderd"].start()
    time.sleep(1)

    frame, picture = 0, np.zeros(w * h * 3 // 2, dtype=np.uint8).tobytes()

    def film(seconds: float) -> None:
      nonlocal frame
      for _ in range(round(seconds * 20)):
        frame += 1
        for stream in streams:
          server.send(stream, picture, frame, frame * 50_000_000, frame * 50_000_000)
        time.sleep(0.02)

    film(self.SEGMENT * 1.6 + 2)
    process, video = managed_processes["encoderd"], VideoRestart()
    os.kill(process.proc.pid, signal.SIGKILL)
    film(1)
    video.step(True, [process])
    process.start()
    killed_at = frame
    film(self.SEGMENT * 2 + 6)
    time.sleep(1)
    managed_processes["encoderd"].stop()
    managed_processes["loggerd"].stop()

    route = sorted(Path(Paths.log_root()).iterdir(), key=lambda p: int(p.name.rsplit("--", 1)[1]))
    after = 0
    assert len(route) >= 4
    for folder in route[:-1]:  # the last one ends with the test
      log = list(LogReader(str(folder / "rlog.zst")))
      for name, kind in CAMERAS:
        assert (folder / name).stat().st_size > 0, f"{folder.name} has no {name}"
        ids = [(getattr(m, kind).segmentId, getattr(m, kind).frameId) for m in log if m.which() == kind]
        assert [i for i, _ in ids] == list(range(len(ids))) and ids, f"{folder.name} {name}: a picture's number is its place in the file"
        frames = [f for _, f in ids]
        assert frames == list(range(frames[0], frames[0] + len(frames))), f"{folder.name} {name}: no gap within a file"
        after += frames[0] > killed_at - 5
    assert after >= len(CAMERAS), "there are whole files from after the restart"


if __name__ == "__main__":
  unittest.main()
