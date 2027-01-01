#!/usr/bin/env python3
"""Copies drives to the operator's own WhiskersCloud while the car is parked (WhiskersPilot). docs/whiskerspilot/CLOUD.md

It sends to one address, the operator's, which has to be a Tailscale one: never to comma, and nothing at all while the setting is off. Only over
Wi-Fi unless cellular was allowed. It stops as soon as the car is started, goes on later where it stopped, and never deletes or changes anything
that was recorded. What the server has is noted next to the drives, in <drive>.cloud. stock openpilot's own upload marks are left alone:
recordings.py uses them to keep the drives off comma's servers.

One thing goes also while driving: when the car was set off and parked (DriveNotes, docs/whiskerspilot/DRIVE-GUARD.md).

A drive that is kept on one side becomes kept on the other. Only choosing it counts: nothing is ever un-kept from afar.

The newest drive goes first: what it was (record, report), its short log and small video. With "full", and with "auto" at home, the full logs and
videos follow, when every drive's small files are there. Those of recordings in which the car never moved go last.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from openpilot.cereal import log, messaging
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.common.time_helpers import min_date
from openpilot.common.utils import atomic_write
from openpilot.system.loggerd.config import get_available_bytes
from openpilot.whiskers import cloud_settings, drive_records, features

NetworkType = log.DeviceState.NetworkType

SMALL = ("qlog.zst", "qcamera.ts")
FULL = ("rlog.zst", "fcamera.hevc", "ecamera.hevc", "dcamera.hevc")
REPORTS = ("report.json", "report.html")

PIECE = 1024 * 1024  # per request: what a broken connection can cost
BLOCK = 64 * 1024  # between two of these it is checked that uploading is still allowed
TIMEOUT = 30
STALE_MESSAGE = 5.0  # deviceState comes twice a second
STOOD = 50  # meters: a recording with fewer was made standing still
STILL_WRITTEN = 120  # seconds since the last change: a lock older than that is left over from a power cut
RETRY = (60, 3600)  # seconds after something failed, doubling from the first to the second
AGAIN = 300  # seconds between looks for new drives
FULL_WAIT = 3600  # before asking again about a drive that the server has no room for
FULL_WAITS = "the full videos wait for your home Wi-Fi"
TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


class Stopped(Exception):
  """Uploading stopped being allowed. Its message is the reason."""


class Failed(Exception):
  """The server can't be reached, or won't have it. Its message goes into the status."""


class Conditions:
  """Whether uploading is allowed right now, and if not, why."""

  def __init__(self, params: Params, clock: Callable[[], float] = time.monotonic):
    self.params, self.clock = params, clock
    self._device = None
    self._heard = 0.0
    self.poll: Callable[[], object] = lambda: None  # fetches what is new

  def device_state(self, device) -> None:
    self._device, self._heard = device, self.clock()

  def why_not(self) -> str:
    """Empty: allowed."""
    params = self.params
    if not features.on(params, "WhiskersCloud"):
      return "off"
    if not (params.get("WhiskersCloudUrl") and params.get("WhiskersCloudToken")):
      return "no address or token yet"
    self.poll()
    if not params.get_bool("IsOffroad"):
      return "the car is on"
    if self._device is None or self.clock() - self._heard > STALE_MESSAGE:
      return "waiting for the device's state"
    if self._device.started:
      return "the car is on"
    network = self._device.networkType
    if network == NetworkType.none:
      return "no network"
    if not features.on(params, "WhiskersCloudCellular") and (network not in (NetworkType.wifi, NetworkType.ethernet) or self._device.networkMetered):
      return "waiting for Wi-Fi"
    return ""

  def full_quality(self) -> bool:
    """Full on an unmetered local network, small on cellular, phone hotspots and other metered links; explicit choices win."""
    choice = features.value(self.params, "WhiskersCloudVideo")
    if choice in ("small", "full"):
      return choice == "full"
    if self._device is None:
      return False
    return self._device.networkType in (NetworkType.wifi, NetworkType.ethernet) and not self._device.networkMetered

  def check(self) -> None:
    if why := self.why_not():
      raise Stopped(why)

  def check_full(self) -> None:
    """For a full log or video: with Auto, the network can also have become one that only the small files are for."""
    self.check()
    if not self.full_quality():
      raise Stopped(FULL_WAITS)


def on_tailnet(host: str) -> bool:
  try:
    address = ipaddress.ip_address(host)
  except ValueError:
    return False
  return address.is_loopback or any(address.version == net.version and address in net for net in TAILNET)


class Client:
  """Requests to the server, over the proxy that Tailscale offers if it runs without a network interface."""

  def __init__(self, url: str, token: str, proxy: str | None = None):
    parts = urlsplit(url if "//" in url else "http://" + url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
      raise Failed("the address isn't one of a server")
    self.https = parts.scheme == "https"
    self.host, self.port = parts.hostname, parts.port or (443 if self.https else 8321)
    self.token = token
    self.proxy = urlsplit(proxy if "//" in proxy else "http://" + proxy) if proxy else None
    self._connection: http.client.HTTPConnection | None = None
    # nowhere but to the operator's own network, whatever was typed in: never comma, and never in the clear over the internet
    if not self._over_tailscale():
      raise Failed("the address isn't a Tailscale address")

  def _over_tailscale(self) -> bool:
    if self.proxy is not None:  # the proxy looks the name up
      return on_tailnet(self.host) or self.host.endswith(".ts.net") or ("." not in self.host and ":" not in self.host)
    try:
      found = {info[4][0] for info in socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)}
    except OSError as e:
      raise Failed("the server's name isn't known. Is Tailscale running?") from e
    return bool(found) and all(on_tailnet(address) for address in found)

  def _connect(self) -> http.client.HTTPConnection:
    kind = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
    if self.proxy is None:
      return kind(self.host, self.port, timeout=TIMEOUT)
    connection = kind(self.proxy.hostname, self.proxy.port or 1055, timeout=TIMEOUT)
    if self.https:
      connection.set_tunnel(self.host, self.port)
    return connection

  def request(self, method: str, path: str, body: bytes = b"", headers: dict | None = None, check: Callable[[], None] | None = None) -> tuple[int, dict]:
    if self.proxy is not None and not self.https:
      host = f"[{self.host}]" if ":" in self.host else self.host
      path = f"http://{host}:{self.port}{path}"
    try:
      if self._connection is None:
        self._connection = self._connect()
      connection = self._connection
      connection.putrequest(method, path)
      for name, value in {"Authorization": f"Bearer {self.token}", "Content-Length": str(len(body)), **(headers or {})}.items():
        connection.putheader(name, value)
      connection.endheaders()
      view = memoryview(body)
      for start in range(0, len(view), BLOCK):
        if check:
          check()
        connection.send(view[start:start + BLOCK])
      response = connection.getresponse()
      data = response.read()
    except Stopped:
      self.close()  # in the middle of a request
      raise
    except (OSError, http.client.HTTPException) as e:
      self.close()
      raise Failed("can't reach the server") from e
    if response.status in (401, 403):
      raise Failed("the server refused the token")
    try:
      answer = json.loads(data or b"{}")
    except ValueError as e:
      raise Failed("that isn't a WhiskersCloud server") from e
    if not isinstance(answer, dict):
      raise Failed("that isn't a WhiskersCloud server")
    return response.status, answer

  def close(self) -> None:
    if self._connection is not None:
      self._connection.close()
      self._connection = None


@dataclass(frozen=True)
class Item:
  drive: str
  rel: str  # as on the server: record.json, or <minute>/<file>
  path: Path
  size: int
  when: float | None  # when the drive began
  keep: bool
  full: bool = False  # one of the large ones


def drive_began(drive: str, parts: dict[int, Path]) -> float | None:
  """A file is last written when its minute ends. Only the last minute can be shorter, so the one before says it best."""
  started = drive_records.read(drive).get("started")
  if isinstance(started, str):
    try:
      return datetime.fromisoformat(started).timestamp()
    except ValueError:
      pass
  minute = sorted(parts)[-2:][0]
  try:
    changed = max(file.stat().st_mtime for file in parts[minute].iterdir() if file.name in (*SMALL, *FULL))
  except (OSError, ValueError):
    return None
  return changed - 60 * (minute + 1) if changed > min_date().timestamp() else None


def stood_still(drive: str) -> bool:
  """Nobody misses the full videos of it. On 2026-12-31 eight of these were sent over a bad Wi-Fi before the 80 minutes of a real drive."""
  summary = drive_records.read(drive).get("summary")
  meters = summary.get("meters") if isinstance(summary, dict) else None
  return isinstance(meters, int | float) and meters < STOOD  # when it isn't known, it counts as a drive


def finished(folder: Path) -> bool:
  now = time.time()  # noqa: TID251
  try:
    return not any(now - lock.stat().st_mtime < STILL_WRITTEN for lock in folder.glob("*.lock"))
  except OSError:
    return False


def drives() -> dict[str, dict[int, Path]]:
  """What is recorded, newest first: the folder of each minute of each drive."""
  found: dict[str, dict[int, Path]] = {}
  try:
    with os.scandir(Paths.log_root()) as entries:
      for entry in entries:
        if (part := drive_records.split(entry.name)) and drive_records.DRIVE_NAME.fullmatch(part[0]) and entry.is_dir():
          found.setdefault(part[0], {})[part[1]] = Path(entry.path)
  except OSError:
    return {}
  return {drive: dict(sorted(found[drive].items())) for drive in sorted(found, reverse=True)}


def report_file(drive: str, parts: dict[int, Path], name: str) -> Path | None:
  records = drive_records.folder()
  for path in (records / f"{drive}.{name}", records / drive / name, *(folder / name for folder in parts.values())):
    if path.is_file():
      return path
  return None


def size_of(path: Path) -> int:
  try:
    return path.stat().st_size
  except OSError:
    return 0


def sha256_of(path: Path, check: Callable[[], None] | None = None) -> str:
  digest = hashlib.sha256()
  with open(path, "rb") as f:
    while block := f.read(BLOCK * 4):
      if check:
        check()
      digest.update(block)
  return digest.hexdigest()


def plan(full: bool, index: dict) -> list[Item]:
  """What the server doesn't have yet, in the order to send it."""
  there, gone, stripped = index.get("drives", {}), index.get("gone", {}), set(index.get("stripped", []))
  kept = drive_records.kept()
  small: list[Item] = []
  large: list[Item] = []
  for drive, parts in drives().items():
    if drive in gone:  # deleted or pruned on the server: it isn't sent again
      continue
    have = there.get(drive, {})
    when, keep = drive_began(drive, parts), drive in kept

    def add(into: list[Item], rel: str, path: Path, compare: bool = False, drive=drive, have=have, when=when, keep=keep):
      size = size_of(path)
      if not size:
        return
      stored = have.get(rel)
      if stored and stored[0] == size and (not compare or stored[1] == sha256_of(path)):
        return
      into.append(Item(drive, rel, path, size, when, keep, into is large))

    record = drive_records.folder() / f"{drive}.json"
    add(small, "record.json", record, compare=True)
    for name in REPORTS:
      if path := report_file(drive, parts, name):
        add(small, name, path, compare=True)
    for minute, folder in parts.items():
      if not finished(folder):
        continue
      for name in SMALL:
        add(small, f"{minute}/{name}", folder / name)
      for name in FULL if full and drive not in stripped else ():  # stripped: the server needed their room
        add(large, f"{minute}/{name}", folder / name)
  stood = {drive for drive in {item.drive for item in large} if stood_still(drive)}
  return small + sorted(large, key=lambda item: item.drive in stood)


