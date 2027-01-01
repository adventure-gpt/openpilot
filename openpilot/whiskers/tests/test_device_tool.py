"""The development tool that updates the 3X from the PC. The on-device half runs for real here, on a pretend device: real git and real files, but
stand-ins for the operating system's services, the build and the health check. Those were tried on the 3X, see docs/whiskerspilot/UNATTENDED.md."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import openpilot.cereal.messaging as messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers import device

STAND_INS = {
  "sync": "",  # the real one makes everything else on the computer wait for the disk
  "sudo": 'exec "$@"',
  "systemctl": 'echo "systemctl $*" >> "$WHISKERS_ROOT/calls"',
  "umount": "exit 1",
  "reboot": 'echo reboot >> "$WHISKERS_ROOT/calls"',
  "systemd-run": 'echo "systemd-run $*" >> "$WHISKERS_ROOT/calls"',
  # fails as mount does if one of the folders isn't there
  "unshare": '[ -d "$8" ] && [ -d "$9" ] || exit 32\necho build >> "$WHISKERS_ROOT/calls"\nexit "$(cat "$WHISKERS_ROOT/build_result")"',
  # one line for each health check, and one for each look at whether the car stands in Park (none left: it doesn't). The other scripts do nothing
  "python": """script=$(cat)
case $script in
  *STEADY*) file=health;;
  *'idle in Park'*) file=still; echo "still $2" >> "$WHISKERS_ROOT/calls";;
  *) exit 0;;
