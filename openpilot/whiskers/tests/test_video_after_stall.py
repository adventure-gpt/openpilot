"""The video goes on after the disk stalled (loggerd.cc).

On drive 0x54 (2027-01-01) loggerd stood still for 14 s over the end of a segment. It then took the waiting packets for dead cameras, began the next
segment too early, and never agreed with encoderd about the segment again: no video from 656 s on, 25 minutes of it on 0x51.
Here the real loggerd gets the packets of four made-up encoders, and every picture has its number written in it."""
import os
import re
import signal
import time
import unittest
from pathlib import Path

import openpilot.cereal.messaging as messaging
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.manager.process_config import managed_processes
from openpilot.tools.lib.logreader import LogReader

KEYFRAME = 8  # V4L2_BUF_FLAG_KEYFRAME
FPS = 20
GROUP = 15  # pictures from one keyframe to the next
# service: file, kind in the log
ENCODERS = {"narrowRoadEncodeData": ("fcamera.hevc", "narrowRoadEncodeIdx"), "wideRoadEncodeData": ("ecamera.hevc", "wideRoadEncodeIdx"),
            "cabinEncodeData": ("dcamera.hevc", "cabinEncodeIdx"), "qNarrowRoadEncodeData": ("qcamera.ts", "qNarrowRoadEncodeIdx")}
SMALL = "qNarrowRoadEncodeData"
OTHERS = ("accelerometer", "carState", "gyroscope")  # what else a drive has: the first and the last that loggerd looks at are not video


