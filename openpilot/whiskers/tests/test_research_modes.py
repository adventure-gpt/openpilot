"""The research presets, and the tool that sets them and looks at the drives."""
import contextlib
import csv
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params, ParamKeyType
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers import research
from openpilot.whiskers import comma_ledger, comma_servers, drive_records, policy, research_modes, researchd
from openpilot.whiskers.research_modes import NotNow, PRESETS, choose, current

A, B = "00000001--0123456789", "00000002--0123456789"
TOUCHED = sorted({key for preset in PRESETS.values() for key in preset.settings})


class TestPresets(OpenpilotTestCase):
  def setup_method(self):
    os.environ.pop("WHISKERS_DM", None)
    self.params = Params()

  def settings(self) -> dict:
    return {key: self.params.get(key) for key in TOUCHED}

  def _restart(self) -> None:
    comma_servers.apply_setting(self.params)

  def test_settings_exist(self):
    for preset in PRESETS.values():
      for key, value in preset.settings.items():
        assert self.params.get_type(key) == (ParamKeyType.BOOL if isinstance(value, bool) else ParamKeyType.STRING), key

  def test_what_they_do(self):
    """Driver monitoring, its shadow and comma's servers, after a restart. The gas and brake are the other presets'."""
    expected = {"everyday": (False, False, False), "aeb": (False, False, False), "longitudinal": (False, False, False), "dm": (True, False, False),
                "comma": (True, False, True), "shadow-dm": (False, True, False), "cloud": (False, False, False),
                "dm-cloud": (True, False, False), "route-model": (False, False, False), "stock-model": (False, False, False),
                "lane-changes": (False, False, False), "standard-braking": (False, False, False)}
    assert set(expected) == set(PRESETS)
    for name, modes in expected.items():
      choose(self.params, name)
      self._restart()
      assert (policy.driver_monitoring_enabled(), policy.shadow_dm_enabled(), policy.comma_servers_allowed()) == modes, name
      assert current(self.params) == name and not research_modes.changed_since(self.params)
    choose(self.params, "aeb")
    assert not self.params.get_bool("AlphaLongitudinalEnabled")
    choose(self.params, "longitudinal")
    assert self.params.get_bool("AlphaLongitudinalEnabled")
    choose(self.params, "route-model")
    assert self.params.get("WhiskersDrivingModel") == "knav" and self.params.get_bool("NavigationEnabled")
    choose(self.params, "stock-model")
    assert self.params.get("WhiskersDrivingModel") == "stock"
    choose(self.params, "lane-changes")
    assert self.params.get_bool("WhiskersAutoLaneChange") and self.params.get_bool("WhiskersRouteLaneChange")
    choose(self.params, "standard-braking")
    assert not self.params.get_bool("WhiskersStrongBraking")
    choose(self.params, "cloud")
    assert self.params.get_bool("WhiskersCloud") and not self.params.get_bool("WhiskersDriverMonitoring")
    choose(self.params, "dm-cloud")
    assert self.params.get_bool("WhiskersCloud") and self.params.get_bool("WhiskersDriverMonitoring")

  def test_everyday_puts_everything_back(self):
    self.params.put("WhiskersDrivingModel", "knav", block=True)
    self.params.put_bool("AlphaLongitudinalEnabled", True, block=True)
    before = self.settings()
    for name in PRESETS:
      choose(self.params, name)
    choose(self.params, "everyday")
    assert self.settings() == before
    assert self.params.get(research_modes.SAVED) is None and current(self.params) == "everyday"

  def test_own_changes_stay(self):
    choose(self.params, "shadow-dm")
    self.params.put_bool("RecordFront", False, block=True)
    self.params.put_bool("WhiskersStrongBraking", True, block=True)
    assert research_modes.changed_since(self.params) == ["RecordFront"]
    choose(self.params, "everyday")
    assert self.params.get("RecordFront") is False and self.params.get_bool("WhiskersStrongBraking")

  def test_all_uses_of_comma_and_back(self):
    choose(self.params, "comma")
    assert policy.comma_uses_chosen(self.params) == set(policy.COMMA_USES)
    choose(self.params, "everyday")
    assert not any(self.params.get_bool(key) for key in ("WhiskersCommaServers", *policy.COMMA_USES))

  def test_the_drives_go_to_one_place(self):
    """comma or WhiskersCloud, also when a mode begins or ends what the switch under Research does."""
    def places() -> tuple[bool, bool]:
      return self.params.get_bool("WhiskersCommaServers"), self.params.get_bool("WhiskersCloud")
    self.params.put_bool("WhiskersCloud", True, block=True)
    choose(self.params, "comma")
    assert places() == (True, False)
    choose(self.params, "dm")
    assert places() == (False, True) and self.params.get_bool("WhiskersDriverMonitoring")
    choose(self.params, "everyday")
    assert places() == (False, True) and not self.params.get_bool("WhiskersDriverMonitoring")

    comma_servers.connect(self.params)
    before = self.settings()
    for name in ("dm", "shadow-dm"):  # which end what the switch began
      choose(self.params, name)
      assert places() == (False, True), name
    choose(self.params, "everyday")
    assert places() == (True, False) and self.settings() == before
    comma_servers.disconnect(self.params)

    self.params.put_bool("WhiskersCloud", False, block=True)  # by hand: a mode that has nothing to do with it leaves it off
    choose(self.params, "shadow-dm")
    assert places() == (False, False)

  def test_not_while_driving(self):
    self.params.put_bool("IsOffroad", False, block=True)
    with self.assertRaises(NotNow):
      choose(self.params, "aeb")
    assert current(self.params) == "everyday"

  def test_unknown(self):
    with self.assertRaises(NotNow):
      choose(self.params, "fast")
    self.params.put("WhiskersResearch", "from a later version", block=True)
    assert current(self.params) == "everyday"
    choose(self.params, "aeb")

  def test_restart(self):
    choose(self.params, "aeb")
    assert not research_modes.needs_restart(self.params)
    choose(self.params, "comma")
    assert research_modes.needs_restart(self.params)
    self._restart()
    assert not research_modes.needs_restart(self.params)