esac
result=
read -r result < "$WHISKERS_ROOT/$file" && sed -i 1d "$WHISKERS_ROOT/$file"
exit "${result:-1}"
""",
  "tmux": "echo the screen",
  "pgrep": '[ -e "$WHISKERS_ROOT/manager" ]',
  "ip": 'cat "$WHISKERS_ROOT/route" 2>/dev/null || true',  # the default route, if there is one
}
SECRETS = {"GithubSshKeys": b"ssh-ed25519 AAAAtest", "SshEnabled": b"1", "GithubUsername": b"adventure-gpt", "AdbEnabled": b"1"}
SETTINGS = {"HasAcceptedTerms": b"2", "IsOffroad": b"1", "MapboxToken": b"pk.test", "WhiskersStrongBraking": b"1",
            "LiveTorqueParameters": b"\x00\x01binary\x00\n\n"}


class Agent(unittest.TestCase):
  def setUp(self):
    root = tempfile.TemporaryDirectory()
    self.addCleanup(root.cleanup)
    self.root = Path(root.name)
    self.data, self.dev = self.root / "data", self.root / "data/whiskers_dev"
    self.origin, self.install, self.previous = self.root / "origin", self.data / "openpilot", self.dev / "previous"

    for path in ("bin", "etc", "data/etc/netplan", "data/scons_cache", "data/params/d_first", "data/log", "data/media/0/realdata/drive--0",
                 "data/safe_staging", "origin", "run/systemd/timesync"):
      (self.root / path).mkdir(parents=True)
    for name, body in STAND_INS.items():
      (self.root / "bin" / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
      (self.root / "bin" / name).chmod(0o755)
    (self.root / "etc/profile").touch()
    (self.root / "calls").touch()
    (self.root / "manager").touch()
    (self.root / "run/systemd/timesync/synchronized").touch()
    (self.root / "VERSION").write_text("20.8\n")
    self.build_result(0)
    self.health(0, 0, 0)
    self.still()

    self.git("init", "-q", "-b", "whiskerspilot")
    self.first = self.commit("first")
    self.git("clone", "-q", "--depth=1", f"file://{self.origin}", str(self.install), cwd=self.root)

    (self.data / "params/d").symlink_to(self.data / "params/d_first")
    for name, value in (SECRETS | SETTINGS).items():
      self.param(name).write_bytes(value)
    (self.data / "etc/netplan/90-NM-home.yaml").write_text("the Wi-Fi password")
    (self.data / "log/swaglog.0").touch()
    (self.data / "continue.sh").write_text("the installer's\n")

  def git(self, *command, cwd=None):
    who = ["-c", "user.name=t", "-c", "user.email=t", "-c", "commit.gpgsign=false", "-c", "protocol.file.allow=always"]
    return subprocess.check_output(["git", *who, *command], cwd=cwd or self.origin, text=True).strip()

  def commit(self, text, agnos="20.8"):
    (self.origin / "launch_openpilot.sh").write_text(f"echo {text}\n")
    (self.origin / "launch_env.sh").write_text(f'export AGNOS_VERSION="{agnos}"\n')
    self.git("add", ".")
    self.git("commit", "-q", "-m", text)
    return self.git("rev-parse", "HEAD")

  def param(self, name):
    return self.data / "params/d" / name

  def build_result(self, code):
    (self.root / "build_result").write_text(str(code))

  def health(self, *codes):
    (self.root / "health").write_text("".join(f"{c}\n" for c in codes))

  def still(self, *codes):
    (self.root / "still").write_text("".join(f"{c}\n" for c in codes))

  def agent(self, *args):
    env = {**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "WHISKERS_ROOT": str(self.root), "WHISKERS_URL": f"file://{self.origin}",
           "WHISKERS_CLOCK_TIMEOUT": "2", "WHISKERS_NETWORK_TIMEOUT": "1", "WHISKERS_CAR_POLL": "0.1",
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"}
    return subprocess.run([str(device.AGENT), *args], env=env, cwd=self.root, capture_output=True, text=True)

  def job(self, *args, ok=True):
    self.dev.mkdir(exist_ok=True)
    (self.root / "calls").write_text("")
    begin = self.agent("begin", *args)
    assert begin.returncode == 0, begin.stderr
    assert f"job {' '.join(args)}" in self.calls().replace(f"{self.dev / 'agent'} ", "job ")
    p = self.agent(*args)
    assert (p.returncode == 0) == ok, self.log()

  def deploy(self, ref="whiskerspilot", fresh=0, reset=0, keep_settings=1, erase_media=0, reboot=0, ok=True):
    self.job("deploy", ref, *(str(v) for v in (fresh, reset, keep_settings, erase_media, reboot)), ok=ok)

  def start(self):
    """What happens when WhiskersPilot is started: continue.sh calls boot, and that starts the watch."""
    (self.root / "calls").write_text("")
    p = self.agent("boot")
    assert p.returncode == 0, self.log()
    return "whiskers-dev-watch" in self.calls()

  def watch(self):
    return self.agent("watch").returncode

  def calls(self):
    return (self.root / "calls").read_text()

  def log(self):
    return (self.dev / "current.log").read_text()

  def state(self):
    return (self.dev / "state").read_text().strip()

  def runs(self, path=None):
    return self.git("rev-parse", "HEAD", cwd=path or self.install)

  def settings(self):
    return {name: self.param(name).read_bytes() for name in SECRETS | SETTINGS if self.param(name).exists()}


class TestDeploy(Agent):
  def test_new_version(self):
    second = self.commit("second")
    (self.install / "built.o").write_text("from the last build")
    self.deploy()
    assert (self.runs(), self.runs(self.previous)) == (second, self.first)
    assert self.calls().splitlines()[-3:] == ["build", "systemctl stop comma", "systemctl start comma"], "it runs until the new one is built"
    assert self.state() == "trial"
    assert self.start(), "the trial starts with WhiskersPilot"
    assert self.watch() == 0
    assert self.state() == "ok"
    assert not self.start(), "the trial is over"
    assert self.settings() == SECRETS | SETTINGS
    assert not self.param("DisableUpdates").exists()

  def test_builds_on_what_is_there(self):
    (self.install / ".gitignore").write_text("*.o\n")
    (self.origin / ".gitignore").write_text("*.o\n")
    self.commit("second")
    (self.install / "built.o").write_text("from the last build")
    self.deploy()
    assert (self.install / "built.o").exists()
    self.deploy(fresh=1)
    assert not (self.install / "built.o").exists()

  def test_other_branch(self):
    self.git("checkout", "-q", "-b", "try-this")
    other = self.commit("other")
    self.deploy("try-this")
    assert self.runs() == other
    assert self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=self.install) == "try-this", "the updater follows the branch that is installed"

  def test_older_commit_holds_updates(self):
    self.commit("second")
    self.deploy()
    self.git("config", "uploadpack.allowAnySHA1InWant", "true")
    self.deploy(self.first)
    assert self.runs() == self.first
    assert self.param("DisableUpdates").read_text() == "1", "or the updater would bring the newest one"
    self.deploy()
    assert not self.param("DisableUpdates").exists()

  def test_held_by_the_operator_stays_held(self):
    self.param("DisableUpdates").write_text("1")
    self.deploy()
    assert self.param("DisableUpdates").read_text() == "1"

  def test_does_not_build(self):
    self.commit("broken")
    self.build_result(1)
    self.deploy(ok=False)
    assert self.runs() == self.first
    assert "systemctl" not in self.calls().replace("systemctl reset-failed", ""), "WhiskersPilot was never stopped"
    assert self.state().startswith("failed: it doesn't build")

  def test_waits_for_the_clock(self):
    (self.root / "run/systemd/timesync/synchronized").unlink()
    self.commit("second")
    self.deploy()
    assert "waiting for the right time" in self.log() and "trying anyway" in self.log() and self.state() == "trial"

  def test_no_such_branch(self):
    self.deploy("nothing", ok=False)
    assert self.runs() == self.first and "no branch nothing" in self.state()

  def test_not_while_driving(self):
    self.param("IsOffroad").write_text("0")
    self.commit("second")
    self.deploy(ok=False)
    self.job("rollback", "0", ok=False)
    self.job("restart", ok=False)
    assert self.state() == "failed: the car is on, and not standing still in Park"
    assert "systemctl stop" not in self.calls() and self.runs() == self.first

  def test_idle_in_park(self):
    self.param("IsOffroad").write_text("0")
    second = self.commit("second")
    self.still(0, 0, 0, 0, 0)  # at the start, during the download and the build, before and right before the swap
    self.deploy()
    assert self.runs() == second and self.calls().splitlines()[-2:] == ["systemctl stop comma", "systemctl start comma"]
    self.still(0, 0)
    self.job("rollback", "0")
    assert self.runs() == self.first
    self.still(0)
    self.job("restart")

  def test_taken_out_of_park_before_the_swap(self):
    self.deploy()
    self.start()
    self.watch()
    self.param("IsOffroad").write_text("0")
    second = self.runs()
    self.commit("third")
    self.still(0, 0, 0, 0)  # the last look says no
    self.deploy(ok=False)
    assert "systemctl stop" not in self.calls() and (self.runs(), self.runs(self.previous)) == (second, self.first), "the way back stays"
    self.still(0)
    self.job("rollback", "0", ok=False)
    assert "systemctl stop" not in self.calls() and self.runs() == second

  def test_taken_out_of_park_during_the_build(self):
    self.param("IsOffroad").write_text("0")
    self.commit("second")
    (self.root / "bin/unshare").write_text('#!/usr/bin/env bash\nsleep 60\necho built >> "$WHISKERS_ROOT/calls"\n')
    self.still(0, 0, 1)
    start = time.monotonic()
    self.deploy(ok=False)
    assert time.monotonic() - start < 30 and "built" not in self.calls() and "systemctl stop" not in self.calls()
    assert self.runs() == self.first and "build was stopped" in self.state()

  def test_taken_out_of_park_during_the_download(self):
    self.param("IsOffroad").write_text("0")
    self.commit("second")
    real = shutil.which("git")
    slow = f'#!/usr/bin/env bash\nif [ "$1" = fetch ]; then sleep 60; echo fetched >> "$WHISKERS_ROOT/calls"; fi\nexec {real} "$@"\n'
    (self.root / "bin/git").write_text(slow)
    (self.root / "bin/git").chmod(0o755)
    self.still(0, 1)
    start = time.monotonic()
    self.deploy(ok=False)
    (self.root / "bin/git").unlink()
    assert time.monotonic() - start < 30 and "fetched" not in self.calls() and "build\n" not in self.calls()
    assert self.runs() == self.first and "download was stopped" in self.state()

  def test_turned_off_during_the_build(self):
    self.param("IsOffroad").write_text("0")
    second = self.commit("second")
    self.still(0, 0, 1)  # the messages end, and shortly after the car is off
    (self.root / "bin/unshare").write_text(f'#!/usr/bin/env bash\necho -n 1 > "{self.param("IsOffroad")}"\nsleep 4\necho build >> "$WHISKERS_ROOT/calls"\n')
    self.deploy()
    assert self.runs() == second

  def test_other_operating_system(self):
    """It would start the download from comma's server on the next start."""
    self.commit("second", agnos="21")
    self.deploy(ok=False)
    assert self.runs() == self.first and "needs AGNOS 21" in self.state()

  def test_one_at_a_time(self):
    self.dev.mkdir()
    with subprocess.Popen(["flock", str(self.dev / "lock"), "sleep", "60"]) as other:
      time.sleep(0.3)
      p = self.agent("begin", "deploy")
      subprocess.run(["pkill", "-P", str(other.pid)], check=False)
      other.kill()
    assert p.returncode != 0 and "another job" in p.stdout


