"""Your Drives on the 3X: what it says about the recordings, and that the player shows the right picture at the right time.

The screens themselves are drawn in ui_shots.py, see test_ui.py.
"""
import datetime
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("RAYLIB_BACKEND", "headless")

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.loggerd import deleter
from openpilot.tools.whiskers.fake_drives import cut_video, number_of, write_drive, write_video
from openpilot.whiskers.drives import PTS_CLOCK, PTS_WRAP, Library, Segment, apply_time_zone, count_drives, video_duration
from openpilot.whiskers.playback import FRAME, HEIGHT, WIDTH, Playback, still

NAME = "0000002a--0123456789"
SECONDS = 3.0


def number(frame) -> int:
  return number_of(frame[:WIDTH * HEIGHT].reshape(HEIGHT, WIDTH)[::2, ::2])


class VideoTest(OpenpilotTestCase):
  @classmethod
  def setUpClass(cls):
    super().setUpClass()
    cls.folder = tempfile.TemporaryDirectory()
    cls.addClassCleanup(cls.folder.cleanup)
    cls.videos = [Path(cls.folder.name) / f"{i}.ts" for i in range(3)]
    for i, video in enumerate(cls.videos):  # the picture numbers go on from one to the next
      write_video(video, SECONDS, first=round(i * SECONDS / FRAME))

  def setUp(self):
    super().setUp()
    self.root = Path(Paths.log_root())
    self.root.mkdir(parents=True, exist_ok=True)
    self.ended = datetime.datetime(2026, 12, 22, 17, 42).timestamp()

  def record(self, name=NAME, ended=None, count=3):
    write_drive(self.root, name, [(video, SECONDS) for video in self.videos[:count]], ended or self.ended, full=False)


