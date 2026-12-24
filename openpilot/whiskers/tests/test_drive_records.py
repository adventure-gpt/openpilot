"""The files next to the recordings, and the order in which drives make room."""
from collections import namedtuple
from pathlib import Path
from unittest import mock

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.loggerd import deleter
from openpilot.whiskers import drive_records, retention

A, B, C = (f"0000000{n}--0123456789" for n in (1, 2, 3))
FILES = ("rlog.zst", "qlog.zst", "qcamera.ts", "fcamera.hevc", "ecamera.hevc")


def marks(*kinds: tuple[str, int]) -> dict:
  return {"marks": [{"kind": kind, "segment": minute} for kind, minute in kinds]}


def record_minutes(drive: str, minutes: int) -> None:
  for minute in range(minutes):
    folder = Path(Paths.log_root()) / f"{drive}--{minute}"
    folder.mkdir(parents=True)
    for name in FILES:
      (folder / name).write_bytes(b"test")


class TestDriveRecords(OpenpilotTestCase):
  def test_names(self):
    assert drive_records.split(f"{A}--12") == (A, 12)
    assert drive_records.split("2026-12-23--10-11-12--0") == ("2026-12-23--10-11-12", 0)
    for other in ("boot", "crash", "clips", A, ""):
      assert drive_records.split(other) is None, other
    for bad in ("../a--b", "a", "a--b/c", "a--b.json", ""):
      with self.assertRaises(ValueError):
        drive_records.keep(bad)

  def test_beside_the_recordings(self):
    """The deleter and the uploader go through everything in the recordings' folder."""
    assert drive_records.folder().parent == Path(Paths.log_root()).parent
    assert drive_records.folder() != Path(Paths.log_root())

  def test_record(self):
    assert drive_records.read(A) == {} and drive_records.recorded() == []
    drive_records.write(A, {"mode": {"driverMonitoring": True}})
    assert drive_records.read(A)["mode"] == {"driverMonitoring": True} and drive_records.recorded() == [A]
    (drive_records.folder() / f"{A}.json").write_text('{"mode": {')  # cut off
    assert drive_records.read(A) == {}

  def test_flags(self):
    for flag, check in ((drive_records.keep, lambda: A in drive_records.kept()),
                        (drive_records.allow_comma, lambda: drive_records.may_go_to_comma(f"{A}--0/rlog.zst"))):
      assert not check()
      flag(A)
      flag(A)
      assert check()
      flag(A, False)
      flag(A, False)
      assert not check()

  def test_comma_gets_nothing_else(self):
    drive_records.allow_comma(A)
    assert drive_records.may_go_to_comma(f"{A}--0") and drive_records.may_go_to_comma(f"{A}--11/qlog.zst")
    for path in (f"{B}--0", f"{A}--0/../{B}--0", "boot/x", f"../{A}--0", "", "/", A):
      assert not drive_records.may_go_to_comma(path), path