class TestTrial(Agent):
  def setUp(self):
    super().setUp()
    self.second = self.commit("second")

  def test_goes_back_if_it_does_not_run(self):
    self.deploy()
    self.start()
    self.param("WhiskersStrongBraking").write_text("changed by the new version")
    self.param("GithubSshKeys").unlink()
    self.health(1, 0)
    self.watch()
    assert self.state().startswith("rolled back: the new version didn't run.") and self.state().endswith("is back and runs")
    assert (self.runs(), self.runs(self.dev / "failed")) == (self.first, self.second)
    assert {**self.settings(), "DisableUpdates": self.param("DisableUpdates").read_bytes()} == {**SECRETS, **SETTINGS, "DisableUpdates": b"1"}
    assert not self.start()

  def test_updates_go_on_after_several_failures(self):
    for _ in range(3):
      self.deploy()
      self.start()
      self.health(1, 0)
      self.watch()
      assert self.param("DisableUpdates").read_text() == "1"
    self.deploy()
    assert not self.param("DisableUpdates").exists()

  def test_goes_back_if_it_keeps_restarting_the_device(self):
    self.deploy(reboot=1)
    assert self.calls().splitlines()[-1] == "reboot"
    assert [self.start() for _ in range(4)] == [True, True, True, False], "nothing on the PC is needed for this"
    assert self.runs() == self.first and self.state() == "rolled back: it kept restarting"
    assert self.settings() == SECRETS | SETTINGS

  def test_power_cut_in_the_swap(self):
    self.deploy()
    self.install.rename(self.dev / "next")  # as between the two moves
    self.start()
    assert self.runs() == self.first and self.state().startswith("rolled back")
    assert self.param("DisableUpdates").read_text() == "1"

  def _wifi_before(self):
    """The device is on Wi-Fi, and the new version brings upstream's networkd, which takes NetworkManager's place until the next boot."""
    (self.root / "route").write_text("default via 192.168.0.1")
    (self.origin / "openpilot/system").mkdir(parents=True)
    (self.origin / "openpilot/system/networkd.py").write_text("")
    self.second = self.commit("networkd")
    self.deploy()
    self.start()
    (self.root / "run/networkd").mkdir()
    (self.root / "run/networkd/lock").touch()

  def test_wifi_that_stays_passes(self):
    self._wifi_before()
    assert self.watch() == 0 and self.state() == "ok" and self.runs() == self.second

  def test_goes_back_if_the_wifi_is_gone(self):
    self._wifi_before()
    (self.root / "route").unlink()
    (self.root / "calls").write_text("")
    self.watch()
    assert self.runs() == self.first and self.state().startswith("rolled back")
    assert self.calls().splitlines()[-1] == "reboot", "NetworkManager only comes back with a reboot"
    assert "systemctl start comma" not in self.calls()
    assert not self.start()

  def test_rollback_across_networkd_restarts_the_device(self):
    self._wifi_before()
    assert self.watch() == 0
    self.job("rollback", "0")
    assert self.runs() == self.first and self.state() == "ok" and self.calls().splitlines()[-1] == "reboot"

  def drive_away(self, *health):
    """The watch of a new version while the car is on. Returns the thread, once the watch has found something and waits"""
    (self.root / "calls").write_text("")
    self.param("IsOffroad").write_bytes(b"0")
    self.health(*health)
    watch = threading.Thread(target=self.watch)
    watch.start()
    self.addCleanup(watch.join, 10)
    self.addCleanup(self.param("IsOffroad").write_bytes, b"1")
    deadline = time.monotonic() + 20
    while "car is off" not in self.state() and time.monotonic() < deadline:
      time.sleep(0.05)
    time.sleep(0.5)
    assert watch.is_alive() and "car is off" in self.state(), self.log()
    assert "systemctl" not in self.calls() and self.runs() == self.second, "never while the car is driving"
    assert (self.dev / "trial").exists()
    return watch

  def test_out_of_wifi_on_the_road(self):
    (self.root / "route").write_text("default via 192.168.1.1")
    self.deploy()
    (self.root / "route").unlink()
    watch = self.drive_away(0, 0)
    self.param("IsOffroad").write_bytes(b"1")
    watch.join(10)
    assert self.state() == "ok" and self.runs() == self.second and "systemctl" not in self.calls()

  def test_a_process_that_dies_on_the_road(self):
    self.deploy()
    watch = self.drive_away(1, 1, 0)
    self.param("IsOffroad").write_bytes(b"1")
    watch.join(10)
    assert "rolled back" in self.state() and self.runs() == self.first

  def test_goes_back_while_idle_in_park(self):
    self.deploy()
    self.param("IsOffroad").write_bytes(b"0")
    self.health(1, 0)
    self.still(0)
    self.watch()
    assert self.runs() == self.first and "rolled back" in self.state()

  def test_nothing_drives_without_the_manager(self):
    self.deploy()
    self.param("IsOffroad").write_bytes(b"0")
    (self.root / "manager").unlink()
    self.health(1, 0)
    self.watch()
    assert self.runs() == self.first

  def test_no_wifi_before_is_not_missed(self):
    self.deploy()
    self.start()
    assert self.watch() == 0 and self.state() == "ok"

  def test_access_comes_back(self):
    self.deploy()
    self.start()
    self.param("GithubSshKeys").write_text("other")
    self.param("SshEnabled").write_text("0")
    self.watch()
    assert self.settings() == SECRETS | SETTINGS

  def test_starts_without_the_tool(self):
    self.deploy()
    text = (self.data / "continue.sh").read_text()
    (self.dev / "agent").unlink(missing_ok=True)
    (self.install / "launch_openpilot.sh").write_text("#!/bin/bash\necho started\n")
    (self.install / "launch_openpilot.sh").chmod(0o755)
    assert text.endswith(f"cd {self.install}\nexec ./launch_openpilot.sh\n")
    assert subprocess.check_output([str(self.data / "continue.sh")], text=True) == "started\n"


