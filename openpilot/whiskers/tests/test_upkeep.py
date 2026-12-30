"""Safe start, the settings backup and the faster GPS start (whiskers/safe_start.py, cloud_settings.py, settings_store.py, gps_aid.py, upkeep.py)."""
import base64
import datetime
import json
import os
import pty
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tty
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.serial import Serial
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.qcomgpsd import qcomgpsd
from openpilot.tools.whiskers import settings_store
from openpilot.whiskers import cloud_settings, features, gps_aid, safe_start, upkeep
from openpilot.whiskers.features import FEATURES

CHANGED = {"WhiskersSmoothStops": False, "WhiskersAttentionCheck": 30, "WhiskersChimeVolume": "quiet", "WhiskersDrivingModel": "knav",
           "WhiskersAutoLaneChange": True}
BASICS = {"WhiskersDriverMonitoring": True, "NavigationEnabled": False, "MapboxToken": "pk.example", "WhiskersStrongBraking": False}


class Clock:
  def __init__(self):
    self.t = 1000.0

  def __call__(self) -> float:
    return self.t


def process(name: str, exitcode=None):
  p = MagicMock(shutting_down=False)
  p.name, p.proc.exitcode = name, exitcode
  return p


def set_all(params: Params, values: dict) -> None:
  for key, value in values.items():
    params.put(key, value, block=True)