def keep_as_there(index: dict) -> None:
  """Drives that were newly kept in the cloud are kept here as well, if they are still here. One that is un-kept here afterwards stays so."""
  there = index.get("keep")
  if not isinstance(there, list):  # an older server
    return
  path = drive_records.folder() / "cloud-keeps.json"
  try:
    before = json.loads(path.read_text())
    assert isinstance(before, list)
  except (OSError, ValueError, AssertionError):
    before = []
  if sorted(there) == sorted(before):
    return
  here = drives()
  for drive in set(there) - set(before) - drive_records.kept():
    if drive in here:
      drive_records.keep(drive)
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(str(path), overwrite=True) as f:
      json.dump(sorted(there), f)
  except OSError:
    cloudlog.exception("cloud: couldn't note what is kept there")


def note_archive(index: dict) -> None:
  """How the archive on the operator's computer is doing, as the server last heard. For the Health page."""
  said = index.get("archive")
  if not isinstance(said, dict):  # an older server
    return
  path = drive_records.folder() / "archive.json"
  try:
    if json.loads(path.read_text()) == said:
      return
  except (OSError, ValueError):
    pass
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(str(path), overwrite=True) as f:
      json.dump(said, f)
  except OSError:
    cloudlog.exception("cloud: couldn't note how the archive is")