class TestRollback(Agent):
  def test_back_and_forth(self):
    second = self.commit("second")
    (self.install / ".overlay_init").touch()
    self.deploy()
    self.param("MapboxToken").write_text("new")
    (self.dev / "back/old").mkdir(parents=True)  # from one that was interrupted
    self.job("rollback", "0")
    assert (self.runs(), self.runs(self.previous)) == (self.first, second)
    assert not (self.install / ".overlay_init").exists(), "or the next start would install what the updater staged before"
    assert self.param("MapboxToken").read_text() == "new", "settings aren't part of it"
    assert self.param("DisableUpdates").read_text() == "1"
    self.job("rollback", "0")
    assert self.runs() == second
    self.job("rollback", "1")
    assert self.settings() == SECRETS | SETTINGS

  def route_lanes(self, default):
    keys = self.origin / "openpilot/common/params_keys.h"
    keys.parent.mkdir(parents=True, exist_ok=True)
    keys.write_text(f'    {{"WhiskersRouteLaneChange", {{PERSISTENT, BOOL, "{default}"}}}},  // lane changes for the route\n')
    return self.commit(f"route lanes {default}")

  def test_no_lane_changes_without_a_nudge_in_an_older_version(self):
    old = self.route_lanes(0)
    self.deploy()
    self.route_lanes(1)
    self.deploy()
    self.param("WhiskersRouteLaneChange").write_text("1")
    self.job("rollback", "0")
    assert self.runs() == old and self.param("WhiskersRouteLaneChange").read_text() == "0"
    assert "nudge" in self.log()

  def test_it_stays_on_where_it_waits_for_the_nudge(self):
    self.route_lanes(1)
    self.deploy()
    self.param("WhiskersRouteLaneChange").write_text("1")
    self.commit("the next one")
    self.deploy()
    self.job("rollback", "0")
    assert self.param("WhiskersRouteLaneChange").read_text() == "1"

  def test_when_a_version_goes_back_by_itself(self):
    self.route_lanes(0)
    self.deploy()
    self.route_lanes(1)
    self.deploy()
    self.param("WhiskersRouteLaneChange").write_text("1")
    (self.dev / "previous_params/WhiskersRouteLaneChange").write_text("1")
    (self.dev / "trial").write_text("99")
    self.start()
    assert "rolled back" in self.state() and self.param("WhiskersRouteLaneChange").read_text() == "0"

  def test_nothing_to_go_back_to(self):
    self.job("rollback", "0", ok=False)
    assert self.state() == "failed: there is no previous version" and self.runs() == self.first


