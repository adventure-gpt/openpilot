"""Out of Park nothing but driving stays on the device, and a parked car is never locked. docs/whiskerspilot/DRIVE-GUARD.md"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.basedir import BASEDIR
from openpilot.whiskers import drive_guard
from openpilot.whiskers.gear_file import GearFile

HERE = Path(BASEDIR) / "openpilot/whiskers"
Gear = car.CarState.GearShifter
PARK, DRIVE = ("park", False), ("drive", True)


class Steps:
  def __init__(self):
    self.decision, self.now = drive_guard.Decision(), 100.0
    self.enabled, self.car_off, self.gear, self.manager = True, False, None, True

  def run(self, seconds: float = 0.0) -> bool:
    end = self.now + seconds
    while True:
      closed = self.decision.step(self.now, self.enabled, self.car_off, self.gear, lambda: self.manager)
      if self.now >= end:
        return closed
      self.now += drive_guard.TICK


class TestDecision(unittest.TestCase):
  def setUp(self):
    self.car = Steps()

  def test_parked_with_the_car_off(self):
    self.car.car_off = True
    assert not self.car.run() and not self.car.run(3600)

  def test_a_drive(self):
    self.car.car_off = True
    self.car.run()
    self.car.car_off, self.car.gear = False, PARK
    assert not self.car.run(60), "the engine runs, idle in Park: everything as usual"
    for gear in (("reverse", True), DRIVE, ("neutral", False), ("drive", False), ("park", True)):
      self.car.gear = PARK
      self.car.run(10)
      self.car.gear = gear
      assert self.car.run(), f"{gear}: closed at once"
    self.car.gear = PARK
    assert self.car.run(drive_guard.PARK_SETTLE - 1), "not yet"
    assert not self.car.run(1.5)

  def test_turned_off_while_closed(self):
    self.car.gear = DRIVE
    self.car.run()
    self.car.gear, self.car.car_off = None, True
    assert self.car.run(drive_guard.OFF_SETTLE - 1)
    assert not self.car.run(1.5)

  def test_a_restart_of_whiskerspilot_in_the_middle_of_a_drive(self):
    self.car.gear = DRIVE
    self.car.run()
    self.car.gear, self.car.manager = None, False
    assert self.car.run(10)
    self.car.car_off, self.car.manager = True, True  # manager says "off" when it starts
    assert self.car.run(8)
    self.car.car_off = False
    assert self.car.run(60)

  def test_the_gear_is_lost(self):
    self.car.gear = DRIVE
    self.car.run()
    self.car.gear = None
    assert self.car.run(3600), "in doubt it stays closed"

  def test_in_doubt_with_the_car_on(self):
    assert not self.car.run(drive_guard.BLIND_CLOSE - 1), "the gear takes a moment after the engine starts"
    assert self.car.run(1.5)
    self.car.car_off = True
    assert not self.car.run(drive_guard.OFF_SETTLE), "turning the car off always opens"

  def test_without_whiskerspilot_running(self):
    """Nothing of it is driving, and who has to mend it must get in."""
    self.car.gear = DRIVE
    self.car.run()
    self.car.gear, self.car.manager = None, False
    assert self.car.run(drive_guard.BLIND_OPEN - 1)
    assert not self.car.run(1.5)

  def test_switched_off(self):
    self.car.gear = DRIVE
    self.car.run()
    self.car.enabled = False
    assert not self.car.run()


class Fake(drive_guard.Device):
  """The 3X as files in a folder, with systemctl answered here."""

  def __init__(self, root: Path):
    super().__init__(str(root))
    self.commands, self.killed, self.ssh_runs = [], [], True
    for folder in ("data/params/d", "data/openpilot/openpilot/whiskers", "dev/shm", "proc", "run"):
      (root / folder).mkdir(parents=True)
    (root / "data/openpilot/openpilot/whiskers/drive_guard.py").touch()
    for name, value in (("IsOffroad", "1"), ("SshEnabled", "1"), ("AdbEnabled", "1")):
      self.put(name, value)

  def put(self, name, value):
    (self.root / "data/params/d" / name).write_text(value)

  def process(self, pid: int, comm: str, cgroup: str, cmdline: bytes = b""):
    proc = self.root / f"proc/{pid}"
    proc.mkdir(parents=True)
    (proc / "comm").write_text(comm + "\n")
    (proc / "cmdline").write_bytes(cmdline or comm.encode())
    procs = self.root / "sys/fs/cgroup" / cgroup / "cgroup.procs"
    procs.parent.mkdir(parents=True, exist_ok=True)
    with open(procs, "a") as f:
      f.write(f"{pid}\n")

  def says(self, gear: str, moving: bool, at: float):
    self.gear_file.write_text(json.dumps({"t": at, "gear": gear, "moving": moving}))

  def command(self, *args):
    self.commands.append(" ".join(args))
    if "is-active" in args:
      return 0 if self.ssh_runs else 3
    if "stop" in args:
      self.ssh_runs = False
    if args[-1].endswith("restore.sh"):
      self.ssh_runs = True
      self.flag.unlink(missing_ok=True)
    return 0

  def kill(self, pid):
    self.killed.append(pid)
    (self.root / f"proc/{pid}/comm").write_text("zombie")
    for procs in (self.root / "sys/fs/cgroup").rglob("cgroup.procs"):
      procs.write_text("".join(f"{p}\n" for p in procs.read_text().split() if int(p) != pid))


class TestDevice(unittest.TestCase):
  def setUp(self):
    root = tempfile.TemporaryDirectory()
    self.addCleanup(root.cleanup)
    self.device = Fake(Path(root.name))
    self.guard = drive_guard.Guard(self.device)
    # what is on it: a login with a copy and a script that was detached from it, sshd itself, and what drives
    self.device.process(100, "sshd", "user.slice/user-1000.slice/session-5.scope")
    self.device.process(101, "cat", "user.slice/user-1000.slice/session-5.scope")
    self.device.process(102, "python3", "user.slice/user-1000.slice/session-2.scope")  # nohup from a login that has ended
    self.device.process(103, "sshd", "system.slice/ssh.service")
    self.device.process(200, "manager.py", "system.slice/comma.service", b"python3\0./manager.py")
    self.device.process(201, "modeld", "app.slice/comma.service")
    self.device.process(202, "tailscaled", "system.slice/whiskers-tailscaled.service")

  def set_off(self, now=10.0):
    self.device.put("IsOffroad", "0")
    self.device.says("drive", True, now)
    self.guard.step(now)

  def test_cuts_what_came_in_and_nothing_that_drives(self):
    self.guard.step(0.0)
    assert not self.device.killed and not self.device.flag.exists()
    self.set_off()
    assert sorted(self.device.killed) == [100, 101, 102, 103]
    assert "systemctl stop ssh.socket ssh.service adbd.service" in self.device.commands and self.device.flag.exists()
    events = json.loads(self.device.events_file.read_text())
    assert [e["state"] for e in events] == ["driving"]

  def test_what_comes_back_goes_again(self):
    self.set_off()
    self.device.killed.clear()
    self.device.process(104, "bash", "user.slice/user-1000.slice/session-9.scope")
    self.device.says("drive", True, 10 + drive_guard.RECHECK)
    self.guard.step(10 + drive_guard.RECHECK)
    assert self.device.killed == [104]

  def test_back_in_park(self):
    self.set_off()
    for now in (20.0, 20 + drive_guard.PARK_SETTLE):
      self.device.says("park", False, now)
      self.guard.step(now)
    assert not self.device.flag.exists() and self.device.ssh_runs
    assert [e["state"] for e in json.loads(self.device.events_file.read_text())] == ["driving", "parked"]

  def test_ssh_that_stopped_is_started_while_parked(self):
    self.guard.step(0.0)
    self.device.ssh_runs = False
    self.guard.step(drive_guard.RECHECK)
    assert self.device.ssh_runs

  def test_stays_off_if_the_owner_had_it_off(self):
    self.guard.step(0.0)
    self.device.put("SshEnabled", "0")
    self.device.ssh_runs, before = False, len(self.device.commands)
    self.guard.step(drive_guard.RECHECK)
    assert not any("restore.sh" in c for c in self.device.commands[before:])

  def test_an_old_or_broken_gear_file_says_nothing(self):
    self.device.says("drive", True, 100.0)
    assert self.device.gear(101.0) == ("drive", True)
    assert self.device.gear(100.0 + drive_guard.FRESH + 0.1) is None
    assert self.device.gear(50.0) is None, "from before a restart of the device"
    self.device.says("unknown", False, 100.0)
    assert self.device.gear(100.0) is None
    self.device.gear_file.write_text("{")
    assert self.device.gear(100.0) is None

  def test_a_version_without_it_is_not_held(self):
    """After a rollback nothing writes the gear."""
    self.set_off()
    (self.device.root / "data/openpilot/openpilot/whiskers/drive_guard.py").unlink()
    self.guard.step(11.0)
    assert not self.device.flag.exists()

  def test_manager(self):
    assert self.device.manager_runs()
    (self.device.root / "proc/200/cmdline").write_bytes(b"sleep")
    assert not self.device.manager_runs()


class TestStart(unittest.TestCase):
  """drive_guard.sh and the restore.sh that it writes, with stand-ins for the operating system."""

  def setUp(self):
    root = tempfile.TemporaryDirectory()
    self.addCleanup(root.cleanup)
    self.root = Path(root.name)
    for folder in ("bin", "data/params/d"):
      (self.root / folder).mkdir(parents=True)
    stand_ins = {"sudo": 'exec "$@"', "timeout": 'shift; exec "$@"', "systemd-run": 'echo "systemd-run $*" >> "$WHISKERS_ROOT/calls"',
                 "systemctl": 'echo "systemctl $*" >> "$WHISKERS_ROOT/calls"; [ "$1" != is-active ] || [ -e "$WHISKERS_ROOT/active" ]'}
    for name, body in stand_ins.items():
      (self.root / "bin" / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
      (self.root / "bin" / name).chmod(0o755)
    (self.root / "calls").touch()
    self.run_dir = self.root / "run/whiskers-guard"

  def sh(self, script: Path):
    env = {**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "WHISKERS_ROOT": str(self.root)}
    subprocess.run(["bash", str(script)], env=env, check=True, capture_output=True, timeout=30)

  def calls(self) -> str:
    return (self.root / "calls").read_text()

  def test_start(self):
    self.sh(HERE / "drive_guard.sh")
    assert (self.run_dir / "drive_guard.py").read_text() == (HERE / "drive_guard.py").read_text()
    for name in ("ssh", "adbd"):
      conf = self.root / f"run/systemd/system/{name}.service.d/whiskers-guard.conf"
      assert "ConditionPathExists=!/run/whiskers-guard/closed" in conf.read_text()
    started = self.calls().splitlines()[-1]
    for part in ("--unit=whiskers-drive-guard", "Restart=always", "WatchdogSec=30", f"ExecStopPost=/bin/bash {self.run_dir}/restore.sh"):
      assert part in started, part

  def test_already_running(self):
    self.sh(HERE / "drive_guard.sh")
    (self.root / "active").touch()
    (self.root / "calls").write_text("")
    self.sh(HERE / "drive_guard.sh")
    assert "systemd-run" not in self.calls() and "stop" not in self.calls()

  def test_restore(self):
    self.sh(HERE / "drive_guard.sh")
    for ssh, adb in (("1", "1"), ("1", "0"), ("0", "0")):
      (self.root / "data/params/d/SshEnabled").write_text(ssh)
      (self.root / "data/params/d/AdbEnabled").write_text(adb)
      (self.run_dir / "closed").touch()
      (self.root / "calls").write_text("")
      self.sh(self.run_dir / "restore.sh")
      assert not (self.run_dir / "closed").exists()
      assert ("start ssh.service" in self.calls()) == (ssh == "1")
      assert ("start adbd.service" in self.calls()) == (adb == "1")

  def test_launched_with_whiskerspilot(self):
    assert 'openpilot/whiskers/drive_guard.sh" < /dev/null &> /dev/null &' in (Path(BASEDIR) / "launch_chffrplus.sh").read_text()


class TestGearFile(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.now = 5.0
    self.path = Path(folder.name) / "gear"
    self.file = GearFile(str(self.path), lambda: self.now)

  def state(self, gear, speed=0.0, standstill=True, valid=True):
    msg = messaging.new_message("carState", valid=valid)
    msg.carState.gearShifter, msg.carState.vEgo, msg.carState.standstill, msg.carState.canValid = gear, speed, standstill, True
    return msg.as_reader()

  def said(self):
    return json.loads(self.path.read_text())

  def test_what_it_says(self):
    self.file.update([])
    assert not self.path.exists()
    self.file.update([self.state(Gear.park)])
    assert self.said() == {"t": 5.0, "gear": "park", "moving": False}
    self.now = 5.1
    self.file.update([self.state(Gear.park), self.state(Gear.reverse, 1.0, False)])
    assert self.said() == {"t": 5.1, "gear": "reverse", "moving": True}, "the newest, and at once"
    self.now = 5.2
    self.file.update([self.state(Gear.reverse, 1.0, False)])
    assert self.said()["t"] == 5.1
    self.now = 6.0
    self.file.update([self.state(Gear.reverse, 1.0, False)])
    assert self.said()["t"] == 6.0
    self.file.update([self.state(Gear.park, valid=False)])
    assert self.said()["gear"] == "unknown"


if __name__ == "__main__":
  unittest.main()