class TestTool(OpenpilotTestCase):
  def setup_method(self):
    os.environ.pop("WHISKERS_DM", None)
    self.params = Params()
    for drive, minutes, comma in ((A, 2, False), (B, 1, True)):
      for minute in range(minutes):
        folder = Path(Paths.log_root()) / f"{drive}--{minute}"
        folder.mkdir(parents=True)
        for name in researchd.FILES:
          (folder / name).write_bytes(f"{drive}{minute}{name}".encode())
      drive_records.write(drive, {"started": "2026-12-23T10:00:00+00:00", "seconds": 60 * minutes, "modeChanges": 0,
                                  "mode": {"driverMonitoring": comma, "commaServers": comma, "preset": "comma" if comma else "", "openpilotLongitudinal": True},
                                  "state": {"commit": "abc"}, "marks": [{"kind": "bookmark", "segment": 0}] * minutes})
    drive_records.allow_comma(B)

  def run_tool(self, *arguments: str, code: int = 0) -> str:
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["research.py", *arguments]), mock.patch.dict(os.environ), contextlib.redirect_stdout(out):
      assert research.main() == code
    return out.getvalue()

  def test_set(self):
    assert "aeb" in self.run_tool("list") and "everyday" in self.run_tool("show")
    assert "the car's own cruise control" in self.run_tool("set", "aeb")
    assert "Restart" in self.run_tool("set", "comma")

  def test_drives(self):
    text = self.run_tool("drives")
    assert A in text and "2 x bookmark" in text and "comma on" in text
    row, _ = json.loads(self.run_tool("drives", "--json"))
    assert row["drive"] == A and row["mode.driverMonitoring"] is False and row["state.commit"] == "abc" and row["marks.bookmark"] == 2

  def test_drive_without_a_record(self):
    """From before this was there."""
    folder = Path(Paths.log_root()) / "00000000--0123456789--0"
    folder.mkdir()
    assert "no record" in self.run_tool("drives")
    assert "missing" in self.run_tool("check", "00000000--0123456789", code=1)

  def test_keep_and_withhold(self):
    self.run_tool("keep", "last")
    assert drive_records.kept() == {B}
    self.run_tool("release", B)
    assert not drive_records.kept()
    self.run_tool("keep", A)
    self.run_tool("keep", B)
    assert "2 drives" in self.run_tool("release", "all") and not drive_records.kept()
    self.run_tool("withhold", B)
    assert not drive_records.may_go_to_comma(f"{B}--0")
    with self.assertRaises(SystemExit):
      self.run_tool("keep", "00000009--0123456789")

  def test_check(self):
    assert "complete" in self.run_tool("check", A)
    (Path(Paths.log_root()) / f"{A}--0" / "rlog.zst").write_bytes(b"")
    assert "minute 0: missing rlog.zst" in self.run_tool("check", A, code=1)

  def test_export(self):
    with tempfile.TemporaryDirectory() as folder:
      table = Path(folder) / "drives.csv"
      self.run_tool("export", "--csv", str(table))
      with open(table, newline="") as f:
        rows = list(csv.DictReader(f))
    assert [row["drive"] for row in rows] == [A, B] and [row["mode.commaServers"] for row in rows] == ["False", "True"]
    assert [row["comma"] for row in rows] == ["False", "True"]
    assert len(json.loads(self.run_tool("export"))) == 2

  def _send(self, drive: str, name: str, status: int = 200) -> None:
    comma_ledger.sent(str(Path(Paths.log_root()) / f"{drive}--0" / name), status, "automatic")

  def test_payload(self):
    self._send(B, "qlog.zst")
    text = self.run_tool("payload", B)
    line, = (line for line in text.splitlines() if f"{B}--0/qlog.zst" in line)
    assert "comma may get it" in text and "by itself" in line and "sent" in line and "automatic: 200" in line and "another version" not in line
    assert "if they ask" in next(line for line in text.splitlines() if "rlog.zst" in line)
    assert "stays here" in self.run_tool("payload", A)

  def test_compare(self):
    """Against a copy that has one file as sent, one that was changed, and one that nobody here sent, and misses one."""
    for name in ("qlog.zst", "qcamera.ts", "fcamera.hevc"):
      self._send(B, name)
    self._send(B, "rlog.zst", status=412)
    here = Path(Paths.log_root()) / f"{B}--0"
    with tempfile.TemporaryDirectory() as folder:
      copy = Path(folder) / "0"
      copy.mkdir()
      (copy / "qlog.zst").write_bytes((here / "qlog.zst").read_bytes())
      text = self.run_tool("compare", B, "--copy", folder, code=1)
      assert "sent, but comma doesn't have it" in text
      (copy / "qcamera.ts").write_bytes(b"changed")
      (copy / "fcamera.hevc").write_bytes((here / "fcamera.hevc").read_bytes())
      (copy / "other").write_bytes(b"")
      lines = {line.split()[0]: line for line in self.run_tool("compare", B, "--copy", folder, code=1).splitlines() if line.startswith("  ")}
      assert lines["0/qlog.zst"].endswith("the same") and "different" in lines["0/qcamera.ts"] and "nothing here says how" in lines["0/other"]
      (copy / "other").unlink()
      (copy / "qcamera.ts").write_bytes((here / "qcamera.ts").read_bytes())
      self.run_tool("compare", B, "--copy", folder)

  def test_other_folder(self):
    """What pull_drives.py copied to a computer."""
    with tempfile.TemporaryDirectory() as folder:
      drives, records = Path(folder) / "drives", Path(folder) / "drives_records"
      (drives / "00000005--0123456789--0").mkdir(parents=True)
      records.mkdir()
      (records / "00000005--0123456789.json").write_text('{"mode": {"preset": "aeb"}}')
      row, = json.loads(self.run_tool("--folder", str(drives), "export"))
      assert row["drive"] == "00000005--0123456789" and row["mode.preset"] == "aeb"