class TestRadarReports(Agent):
  """The radar's object reports are on in the car since 2026-12-30. A version without the setting to ignore them would follow and brake on them."""

  def with_setting(self, text):
    keys = self.origin / "openpilot/common/params_keys.h"
    keys.parent.mkdir(parents=True, exist_ok=True)
    keys.write_text('{"WhiskersIgnoreRadarPoints", {PERSISTENT, BOOL, "0"}},')
    return self.commit(text)

  def test_no_way_back_to_a_version_that_brakes_on_them(self):
    second = self.with_setting("second")
    self.deploy()
    self.param("WhiskersIgnoreRadarPoints").write_text("1")
    self.job("rollback", "0", ok=False)
    assert self.runs() == second and "radar" in self.state() and "systemctl stop" not in self.calls()
    self.param("WhiskersIgnoreRadarPoints").write_text("0")
    self.job("rollback", "0")
    assert self.runs() == self.first

  def test_not_installed_either(self):
    self.param("WhiskersIgnoreRadarPoints").write_text("1")
    self.commit("second")
    self.deploy(ok=False)
    assert self.runs() == self.first and "radar" in self.state() and "build" not in self.calls()
    third = self.with_setting("third")
    self.deploy()
    assert self.runs() == third

  def test_a_reset_keeps_it(self):
    self.param("WhiskersIgnoreRadarPoints").write_text("1")
    self.with_setting("second")
    self.deploy(fresh=1, reset=1, keep_settings=0)
    assert self.param("WhiskersIgnoreRadarPoints").read_text() == "1" and not self.param("MapboxToken").exists()

  def test_the_way_back_for_the_radar_survives_a_reset(self):
    for name in ("radar_settings.json", "radar_settings-2.json"):
      (self.data / name).write_text("what the radar had")
    self.deploy(fresh=1, reset=1, keep_settings=0)
    assert (self.data / "radar_settings.json").read_text() == "what the radar had" and (self.data / "radar_settings-2.json").exists()

  def test_the_settings_from_before_the_radar_was_changed(self):
    self.param("WhiskersIgnoreRadarPoints").write_text("0")
    self.with_setting("second")
    self.deploy()
    third = self.with_setting("third")
    self.deploy()
    self.param("WhiskersIgnoreRadarPoints").write_text("1")
    self.param("MapboxToken").write_text("new")
    self.job("rollback", "1")
    assert self.runs() != third and self.param("MapboxToken").read_text() == "pk.test"
    assert self.param("WhiskersIgnoreRadarPoints").read_text() == "1"