class TestSafeStart(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    set_all(self.params, CHANGED | BASICS)

  def assert_changed(self):
    assert {key: self.params.get(key) for key in CHANGED} == CHANGED
    assert self.params.get("Offroad_WhiskersSafeStart") is None

  def assert_standard(self):
    for key in CHANGED:
      assert self.params.get(key) in (None, self.params.get_default_value(key)), key
    assert {key: self.params.get(key) for key in BASICS} == BASICS, "the basics, tokens and navigation are not touched"

  def test_three_failed_starts(self):
    for _ in range(3):
      safe_start.boot(self.params)
      self.assert_changed()
    assert self.params.get("WhiskersFailedStarts") == 3
    safe_start.boot(self.params)  # the fourth
    self.assert_standard()
    assert "3 times" in self.params.get("Offroad_WhiskersSafeStart")["text"]
    assert self.params.get("WhiskersFailedStarts") == 1
    assert safe_start.restore(self.params) == sorted(CHANGED)
    self.assert_changed()
    assert self.params.get("WhiskersSettingsAside") is None and self.params.get("WhiskersFailedStarts") == 0

  def test_the_radars_reports_stay_ignored(self):
    """Its default is off, and the reports are a setting inside the car's radar: they don't go off with it"""
    self.params.put_bool("WhiskersIgnoreRadarPoints", True, block=True)
    for _ in range(4):
      safe_start.boot(self.params)
    self.assert_standard()
    assert self.params.get_bool("WhiskersIgnoreRadarPoints")

  def test_keep(self):
    for _ in range(4):
      safe_start.boot(self.params)
    safe_start.keep(self.params)
    self.assert_standard()
    assert self.params.get("WhiskersSettingsAside") is None and self.params.get("Offroad_WhiskersSafeStart") is None

  def test_off(self):
    self.params.put_bool("WhiskersSafeStart", False, block=True)
    for _ in range(6):
      safe_start.boot(self.params)
    watch = safe_start.Watch(self.params, Clock())
    watch.step(True, [process("modeld", 1)])
    watch.stopping()
    self.assert_changed()
    assert self.params.get("WhiskersFailedStarts") in (None, 0) and not safe_start.state_file(self.params).exists()

  def test_nonsense_in_the_switch_leaves_it_on(self):
    Path(self.params.get_param_path("WhiskersSafeStart")).write_bytes(b"\xffgarbage")
    assert safe_start.enabled(self.params)

  def test_healthy_starts_dont_add_up(self):
    clock = Clock()
    for _ in range(8):
      safe_start.boot(self.params)
      watch = safe_start.Watch(self.params, clock)
      watch.step(False, [process("ui")])
      clock.t += safe_start.BOOT_HEALTHY + 1
      watch.step(False, [process("ui")])
    self.assert_changed()
    assert self.params.get("WhiskersFailedStarts") == 0

  def test_asked_restarts_dont_count(self):
    for _ in range(8):
      safe_start.boot(self.params)
      watch = safe_start.Watch(self.params, Clock())
      watch.step(False, [process("ui")])
      watch.stopping()
    self.assert_changed()

  def test_stopping_the_service_doesnt_count(self):
    """`systemctl stop comma`, as device.py does it, hangs up on manager. It still ends by it, and a process that manager started keeps out of it."""
    program = """
import os, signal, time
from openpilot.common.params import Params
from openpilot.whiskers import upkeep
keeper = upkeep.Upkeep(Params())
keeper.mind_hangups()
keeper.tick(False, [])
ready, tell = os.pipe()
if child := os.fork():
  assert os.read(ready, 1) == b"1", "a started process has manager's handler"
  os.kill(child, signal.SIGHUP)
  assert os.waitpid(child, 0)[1] == signal.SIGHUP
  assert Params().get("WhiskersFailedStarts") == 1, "a child counted"
  os.kill(os.getpid(), signal.SIGHUP)
else:
  os.write(tell, b"1" if signal.getsignal(signal.SIGHUP) == signal.SIG_DFL else b"0")
time.sleep(5)
"""
    for _ in range(4):
      safe_start.boot(self.params)
      assert self.params.get("WhiskersFailedStarts") == 1
      run = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, timeout=30)
      assert run.returncode == -signal.SIGHUP, run.stderr
      assert self.params.get("WhiskersFailedStarts") == 0
    self.assert_changed()

  def test_the_drives_still_go_to_one_place(self):
    params = Params()
    params.put_bool("WhiskersCloud", False, block=True)
    params.put_bool("WhiskersCommaServers", True, block=True)
    assert "WhiskersCloud" not in safe_start.standard_settings(params, 3) and params.get("WhiskersCloud") is False
    params.put_bool("WhiskersCommaServers", False, block=True)
    assert "WhiskersCloud" in safe_start.standard_settings(params, 3) and params.get("WhiskersCloud") is True

  def test_empty_defaults_are_no_change(self):
    """manager writes the default of a setting that is a text without one as an empty file. That isn't a choice anybody made."""
    for key in CHANGED:
      self.params.remove(key)
    Path(self.params.get_param_path("WhiskersBlindTest")).write_bytes(b"")
    for _ in range(4):
      safe_start.boot(self.params)
    assert self.params.get("Offroad_WhiskersSafeStart") is None and not safe_start.aside(self.params)

  def test_a_dead_process_counts_even_with_a_restart(self):
    clock = Clock()
    for _ in range(3):
      safe_start.boot(self.params)
      watch = safe_start.Watch(self.params, clock)
      watch.step(False, [process("ui", 1)])
      clock.t += safe_start.BOOT_HEALTHY + 1
      watch.step(False, [process("ui", 1)])
      watch.stopping()
    safe_start.boot(self.params)
    self.assert_standard()

  def test_drives(self):
    clock = Clock()
    safe_start.boot(self.params)
    watch = safe_start.Watch(self.params, clock)
    clock.t += safe_start.BOOT_HEALTHY + 1
    watch.step(False, [])
    for _ in range(5):  # short drives without trouble say nothing
      watch.step(True, [process("modeld")])
      clock.t += 10
      watch.step(False, [])
    self.assert_changed()
    for _ in range(3):
      watch.step(True, [process("modeld")])
      watch.step(True, [process("modeld", -11)])
      clock.t += 500
      watch.step(False, [])
    self.assert_changed()
    watch.step(True, [])  # the fourth drive starts with the standard ones
    self.assert_standard()

  def test_a_good_drive_clears(self):
    clock = Clock()
    watch = safe_start.Watch(self.params, clock)
    for good in (False, False, True, False, False):
      watch.step(True, [])
      watch.step(True, [process("modeld", None if good else 1)])
      clock.t += safe_start.DRIVE_HEALTHY + 1
      watch.step(True, [process("modeld", None if good else 1)])
      watch.step(False, [])
    self.assert_changed()

  def test_what_driving_doesnt_need_doesnt_count(self):
    assert safe_start.dead([process("voiced", 1), process("researchd", 1), process("modeld", 0), process("card")], {"voiced", "researchd"}) == []

  def test_power_cut_between_writes(self):
    """Every write of the reset fails in turn, as if the power went there. The next start finishes the job, and nothing set aside is lost."""
    for cut in range(1, 9):
      set_all(self.params, CHANGED)
      safe_start.keep(self.params)
      safe_start.write_counts(self.params, {"boot": 3, "drive": 0})
      params, writes = MagicMock(wraps=self.params), []

      def write(name, writes=writes, cut=cut):
        def call(*args, **kwargs):
          writes.append(name)
          if len(writes) >= cut:
            raise KeyboardInterrupt  # not an error that anything catches
          return getattr(self.params, name)(*args, **kwargs)
        return call
      params.put.side_effect, params.remove.side_effect = write("put"), write("remove")
      try:
        safe_start.boot(params)
      except KeyboardInterrupt:
        pass
      safe_start.boot(self.params)
      for _ in range(3):
        safe_start.boot(self.params)
      self.assert_standard()
      assert safe_start.restore(self.params) == sorted(CHANGED), cut
      self.assert_changed()

  def test_spoiled_count_file(self):
    safe_start.write_counts(self.params, {"boot": 2, "drive": 0})
    safe_start.state_file(self.params).write_bytes(b"{\"boo")
    assert safe_start.read_counts(self.params)["boot"] == 2, "from the setting"
    Path(self.params.get_param_path("WhiskersFailedStarts")).write_bytes(b"many")
    assert safe_start.read_counts(self.params) == {"boot": 0, "drive": 0}

  def test_never_raises(self):
    broken = MagicMock()
    broken.get_param_path.side_effect = OSError
    broken.get.side_effect = broken.put.side_effect = RuntimeError
    safe_start.boot(broken)
    safe_start.Watch(broken).step(True, [process("modeld", 1)])

  def test_nonsense_in_every_setting(self):
    """Idea 40's next step: one setting at a time gets garbage. Everything that reads it falls back to its default."""
    params = Params()
    for feature in FEATURES:
      for garbage in (b"\xff\xfe\x00", b"-99999999999999999999", b"{\"a\":", b""):
        Path(params.get_param_path(feature.param)).write_bytes(garbage)
        value = features.value(params, feature.param)
        assert value == feature.default or (isinstance(feature.default, bool) and value is False), (feature.param, garbage, value)
      params.remove(feature.param)
    safe_start.standard_settings(params, 3)


