"""What WhiskersCloud keeps on its server, and the rules for it: names, limits, resuming, room.

Only the standard library, and Python 3.8: this is what the server box has.

  drives/<drive>/meta.json        when it was driven, whether it is kept, size and hash of every file, length of every video
  drives/<drive>/files/...        record.json, report.*, and <minute>/<file> as loggerd wrote them
  partial/<key>.part, .json       uploads that aren't complete
  cache/<drive>/                  MP4 copies and thumbnails, made when first looked at, deleted first when room is needed
  settings/<milliseconds>.json    the newest backups of the device's settings
  device.json                     what the device last said about itself
  gone.json                       drives that were deleted or pruned here, so that they aren't sent again
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

GB = 1_000_000_000
MB = 1_000_000

DRIVE = re.compile(r"[A-Za-z0-9_-]{1,40}--[A-Za-z0-9_-]{1,40}")
MINUTE = re.compile(r"(0|[1-9]\d{0,3})")
SHA256 = re.compile(r"[0-9a-f]{64}")
# the largest of each that is accepted. A minute of full resolution is about 75 MB
SEGMENT_FILES = {"qlog.zst": 100 * MB, "qlog.bz2": 100 * MB, "qlog": 200 * MB, "rlog.zst": 300 * MB, "rlog.bz2": 300 * MB, "rlog": 600 * MB,
                 "qcamera.ts": 50 * MB, "fcamera.hevc": 300 * MB, "ecamera.hevc": 300 * MB, "dcamera.hevc": 300 * MB}
LARGE = ("rlog.zst", "rlog.bz2", "rlog", "fcamera.hevc", "ecamera.hevc", "dcamera.hevc")  # the first to go when room is needed
DRIVE_FILES = {"record.json": 2 * MB, "report.json": 5 * MB, "report.html": 10 * MB}
SETTINGS_LIMIT = 2 * MB
SETTINGS_KEPT = 20
STALE_PARTIAL = 3 * 86400
CACHE_LIMIT = 1 * GB

PACKET, PTS_CLOCK, PTS_WRAP, FPS = 188, 90000, 1 << 33, 20
EDGE = 340 * PACKET


class Refused(Exception):
  """A request that isn't carried out. status is the HTTP answer, extra goes along with it."""

  def __init__(self, status: int, message: str, **extra):
    super().__init__(message)
    self.status, self.extra = status, extra


def now() -> float:
  return time.time()  # noqa: TID251


def check_drive(name: str) -> str:
  if not DRIVE.fullmatch(name):
    raise Refused(400, "not a drive")
  return name


def file_limit(rel: str) -> int:
  """rel is a drive's file as a path below it. Anything not listed here can't be stored."""
  parts = rel.split("/")
  if len(parts) == 1 and parts[0] in DRIVE_FILES:
    return DRIVE_FILES[parts[0]]
  if len(parts) == 2 and MINUTE.fullmatch(parts[0]) and parts[1] in SEGMENT_FILES:
    return SEGMENT_FILES[parts[1]]
  raise Refused(400, "not a file of a drive")


def picture_times(data: bytes):
  """When the pictures that start in this piece of a transport stream are due (as in openpilot/whiskers/drives.py)."""
  for i in range(0, len(data) - PACKET + 1, PACKET):
    if data[i] != 0x47 or not data[i + 1] & 0x40:
      continue
    start = i + 4 + (1 + data[i + 4] if data[i + 3] & 0x20 else 0)
    head = data[start:min(start + 14, i + PACKET)]
    if len(head) == 14 and head[:3] == b"\0\0\1" and head[3] & 0xF0 == 0xE0 and head[7] & 0x80:
      yield (head[9] >> 1 & 7) << 30 | head[10] << 22 | (head[11] >> 1) << 15 | head[12] << 7 | head[13] >> 1


