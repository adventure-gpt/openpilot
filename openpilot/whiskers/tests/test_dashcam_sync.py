"""The desktop's copy of the dashcam: dashcam_sync.py against the real dashcam_server.py, which runs here on a made-up device.

What can't be shown here is the Wi-Fi, and Windows. docs/whiskerspilot/DRIVES.md says what was tried on the 3X.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from openpilot.tools.whiskers import dashcam_sync
from openpilot.tools.whiskers.dashcam_sync import Archive, CarOn, Gone, Link, Lost, Pace, Stopped, TooSlow, fetch_full, in_background, sync

OLD, MIDDLE, NEW = "00000001--aaaaaaaaaa", "00000002--bbbbbbbbbb", "00000003--cccccccccc"
END = datetime.datetime(2026, 12, 20, 17, 42).timestamp()


class SyncTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.device, self.pc = Path(folder.name) / "3x", Path(folder.name) / "pc" / "Videos"
    self.recordings, self.params = self.device / "data/media/0/realdata", self.device / "data/params/d"
    self.recordings.mkdir(parents=True)
    self.params.mkdir(parents=True)
    self.parked(True)
    for name in ("CONFIG", "STATE", "LOG"):
      self.enterContext(mock.patch.object(dashcam_sync, name, Path(folder.name) / {"CONFIG": "", "STATE": "state", "LOG": "log"}[name]))
    self.enterContext(mock.patch.dict(os.environ, {"WHISKERS_ROOT": str(self.device)}))
    self.enterContext(mock.patch.object(dashcam_sync, "time_zone", lambda: None))
    self.saved_settings = Path(folder.name) / "settings"
    self.enterContext(mock.patch.object(dashcam_sync.settings_store, "FOLDER", self.saved_settings))
    self.said: list[str] = []

  def parked(self, value: bool) -> None:
    (self.params / "IsOffroad").write_text(str(int(value)))

  def record(self, drive: str, minutes: int, ended: float, size: int = 300_000, file: str = "qcamera.ts") -> None:
    for i in range(minutes):
      folder = self.recordings / f"{drive}--{i}"
      folder.mkdir(exist_ok=True)
      (folder / file).write_bytes(os.urandom(size))
      changed = ended - 60 * (minutes - 1 - i)
      os.utime(folder / file, (changed, changed))

  def link(self) -> Link:
    device = mock.Mock(command=lambda remote: ["bash", "-c", remote])
    link = Link(device)
    self.addCleanup(link.close)
    return link

  def sync(self, link: Link | None = None, limit: int = 10**9, **options) -> int:
    options = {"pace": Pace(lambda seconds: None), "free": lambda root: 10**12, **options}
    return sync(link or self.link(), self.pc, self.said.append, limit, **options)

  def copies(self) -> dict[str, list[str]]:
    return {folder.name: sorted(f.name for f in folder.iterdir()) for folder in self.pc.iterdir()} if self.pc.is_dir() else {}

  def on_device(self) -> dict[str, tuple[int, str]]:
    return {str(f.relative_to(self.device)): (f.stat().st_mtime_ns, hashlib.sha256(f.read_bytes()).hexdigest()) for f in self.device.rglob("*")
            if f.is_file() and f.name != "last_pc_copy"}  # the one note that a sync leaves


class TestSync(SyncTest):
  def test_copies_everything_once(self):
    self.record(OLD, 2, END - 86400)
    self.record(NEW, 3, END)
    before = self.on_device()
    assert self.sync() == 5
    assert self.copies() == {f"2026-12-20 17.39 ({NEW})": ["000.ts", "001.ts", "002.ts", "play.m3u"],
                             f"2026-12-19 17.40 ({OLD})": ["000.ts", "001.ts", "play.m3u"]}
    for i in range(3):
      here, there = self.pc / f"2026-12-20 17.39 ({NEW})/{i:03d}.ts", self.recordings / f"{NEW}--{i}/qcamera.ts"
      assert here.read_bytes() == there.read_bytes() and here.stat().st_mtime_ns == there.stat().st_mtime_ns
    assert (self.pc / f"2026-12-20 17.39 ({NEW})/play.m3u").read_text().split("\n")[1:5] == ["#EXTINF:60,Minute 0", "000.ts", "#EXTINF:60,Minute 1", "001.ts"]
    assert self.said[0].startswith("2026-12-20"), "the newest comes first"
    assert self.sync() == 0 and len(self.said) == 2
    assert self.on_device() == before, "nothing changes on the 3X"

  def test_what_the_3x_deleted_stays_here(self):
    self.record(OLD, 2, END)
    self.sync()
    for f in self.recordings.rglob("qcamera.ts"):
      f.unlink()
    assert self.sync() == 0 and len(self.copies()) == 1

  def test_goes_on_where_it_stopped(self):
    self.record(NEW, 1, END, size=1_000_000)
    link = self.link()
    real, asked = link.ask, []

    def ask(do, **details):
      asked.append((do, details.get("offset")))
      if details.get("offset", 0) >= 256 << 10:
        link.process.kill()
      return real(do, **details)
    with mock.patch.object(link, "ask", ask), self.assertRaises(Lost):
      self.sync(link)
    part, = self.pc.rglob("*.part")
    assert part.stat().st_size == 256 << 10 and not list(self.pc.rglob("*.ts"))
    link = self.link()
    with mock.patch.object(link, "ask", side_effect=link.ask) as again:
      assert self.sync(link) == 1
    assert [c.kwargs["offset"] for c in again.call_args_list if c.args == ("read",)][0] == 256 << 10
    assert next(self.pc.rglob("*.ts")).read_bytes() == (self.recordings / f"{NEW}--0/qcamera.ts").read_bytes()
    assert not list(self.pc.rglob("*.part"))

  def test_does_not_go_on_with_another_recording(self):
    """The same name with another content, as after the 3X was erased."""
    self.record(NEW, 1, END)
    folder = self.pc / f"2026-12-20 17.41 ({NEW})"
    folder.mkdir(parents=True)
    (folder / "000.ts.300000-5.part").write_bytes(b"x" * 1000)
    assert self.sync() == 1 and self.copies()[folder.name] == ["000.ts", "play.m3u"]

  def test_damaged_copy(self):
    self.record(NEW, 1, END)
    link = self.link()
    real = link.ask

    def ask(do, **details):
      head, body = real(do, **details)
      return head, bytes(len(body)) if do == "read" else body
    with mock.patch.object(link, "ask", ask), self.assertRaisesRegex(Stopped, "damaged"):
      self.sync(link)
    assert not list(self.pc.rglob("*.ts")) and not list(self.pc.rglob("*.part"))
    assert self.sync() == 1

  def test_not_while_the_car_is_on(self):
    self.record(NEW, 3, END)
    self.parked(False)
    with self.assertRaises(CarOn):
      self.sync()
    (self.params / "IsOffroad").unlink()
    with self.assertRaises(CarOn):
      self.sync()
    assert not self.copies()

  def test_the_car_is_switched_on(self):
    self.record(NEW, 3, END)
    chunks = []

    def sleep(_):
      chunks.append(1)
      if len(chunks) == 3:
        self.parked(False)
    with self.assertRaises(CarOn):
      self.sync(pace=Pace(sleep))
    assert len(chunks) == 3, "not one more"

  def test_what_is_still_recorded(self):
    self.record(NEW, 3, time.time())  # noqa: TID251
    (self.recordings / f"{NEW}--2/qcamera.ts.lock").touch()
    self.record(OLD, 1, END)
    (self.recordings / f"{OLD}--0/rlog.lock").touch()  # after a power cut
    assert self.sync() == 3

  def test_what_is_not_a_drive(self):
    (self.recordings / "boot").mkdir()
    (self.recordings / f"{OLD}--0").mkdir()
    (self.recordings / f"{NEW}--0").mkdir()
    (self.recordings / f"{NEW}--0/qcamera.ts").touch()
    assert self.sync() == 0
    self.recordings.joinpath("boot").rmdir()

  def test_the_3x_needs_the_space(self):
    self.record(NEW, 3, END)
    link = self.link()
    real = link.ask

    def ask(do, **details):
      if details.get("folder") == f"{NEW}--1":
        (self.recordings / f"{NEW}--1/qcamera.ts").unlink(missing_ok=True)
      return real(do, **details)
    with mock.patch.object(link, "ask", ask):
      assert self.sync(link) == 2

  def test_requests_that_are_not_for_recordings(self):
    secret = self.device / "data/secret"
    secret.write_text("x")
    for folder, file in (("../../..", "qcamera.ts"), (f"{NEW}--0", "../../../../secret"), (f"{NEW}--0/..", "qcamera.ts")):
      with self.assertRaises(Lost):
        self.link().ask("read", folder=folder, file=file, offset=0, length=10)
    with self.assertRaises(Lost):
      self.link().ask("delete", folder=f"{NEW}--0", file="qcamera.ts")
    with self.assertRaises(Gone):
      self.link().ask("read", folder=f"{NEW}--0", file="qcamera.ts", offset=0, length=10)

  def test_server_cannot_change_recordings(self):
    code = dashcam_sync.SERVER.read_text()
    assert not [word for word in ("unlink", "remove", "rmtree", "rmdir", "truncate", "subprocess", "system(") if word in code]
    written = sorted(re.findall(r'open\((\w+), "([^r"][^"]*)"', code))
    assert written == [("COPIED", "w"), ("COPYING", "w"), ("new", "w")], "two notes about the copy, and the time zone"
    assert code.count("os.replace") == 1  # the time zone's

  def test_settings_go_along(self):
    (self.device / "data/whiskers_settings_backup.json").write_text('{"format": 1, "settings": {"IsMetric": true}}')
    self.record(NEW, 1, END)
    assert self.sync() == 1
    copy, = self.saved_settings.glob("settings *.json")
    assert b"IsMetric" in copy.read_bytes() and (self.device / "data/media/0/realdata_records/last_pc_copy").is_file()
    self.sync()
    assert len(list(self.saved_settings.glob("*"))) == 1, "only what changed"

  def test_time_zone(self):
    self.record(NEW, 1, END)
    with mock.patch.object(dashcam_sync, "time_zone", lambda: "America/New_York"):
      self.sync()
    assert (self.params / "WhiskersTimeZone").read_text() == "America/New_York"
    with self.assertRaises(Lost):
      self.link().ask("time zone", zone="../x")


class TestExtras(SyncTest):
  """What --report copies besides the video, for report.py."""

  def test_logs_records_and_notes(self):
    self.record(NEW, 2, END)
    self.record(NEW, 2, END, size=5000, file="qlog.zst")
    records = self.device / "data/media/0/realdata_records"
    records.mkdir(parents=True)
    (records / f"{NEW}.json").write_text('{"drive": "x"}')
    (records / f"{NEW}.note-5.wav").write_bytes(b"RIFF")
    (records / f"{NEW}.keep").write_bytes(b"")
    link = self.link()
    self.sync(link)
    pace = Pace(lambda seconds: None)
    assert dashcam_sync.copy_extras(link, self.pc, self.said.append, pace) == 2
    assert next(iter(self.copies().values())) == sorted(["000.ts", "000.qlog.zst", "001.ts", "001.qlog.zst", "play.m3u", "record.json", f"{NEW}.note-5.wav"])
    assert dashcam_sync.copy_extras(link, self.pc, self.said.append, pace) == 0, "nothing twice"
    archive = Archive(self.pc)
    assert archive.used == 2 * 300_000 + 2 * 5000 + len('{"drive": "x"}') + 4
    archive.make_room(archive.used, archive.used, [], self.said.append)
    assert not self.copies(), "they go with their drive"

  def test_only_records(self):
    link = self.link()
    with self.assertRaises(Lost):
      link.ask("record", name="../params/d/GithubSshKeys")


class TestLimit(SyncTest):
  def used(self) -> int:
    return sum(f.stat().st_size for f in self.pc.rglob("*") if f.is_file() and f.suffix != ".m3u")

  def test_never_over_the_limit(self):
    """Measured after every piece, while room is made for a new drive."""
    self.record(OLD, 3, END - 2 * 86400)
    self.record(MIDDLE, 3, END - 86400)
    assert self.sync(limit=2_000_000) == 6
    self.record(NEW, 3, END)
    most = []
    assert self.sync(limit=2_000_000, pace=Pace(lambda _: most.append(self.used()))) == 3
    assert max(most) <= 2_000_000
    assert [name[-11:-1] for name in sorted(self.copies())] == ["bbbbbbbbbb", "cccccccccc"]
    assert len(list(self.recordings.rglob("qcamera.ts"))) == 9, "all of them are still on the 3X"
    assert self.sync(limit=2_000_000) == 0, "the deleted one doesn't come back"

  def test_only_whole_drives(self):
    self.record(OLD, 3, END - 86400)
    self.record(NEW, 3, END)
    assert self.sync(limit=1_500_000) == 3 and list(self.copies()) == [f"2026-12-20 17.39 ({NEW})"]

  def test_a_lower_limit(self):
    self.record(OLD, 3, END - 86400)
    self.record(NEW, 3, END)
    self.sync()
    assert self.sync(limit=1_000_000) == 0 and list(self.copies()) == [f"2026-12-20 17.39 ({NEW})"]

  def test_only_deletes_its_own_files(self):
    self.record(OLD, 1, END - 86400)
    self.sync()
    folder = self.pc / f"2026-12-19 17.41 ({OLD})"
    (folder / "clip for the insurance.mp4").write_bytes(b"x" * 1000)
    (self.pc / "holiday.mp4").write_bytes(b"x")
    self.record(NEW, 1, END)
    self.sync(limit=400_000)
    assert [f.name for f in folder.iterdir()] == ["clip for the insurance.mp4"] and (self.pc / "holiday.mp4").exists()

  def test_a_copy_that_is_open(self):
    """Windows refuses to delete it. Nothing is copied over the limit then, until it is closed."""
    self.record(OLD, 1, END - 86400)
    self.sync()
    self.record(NEW, 1, END)
    real = Path.unlink

    def unlink(path, missing_ok=False):
      if OLD in str(path):
        raise PermissionError("in use")
      real(path, missing_ok)
    with mock.patch.object(Path, "unlink", unlink), self.assertRaisesRegex(Stopped, "limit"):
      self.sync(limit=400_000)
    assert self.used() == 300_000
    assert self.sync(limit=400_000) == 1 and self.used() == 300_000

  def test_leftover_parts_count(self):
    self.record(OLD, 1, END)
    folder = self.pc / f"2026-12-19 17.41 ({MIDDLE})"
    folder.mkdir(parents=True)
    (folder / "000.ts.300000-5.part").write_bytes(bytes(200_000))
    assert Archive(self.pc).used == 200_000
    assert self.sync(limit=400_000) == 1 and self.used() == 300_000

  def test_full_disk(self):
    self.record(NEW, 1, END)
    with self.assertRaisesRegex(Stopped, "disk"):
      self.sync(free=lambda root: dashcam_sync.KEEP_FREE + 1000)
    assert not list(self.pc.rglob("*.ts"))

  def test_limits_stay_under_what_the_operator_allows(self):
    assert dashcam_sync.LIMIT == 10e9 and dashcam_sync.LIMIT + dashcam_sync.FULL_LIMIT < 15e9


class TestPace(unittest.TestCase):
  def test_follows_the_speed(self):
    pace = Pace(lambda seconds: None)
    pace.took(1 << 20, 0.1)
    assert pace.chunk == 1 << 20
    for _ in range(20):
      pace.took(200_000, 1.0)
    assert 190_000 < pace.chunk < 250_000

  def test_leaves_room_for_others(self):
    slept = []
    Pace(slept.append).took(1 << 20, 0.4)
    assert slept == [0.1]

  def test_gives_up_when_slow(self):
    pace = Pace(lambda seconds: None)
    with self.assertRaises(TooSlow):
      for i in range(20):
        pace.took(100_000, 1.0)
        assert i < 15

  def test_one_hiccup_is_fine(self):
    pace = Pace(lambda seconds: None)
    for i in range(60):
      pace.took(1 << 20, 6.0 if i == 30 else 0.5)

  def test_no_answer(self):
    device = mock.Mock(command=lambda remote: ["sleep", "10"])
    link = Link(device)
    self.addCleanup(link.close)
    with mock.patch.object(dashcam_sync, "PATIENCE", 0.2), self.assertRaises(TooSlow):
      link.ask("list", file="qcamera.ts")


class TestBackground(SyncTest):
  def run_at(self, minute: float, result) -> bool:
    """Whether it did anything."""
    run = mock.Mock(side_effect=[result])
    in_background(run, lambda: 1e9 + minute * 60)
    return run.called

  def log(self) -> list[str]:
    return [line.split("  ", 1)[1] for line in dashcam_sync.LOG.read_text().splitlines()] if dashcam_sync.LOG.exists() else []

  def test_backs_off_when_the_wifi_is_slow(self):
    ran = [minute for minute in range(0, 1000, 10) if self.run_at(minute, TooSlow("slow"))]
    assert ran == [0, 20, 60, 140, 300, 460, 620, 780, 940]
    assert not self.run_at(1000, 5) and self.run_at(1100, 5) and self.run_at(1110, 0), "and is back at once when it isn't"

  def test_log_says_what_changes(self):
    away = SystemExit("can't reach the 3X")
    for minute, result in enumerate([away, away, away, 3, 0, 0, CarOn("the car is on"), away, away]):
      assert self.run_at(minute, result)
    assert self.log() == ["can't reach the 3X", "copied 3 minutes", "up to date", "the car is on", "can't reach the 3X"]

  def test_its_own_mistakes_are_in_the_log(self):
    self.run_at(0, ZeroDivisionError("oops"))
    assert "ZeroDivisionError: oops" in dashcam_sync.LOG.read_text()

  def test_unreadable_state(self):
    dashcam_sync.STATE.write_text("{")
    assert self.run_at(0, 0) and json.loads(dashcam_sync.STATE.read_text())["text"] == "up to date"

  def test_only_one(self):
    with dashcam_sync.only_one(), self.assertRaises(SystemExit), dashcam_sync.only_one():
      pass
    with dashcam_sync.only_one():
      pass


class TestInstalled(unittest.TestCase):
  def test_runs_anywhere(self):
    """From a folder of its own, as `install` copies it, with only Python."""
    with tempfile.TemporaryDirectory() as home:
      folder = Path(home) / "AppData/Local/WhiskersPilot"
      folder.mkdir(parents=True)
      for file in dashcam_sync.PROGRAM:
        shutil.copy(Path(dashcam_sync.__file__).with_name(file), folder)
      p = subprocess.run([sys.executable, "-S", "-E", f"{folder}/dashcam_sync.py", "--help"], capture_output=True, text=True, timeout=30, cwd="/")
    assert p.returncode == 0 and "uninstall" in p.stdout, p.stderr


class TestFull(SyncTest):
  def test_a_minute(self):
    self.record(OLD, 2, END - 86400, file="fcamera.hevc")
    self.record(NEW, 3, END)
    self.record(NEW, 3, END, file="fcamera.hevc")
    self.sync()
    fetch_full(self.link(), self.pc, "last", [1], "road", self.said.append)
    copy, = (self.pc / "Full resolution").rglob("*.hevc")
    assert copy.relative_to(self.pc) == Path(f"Full resolution/2026-12-20 17.39 ({NEW})/001 road.hevc")
    assert copy.read_bytes() == (self.recordings / f"{NEW}--1/fcamera.hevc").read_bytes()
    assert self.sync() == 0 and copy.exists(), "it is not part of the small copies"

  def test_what_is_not_there(self):
    self.record(NEW, 2, END, file="fcamera.hevc")
    for drive, minutes, camera in (("last", [7], "road"), ("0000", [], "wide"), ("last", [], "wide")):
      with self.assertRaises(SystemExit):
        fetch_full(self.link(), self.pc, drive, minutes, camera, self.said.append)

  def test_has_a_limit(self):
    self.record(NEW, 3, END, file="fcamera.hevc")
    with self.assertRaisesRegex(SystemExit, "full"):
      fetch_full(self.link(), self.pc, "last", [], "road", self.said.append, limit=700_000)
    assert len(list(self.pc.rglob("*.hevc"))) == 2


if __name__ == "__main__":
  unittest.main()