def note_uploaded(drive: str, rel: str, size: int) -> None:
  """Next to the drive's record. Its own file, so that nothing has to be shared with anything else that writes there."""
  path = drive_records.folder() / f"{drive}.cloud"
  try:
    noted = json.loads(path.read_text())
    assert isinstance(noted, dict)
  except (OSError, ValueError, AssertionError):
    noted = {}
  noted[rel] = size
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(str(path), overwrite=True) as f:
      json.dump(noted, f)
  except OSError:
    cloudlog.exception("cloud: couldn't note what was uploaded")


class Uploader:
  def __init__(self, params: Params, conditions: Conditions, clock: Callable[[], float] = time.monotonic):
    self.params, self.conditions, self.clock = params, conditions, clock
    self.status: dict = {}
    self.waiting = 0
    self.last_upload: float | None = None
    self._no_room: dict[str, float] = {}  # drive -> when to ask again
    self._settings_sent = ""

  def say(self, state: str, detail: str = "") -> None:
    status = {"state": state, "detail": detail, "waiting": self.waiting, "lastUpload": self.last_upload}
    if status != self.status:
      self.status = status
      self.params.put("WhiskersCloudStatus", status, block=True)  # seldom, and nothing waits on this process

  def send(self, client: Client, item: Item) -> bool:
    """Whether the server has it now. Goes on where an earlier try stopped."""
    check = self.conditions.check_full if item.full else self.conditions.check
    sha = sha256_of(item.path, check)
    query = f"?size={item.size}&sha256={sha}" + (f"&time={item.when:.0f}" if item.when else "") + ("&keep=1" if item.keep else "")
    url = f"/api/device/upload/{quote(item.drive)}/{quote(item.rel)}{query}"
    status, answer = client.request("GET", url)
    mismatches = 0
    with open(item.path, "rb") as f:
      while status in (200, 409) and not answer.get("done"):
        offset = answer.get("offset")
        if not isinstance(offset, int) or not 0 <= offset < item.size:
          raise Failed("the server's answer makes no sense")
        check()
        f.seek(offset)
        piece = f.read(min(PIECE, item.size - offset))
        if not piece:  # the file has become shorter: next time
          return False
        status, answer = client.request("PUT", url, piece, {"X-Offset": str(offset)}, check)
        if status == 422:  # the hash didn't match: once more from the start
          mismatches += 1
          if mismatches > 1:
            return False
          status, answer = 200, {"offset": 0}
        elif status == 200 and not answer.get("done") and answer.get("offset", 0) <= offset:
          raise Failed("the server doesn't take it")
    if answer.get("done"):
      note_uploaded(item.drive, item.rel, item.size)
      return True
    if status == 507:
      self._no_room[item.drive] = self.clock() + FULL_WAIT
      return False
    if status in (404, 410, 413):  # deleted there, or more than the server takes
      return False
    raise Failed(f"the server said {status}")

  def send_settings(self, client: Client) -> None:
    if not features.on(self.params, "WhiskersSettingsBackup"):
      return
    body = json.dumps(cloud_settings.backup(self.params), sort_keys=True).encode()
    digest = hashlib.sha256(client.host.encode() + body).hexdigest()
    if digest != self._settings_sent and client.request("POST", "/api/device/settings", body)[0] == 200:
      self._settings_sent = digest

  def run_once(self) -> None:
    """One look at what is there to send, and sending it. Raises Stopped or Failed."""
    params = self.params
    self.conditions.check()
    client = Client(params.get("WhiskersCloudUrl"), params.get("WhiskersCloudToken"), params.get("WhiskersCloudProxy"))
    try:
      status, index = client.request("GET", "/api/device/index")
      if status != 200:
        raise Failed(f"the server said {status}")
      keep_as_there(index)
      note_archive(index)
      now = self.clock()
      self._no_room = {drive: until for drive, until in self._no_room.items() if until > now}
      full = self.conditions.full_quality()
      items = plan(full, index)
      self.waiting = len(items)
      self.report_device(client)
      self.send_settings(client)
      for item in items:
        self.conditions.check()
        if item.drive in self._no_room:
          continue
        self.say("uploading", f"{self.waiting} files to go" if self.waiting != 1 else "one file to go")
        try:
          sent = self.send(client, item)
        except OSError:  # the recording made room for a new one
          continue
        if sent:
          self.waiting -= 1
          self.last_upload = time.time()  # noqa: TID251
      self.report_device(client)
      if self._no_room:
        self.say("waiting", "the server is full of newer and kept drives")
      else:
        later = not full and features.value(params, "WhiskersCloudVideo") == "auto" and any(item.full for item in plan(True, index))
        self.say("done", FULL_WAITS if later else "everything is there")
    finally:
      client.close()

  def report_device(self, client: Client) -> None:
    about = {"free": get_available_bytes(default=0), "waiting": self.waiting, "version": self.params.get("Version") or "",
             "branch": self.params.get("GitBranch") or "", "kept": sorted(drive_records.kept())}
    client.request("POST", "/api/device/status", json.dumps(about).encode())


