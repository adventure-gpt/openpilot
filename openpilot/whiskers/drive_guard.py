#!/usr/bin/env python3
"""Out of Park, nothing but driving may be on the device (WhiskersPilot). docs/whiskerspilot/DRIVE-GUARD.md

Runs as root in a service of its own, started by drive_guard.sh. While the car is driven it stops SSH and ADB, ends every login session with
everything it started, and keeps both from coming back. In Park, or with the car off, it puts them back as the settings say.

Standard library only, and no messaging: a topic has room for a limited number of readers, and one more that stays could disturb driving.
researchd, which reads carState anyway, writes the gear into a small file.

It must never keep the owner out of a parked car, so: drive_guard.sh has systemd run restore.sh whenever this ends, crashes or stops answering,
everything it changes is under /run and gone after a restart, a car that is off always opens, and nothing here is needed to drive.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import time
from pathlib import Path

ROOT = os.environ.get("WHISKERS_ROOT", "")  # only the tests set it

TICK = 0.5           # s between looks
FRESH = 3.0          # s after which the gear in the file is too old to say anything
PARK_SETTLE = 3.0    # s in Park and standing before it opens
OFF_SETTLE = 15.0    # s with the car off. Longer: manager says "off" for a moment when it starts, also in the middle of a drive
BLIND_CLOSE = 90.0   # s with the car on and no gear, while WhiskersPilot runs: after that, in doubt, closed
BLIND_OPEN = 30.0    # s with the car on and no gear, while WhiskersPilot doesn't run: nothing is driving it, so open
RECHECK = 10.0       # s between looks whether it is still as it should be
EVENTS_KEPT = 20


class Decision:
  """Whether to be closed, from what can be seen. No side effects."""

  def __init__(self):
    self.closed = False
    self.why = "just started"
    self._condition = ""
    self._since = 0.0

  def _held(self, condition: str, now: float) -> float:
    if condition != self._condition:
      self._condition, self._since = condition, now
    return now - self._since

  def step(self, now: float, enabled: bool, car_off: bool, gear: tuple[str, bool] | None, manager_runs) -> bool:
    """gear: (gearShifter, moving) if known and fresh. manager_runs: asked only when it matters."""
    if not enabled:
      return self._to(False, "switched off", "disabled", now)
    if gear is not None and (gear[0] != "park" or gear[1]):  # at once
      return self._to(True, "moving" if gear[0] == "park" else f"gear {gear[0]}", "driving", now)
    if car_off:
      if self._held("off", now) >= OFF_SETTLE or not self.closed:
        self.closed, self.why = False, "car off"
    elif gear is not None:
      if self._held("park", now) >= PARK_SETTLE or not self.closed:
        self.closed, self.why = False, "in Park"
    elif manager_runs():
      if self._held("blind", now) >= BLIND_CLOSE:
        self.closed, self.why = True, "the gear isn't known"
    elif self._held("down", now) >= BLIND_OPEN:
      self.closed, self.why = False, "WhiskersPilot isn't running"
    return self.closed

  def _to(self, closed: bool, why: str, condition: str, now: float) -> bool:
    self._held(condition, now)
    self.closed, self.why = closed, why
    return closed


class Device:
  """What it reads and does on the 3X."""

  def __init__(self, root: str = ROOT, run_dir: str | None = None):
    self.root = Path(root or "/")
    self.run_dir = Path(run_dir) if run_dir else self.root / "run/whiskers-guard"
    self.flag = self.run_dir / "closed"
    self.gear_file = self.root / "dev/shm/whiskers_gear"
    self.events_file = self.root / "data/whiskers_guard/events.json"

  def param(self, name: str) -> str | None:
    try:
      return (self.root / "data/params/d" / name).read_text(errors="replace")
    except OSError:
      return None

  def enabled(self) -> bool:
    # a version without this file (a rollback) has no gear file either, and must not be locked
    return self.param("WhiskersDriveGuard") != "0" and (self.root / "data/openpilot/openpilot/whiskers/drive_guard.py").is_file()

  def car_off(self) -> bool:
    return self.param("IsOffroad") == "1"

  def gear(self, now: float) -> tuple[str, bool] | None:
    try:
      said = json.loads(self.gear_file.read_text())
      if not 0 <= now - float(said["t"]) < FRESH or said["gear"] == "unknown":
        return None
      return str(said["gear"]), bool(said["moving"])
    except (OSError, ValueError, KeyError, TypeError):
      return None

  def manager_runs(self) -> bool:
    for entry in (self.root / "proc").glob("[0-9]*/cmdline"):
      try:
        if b"manager.py" in entry.read_bytes():
          return True
      except OSError:
        pass
    return False

  def command(self, *args: str) -> int:
    try:
      return subprocess.run(args, capture_output=True, timeout=15).returncode
    except (OSError, subprocess.SubprocessError):
      return -1

  def sessions(self) -> set[int]:
    """Every process that came in from outside: login sessions with all they started, also with nohup or setsid, and any sshd."""
    found: set[int] = set()
    cgroups = self.root / "sys/fs/cgroup"
    for top in (cgroups / "user.slice", cgroups / "system.slice/ssh.service", cgroups / "system.slice/adbd.service"):
      for procs in [top / "cgroup.procs", *top.rglob("cgroup.procs")]:
        try:
          found.update(int(pid) for pid in procs.read_text().split())
        except (OSError, ValueError):
          pass
    for comm in (self.root / "proc").glob("[0-9]*/comm"):
      try:
        if comm.read_text().strip() == "sshd":
          found.add(int(comm.parent.name))
      except (OSError, ValueError):
        pass
    found -= {1, os.getpid()}
    return found

  def kill(self, pid: int) -> None:
    try:
      os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
      pass

  def close(self) -> None:
    self.run_dir.mkdir(parents=True, exist_ok=True)
    self.flag.touch()  # first: from here on the service doesn't start, whatever asks for it
    self.command("systemctl", "stop", "ssh.socket", "ssh.service", "adbd.service")
    for _ in range(3):  # what forked while we were at it
      if not (pids := self.sessions()):
        break
      for pid in pids:
        self.kill(pid)
      time.sleep(0.05)

  def still_closed(self) -> None:
    if not self.flag.exists() or self.command("systemctl", "is-active", "--quiet", "ssh.service") == 0 or self.sessions():
      self.close()

  def open(self) -> None:
    self.command("/bin/bash", str(self.run_dir / "restore.sh"))

  def still_open(self) -> None:
    """Whatever went wrong before: SSH that is switched on is running while the car is parked."""
    if self.flag.exists() or (self.param("SshEnabled") == "1" and self.command("systemctl", "is-active", "--quiet", "ssh.service") != 0):
      self.open()

  def note(self, state: str, why: str) -> None:
    """For the cloud process, which passes it on when there is a network."""
    try:
      events = json.loads(self.events_file.read_text())
      assert isinstance(events, list)
    except (OSError, ValueError, AssertionError):
      events = []
    if events and events[-1].get("state") == state:
      return
    events = [*events, {"state": state, "why": why, "at": round(time.time(), 1)}][-EVENTS_KEPT:]  # noqa: TID251 - the calendar's time
    try:
      self.events_file.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
      new = self.events_file.with_name("events.new")
      new.write_text(json.dumps(events))
      new.chmod(0o644)
      os.replace(new, self.events_file)
    except OSError:
      print("couldn't note the change", flush=True)


class Guard:
  def __init__(self, device: Device):
    self.device, self.decision = device, Decision()
    self.closed = False
    self.checked = 0.0

  def step(self, now: float) -> None:
    device = self.device
    closed = self.decision.step(now, device.enabled(), device.car_off(), device.gear(now), device.manager_runs)
    if closed != self.closed:
      self.closed, self.checked = closed, now
      print(f"{'closed' if closed else 'open'}: {self.decision.why}", flush=True)
      if closed:
        device.close()
      else:
        device.open()
      device.note("driving" if closed else "parked", self.decision.why)
    elif now - self.checked >= RECHECK:
      self.checked = now
      if closed:
        device.still_closed()
      else:
        device.still_open()


def tell_systemd(text: str) -> None:
  if address := os.environ.get("NOTIFY_SOCKET"):
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
      s.sendto(text.encode(), "\0" + address[1:] if address.startswith("@") else address)


def main() -> None:
  guard = Guard(Device())
  guard.device.open()  # nothing is known yet, and a run before this one may have left it closed
  tell_systemd("READY=1")
  while True:
    guard.step(time.monotonic())
    tell_systemd("WATCHDOG=1")
    time.sleep(TICK)


if __name__ == "__main__":
  main()
