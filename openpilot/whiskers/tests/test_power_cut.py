"""Power can go at any moment: the fork's writers are killed in the middle, and every reader gets half files (idea 31).

kill -9 shows that a reader never sees half of a new file. It can't show what a real power cut adds, data that was never written to the storage, so
the writers also have to fsync before they rename, which the last test checks. The rest is for the 3X: tools/whiskers/power_cut_check.py.
"""
import json
import os
import random
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers import power_cut_check, settings_store
from openpilot.whiskers import cloud_settings, comma_ledger, drive_records, health, safe_start

DRIVE = "00000001--aaaaaaaaaa"

WRITER = """
import sys, itertools
from openpilot.common.params import Params
from openpilot.whiskers import cloud_settings, drive_records, safe_start
params, what = Params(), sys.argv[1]
print("ready", flush=True)
for i in itertools.count():
  filler = "x" * (i % 7 * 3000)
  if what == "record":
    drive_records.write("00000001--aaaaaaaaaa", {"i": i, "filler": filler})
  elif what == "backup":
    cloud_settings.write_durably(cloud_settings.backup_file(), cloud_settings.encode({"format": 1, "settings": {"i": i, "filler": filler}}))
  elif what == "summary":
    params.put("WhiskersLastDrive", {"i": i, "filler": filler}, block=True)
  elif what == "marks":
    drive_records.keep("00000001--aaaaaaaaaa", i % 2 == 0)
    drive_records.note_lost("00000001--aaaaaaaaaa--3", "fcamera.hevc")
  elif what == "counts":
    safe_start.write_counts(params, {"boot": i % 3, "drive": i % 2})
"""


class TestKilled(OpenpilotTestCase):
  def killed(self, what: str, check, rounds: int = 12) -> None:
    for _ in range(rounds):
      writer = subprocess.Popen([sys.executable, "-c", WRITER, what], stdout=subprocess.PIPE, cwd=BASEDIR, env={**os.environ, "PYTHONPATH": BASEDIR})
      assert writer.stdout is not None and writer.stdout.readline() == b"ready\n"
      time.sleep(random.uniform(0.001, 0.05))
      writer.send_signal(signal.SIGKILL)
      writer.communicate()
      check()

  def test_drive_record(self):
    drive_records.write(DRIVE, {"i": -1, "filler": ""})

    def check():
      found = drive_records.read(DRIVE)
      assert found and (found["i"] == -1 or len(found["filler"]) == found["i"] % 7 * 3000), "half a record"
      assert drive_records.recorded() == [DRIVE]
    self.killed("record", check)

  def test_settings_backup(self):
    def check():
      path = cloud_settings.backup_file()
      if path.is_file():
        saved = json.loads(path.read_bytes())["settings"]
        assert len(saved["filler"]) == saved["i"] % 7 * 3000
    self.killed("backup", check)

  def test_drive_summary(self):
    def check():
      found = Params().get("WhiskersLastDrive")
      assert found is None or len(found["filler"]) == found["i"] % 7 * 3000
    self.killed("summary", check)

  def test_marks(self):
    def check():
      assert drive_records.kept() <= {DRIVE}
      assert all(line.endswith("fcamera.hevc") for line in drive_records.lost(DRIVE)[:-1])
    self.killed("marks", check)

  def test_counts(self):
    def check():
      counts = safe_start.read_counts(Params())
      assert counts["boot"] in (0, 1, 2) and counts["drive"] in (0, 1, 2)
    self.killed("counts", check)


SPOILED = (b"", b"{", b'{"format": 1, "settings": {"a"', b"\0" * 4096, b"\xff\xfe garbage", b"[1, 2]", b"null", b"3")


class TestSpoiledFiles(OpenpilotTestCase):
  """Each reader, with each kind of half or spoiled file."""

  def test_every_reader(self):
    params = Params()
    folder = drive_records.folder()
    folder.mkdir(parents=True, exist_ok=True)
    for data in SPOILED:
      for name in (f"{DRIVE}.json", f"{DRIVE}.lost", "comma.jsonl", "last_pc_copy"):
        (folder / name).write_bytes(data)
      assert drive_records.read(DRIVE) == {}, data
      drive_records.lost(DRIVE)
      assert comma_ledger.entries() == []
      health.pc_copy()
      health.radar(params)
      safe_start.state_file(params).write_bytes(data)
      safe_start.read_counts(params)
      for key in ("WhiskersSettingsAside", "WhiskersGpsAid", "WhiskersLastDrive", "WhiskersCloudStatus", "WhiskersModelStatus"):
        Path(params.get_param_path(key)).write_bytes(data)
      safe_start.aside(params)
      safe_start.restore(params)
      health.model(params)
      health.copies(params)
      Path(cloud_settings.backup_file()).parent.mkdir(parents=True, exist_ok=True)
      cloud_settings.backup_file().write_bytes(data)
      with self.assertRaises(ValueError):
        settings_store.load(cloud_settings.backup_file())
      cloud_settings.backup(params, private=True)
      logs = health.log_lines(folder)
      assert isinstance(logs, list)

  def test_spoiled_copies_on_the_computer_are_passed_over(self):
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
      good = settings_store.save(b'{"format": 1, "settings": {}}', Path(folder))
      (Path(folder) / "settings 9999-01-01 00.00.00.json").write_bytes(b"{")
      assert settings_store.choose(None, Path(folder)) == good

  def test_the_writers_reach_the_storage(self):
    for write in (lambda: drive_records.write(DRIVE, {}), lambda: cloud_settings.write_durably(cloud_settings.backup_file(), b"{}"),
                  lambda: safe_start.write_counts(Params(), {"boot": 0, "drive": 0})):
      with patch("os.fsync", wraps=os.fsync) as fsync:
        write()
      assert fsync.called


AFTER = {"unreadable": [], "bad_records": [], "backup": "ok", "git": "ok", "update": {"waiting": False, "old_left": False},
         "video": {"segment": "x--0", "recording": True, "began": 1000.0, "seconds": 39.0, "log": 10, "unpacked": 100}}


class TestCheckScript(unittest.TestCase):
  def test_dry_run_touches_nothing(self):
    with patch.object(power_cut_check, "connect") as connect:
      assert power_cut_check.main([]) == 0
    assert not connect.called

  def test_report(self):
    assert power_cut_check.seconds_lost(AFTER["video"], 1041.0) == 2.0
    assert power_cut_check.seconds_lost(None, 1041.0) is None
    ok, text = power_cut_check.report(AFTER, 1041.0)
    assert ok and "2.0 s are missing" in text
    ok, text = power_cut_check.report(AFTER | {"git": "missing blob", "unreadable": ["X"]}, 1100.0)
    assert not ok and text.count("PROBLEM") == 3

  def test_probe_reads_only(self):
    compile(power_cut_check.PROBE, "probe", "exec")
    assert not [word for word in ('"w"', "unlink", ".put(", "remove", "rmtree", "os.replace") if word in power_cut_check.PROBE]

  def test_waiting_for_the_plug(self):
    device = MagicMock()
    device.run.side_effect = ["100.0", "101.0", power_cut_check.Unreachable("gone")]
    assert power_cut_check.wait_until_gone(device, sleep=lambda s: None) == 101.0


if __name__ == "__main__":
  unittest.main()