class DriveNotes:
  """Tells the server when the car was set off and parked, as drive_guard.py noted it. Also while driving: it is a few hundred bytes, and only
  the newest ones. Without a network they wait."""

  def __init__(self, params: Params, path: Path | None = None, clock: Callable[[], float] = time.monotonic):
    self.params, self.clock = params, clock
    self.path = path or Path("/data/whiskers_guard/events.json")
    self.sent = b""
    self.next, self.retry = 0.0, RETRY[0]

  def step(self) -> None:
    if self.clock() < self.next or not features.on(self.params, "WhiskersCloud"):
      return
    url, token = self.params.get("WhiskersCloudUrl"), self.params.get("WhiskersCloudToken")
    try:
      events = self.path.read_bytes()
    except OSError:
      return
    if events == self.sent or not (url and token):
      return
    try:
      client = Client(url, token, self.params.get("WhiskersCloudProxy"))
      try:
        status, _ = client.request("POST", "/api/device/drive", events)
      finally:
        client.close()
      if status != 200:  # a server from before this
        raise Failed(f"the server said {status}")
      self.sent, self.retry = events, RETRY[0]
    except Failed:
      self.next, self.retry = self.clock() + self.retry, min(2 * self.retry, RETRY[1])


class Cloud:
  """When to try again."""

  def __init__(self, uploader: Uploader, clock: Callable[[], float] = time.monotonic):
    self.uploader, self.clock = uploader, clock
    self.next = 0.0
    self.retry = RETRY[0]
    self._blocked = ""
    self._full = False

  def step(self) -> None:
    uploader = self.uploader
    why = uploader.conditions.why_not()
    if why:
      self._blocked = why
      uploader.say("off" if why == "off" else "waiting", why)
      return
    full, self._full = self._full, uploader.conditions.full_quality()
    if self._blocked or (self._full and not full):  # parked again, or back on Wi-Fi: try at once
      self._blocked, self.next, self.retry = "", 0.0, RETRY[0]
    if self.clock() < self.next:
      return
    try:
      uploader.run_once()
      self.next, self.retry = self.clock() + AGAIN, RETRY[0]
    except Stopped as e:
      self._blocked = str(e)
      uploader.say("waiting", str(e))
    except Failed as e:
      uploader.say("error", str(e))
      self.next, self.retry = self.clock() + self.retry, min(2 * self.retry, RETRY[1])
    except Exception:
      cloudlog.exception("cloud: upload failed")
      uploader.say("error", "something went wrong, see the log")
      self.next = self.clock() + RETRY[1]


def lowest_priority() -> None:
  try:
    os.nice(19)
    os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))
  except (AttributeError, OSError):
    pass


def main():
  lowest_priority()
  params = Params()
  device = messaging.sub_sock("deviceState", conflate=True)
  conditions = Conditions(params)

  def poll():
    if (msg := messaging.recv_sock(device)) is not None:
      conditions.device_state(msg.deviceState)
  conditions.poll = poll

  cloud = Cloud(Uploader(params, conditions))
  notes = DriveNotes(params)
  while True:
    notes.step()
    cloud.step()
    time.sleep(1)


if __name__ == "__main__":
  main()