class TestVideoAfterStall(OpenpilotTestCase):
  def begin(self, segment: int, timeouts: bool, audio: bool = False) -> None:
    """A segment has this many seconds. With timeouts loggerd also begins a new one by the clock, as in the car"""
    Params().put_bool("RecordFront", True, block=True)
    Params().put_bool("RecordAudio", audio, block=True)
    os.environ["LOGGERD_TEST"], os.environ["LOGGERD_SEGMENT_LENGTH"] = "1", str(segment)
    if timeouts:
      os.environ["LOGGERD_TEST_TIMEOUTS"] = "1"
    self.per_segment, self.audio = segment * FPS, audio
    self.sent = dict.fromkeys(ENCODERS, 0)
    self.pm = messaging.PubMaster([*ENCODERS, *OTHERS, *(["rawAudioData"] if audio else [])])
    self.loggerd = managed_processes["loggerd"]
    self.loggerd.start()
    self.addCleanup(self.loggerd.stop)
    for service in self.pm.sock:
      assert self.pm.wait_for_readers_to_update(service, timeout=10, dt=0.01)

  def picture(self, service: str, number: int) -> None:
    msg = messaging.new_message(service, valid=True)
    data, place = getattr(msg, service), number % self.per_segment
    key = place % GROUP == 0
    data.idx = {"frameId": number, "encodeId": self.sent[service], "segmentNum": number // self.per_segment, "segmentId": place,
                "timestampSof": number * 50_000_000, "timestampEof": number * 50_000_000, "flags": KEYFRAME if key else 0,
                "type": "qcameraH264" if service == SMALL else "fullHEVC"}
    data.width, data.height = 526, 330
    data.data = (b"\0\0\0\1\x65" if key else b"\0\0\0\1\x41") + b"<%06d>" % number
    if key:
      data.header = b"\0\0\0\1\x67\x42\0\x1e"
    self.sent[service] += 1
    self.pm.send(service, msg)

  def rest(self) -> None:
    for service in OTHERS:
      self.pm.send(service, messaging.new_message(service))
    if self.audio:
      msg = messaging.new_message("rawAudioData")
      msg.rawAudioData.data, msg.rawAudioData.sampleRate = bytes(800 * 2), 16000
      self.pm.send("rawAudioData", msg)

  def drive(self, first: int, last: int, services=tuple(ENCODERS), pace: float = 1 / FPS) -> None:
    for number in range(first, last):
      for service in services:
        self.picture(service, number)
      self.rest()
      if pace:
        time.sleep(pace)
      elif number % 10 == 0:
        self.caught_up()

  def caught_up(self) -> None:
    for service in self.pm.sock:
      if not self.pm.wait_for_readers_to_update(service, timeout=10, dt=0.001):
        code = self.loggerd.proc.exitcode
        self.fail("loggerd hangs" if code is None else f"loggerd crashed: {code}")

  def end(self) -> dict[str, list[list[int]]]:
    """The pictures in each segment's file, for each encoder. The log has to say the same"""
    self.caught_up()
    time.sleep(0.2)
    assert self.loggerd.stop() == 0, "loggerd crashed"
    found: dict[str, list[list[int]]] = {service: [] for service in ENCODERS}
    self.folders = sorted(Path(Paths.log_root()).iterdir(), key=lambda p: int(p.name.rsplit("--", 1)[1]))
    for folder in self.folders:
      log = list(LogReader(str(folder / "rlog.zst")))
      for service, (name, kind) in ENCODERS.items():
        said = [getattr(m, kind).frameId for m in log if m.which() == kind]
        path = folder / name
        written = [int(n) for n in re.findall(rb"<(\d{6})>", path.read_bytes())] if path.exists() else []
        assert written == said, f"{folder.name} {name}: the file and the log disagree"
        found[service].append(written)
    for service, files in found.items():
      numbers = [n for file in files for n in file]
      print(service, [(f[0], f[-1], len(f)) if f else None for f in files])
      assert numbers == sorted(set(numbers)), f"{service}: twice, or not in order"
    return found

  def whole(self, found, first: int, last: int, services=tuple(ENCODERS)) -> None:
    """Every picture from first to last is there, and a segment's files belong together"""
    for service in services:
      missing = set(range(first, last)) - {n for file in found[service] for n in file}
      assert not missing, f"{service}: {len(missing)} pictures are missing, {min(missing)} to {max(missing)}"
    for i in range(len(self.folders)):
      parts = {n // self.per_segment for service in services for n in found[service][i] if first <= n < last}
      assert len(parts) <= 1, f"{self.folders[i].name}: has pictures from encoderd's segments {parts}"

  def test_an_ordinary_drive(self):
    self.begin(3, timeouts=True)
    self.drive(0, 240)
    found = self.end()
    self.whole(found, 0, 240)
    assert all([len(f) for f in files] == [60] * 4 for files in found.values())

  def stall(self, audio: bool) -> None:
    """The disk stalls over the end of a segment: loggerd stands still, all else goes on"""
    self.begin(3, timeouts=True, audio=audio)
    self.drive(0, 45)
    self.caught_up()
    os.kill(self.loggerd.proc.pid, signal.SIGSTOP)
    self.drive(45, 80)
    os.kill(self.loggerd.proc.pid, signal.SIGCONT)
    self.drive(80, 300)
    found = self.end()
    self.whole(found, 0, 300)
    assert len(self.folders) == 5, "and no segment too many"

  def test_a_stall_over_the_end_of_a_segment(self):
    self.stall(audio=False)

  def test_the_same_with_sound(self):
    self.stall(audio=True)

  def rotated_early(self) -> None:
    """loggerd is a segment ahead of encoderd: for a moment no pictures came, just at the end of the segment"""
    self.begin(3, timeouts=True)
    self.drive(0, 30)
    for _ in range(36):  # 1.8 s
      self.rest()
      time.sleep(0.05)

  def test_only_the_small_video_is_late(self):
    """Drive 0x54: 14 s of the large videos don't fit into their queues, so only the small one still had pictures of the old segment"""
    self.rotated_early()
    self.drive(30, 60, services=(SMALL,), pace=0.002)
    self.drive(60, 300)
    self.whole(self.end(), 60, 300)

  def test_the_large_ones_had_already_gone_on(self):
    large = tuple(s for s in ENCODERS if s != SMALL)
    self.rotated_early()
    self.drive(60, 65, services=large, pace=0.01)
    self.drive(30, 65, services=(SMALL,), pace=0.002)
    self.drive(65, 300)
    found = self.end()
    self.whole(found, 60 + GROUP, 300, services=large)  # their files were begun and are cut: up to the next keyframe is lost
    self.whole(found, 60, 300, services=(SMALL,))
    self.whole(found, 120, 300)

  def test_all_cameras_paused(self):
    """encoderd counts pictures, not time: after a pause of the cameras it stays behind for good"""
    self.rotated_early()
    self.drive(31, 300)  # from the next keyframe on
    self.whole(self.end(), 45, 300)

  def test_one_camera_dies(self):
    """The others lose nothing, however long it lasts"""
    self.begin(15, timeouts=False)
    self.drive(0, 50, pace=0)
    others = tuple(s for s in ENCODERS if s != "cabinEncodeData")
    self.drive(50, 2100, services=others, pace=0)
    self.whole(self.end(), 0, 1800, services=others)  # the last one waits for the next segment

  def test_no_sound_comes(self):
    """The small video waits for it forever, and the large ones have to be as always"""
    self.begin(15, timeouts=False, audio=True)
    self.audio = False
    self.drive(0, 1200, pace=0)
    found = self.end()
    for service in set(ENCODERS) - {SMALL}:
      assert [len(f) for f in found[service][:3]] == [300] * 3, service

  def test_encoderd_leaves_segments_out(self):
    """After a gap in the camera's numbers it is several segments further at once"""
    self.begin(3, timeouts=False)
    self.drive(0, 60, pace=0)
    self.drive(240, 480, pace=0)
    self.whole(self.end(), 240, 480)


if __name__ == "__main__":
  unittest.main()