class TestRetention(OpenpilotTestCase):
  """The storage is full: what does the deleter take?"""

  def setup_method(self):
    full = namedtuple("Stats", ["f_bavail", "f_blocks", "f_frsize"])(0, 10, 4096)
    self.enterContext(mock.patch.object(deleter.os, "statvfs", return_value=full))
    self.enterContext(mock.patch.object(deleter, "records", retention.Records()))
    self.enterContext(mock.patch.object(retention, "RECENT", 0))

  def _delete(self) -> str:
    """What the next step of the deleter changed."""
    root = Path(Paths.log_root())
    before = {path.relative_to(root).as_posix() for path in root.rglob("*")}
    deleter.deleter_step()
    gone = before - {path.relative_to(root).as_posix() for path in root.rglob("*")}
    folders = {path for path in gone if "/" not in path}
    return ", ".join(sorted(folders or gone))

  def test_oldest_first(self):
    record_minutes(A, 2)
    record_minutes(B, 1)
    assert [self._delete() for _ in range(3)] == [f"{A}--0", f"{A}--1", f"{B}--0"]
    assert Params().get(retention.ALERT) is None and not drive_records.lost(A)

  def test_kept_drives_last_and_their_logs_after_their_video(self):
    record_minutes(A, 2)
    record_minutes(B, 2)
    drive_records.keep(A)
    order = [self._delete() for _ in range(6)]
    video = "{0}/ecamera.hevc, {0}/fcamera.hevc"
    assert order == [f"{B}--0", f"{B}--1", video.format(f"{A}--0"), video.format(f"{A}--1"), f"{A}--0", f"{A}--1"]
    assert drive_records.lost(A) == ["0 full-size video", "1 full-size video", "0 everything", "1 everything"]
    assert not drive_records.lost(B)

  def test_says_when_a_kept_drive_loses_something(self):
    record_minutes(A, 1)
    drive_records.keep(A)
    self._delete()
    assert Params().get(retention.ALERT) is not None
    retention.clear_alert_if_released(Params())
    assert Params().get(retention.ALERT) is not None
    drive_records.keep(A, False)
    retention.clear_alert_if_released(Params())
    assert Params().get(retention.ALERT) is None

  def test_minutes_with_a_mark_go_last(self):
    record_minutes(A, 5)
    record_minutes(B, 2)
    drive_records.write(A, marks(("factoryBraking", 2)))
    drive_records.write(B, marks(("hardBraking", 0)))
    assert [self._delete() for _ in range(7)] == [f"{A}--0", f"{A}--4", f"{B}--0", f"{B}--1", f"{A}--1", f"{A}--2", f"{A}--3"]

  def test_marks_do_not_fill_the_storage(self):
    """With a mark in every minute, everyday drives still make room before kept ones."""
    record_minutes(A, 43)
    assert retention.EVIDENCE_LIMIT[False] == 40
    drive_records.write(A, marks(*(("bookmark", minute) for minute in range(43))))
    assert [self._delete() for _ in range(3)] == [f"{A}--{n}" for n in range(3)]
    record_minutes(B, 1)
    drive_records.keep(B)
    ranks = retention.Order([f"{A}--{n}" for n in range(3, 43)] + [f"{B}--0"], retention.Records())
    assert ranks.rank(f"{A}--3") == retention.EVIDENCE and ranks.rank(f"{B}--0") == retention.KEPT

  def test_new_drives_survive_a_storage_full_of_kept_ones(self):
    record_minutes(A, 3)
    record_minutes(B, 3)
    drive_records.keep(A)
    with mock.patch.object(retention, "RECENT", 2):
      order = [self._delete() for _ in range(4)]
    assert order[0] == f"{B}--0", "older than the newest hour"
    assert order[1:] == [f"{A}--{n}/ecamera.hevc, {A}--{n}/fcamera.hevc" for n in range(3)]
    assert Params().get(retention.ALERT) is not None
    with mock.patch.object(retention, "RECENT", 2):
      assert self._delete() == f"{B}--1", "but the logs of a kept drive are worth more than an everyday drive"
    assert not drive_records.lost(B)

  def test_everything_goes_in_the_end(self):
    """WhiskersPilot doesn't start with a full storage, so nothing may be impossible to delete."""
    record_minutes(A, 2)
    drive_records.keep(A)
    drive_records.write(A, marks(("bookmark", 0)))
    for _ in range(5):
      self._delete()
    assert not list(Path(Paths.log_root()).iterdir())

  def test_what_is_being_recorded_stays(self):
    record_minutes(A, 1)
    (Path(Paths.log_root()) / f"{A}--0" / "rlog.lock").touch()
    assert self._delete() == ""

  def test_spoiled_record(self):
    record_minutes(A, 1)
    drive_records.write(A, {"marks": [{"kind": "bookmark"}, 3, None, {"segment": "x", "kind": "bookmark"}]})
    assert self._delete() == f"{A}--0"