class TestReset(Agent):
  def test_reset(self):
    self.deploy(fresh=1, reset=1, keep_settings=0, reboot=1)
    assert {p.name for p in self.data.iterdir()} == {"openpilot", "params", "etc", "media", "whiskers_dev", "continue.sh", "scons_cache"}
    assert self.settings() == SECRETS | {"HasAcceptedTerms": b"2"}
    assert (self.data / "etc/netplan/90-NM-home.yaml").read_text() == "the Wi-Fi password"
    assert (self.data / "media/0/realdata/drive--0").exists()
    assert self.calls().splitlines()[-1] == "reboot"
    assert self.param("SshEnabled").stat().st_mode & 0o777 == 0o644 or os.umask(0) != 0o022

  def test_new_drives_stay_newer_than_the_kept_ones(self):
    self.param("RouteCount").write_text("42")
    self.deploy(fresh=1, reset=1, keep_settings=0)
    assert self.param("RouteCount").read_text() == "42", "or the deleter would take the new ones first"
    self.deploy(fresh=1, reset=1, keep_settings=0, erase_media=1)
    assert not self.param("RouteCount").exists()

  def test_terms_are_not_accepted_for_you(self):
    self.param("HasAcceptedTerms").unlink()
    self.deploy(fresh=1, reset=1, keep_settings=0)
    assert not self.param("HasAcceptedTerms").exists()

  def test_options(self):
    self.deploy(fresh=1, reset=1, keep_settings=1, erase_media=1)
    assert self.settings() == SECRETS | SETTINGS and not (self.data / "media/0").exists()

  def test_failed_reset_changes_nothing(self):
    self.build_result(1)
    self.deploy(fresh=1, reset=1, keep_settings=0, erase_media=1, ok=False)
    assert self.settings() == SECRETS | SETTINGS and (self.data / "media/0/realdata/drive--0").exists() and (self.data / "log").exists()

  def test_goes_back_with_the_old_settings(self):
    self.deploy(fresh=1, reset=1, keep_settings=0)
    self.start()
    self.health(1, 0)
    self.watch()
    assert self.settings() == SECRETS | SETTINGS

  def test_no_reset_without_a_key(self):
    self.param("GithubSshKeys").unlink()
    self.deploy(fresh=1, reset=1, keep_settings=0, ok=False)
    assert "no SSH key" in self.state() and self.param("MapboxToken").exists()


class TestSetup(Agent):
  """A device that has just been erased: only Wi-Fi and comma's public key are there."""

  def setUp(self):
    super().setUp()
    subprocess.check_call(["rm", "-rf", str(self.install), str(self.data / "params"), str(self.data / "continue.sh")])
    self.dev.mkdir()

  def test_install(self):
    assert self.agent("give_access", "ssh-ed25519 AAAAtest", "adventure-gpt", "2").returncode == 0
    self.param("SshEnabled").write_text("1")  # the operating system did this for the setup
    self.deploy(fresh=1)
    assert self.runs() == self.first and self.param("GithubSshKeys").read_bytes() == SECRETS["GithubSshKeys"]
    assert self.param("HasAcceptedTerms").read_text() == "2"
    assert not self.previous.exists(), "there is nothing to go back to"
    assert self.start() and self.watch() == 0 and self.state() == "ok"

  def test_second_try(self):
    self.agent("give_access", "ssh-ed25519 AAAAtest", "adventure-gpt", "2")
    self.build_result(1)
    self.deploy(fresh=1, ok=False)
    assert not (self.data / "continue.sh").exists(), "or the setup would end without anything installed"
    self.build_result(0)
    self.deploy(fresh=1)
    assert self.runs() == self.first and not self.previous.exists()

  def test_first_version_does_not_run(self):
    self.agent("give_access", "ssh-ed25519 AAAAtest", "adventure-gpt", "")
    assert not self.param("HasAcceptedTerms").exists()
    self.deploy(fresh=1)
    self.start()
    self.health(1)
    self.watch()
    assert self.state().startswith("failed: it doesn't run") and self.runs() == self.first

  def test_not_on_an_installed_device(self):
    (self.data / "continue.sh").touch()
    assert self.agent("give_access", "key", "name", "2").returncode != 0
    assert not (self.data / "params").exists()