class TestLibrary(VideoTest):
  def test_a_drive(self):
    self.record()
    (self.root / f"{NAME}--0/fcamera.hevc").write_bytes(bytes(1_000_000))
    drive, = Library().scan()
    assert drive.name == NAME and [s.path for s in drive.segments] == [str(self.root / f"{NAME}--{i}/qcamera.ts") for i in range(3)]
    self.assertAlmostEqual(drive.duration, 3 * SECONDS, places=3)
    self.assertAlmostEqual(drive.began or 0, self.ended - 3 * SECONDS, places=2)
    assert drive.size == 1_000_000 + sum(v.stat().st_size for v in self.videos)
    assert not drive.full, "two minutes of it are missing"
    for i in (1, 2):
      (self.root / f"{NAME}--{i}/fcamera.hevc").touch()
    assert Library().scan()[0].full
    assert count_drives() == 1

  def test_newest_first(self):
    """By time, not by number: the numbers start over when the settings are erased."""
    self.record("00000000--aaaaaaaaaa", self.ended)
    self.record("00000007--bbbbbbbbbb", self.ended - 86400)
    self.record("00000001--cccccccccc", self.ended + 600)
    assert [d.name[-1] for d in Library().scan()] == ["c", "a", "b"]

  def test_ten_minutes_are_in_order(self):
    write_drive(self.root, NAME, [(self.videos[0], SECONDS)] * 11, self.ended, full=False)
    drive, = Library().scan()
    assert [int(s.path.split("--")[-1].split("/")[0]) for s in drive.segments] == list(range(11))

  def test_nothing(self):
    assert Library().scan() == [] and count_drives() == 0
    self.root.rmdir()
    assert Library().scan() == [] and count_drives() == 0

  def test_what_is_not_a_drive(self):
    for name in ("boot", "crash", "0000002a--0123456789", "x--1"):
      (self.root / name).mkdir()
    (self.root / f"{NAME}--0").touch()
    assert Library().scan() == []

  def test_unusable_videos(self):
    self.record()
    (self.root / f"{NAME}--0/qcamera.ts").write_bytes(b"")
    (self.root / f"{NAME}--1/qcamera.ts").unlink()
    (self.root / "00000001--dddddddddd--0").mkdir()
    (self.root / "00000001--dddddddddd--0/qcamera.ts").write_bytes(os.urandom(5000))
    drives = {d.name: d for d in Library().scan()}
    assert [Path(s.path).parent.name for s in drives[NAME].segments] == [f"{NAME}--2"]
    assert drives[NAME].segments[0].start == 0
    assert drives["00000001--dddddddddd"].segments == () and drives["00000001--dddddddddd"].duration == 0

  def test_power_cut(self):
    """The end is missing, in the middle of a packet, and the file system left zeros."""
    data = self.videos[0].read_bytes()
    broken = self.root / "broken.ts"
    broken.write_bytes(data[:len(data) // 2 + 77] + bytes(3000))
    assert 0.3 * SECONDS < video_duration(str(broken)) < 0.8 * SECONDS

  def test_clock_was_not_set(self):
    self.record(ended=datetime.datetime(1970, 1, 2).timestamp())
    assert Library().scan()[0].began is None

  def test_clock_was_set_during_the_drive(self):
    self.record()
    os.utime(self.root / f"{NAME}--0/qcamera.ts", (100000, 100000))
    self.assertAlmostEqual(Library().scan()[0].began or 0, self.ended - 3 * SECONDS, places=2)

  def test_time_stamps_that_start_over(self):
    """They have 33 bits, which last for 26.5 hours of the device being on."""
    video = self.root / "wrap.ts"
    write_video(video, SECONDS, started=PTS_WRAP / PTS_CLOCK - 1.5 - 1.4)  # the format adds 1.4 s
    self.assertAlmostEqual(video_duration(str(video)), SECONDS, places=3)
    playback = Playback((Segment(str(video), 0., SECONDS),))
    self.addCleanup(playback.close)
    playback.seek(2.5)
    watch(playback, 0.1)
    assert number(playback.frame) in (50, 51, 52)

  def test_looks_again_cheaply(self):
    self.record()
    library = Library()
    library.scan()
    with mock.patch("openpilot.whiskers.drives.video_duration", side_effect=AssertionError):
      assert len(library.scan()) == 1
    write_video(self.root / f"{NAME}--2/qcamera.ts", 1.0)
    self.assertAlmostEqual(library.scan()[0].duration, 2 * SECONDS + 1, places=3)


def watch(playback: Playback, seconds: float, speed: float = 1.0) -> list[tuple[float, int]]:
  """What a screen with 20 frames a second shows from the first picture on: where in the drive, and the number of the picture."""
  deadline = time.monotonic() + 10
  while playback._first and time.monotonic() < deadline:
    playback.update(time.monotonic())
    time.sleep(0.002)
  assert not playback._first, "no picture"
  shown = [(playback.position, number(playback.frame))] if playback.frame is not None else []
  start = time.monotonic()
  while time.monotonic() - start < seconds / speed:
    time.sleep(FRAME / speed)
    if playback.update(start + (time.monotonic() - start) * speed):
      shown.append((playback.position, number(playback.frame)))
  return shown


class TestPlayback(VideoTest):
  def play(self, count=3) -> Playback:
    self.record(count=count)
    playback = Playback(Library().scan()[0].segments)
    self.addCleanup(playback.close)
    return playback

  def test_plays_through_all_minutes(self):
    playback = self.play()
    shown = watch(playback, 3 * SECONDS + 0.5)
    numbers = [n for _, n in shown]
    assert numbers[0] == 0 and numbers[-1] >= 178 and numbers == sorted(numbers) and len(numbers) > 120, numbers
    for position, n in shown:
      assert abs(position - n * FRAME) < 0.12, (position, n)
    assert not playback.playing and playback.ended and playback.position == playback.duration
    playback.toggle()
    assert watch(playback, 0.3)[0][1] == 0 and playback.playing, "play at the end starts over"

  def test_time_does_not_run_away_from_the_pictures(self):
    playback = self.play()
    watch(playback, 0.2)
    late = time.monotonic() + 100  # as if the decoder had been stuck
    playback.update(late)
    assert playback.position < 2.0

  def test_pause(self):
    playback = self.play()
    watch(playback, 0.5)
    playback.toggle()
    position, n = playback.position, number(playback.frame)
    assert watch(playback, 0.3) == [(position, n)]
    playback.toggle()
    assert [m for _, m in watch(playback, 0.3)][:3] in ([n, n + 1, n + 2], [n, n + 1, n + 3], [n, n + 2, n + 3])

  def test_jumps(self):
    """To the exact picture, in every minute, while paused and while playing."""
    playback = self.play()
    playback.playing = False
    for position in (7.35, 0.0, 2.95, 3.0, 5.5):
      playback.seek(position)
      assert playback.position == position
      watch(playback, 0)
      assert number(playback.frame) == round(position / FRAME) and not playback.playing, position
    playback.toggle()
    playback.seek(6.5)
    assert watch(playback, 0.4)[-1][1] > 132

  def test_jumps_out_of_the_drive(self):
    playback = self.play()
    playback.playing = False
    playback.seek(-10)
    watch(playback, 0)
    assert number(playback.frame) == 0
    playback.seek(1000)
    watch(playback, 0)
    assert number(playback.frame) == 178

  def test_only_the_last_of_many_jumps_counts(self):
    """As when a finger is dragged over the bar."""
    playback = self.play()
    for i in range(60):
      playback.seek(i / 10)
    watch(playback, 0)
    assert number(playback.frame) == 118

  def test_a_minute_that_is_gone(self):
    playback = self.play()
    (self.root / f"{NAME}--1/qcamera.ts").unlink()
    playback.seek(2.5)
    assert watch(playback, 4.0)[-1][1] >= 120 and playback.playing

  def test_nothing_to_play(self):
    self.record(count=1)
    segments = Library().scan()[0].segments
    Path(segments[0].path).write_bytes(b"junk")
    playback = Playback(segments)
    self.addCleanup(playback.close)
    watch(playback, 0)
    assert playback.failed and not playback.playing and playback.frame is None

  def test_close(self):
    """No thread and no ffmpeg stays behind."""
    playback = self.play()
    watch(playback, 0.1)
    playback.close()
    playback._thread.join(2)
    assert not playback._thread.is_alive() and playback.frame is None
    assert not [p for p in Path("/proc").glob("[0-9]*/cmdline") if str(self.root).encode() in _read(p)]

  def test_leaves_the_screen_alone(self):
    """ffmpeg doesn't run on the screen's core, or before it."""
    core = min(os.sched_getaffinity(0))
    self.addCleanup(os.sched_setaffinity, 0, os.sched_getaffinity(0))
    os.sched_setaffinity(0, {core})
    playback = self.play()
    watch(playback, 0.1)
    decoder, = [int(p.parent.name) for p in Path("/proc").glob("[0-9]*/cmdline") if str(self.root).encode() in _read(p)]
    assert core not in os.sched_getaffinity(decoder) and os.getpriority(os.PRIO_PROCESS, decoder) == 10
    assert os.sched_getaffinity(playback._thread.native_id or 0) == {core}

  def test_still(self):
    self.record(count=1)
    segment = Library().scan()[0].segments[0]
    picture = still(segment, 1.0, 526, 330)
    assert picture is not None and number_of(picture[..., 1]) == 20
    assert still(segment, 100., 526, 330) is None


def _read(path: Path) -> bytes:
  try:
    return path.read_bytes()
  except OSError:
    return b""


class TestText(OpenpilotTestCase):
  def test_when(self):
    from openpilot.selfdrive.ui.whiskers.drives import format_start
    now = datetime.datetime(2026, 12, 23, 9, 0)
    with mock.patch.object(time, "tzname", ("EST", "EDT")):
      def at(*when, metric=False, short=False):
        return format_start(datetime.datetime(*when).timestamp(), metric, now, short)
      assert at(2026, 12, 23, 0, 5) == ("Today", "12:05 AM")
      assert at(2026, 12, 22, 23, 59) == ("Yesterday", "11:59 PM")
      assert at(2026, 12, 20, 17, 42) == ("Sun, Dec 20", "5:42 PM")
      assert at(2026, 12, 20, 17, 42, short=True) == ("Sunday", "5:42 PM")
      assert at(2026, 12, 16, 17, 42, short=True) == ("Dec 16", "5:42 PM")
      assert at(2025, 12, 23, 17, 42, metric=True) == ("Tue, Dec 23, 2025", "17:42")
      assert at(2026, 12, 24, 1, 0) == ("Thu, Dec 24", "1:00 AM"), "the clock was ahead"
      assert format_start(None, False, now) == ("Unknown date", "")
      new_year = datetime.datetime(2027, 1, 1, 9, 0)
      assert format_start(datetime.datetime(2026, 12, 23, 22, 27).timestamp(), False, new_year, short=True) == ("Dec 23", "10:27 PM")
      assert format_start(datetime.datetime(2026, 12, 31, 22, 27).timestamp(), False, new_year) == ("Yesterday", "10:27 PM")
    with mock.patch.object(time, "tzname", ("UTC", "UTC")):
      assert format_start(datetime.datetime(2026, 12, 23, 1, 27).timestamp(), False, now) == ("Today", "1:27 AM UTC")
      assert format_start(datetime.datetime(2026, 12, 23, 1, 27).timestamp(), False, now, short=True) == ("Today", "1:27 AM")

  def test_numbers(self):
    from openpilot.selfdrive.ui.whiskers.drives import format_position, format_size
    assert [format_position(s) for s in (0, 9.99, 754, 3870)] == ["0:00", "0:09", "12:34", "1:04:30"]
    assert [format_size(n) for n in (64_000_000, 994_000_000, 1_000_000_000, 10_446_000_000)] == ["64 MB", "994 MB", "1.0 GB", "10.4 GB"]


class TestTimeZone(OpenpilotTestCase):
  def test_from_the_setting(self):
    self.addCleanup(time.tzset)
    self.enterContext(mock.patch.dict(os.environ, {"TZ": "UTC"}))
    time.tzset()
    params = Params()
    apply_time_zone(params)
    assert os.environ["TZ"] == "UTC"
    for junk in ("Nowhere/Town", "../../etc/passwd", "/etc/localtime"):
      params.put("WhiskersTimeZone", junk, block=True)
      apply_time_zone(params)
      assert os.environ["TZ"] == "UTC", junk
    params.put("WhiskersTimeZone", "America/New_York", block=True)
    apply_time_zone(params)
    assert datetime.datetime.fromtimestamp(1_798_000_000) == datetime.datetime(2026, 12, 22, 23, 26, 40)


class TestLocks(OpenpilotTestCase):
  def test_a_power_cut_does_not_keep_a_drive_forever(self):
    folder = Path(Paths.log_root()) / f"{NAME}--0"
    folder.mkdir(parents=True)
    (folder / "rlog.lock").touch()
    with mock.patch.object(deleter, "deleter_thread"):
      deleter.main()
    assert not (folder / "rlog.lock").exists() and folder.exists()


class TestFakeDrives(VideoTest):
  def test_only_removes_its_own(self):
    from openpilot.tools.whiskers import fake_drives
    self.record()
    self.record("00000003--fa4ed41e03")
    assert fake_drives.remove(self.root) == 3
    assert sorted(p.name for p in self.root.iterdir()) == [f"{NAME}--{i}" for i in range(3)]

  def test_cut(self):
    cut_video(self.videos[0], self.root / "short.ts", 1.0)
    self.assertAlmostEqual(video_duration(str(self.root / "short.ts")), 1.0, places=3)


if __name__ == "__main__":
  unittest.main()