def video_duration(path: Path) -> float:
  with open(path, "rb") as f:
    size = os.fstat(f.fileno()).st_size
    first = next(picture_times(f.read(EDGE)), None)
    f.seek(max(0, size // PACKET * PACKET - EDGE))
    last = max(picture_times(f.read(EDGE)), key=lambda t: (t - (first or 0)) % PTS_WRAP, default=None)
  if first is None or last is None:
    return 0.0
  return min(120.0, (last - first) % PTS_WRAP / PTS_CLOCK + 1 / FPS)


def sha256_of(path: Path) -> str:
  digest = hashlib.sha256()
  with open(path, "rb") as f:
    for block in iter(lambda: f.read(1 << 20), b""):
      digest.update(block)
  return digest.hexdigest()


def read_json(path: Path, default):
  try:
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, type(default)) else default
  except (OSError, ValueError):
    return default


def write_json(path: Path, value) -> None:
  """In one step: the file is the old one or the new one, also after a crash."""
  path.parent.mkdir(parents=True, exist_ok=True)
  new = path.with_name(f".{path.name}.{threading.get_ident()}.new")
  with open(new, "w", encoding="utf-8") as f:
    json.dump(value, f)
    f.flush()
    os.fsync(f.fileno())
  os.replace(new, path)


def tree_size(path: Path) -> int:
  total = 0
  for folder, _, files in os.walk(path):
    for name in files:
      try:
        total += os.stat(os.path.join(folder, name)).st_size
      except OSError:
        pass
  return total


class Store:
  def __init__(self, root: Path, quota: int = 25 * GB, floor: int = 10 * GB, free_space=None):
    self.root, self.quota, self.floor = Path(root), quota, floor
    self.free_space = free_space or (lambda: shutil.disk_usage(self.root).free)
    self.drives, self.partial, self.cache, self.settings = (self.root / name for name in ("drives", "partial", "cache", "settings"))
    for folder in (self.drives, self.partial, self.cache, self.settings):
      folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    self.lock = threading.RLock()  # for everything that changes meta.json, gone.json or the room there is
    self._uploading: set[str] = set()

  # *** drives ***

  def meta(self, drive: str) -> dict:
    return read_json(self.drives / check_drive(drive) / "meta.json", {})

  def _save_meta(self, drive: str, meta: dict) -> None:
    write_json(self.drives / drive / "meta.json", meta)

  def names(self) -> list[str]:
    return sorted(p.name for p in self.drives.iterdir() if p.is_dir() and DRIVE.fullmatch(p.name))

  def when(self, drive: str, meta: dict) -> float:
    """For the order of drives: when it was driven, or else when it arrived."""
    return meta.get("time") or meta.get("added") or 0.0

  def path(self, drive: str, rel: str) -> Path:
    check_drive(drive)
    file_limit(rel)
    return self.drives / drive / "files" / rel

  def file(self, drive: str, rel: str) -> Path:
    path = self.path(drive, rel)
    if not path.is_file():
      raise Refused(404, "not here")
    return path

  def index(self) -> dict:
    """What is here, so that the device only sends what isn't."""
    with self.lock:
      drives = {d: {rel: [f["size"], f["sha256"]] for rel, f in self.meta(d).get("files", {}).items()} for d in self.names()}
      stripped = [d for d in drives if self.meta(d).get("stripped")]
      return {"drives": drives, "gone": read_json(self.root / "gone.json", {}), "stripped": stripped}

  def set_keep(self, drive: str, keep: bool) -> None:
    with self.lock:
      meta = self.meta(drive)
      if not meta:
        raise Refused(404, "no such drive")
      meta["keep"] = bool(keep)
      self._save_meta(drive, meta)

  def remove(self, drive: str, why: str) -> None:
    with self.lock:
      check_drive(drive)
      for part, info in self._partials():
        if info["drive"] == drive:
          self._drop_partial(part)
      shutil.rmtree(self.cache / drive, ignore_errors=True)
      shutil.rmtree(self.drives / drive, ignore_errors=True)
      gone = read_json(self.root / "gone.json", {})
      gone[drive] = why
      write_json(self.root / "gone.json", dict(list(gone.items())[-5000:]))

  # *** room ***

  def _partials(self):
    for info_path in list(self.partial.glob("*.json")):
      info = read_json(info_path, {})
      if "drive" in info:
        yield info_path.with_suffix(".part"), info

  def _drop_partial(self, part: Path) -> None:
    for path in (part, part.with_suffix(".json")):
      try:
        path.unlink()
      except OSError:
        pass

  def used(self) -> int:
    """With what the uploads under way will still need."""
    reserved = sum(info["size"] for _, info in self._partials())
    return tree_size(self.drives) + tree_size(self.cache) + tree_size(self.settings) + reserved

  def clean(self) -> None:
    with self.lock:
      for part, info in self._partials():
        try:
          changed = part.stat().st_mtime
        except OSError:
          changed = info.get("started", 0)
        if now() - changed > STALE_PARTIAL and part.name not in self._uploading:
          self._drop_partial(part)
      self.trim_cache()

  def trim_cache(self) -> None:
    if tree_size(self.cache) > CACHE_LIMIT or self.free_space() < self.floor:
      self._drop_cache(CACHE_LIMIT // 2 if self.free_space() >= self.floor else 0)

  def _drop_cache(self, keep_bytes: int = 0) -> None:
    files = sorted((p for p in self.cache.rglob("*") if p.is_file()), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in files)
    for path in files:
      if total <= keep_bytes:
        break
      total -= path.stat().st_size
      path.unlink()

  def make_room(self, size: int, drive: str, when: float) -> None:
    """Room for size more bytes of this drive: within the quota, and leaving the floor of free space.

    Older drives that aren't kept make room, oldest first: first all their full logs and videos, then whole drives. Never newer ones: the device
    sends the newest first, and would otherwise push out one drive with an older one. Nothing is deleted if that wouldn't be enough either, as
    when something else has filled the disk.
    """
    # free space already lacks what partials hold, but not yet what they are still to receive
    pending = sum(max(0, info["size"] - (part.stat().st_size if part.exists() else 0)) for part, info in self._partials())
    over = max(self.used() + size - self.quota, self.floor + pending + size - self.free_space())
    if over <= 0:
      return
    old = []
    for name in self.names():
      meta = self.meta(name)
      if name != drive and not meta.get("keep") and self.when(name, meta) < when:
        old.append((self.when(name, meta), name))
    old.sort()
    freed = tree_size(self.cache)
    strip: dict[str, dict] = {}  # drive -> its large files and their sizes
    for _, name in old:
      large = {rel: f["size"] for rel, f in self.meta(name).get("files", {}).items() if rel.rsplit("/", 1)[-1] in LARGE}
      if freed < over and large:
        strip[name] = large
        freed += sum(large.values())
    plan = []
    for _, name in old:
      if freed >= over:
        break
      plan.append(name)
      freed += tree_size(self.drives / name) - sum(strip.get(name, {}).values())
    if freed < over:
      raise Refused(507, "no room: only newer and kept drives are left, or something else fills the disk")
    self._drop_cache()
    for name, rels in strip.items():
      meta = self.meta(name)
      for rel in rels:
        (self.drives / name / "files" / rel).unlink(missing_ok=True)
        del meta["files"][rel]
      meta["stripped"] = True  # so that the device doesn't send them again
      self._save_meta(name, meta)
    for name in plan:
      self.remove(name, "pruned")

  # *** uploading ***

  def _upload(self, drive: str, rel: str, size: int, sha: str):
    check_drive(drive)
    limit = file_limit(rel)
    if not SHA256.fullmatch(sha):
      raise Refused(400, "no sha256")
    if not 0 < size <= limit:
      raise Refused(413, f"this file may have 1 to {limit} bytes")
    key = hashlib.sha256(f"{drive}/{rel}/{size}/{sha}".encode()).hexdigest()
    return self.partial / f"{key}.part"

  def offset(self, drive: str, rel: str, size: int, sha: str) -> dict:
    part = self._upload(drive, rel, size, sha)
    with self.lock:
      if why := read_json(self.root / "gone.json", {}).get(drive):
        raise Refused(410, f"this drive was {why} here")
      have = self.meta(drive).get("files", {}).get(rel)
      if have and have["size"] == size and have["sha256"] == sha:
        return {"done": True, "offset": size}
      return {"done": False, "offset": part.stat().st_size if part.exists() else 0}

  def receive(self, drive: str, rel: str, size: int, sha: str, offset: int, length: int, read, when: float | None = None, keep: bool = False) -> dict:
    """Appends length bytes, which read(n) gives, at offset. What arrives stays if the connection breaks, and the next try goes on from there."""
    part = self._upload(drive, rel, size, sha)
    if offset < 0 or length <= 0 or offset + length > size:
      raise Refused(400, "that isn't a piece of this file")
    with self.lock:
      if self.offset(drive, rel, size, sha)["done"]:
        raise Refused(409, "already here", done=True, offset=size)
      if part.name in self._uploading:
        raise Refused(503, "this file is being received already")
      have = part.stat().st_size if part.exists() else 0
      if offset != have:
        raise Refused(409, "that is not where it stopped", offset=have)
      if not part.with_suffix(".json").exists():
        for other, info in self._partials():  # the file has changed since: what was received of the old one is of no use
          if info["drive"] == drive and info["rel"] == rel:
            self._drop_partial(other)
        self.make_room(size, drive, when or now())
        write_json(part.with_suffix(".json"), {"drive": drive, "rel": rel, "size": size, "sha256": sha, "started": now()})
      self._uploading.add(part.name)
    try:
      with open(part, "ab") as f:
        left = length
        while left:
          block = read(min(left, 1 << 16))
          if not block:
            break
          f.write(block)
          left -= len(block)
        f.flush()
        os.fsync(f.fileno())
      if not part.exists():
        raise Refused(410, "this drive was deleted here")
      received = part.stat().st_size
      if left or received < size:
        return {"done": False, "offset": received}
      if sha256_of(part) != sha:
        self._drop_partial(part)
        raise Refused(422, "the hash doesn't match: send it again")
      return self._finish(drive, rel, size, sha, part, when, keep)
    finally:
      with self.lock:
        self._uploading.discard(part.name)

  def _finish(self, drive: str, rel: str, size: int, sha: str, part: Path, when: float | None, keep: bool) -> dict:
    target = self.path(drive, rel)
    duration = video_duration(part) if rel.endswith("/qcamera.ts") else None
    with self.lock:
      meta = self.meta(drive) or {"added": now(), "keep": False, "files": {}, "durations": {}}
      target.parent.mkdir(parents=True, exist_ok=True)
      os.replace(part, target)
      self._drop_partial(part)
      meta["files"][rel] = {"size": size, "sha256": sha}
      meta["keep"] = meta["keep"] or keep
      if when:
        meta["time"] = when
      if duration is not None:
        minute = rel.split("/", maxsplit=1)[0]
        meta["durations"][minute] = duration
        for cached in (f"{minute}.mp4", "thumb.jpg"):
          try:
            (self.cache / drive / cached).unlink()
          except OSError:
            pass
      self._save_meta(drive, meta)
    return {"done": True, "offset": size}

  # *** the device ***

  def seen(self, status: dict | None = None) -> None:
    with self.lock:
      device = read_json(self.root / "device.json", {})
      if status is None and now() - device.get("seen", 0) < 60:
        return
      device.update(status or {})
      device["seen"] = now()
      write_json(self.root / "device.json", device)

  def device(self) -> dict:
    return read_json(self.root / "device.json", {})

  def add_settings(self, data: bytes) -> str:
    """Keeps the newest versions. The same settings again don't count as a new one."""
    if len(data) > SETTINGS_LIMIT:
      raise Refused(413, "too large for settings")
    try:
      value = json.loads(data)
      settings = value["settings"]
      assert isinstance(settings, dict)
    except (ValueError, KeyError, TypeError, AssertionError) as e:
      raise Refused(400, "not a settings backup") from e
    with self.lock:
      versions = self.settings_versions()
      if versions and read_json(self.settings / f"{versions[0]}.json", {}).get("settings") == settings:
        return versions[0]
      name = str(max(int(now() * 1000), int(versions[0]) + 1 if versions else 0))
      write_json(self.settings / f"{name}.json", value)
      for old in self.settings_versions()[SETTINGS_KEPT:]:
        (self.settings / f"{old}.json").unlink()
      return name

  def settings_versions(self) -> list[str]:
    """Newest first."""
    return sorted((p.stem for p in self.settings.glob("*.json") if p.stem.isdigit()), key=int, reverse=True)

  def get_settings(self, name: str) -> dict:
    if name not in self.settings_versions():
      raise Refused(404, "no such backup")
    return read_json(self.settings / f"{name}.json", {})