class TestHealthCheck(OpenpilotTestCase):
  """The real check, against a pretend manager, with shorter times."""

  def setUp(self):
    super().setUp()
    code = re.search(r"^healthy\(\).*?<<'EOF'\n(.*?)^EOF$", device.AGENT.read_text(), re.M | re.S)
    assert code is not None
    self.code, n = re.subn(r"STEADY, GRACE, DEAD = 30, 90, 20", "STEADY, GRACE, DEAD = 2, 6, 3", code[1])
    assert n == 1
    Params().put("GitCommit", "abc", block=True)

  def _check(self, processes, commit="abc"):
    """processes: called for every message, gives {name: pid, or None for one that has stopped}"""
    pm = messaging.PubMaster(["managerState"])
    end = threading.Event()

    def manager():
      n = 0
      while not end.wait(0.2):
        msg = messaging.new_message("managerState", valid=True)
        msg.managerState.processes = [{"name": name, "pid": pid or 0, "running": pid is not None, "shouldBeRunning": True}
                                      for name, pid in processes(n).items()]
        pm.send("managerState", msg)
        n += 1
    thread = threading.Thread(target=manager)
    thread.start()
    try:
      return subprocess.run([sys.executable, "-", commit], input=self.code, capture_output=True, text=True, timeout=30)
    finally:
      end.set()
      thread.join()

  def test_steady(self):
    p = self._check(lambda n: {"ui": 1, "pandad": 2})
    assert p.returncode == 0 and "2 processes" in p.stdout, p.stderr

  def test_starts_late(self):
    assert self._check(lambda n: {"ui": 1, "pandad": 2 if n > 8 else None}).returncode == 0

  def test_stopped(self):
    start = time.monotonic()
    p = self._check(lambda n: {"ui": 1, "pandad": None})
    assert p.returncode != 0 and "not running: pandad" in p.stderr
    assert time.monotonic() - start < 7, "it doesn't wait for one that won't come back"

  def test_keeps_restarting(self):
    p = self._check(lambda n: {"ui": 1, "pandad": 2 + n // 4})
    assert p.returncode != 0 and "restarted: pandad" in p.stderr

  def test_old_version_still_runs(self):
    p = self._check(lambda n: {"ui": 1}, commit="new")
    assert p.returncode != 0 and "commit abc is running" in p.stderr

  def test_updater_ends_while_updates_are_held(self):
    assert self._check(lambda n: {"ui": 1, "updated": None}).returncode != 0
    Params().put_bool("DisableUpdates", True, block=True)
    assert self._check(lambda n: {"ui": 1, "updated": None}).returncode == 0

  def test_nothing_runs(self):
    with tempfile.TemporaryDirectory() as stubs:  # it waits for a build, and this computer may be building something else
      (Path(stubs) / "pgrep").symlink_to(shutil.which("false") or "/bin/false")
      env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}"}
      p = subprocess.run([sys.executable, "-", "abc"], input=self.code, capture_output=True, text=True, timeout=30, env=env)
    assert p.returncode != 0 and "WhiskersPilot doesn't start" in p.stderr


class TestStill(OpenpilotTestCase):
  """The real look at the car, against pretend messages."""

  def setUp(self):
    super().setUp()
    code = re.search(r"^still\(\).*?<<'EOF'\n(.*?)^EOF$", device.AGENT.read_text(), re.M | re.S)
    assert code is not None
    self.code = code[1]

  def _look(self, car=None, state=None, control=None, hold="0.5", valid=True, stop_after=None):
    """car: called for every message, gives the fields of carState"""
    pm = messaging.PubMaster(["carState", "selfdriveState", "carControl"])
    end = threading.Event()

    def send():
      n = 0
      while not end.wait(0.02):
        if stop_after is None or n < stop_after:
          fields = {"carState": {"gearShifter": "park", "standstill": True, "vEgo": 0.0} | (car(n) if car else {}),
                    "selfdriveState": state or {}, "carControl": control or {}}
          for name, values in fields.items():
            msg = messaging.new_message(name, valid=valid)
            for key, value in values.items():
              setattr(getattr(msg, name), key, value)
            pm.send(name, msg)
        n += 1
    thread = threading.Thread(target=send)
    thread.start()
    try:
      return subprocess.run([sys.executable, "-", hold], input=self.code, capture_output=True, text=True, timeout=30)
    finally:
      end.set()
      thread.join()

  def test_idle_in_park(self):
    p = self._look()
    assert p.returncode == 0, p.stdout + p.stderr

  def test_gear_read_a_moment_later(self):
    p = self._look(lambda n: {"gearShifter": "unknown"} if n < 50 else {})
    assert p.returncode == 0, p.stdout + p.stderr

  def test_not_idle(self):
    for why, args in {"gear is drive": {"car": lambda n: {"gearShifter": "drive"}},
                      "gear is reverse": {"car": lambda n: {"gearShifter": "reverse"}},
                      "gear isn't known": {"car": lambda n: {"gearShifter": "unknown"}},
                      "moving": {"car": lambda n: {"vEgo": 1.0, "standstill": False}},
                      "openpilot is engaged": {"state": {"enabled": True}},
                      "is engaged": {"control": {"latActive": True}},
                      "no messages": {"valid": False}}.items():
      with self.subTest(why):
        p = self._look(**args)
        assert p.returncode == 1 and why in p.stdout, p.stdout + p.stderr

  def test_shifted_while_it_looks(self):
    p = self._look(lambda n: {"gearShifter": "drive"} if n > 50 else {}, hold="5")
    assert p.returncode == 1 and "gear is drive" in p.stdout, p.stdout + p.stderr

  def test_messages_stop(self):
    p = self._look(hold="5", stop_after=50)
    assert p.returncode == 1 and "stopped" in p.stdout, p.stdout + p.stderr

  def test_nothing_runs(self):
    p = subprocess.run([sys.executable, "-", "2"], input=self.code, capture_output=True, text=True, timeout=30)
    assert p.returncode == 1 and "no messages" in p.stdout, p.stdout + p.stderr


class TestPC(unittest.TestCase):
  def setUp(self):
    root = tempfile.TemporaryDirectory()
    self.addCleanup(root.cleanup)
    self.root = Path(root.name)
    self.key = self.root / "key"
    self.key.write_text("private")
    self.key.chmod(0o777)
    self.enterContext(mock.patch.object(device, "CONFIG", self.root))
    self.enterContext(mock.patch.object(device, "ADDRESS", self.root / "3x"))
    self.enterContext(mock.patch.dict(os.environ, {"PATH": f"{self.root}:{os.environ['PATH']}"}))
    os.environ.pop("WHISKERS_3X", None)

  def _ssh(self, body):
    (self.root / "ssh").write_text(f"#!/usr/bin/env bash\n{body}\n")
    (self.root / "ssh").chmod(0o755)

  def test_key_is_private(self):
    d = device.Device("host", self.key)
    assert d.key != self.key and d.key.stat().st_mode & 0o777 == 0o600 and d.key.read_text() == "private"

  def test_follow_survives_lost_connections(self):
    self._ssh(f"""n=$(cat {self.root}/n 2>/dev/null || echo 0)
echo $((n + 1)) > {self.root}/n
case $n in
  0) printf "working\\n==> buil" ;;
  1|2) exit 255 ;;
  3) printf "trial\\nding\\n    50%%\\n" ;;
  *) printf "ok\\n==> it runs\\n" ;;
esac""")
    with mock.patch.object(device.time, "sleep"), mock.patch("builtins.print") as out:
      assert device.follow(device.Device("host", self.key), False)
    assert [c.args[0][9:] for c in out.call_args_list] == ["building", "    50%", "it runs", "ok"]

  def test_follow_reports_failure(self):
    for result in ("failed: no", "rolled back: it kept restarting"):
      self._ssh(f'printf "{result}\\n==> why\\n"')
      with mock.patch("builtins.print") as out:
        assert not device.follow(device.Device("host", self.key), False)
      assert "==> why" in str(out.call_args_list) and result in str(out.call_args_list)

  def test_does_not_eat_the_callers_input(self):
    """In a script that a shell reads from its input, ssh would take the lines after it."""
    self._ssh('cat > /dev/null; printf "ok\\n"')
    for command in ("restart", "run uptime", "status", "logs"):
      line = f"HOME={self.root} {sys.executable} {device.__file__} --host h --key {self.key} {command}"
      p = subprocess.run(["bash"], input=f"{line}\necho next\n", capture_output=True, text=True, timeout=30)
      assert p.stdout.endswith("next\n") and "ok" in p.stdout, (command, p.stdout, p.stderr)

  def test_address(self):
    args = mock.Mock(host=None, key=str(self.key), port=22)
    with self.assertRaises(SystemExit):
      device.connect(args)
    self._ssh("[[ $* == *192.168.0.7* ]] || exit 255; echo comma-abc")
    args.host = "192.168.0.7"
    assert device.connect(args).host == "192.168.0.7"
    args.host = None
    assert device.connect(args).host == "192.168.0.7", "remembered"
    (self.root / "3x").write_text("192.168.0.3 comma-abc\n")
    with mock.patch.object(device, "find_again", return_value="192.168.0.7") as find, mock.patch("builtins.print"):
      assert device.connect(args).host == "192.168.0.7"
    assert find.call_args.args == ("comma-abc",)

  def test_settings_after_a_rollback(self):
    command, done = self.root / "after_rollback", self.root / "done"
    with mock.patch.object(device, "AFTER_ROLLBACK", command), mock.patch("builtins.print") as said:
      assert device.after_rollback() and "Check them" in said.call_args.args[0]
      command.write_text(f"echo set > {done}\n")
      assert device.after_rollback() and done.read_text() == "set\n"
      command.write_text("false")
      assert not device.after_rollback() and "WEREN'T" in said.call_args.args[0]

  def test_runs_anywhere(self):
    """The PC's side needs only Python, not WhiskersPilot's own packages."""
    p = subprocess.run([sys.executable, "-S", "-I", device.__file__, "--help"], capture_output=True, text=True, timeout=30)
    assert p.returncode == 0 and "rollback" in p.stdout, p.stderr


class TestDevelopmentOnly(unittest.TestCase):
  def test_nothing_in_the_install_uses_it(self):
    search = ["git", "grep", "--untracked", "-lE", "device_agent|whiskers_dev|tools[./]whiskers[./]device|whiskers import device"]
    files = set(subprocess.check_output(search, cwd=BASEDIR, text=True).splitlines())
    own = {"openpilot/tools/whiskers/device.py", "openpilot/tools/whiskers/device_agent.sh", "openpilot/whiskers/tests/test_device_tool.py",
           "openpilot/whiskers/tests/test_branding.py",  # only reads what the tool says
           # these run on the computer too
           "openpilot/tools/whiskers/dashcam_sync.py", "openpilot/tools/whiskers/memory_report.py", "openpilot/tools/whiskers/power_cut_check.py",
           # a person's approved install, started at a terminal
           "openpilot/tools/whiskers/pipeline/dream/approve.py"}
    assert own <= files, "the search works"
    assert not (rest := {f for f in files - own if not f.endswith(".md")}), rest

  def test_no_credentials(self):
    text = device.AGENT.read_text() + Path(device.__file__).read_text().replace("--host 10.0.0.5", "")
    assert not re.findall(r"PRIVATE KEY|ssh-(?:rsa|ed25519) AAAA|\bpk\.\w|\b\d+\.\d+\.\d+\.\d+\b", text)


if __name__ == "__main__":
  unittest.main()