class TestSettingsBackup(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params, self.clock = Params(), Clock()
    self.params.put("MapboxToken", "pk.planted", block=True)
    self.params.put("NavFavorites", {"home": {"place_name": "Balboa Park"}}, block=True)
    self.params.put_bool("IsMetric", True, block=True)

  def keeper(self):
    return upkeep.Upkeep(self.params, self.clock, spawn=MagicMock())

  def step(self, keeper, seconds=upkeep.BACKUP_EVERY):
    self.clock.t += seconds
    keeper.tick(False, [])

  def test_parts(self):
    plain = cloud_settings.backup(self.params)
    assert plain["settings"]["IsMetric"] is True and "NavFavorites" not in json.dumps(plain) and "pk." not in json.dumps(plain)
    private = cloud_settings.backup(self.params, private=True)
    assert private["private"]["NavFavorites"] and "pk." not in json.dumps(private)
    assert cloud_settings.backup(self.params, secrets=True)["secrets"]["MapboxToken"] == "pk.planted"

  def test_tests_on_a_real_device_leave_its_file_alone(self):
    with patch.object(cloud_settings, "PC", False):
      assert Path("/data") not in (cloud_settings.backup_file().parent, gps_aid.folder().parent)
      with patch.dict("os.environ"):
        del os.environ["OPENPILOT_PREFIX"]
        assert str(cloud_settings.backup_file()) == "/data/whiskers_settings_backup.json" and str(gps_aid.folder()) == "/data/whiskers_gps"

  def test_file_follows_changes(self):
    keeper, path = self.keeper(), cloud_settings.backup_file()
    assert Path(self.params.get_param_path()) not in path.parents
    self.step(keeper, 1)
    assert not path.exists(), "not before its time"
    self.step(keeper)
    saved = json.loads(path.read_bytes())
    assert saved["settings"]["IsMetric"] is True and "planted" not in path.read_text()
    before = path.stat().st_mtime_ns
    self.step(keeper)
    assert path.stat().st_mtime_ns == before, "only when something changed"
    self.params.put_bool("IsMetric", False, block=True)
    self.step(keeper)
    assert json.loads(path.read_bytes())["settings"]["IsMetric"] is False

  def test_off(self):
    self.params.put_bool("WhiskersSettingsBackup", False, block=True)
    keeper = self.keeper()
    self.step(keeper)
    assert not cloud_settings.backup_file().exists()

  def test_an_old_copy_does_not_let_the_radars_reports_in(self):
    old = {"settings": {"WhiskersIgnoreRadarPoints": False}}
    self.params.put_bool("WhiskersIgnoreRadarPoints", True, block=True)
    assert cloud_settings.restore(self.params, old) == ([], []) and self.params.get_bool("WhiskersIgnoreRadarPoints")
    self.params.remove("WhiskersIgnoreRadarPoints")
    assert cloud_settings.restore(self.params, {"settings": {"WhiskersIgnoreRadarPoints": True}})[0] == ["WhiskersIgnoreRadarPoints"], "a reset"

  def test_restore_after_reset(self):
    saved = cloud_settings.backup(self.params, private=True, secrets=True)
    for key in ("MapboxToken", "NavFavorites", "IsMetric"):
      self.params.remove(key)
    changed, failed = cloud_settings.restore(self.params, saved)
    assert not failed and {"MapboxToken", "NavFavorites", "IsMetric"} <= set(changed)
    assert cloud_settings.restore(self.params, {"settings": {}, "private": "nonsense", "secrets": {"GithubSshKeys": "x"}}) == ([], [])


class TestCopiesOnTheComputer(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)

  def save(self, install: str, value: int, day: int, **kwargs):
    import datetime
    data = {"format": 1, "settings": {"a": value}, "private": {}, "install": install}
    return settings_store.save(json.dumps(data).encode(), self.folder, now=datetime.datetime(2026, 12, day), **kwargs)

  def test_save_and_choose(self):
    old, new = "2026-12-01T00:00:00", "2026-12-20T00:00:00"
    first = self.save(old, 1, 2)
    assert first and self.save(old, 1, 3) is None, "nothing new"
    assert settings_store.save(b"not json", self.folder) is None and settings_store.save(b"[1]", self.folder) is None
    fresh = self.save(new, 0, 20)
    reset = 1797724800  # 2026-12-20
    assert settings_store.choose(new, self.folder, now=reset + 3600) == first, "right after a reset, the copy from before it"
    assert settings_store.choose(new, self.folder, now=reset + 30 * 86400) == fresh
    assert settings_store.choose(old, self.folder, now=reset) == fresh

  def test_the_copy_from_before_a_reset_stays(self):
    first = self.save("2026-12-01T00:00:00", 1, 1)
    with patch.object(settings_store, "KEPT", 3):
      for i in range(6):
        self.save("2026-12-10T00:00:00", i, 10 + i)
    assert first.exists() and len(settings_store.copies(self.folder)) == 4

  def test_secrets_are_their_own_file(self):
    path = self.save("x", 1, 1, secrets=True)
    assert path.name.startswith("secret") and settings_store.copies(self.folder) == []

  def test_differences(self):
    lines = settings_store.differences({"settings": {"a": 1, "CalibrationParams": "x"}, "private": {"NavFavorites": "Balboa"}}, {"settings": {"a": 2}})
    assert lines == ["CalibrationParams: differs", "a: 1 in the copy, 2 on the 3X", "NavFavorites: differs"]

  def test_over_ssh(self):
    device = MagicMock()
    device.run.return_value = json.dumps({"settings": {"IsMetric": True, "CalibrationParams": {"base64": base64.b64encode(b"x").decode()}}})
    assert settings_store.run(device, "save", folder=self.folder) == 0
    assert settings_store.run(device, "restore", folder=self.folder) == 0
    command = device.run.call_args
    assert command.args[2].endswith("cloud_settings restore") and b"IsMetric" in command.kwargs["stdin"]
    assert settings_store.run(device, "diff", folder=self.folder) == 0


def response(data: bytes):
  r = MagicMock()
  r.__enter__.return_value = r
  r.iter_content.return_value = [data]
  return r


def orbits(kind: int = 3, size: int = 23080) -> bytes:
  """A file as Qualcomm's servers send it, as far as anybody here looks at it."""
  return bytes.fromhex("0132080a001e") + bytes([kind]) + bytes(i * 7 % 256 for i in range(size - 7))


class TestGpsAid(OpenpilotTestCase):
  NOW = datetime.datetime(2026, 12, 30, 17, 53, tzinfo=datetime.UTC).timestamp()

  def setUp(self):
    super().setUp()
    self.params = Params()
    self.params.put_bool("IsOffroad", True, block=True)
    self.commands: list[str] = []
    self.answers = {"AT+QGPSXTRA?": "+QGPSXTRA: 1", "AT+QGPSXTRADATA?": '+QGPSXTRADATA: 10080,"2026/12/30,12:00:00"'}

  def at(self, command: str) -> str:
    self.commands.append(command)
    return self.answers.get(command, "")

  def on(self):
    self.params.put_bool("WhiskersFastGps", True, block=True)

  def test_off_does_nothing(self):
    assert not features.on(self.params, "WhiskersFastGps")
    get, send = MagicMock(), MagicMock()
    assert not gps_aid.wanted(self.params, False) and not gps_aid.fetch(self.params, get, lambda: True)
    gps_aid.at_start(self.params, self.at)
    assert not get.called and not send.called and not self.commands and self.params.get("WhiskersGpsAid") is None

  def test_fetch(self):
    self.on()
    assert gps_aid.wanted(self.params, False) and not gps_aid.wanted(self.params, True)
    get = MagicMock(side_effect=[response(orbits(2)), response(orbits())])
    assert not gps_aid.fetch(self.params, get, lambda: False), "only on Wi-Fi"
    assert gps_aid.fetch(self.params, get, lambda: True) and get.call_count == 2, "one server had an older kind under the same name"
    assert get.call_args.args[0].startswith("https://xtrapath") and (gps_aid.folder() / gps_aid.FILE).read_bytes() == orbits()
    assert not gps_aid.wanted(self.params, False), "not again for an hour"
    later = time.time() + 2 * gps_aid.RETRY  # noqa: TID251
    assert gps_aid.wanted(self.params, False, later), "the modem hasn't got it yet"
    gps_aid.note(self.params, loaded=time.time())  # noqa: TID251
    assert not gps_aid.wanted(self.params, False, later) and gps_aid.wanted(self.params, False, later + gps_aid.FRESH)

  def test_bad_downloads(self):
    self.on()
    for data in (b"", b"<html>", b"x" * 500_000, b"x" * 30_000, orbits(1), orbits(2)):
      assert not gps_aid.fetch(self.params, MagicMock(return_value=response(data)), lambda: True)
    assert not gps_aid.fetch(self.params, MagicMock(side_effect=OSError), lambda: True)
    assert "failed" in self.params.get("WhiskersGpsAid")["error"] and not (gps_aid.folder() / gps_aid.FILE).exists()
    assert not gps_aid.wanted(self.params, False), "not again for an hour"

  def load(self, send=None, **k) -> dict:
    self.slept = []
    self.worked = gps_aid.load(self.params, self.at, send or MagicMock(), now=self.NOW, sleep=self.slept.append, **k)
    return self.params.get("WhiskersGpsAid")

  def test_load(self):
    self.on()
    gps_aid.fetch(self.params, MagicMock(return_value=response(orbits())), lambda: True)
    send = MagicMock()
    said = self.load(send)
    assert self.worked and send.call_args.args == (orbits(), "xtra3.bin") and not self.slept
    assert 'AT+QGPSXTRADATA="UFS:xtra3.bin"' in self.commands and 'AT+QGPSXTRATIME=0,"2026/12/30,17:53:00",1,1,1000' in self.commands
    assert [i for i, c in enumerate(self.commands) if c == 'AT+QFDEL="UFS:xtra3.bin"'] == [2, len(self.commands) - 1], "before it and after it"
    assert said["loaded"] == self.NOW and said["goodUntil"] == datetime.datetime(2027, 1, 6, 12, tzinfo=datetime.UTC).timestamp() and not said["error"]

  def test_load_that_the_modem_reads_for_a_while(self):
    self.on()
    gps_aid.write_durably(gps_aid.folder() / gps_aid.FILE, orbits())
    answers = iter(["", "", "", self.answers.pop("AT+QGPSXTRADATA?")])
    at = self.at
    self.at = lambda command: next(answers) if command == "AT+QGPSXTRADATA?" else at(command)
    assert self.load()["goodUntil"] > self.NOW and self.worked and len(self.slept) == 3

  def test_load_refused_or_broken(self):
    self.on()
    self.load()
    assert not self.worked and not self.commands, "nothing was downloaded"
    gps_aid.write_durably(gps_aid.folder() / gps_aid.FILE, orbits())
    # the modem's own answers on 2026-12-30, after files that it said OK to
    for answer in ("", '+QGPSXTRADATA: 10080,"2025/06/13,22:00:00"', '+QGPSXTRADATA: 10080,"1980/01/05,19:00:00"', '+QGPSXTRADATA: 0,"x"'):
      self.answers["AT+QGPSXTRADATA?"] = answer
      said = self.load()
      assert not self.worked and "didn't take" in said["error"] and "loaded" not in said and sum(self.slept) <= gps_aid.READS, answer
    said = self.load(MagicMock(side_effect=TimeoutError("no CONNECT")))  # does not raise
    assert not self.worked and "CONNECT" in said["error"]

  def test_not_while_the_car_is_on(self):
    self.on()
    gps_aid.write_durably(gps_aid.folder() / gps_aid.FILE, orbits())
    self.params.put_bool("IsOffroad", False, block=True)
    assert "started" in self.load()["error"] and not self.worked and not self.commands

  def test_the_start_waits_for_nothing(self):
    self.on()
    gps_aid.at_start(self.params, self.at, self.NOW)
    assert not self.commands and self.params.get("WhiskersGpsAid")["injected"] is False
    gps_aid.write_durably(gps_aid.folder() / gps_aid.FILE, orbits())
    self.load()
    self.commands.clear()
    for days, aided in ((1, True), (6, True), (7, False)):
      gps_aid.at_start(self.params, self.at, self.NOW + days * 86400)
      assert not self.commands and self.params.get("WhiskersGpsAid")["injected"] is aided, days
    self.params.put("WhiskersGpsAid", {"goodUntil": "x"}, block=True)
    gps_aid.at_start(self.params, self.at, self.NOW)  # does not raise

  def test_turned_on_and_off_again(self):
    self.on()
    gps_aid.write_durably(gps_aid.folder() / gps_aid.FILE, orbits())
    self.answers["AT+QGPSXTRA?"] = "+QGPSXTRA: 0"
    assert "refused" in self.load()["error"] and "AT+QGPSXTRA=1" in self.commands
    self.commands.clear()
    at = self.at

    def takes_it(command: str) -> str:
      if command == "AT+QGPSXTRA=1":
        self.answers["AT+QGPSXTRA?"] = "+QGPSXTRA: 1"
      return at(command)
    self.at = takes_it
    said = self.load()
    assert said["enabledByUs"] and "restart" in said["error"] and not self.worked
    self.params.put_bool("WhiskersFastGps", False, block=True)
    self.commands.clear()
    gps_aid.at_start(self.params, self.at)
    gps_aid.at_start(self.params, self.at)
    assert self.commands == ["AT+QGPSXTRA=0"], "once"

  def test_upload(self):
    lines = iter([b"AT+QFUPL\r\n", b"CONNECT\r\n", b"+QFUPL: 3,1a\r\n", b"OK\r\n"])
    port = MagicMock()
    port.__enter__.return_value = port
    port.readline.side_effect = lambda: next(lines, b"")
    with tempfile.TemporaryDirectory() as folder:
      gps_aid.upload(b"abc", "xtra2.bin", lock=f"{folder}/lock", serial=lambda *a, **k: port)
      assert [c.args[0] for c in port.write.call_args_list] == [b'AT+QFUPL="UFS:xtra2.bin",3,10\r', b"abc"]
      lines = iter([b"+CME ERROR: 407\r\n"])
      with self.assertRaisesRegex(RuntimeError, "407"):
        gps_aid.upload(b"abc", "xtra2.bin", lock=f"{folder}/lock", serial=lambda *a, **k: port)
      with self.assertRaises(TimeoutError):
        gps_aid.upload(b"abc", "xtra2.bin", lock=f"{folder}/lock", serial=lambda *a, **k: port)

  def test_upload_that_the_modem_cut_short(self):
    lines = iter([b"\r\n", b"CONNECT\r\n", b"\r\n", b"+QFUPL: 2,1a\r\n", b"\r\n", b"OK\r\n"])
    port = MagicMock()
    port.__enter__.return_value = port
    port.readline.side_effect = lambda: next(lines, b"")
    with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(RuntimeError, "of 3 bytes"):
      gps_aid.upload(b"abc", "xtra2.bin", lock=f"{folder}/lock", serial=lambda *a, **k: port)

  def test_first_fix_is_noted_with_or_without(self):
    clock = Clock()
    first = gps_aid.FirstFix(clock)
    first.update(self.params, False)
    assert self.params.get("WhiskersGpsAid") is None
    clock.t += 42
    first.update(self.params, True)
    clock.t += 100
    first.update(self.params, True)
    note = self.params.get("WhiskersGpsAid")
    assert note["firstFixSeconds"] == 42 and note["aided"] is False and "latitude" not in json.dumps(note)

  def test_manager_starts_the_download(self):
    self.on()
    clock, spawn = Clock(), MagicMock()
    spawn.return_value.poll.return_value = None
    keeper = upkeep.Upkeep(self.params, clock, spawn)
    for _ in range(5):
      clock.t += upkeep.AID_EVERY + 1
      keeper.tick(False, [])
    assert spawn.call_count == 1 and spawn.call_args.args[0][1:] == ["-m", "openpilot.whiskers.gps_aid", "fetch"]
    spawn.side_effect = OSError
    spawn.return_value.poll.return_value = 0
    clock.t += upkeep.AID_EVERY + 1
    keeper.tick(False, [])  # does not raise


class Modem(threading.Thread):
  """The 3X's modem at the other end of a real serial line, as far as files go, with what it said on 2026-12-30: an empty line around every answer, and
  while it waits for a file it takes everything for the file until nothing comes for a while."""
  def __init__(self, patience: float):
    super().__init__(daemon=True)
    self.patience = patience
    self.ours, self.theirs = pty.openpty()
    tty.setraw(self.theirs)
    self.port = os.ttyname(self.theirs)
    self.files: dict[str, bytes] = {}
    self.waiting: tuple[str, int] | None = None  # for this file, of this size
    self.orbits, self.reading = "2025/06/13,22:00:00", 0  # from when, and how often it still says ERROR
    self.got = b""
    self.mute_connect = self.ended = False

  def say(self, text: str) -> None:
    os.write(self.ours, f"\r\n{text}\r\n".encode())

  def command(self, line: str) -> None:
    name = line.partition('"UFS:')[2].partition('"')[0]
    if line.startswith("AT+QFUPL") and name in self.files:
      self.say("+CME ERROR: 407")
    elif line.startswith("AT+QFUPL"):
      self.waiting = (name, int(line.split(",")[1]))
      if not self.mute_connect:
        self.say("CONNECT")
    elif line.startswith("AT+QGPSXTRADATA="):  # OK to everything
      sort = self.files[name][6]
      self.orbits = {3: f"{datetime.datetime.now(datetime.UTC):%Y/%m/%d},00:00:00", 2: "1980/01/05,19:00:00"}.get(sort, self.orbits)
      self.reading = 2
      self.say("OK")
    elif line == "AT+QGPSXTRADATA?":
      self.say("ERROR" if self.reading else f'+QGPSXTRADATA: 10080,"{self.orbits}"\r\n\r\nOK')
      self.reading = max(0, self.reading - 1)
    elif line.startswith("AT+QFDEL"):
      self.say("OK" if self.files.pop(name, None) is not None else "+CME ERROR: 405")
    else:
      self.say({"AT+QGPS?": "+QGPS: 0\r\n", "AT+QGPSXTRA?": "+QGPSXTRA: 1\r\n"}.get(line, "") + "\r\nOK")

  def run(self) -> None:
    while not self.ended:
      waiting = self.waiting
      ready, _, _ = select.select([self.ours], [], [], self.patience if waiting else 0.05)
      self.got += os.read(self.ours, 4096) if ready else b""
      if waiting:
        name, size = waiting
        if len(self.got) < size and ready:
          continue
        self.files[name], self.got, self.waiting = self.got[:size], self.got[size:], None
        done = len(self.files[name]) == size
        self.say(f"+QFUPL: {len(self.files[name])},196e\r\n")
        self.say("OK" if done else "+CME ERROR: 421")
      while b"\r" in self.got and not self.waiting:
        line, _, self.got = self.got.partition(b"\r")
        self.command(line.decode(errors="replace").strip())

  def end(self) -> None:
    self.ended = True
    self.join()
    os.close(self.ours)
    os.close(self.theirs)


class TestOnASerialLine(OpenpilotTestCase):
  """With the real Serial and qcomgpsd's own commands. The tests with stand-ins passed while the upload could not work"""
  DATA = bytes(i * 7 % 256 for i in range(34335))  # as large as Qualcomm's

  def setUp(self):
    super().setUp()
    self.modem = Modem(patience=0.6)
    self.modem.start()
    self.addCleanup(self.modem.end)
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.lock = f"{folder.name}/lock"
    self.where = {"port": self.modem.port, "lock": self.lock}
    quick = lambda *a, **k: Serial(*a, **(k | {"timeout": 0.2}))  # noqa: E731
    for what, value in (("AT_PORT", self.modem.port), ("AT_LOCK", self.lock), ("Serial", quick)):
      changed = patch.object(qcomgpsd, what, value)
      changed.start()
      self.addCleanup(changed.stop)
    waits = patch("openpilot.common.utils.time.sleep")
    waits.start()
    self.addCleanup(waits.stop)

  def upload(self, data=DATA):
    gps_aid.upload(data, gps_aid.FILE, timeout=0.3, quiet=1.5, **self.where)

  def test_upload(self):
    self.upload()
    assert self.modem.files == {gps_aid.FILE: self.DATA} and qcomgpsd.at_cmd("AT+QGPS?") == "+QGPS: 0"

  def test_one_that_fails_leaves_a_modem_that_listens(self):
    self.modem.mute_connect = True
    with self.assertRaisesRegex(TimeoutError, "CONNECT"):
      self.upload()
    assert self.modem.waiting is None and qcomgpsd.at_cmd("AT+QGPS?") == "+QGPS: 0"

  def test_what_is_left_of_a_broken_one_does_not_stop_the_next(self):
    self.modem.files[gps_aid.FILE] = b"x" * 8097
    params = Params()
    params.put_bool(gps_aid.FEATURE, True, block=True)
    params.put_bool("IsOffroad", True, block=True)
    gps_aid.write_durably(gps_aid.folder() / gps_aid.FILE, orbits())
    took = []
    send = lambda data, name: (self.upload(data), took.append(dict(self.modem.files)))  # noqa: E731
    assert gps_aid.load(params, qcomgpsd.at_cmd, send, sleep=lambda s: None), gps_aid.state(params)
    assert took == [{gps_aid.FILE: orbits()}] and not self.modem.files and not gps_aid.state(params)["error"]
    gps_aid.write_durably(gps_aid.folder() / gps_aid.FILE, orbits(2))
    assert not gps_aid.load(params, qcomgpsd.at_cmd, send, sleep=lambda s: None) and "1980" in gps_aid.state(params)["error"]

  def test_the_gps_starts_with_a_modem_that_waits_for_a_file(self):
    """Whoever left it like that: qcomgpsd asked it in vain for 45 minutes"""
    self.modem.waiting = (gps_aid.FILE, len(self.DATA))
    with self.assertRaisesRegex(Exception, "after retry"):
      qcomgpsd.at_cmd("AT+QGPS?")
    with patch.object(gps_aid.free_the_modem, "__defaults__", (self.modem.port, self.lock, None, 1.5)):
      qcomgpsd.wait_for_modem()
    assert self.modem.waiting is None and qcomgpsd.at_cmd("AT+QGPS?") == "+QGPS: 0"


class TestPlaces(unittest.TestCase):
  def test_hooks(self):
    from openpilot.common.basedir import BASEDIR
    launch = (Path(BASEDIR) / "launch_chffrplus.sh").read_text()
    assert launch.index("openpilot.whiskers.safe_start") < launch.index("./manager.py")
    qcom = (Path(BASEDIR) / "openpilot/system/qcomgpsd/qcomgpsd.py").read_text()
    assert qcom.index("AT+QGPSXTRATIME") < qcom.index("gps_aid.at_start") < qcom.index('AT+QGPS=1')
    assert Paths.log_root()


if __name__ == "__main__":
  unittest.main()
