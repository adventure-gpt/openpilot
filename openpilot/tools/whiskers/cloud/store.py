"""What WhiskersCloud keeps on its server, and the rules for it: names, limits, resuming, room.

Only the standard library, and Python 3.8: this is what the server box has.

  drives/<drive>/meta.json        when it was driven, whether it is kept, size and hash of every file, length of every video
  drives/<drive>/files/...        record.json, report.*, and <minute>/<file> as loggerd wrote them
  partial/<key>.part, .json       uploads that aren't complete
  drives/<drive>/view/<minute>/   the compressed copies of the full-size videos, made by encode.py
  trash/<drive>/                  what was deleted in the viewer, for a week, or until its room is needed
  cache/<drive>/                  indexes, pictures and stories, made when first looked at, deleted first when room is needed
  cache/<drive>/cut/              pieces of video in other formats (cut.py), which go before the rest of the cache
  formats.json, shares.json       the video formats (formats.py), and the links to parts of drives (shares.py)
  shares/<link>/                  the finished videos of those links, until the link ends
  settings/<milliseconds>.json    the newest backups of the device's settings
  device.json                     what the device last said about itself
  pc.json, encoder.json           what keep_sync.py on the PC and encode.py last said
  desktop.json                    where the archive on the PC is, and its token (desktop.py)
  archive-known.json, -names.json what was in that archive the last time, and what its drives are called here
  gone.json                       drives that were deleted or pruned here, so that they aren't sent again
  events.jsonl                    what happened here: arrived, cleaned up, deleted, saved on the PC
  backups/state-<day>.tar.gz      the account, the formats, the links and what is known about the drives, without the servers' tokens and without videos

Room is made in a fixed order (steps below). A full-size file never pushes out a drive, only small ones do, and only when nothing else is left. A kept
drive only ever gives up full-size videos that the PC has said it has, with their hashes.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tarfile
import threading
import time
from pathlib import Path
from typing import BinaryIO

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
TRASH_LIFE = 7 * 86400
RESERVE = 3 * GB  # of the quota, at most an eighth: full-size files leave it to the small ones, so that every new drive gets in
MORE = 50  # videos make room for a fiftieth of the quota at a time, or each file that arrives would clean up a little
LOGS_SHARE = 4  # full logs beyond a quarter of the quota go before any copy that can be watched: they would crowd out all of those in a few weeks
AT_ONCE = 5  # a fifth of the quota is for originals that wait for their copies, also when it costs the copies of the oldest drives
ORIGINALS = {"fcamera.hevc": "road", "ecamera.hevc": "wide", "dcamera.hevc": "cabin"}
FIRST = ("dcamera.hevc", "ecamera.hevc", "fcamera.hevc")  # of a drive's originals, the road camera's go last
LOGS = ("rlog.zst", "rlog.bz2", "rlog")
ENCODER_LOST = 3600  # seconds without a word from encode.py, and nothing waits for it anymore
EVENTS_KEPT = 1000
BACKUPS_KEPT = 14
BACKED_UP = ("account.json", "gone.json", "device.json", "events.jsonl", "archive-names.json", "formats.json", "shares.json")
BACKUP_PATH = re.compile("|".join([*map(re.escape, BACKED_UP), r"settings/\d{1,20}\.json", r"drives/(?P<drive>[A-Za-z0-9_-]+)/(meta|files/record)\.json"]))
BACKUP_LIMIT = 50 * MB  # of one file in it
CHECK_EVERY = 7 * 86400  # all hashes
CHECK_PACE = 40 * MB  # a second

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
    self.drives, self.partial, self.cache, self.settings, self.trash = (self.root / name for name in ("drives", "partial", "cache", "settings", "trash"))
    self.shares = self.root / "shares"
    self.slack = floor // 2  # beyond the quota and into the floor, for small files alone: before a drive is given up for them, or they are refused
    for folder in (self.drives, self.partial, self.cache, self.settings, self.trash, self.shares):
      folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    self.lock = threading.RLock()  # for everything that changes meta.json, gone.json or the room there is
    self._uploading: set = set()
    self.received = 0  # bytes since the start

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
    """What is here, so that the device only sends what isn't. keep: what to hold on to there as well. A full-size file that gave way here counts as here:
    it isn't sent again, but the rest of its drive still is. stripped, for whole drives, is only there because the device looks for it."""
    with self.lock:
      metas = {d: self.meta(d) for d in self.names()}
      return {"drives": {d: {rel: [f["size"], f["sha256"]] for rel, f in {**m.get("given", {}), **m.get("files", {})}.items() if not f.get("bad")}
                         for d, m in metas.items()},
              "gone": read_json(self.root / "gone.json", {}), "stripped": [], "keep": [d for d, m in metas.items() if m.get("keep")]}

  def change(self, drive: str, **what) -> dict:
    with self.lock:
      meta = self.meta(drive)
      if not meta:
        raise Refused(404, "no such drive")
      meta.update(what)
      self._save_meta(drive, meta)
      return meta

  def set_keep(self, drive: str, keep: bool, who: str = "you") -> None:
    with self.lock:
      before = self.meta(drive)
      if not before:
        raise Refused(404, "no such drive")
      if keep and before.get("stripped"):
        self.change(drive, keep=True, stripped=False, given={})  # the 3X may still have the full-size files, and sends them again
      else:
        self.change(drive, keep=bool(keep))
      if bool(before.get("keep")) != bool(keep):
        self.event("kept" if keep else "unkept", drive, by=who)

  def device_keeps(self, drives: list) -> None:
    """What is kept on the 3X. Only a change there counts, so that it doesn't undo what was chosen here since."""
    with self.lock:
      for drive in self.names():
        meta, on = self.meta(drive), drive in drives
        if bool(meta.get("deviceKeep")) != on:
          self.change(drive, deviceKeep=on)
          if on and not meta.get("keep"):
            self.set_keep(drive, True, "3X")

  def remove(self, drive: str, why: str) -> None:
    """deleted: into the trash first. pruned: for its room, so at once."""
    with self.lock:
      check_drive(drive)
      for part, info in list(self._partials()):
        if info["drive"] == drive:
          self._drop_partial(part)
      shutil.rmtree(self.cache / drive, ignore_errors=True)
      place = self.drives / drive
      if why == "deleted" and place.is_dir():
        meta = self.meta(drive)
        meta["deleted"] = now()
        self._save_meta(drive, meta)
        shutil.rmtree(self.trash / drive, ignore_errors=True)
        os.replace(place, self.trash / drive)
      elif place.is_dir():
        self._note_name(drive)
        gone = self.trash / f".{drive}"  # out of the way in one step: a crash can't leave half a drive in the list
        shutil.rmtree(gone, ignore_errors=True)
        os.replace(place, gone)
        shutil.rmtree(gone, ignore_errors=True)
      everything = read_json(self.root / "gone.json", {})
      everything[drive] = why
      write_json(self.root / "gone.json", dict(list(everything.items())[-5000:]))
      self.event(why, drive)

  def _note_name(self, drive: str) -> None:
    """What somebody called it and wrote about it stays, for the archive's list."""
    about = {k: v for k, v in ((k, self.meta(drive).get(k)) for k in ("title", "note")) if v}
    if about:
      path = self.root / "archive-names.json"
      write_json(path, {**read_json(path, {}), drive: about})

  def trashed(self) -> list:
    """The latest first."""
    found = [(p.name, read_json(p / "meta.json", {})) for p in self.trash.iterdir() if DRIVE.fullmatch(p.name)]
    return sorted(((name, meta) for name, meta in found if meta), key=lambda t: -t[1].get("deleted", 0))

  def restore(self, drive: str) -> None:
    with self.lock:
      if not (self.trash / check_drive(drive)).is_dir():
        raise Refused(404, "It isn't in the trash anymore.")
      if (self.drives / drive).exists():
        raise Refused(409, "This drive is here already.")
      os.replace(self.trash / drive, self.drives / drive)
      meta = self.meta(drive)
      meta.pop("deleted", None)
      self._save_meta(drive, meta)
      gone = read_json(self.root / "gone.json", {})
      gone.pop(drive, None)
      write_json(self.root / "gone.json", gone)
      self.event("restored", drive)

  # *** what happened ***

  def event(self, kind: str, drive: str = "", **more) -> None:
    line = json.dumps({"at": round(now(), 1), "kind": kind, **({"drive": drive, "time": self.when(drive, self.meta(drive)) or None} if drive else {}), **more})
    path = self.root / "events.jsonl"
    with self.lock:
      try:
        with open(path, "ab+") as f:
          if f.tell():
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":  # a power cut in the middle of the last one
              f.write(b"\n")
          f.write(line.encode() + b"\n")
        if path.stat().st_size > 300 * EVENTS_KEPT:
          lines = path.read_text(encoding="utf-8").splitlines(keepends=True)[-EVENTS_KEPT // 2:]
          new = path.with_suffix(".new")
          new.write_text("".join(lines), encoding="utf-8")
          os.replace(new, path)
      except OSError:
        pass  # a full disk: the drives matter more

  def events(self, count: int = 100) -> list:
    """The latest first."""
    found = []
    try:
      for line in (self.root / "events.jsonl").read_text(encoding="utf-8").splitlines()[-count:]:
        try:
          found.append(json.loads(line))
        except ValueError:  # a power cut in the middle of it
          pass
    except OSError:
      pass
    return found[::-1]

  # *** the PC's copy of kept drives ***

  def archive(self) -> list:
    """Every kept drive with its files, and which of them the PC has."""
    found = []
    for drive in self.names():
      meta = self.meta(drive)
      if meta.get("keep"):
        saved = meta.get("archived", {})
        found.append({"drive": drive, "time": meta.get("time"), "added": meta.get("added"), "title": meta.get("title", ""),
                      "files": {rel: [f["size"], f["sha256"], saved.get(rel) == f["sha256"]] for rel, f in meta.get("files", {}).items() if not f.get("bad")}})
    return found

  def archived(self, drive: str, files: dict) -> None:
    """The PC has these and nothing else of this drive, and has checked their hashes. Only what is the same here counts."""
    with self.lock:
      meta = self.meta(drive)
      if not meta:
        raise Refused(404, "no such drive")
      before, there = self.safe(meta), meta.get("files", {})
      right = {rel: sha for rel, sha in files.items() if rel in there and there[rel]["sha256"] == sha}
      meta = self.change(drive, archived=right, archivedAt=now())
      if self.safe(meta) and not before:
        self.event("saved", drive)

  @staticmethod
  def safe(meta: dict) -> bool:
    saved = meta.get("archived", {})
    return bool(saved) and all(saved.get(rel) == f["sha256"] for rel, f in meta.get("files", {}).items())

  def pc_said(self, status: dict) -> None:
    write_json(self.root / "pc.json", {**status, "seen": now()})

  def pc(self) -> dict:
    return read_json(self.root / "pc.json", {})

  # *** driving or parked ***

  def car_said(self, events: list) -> None:
    """The device sends its newest ones, again after a restart: each counts once."""
    with self.lock:
      known = {(e["at"], e["state"]): e for e in [*self.car(), *events]}
      write_json(self.root / "car.json", [known[key] for key in sorted(known)][-100:])

  def car(self) -> list:
    return read_json(self.root / "car.json", [])

  # *** room ***

  def arriving(self) -> dict:
    """drive -> [bytes here, bytes in all] of the files under way."""
    found: dict = {}
    for part, info in self._partials():
      have = found.setdefault(info["drive"], [0, 0])
      try:
        have[0] += part.stat().st_size
      except OSError:
        pass
      have[1] += info["size"]
    return found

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
    return sum(tree_size(p) for p in (self.drives, self.cache, self.settings, self.trash, self.shares)) + reserved

  def clean(self) -> None:
    """Hourly: what nobody needs anymore, and room if the limits are passed, as by the compressed copies or by something else on this machine."""
    with self.lock:
      for part, info in list(self._partials()):
        try:
          changed = part.stat().st_mtime
        except OSError:
          changed = info.get("started", 0)
        if now() - changed > STALE_PARTIAL and part.name not in self._uploading:
          self._drop_partial(part)
      for name, meta in self.trashed():
        if now() - meta.get("deleted", 0) > TRASH_LIFE:
          shutil.rmtree(self.trash / name, ignore_errors=True)
          self.event("emptied", "", name=name)
      for folder in self.cache.iterdir():
        if DRIVE.fullmatch(folder.name) and not (self.drives / folder.name).is_dir():
          shutil.rmtree(folder, ignore_errors=True)
      self.trim_cache()
      over = self.used() - self.quota
      if over > 0:
        self._free(over, [s for s in self.steps() if s[0] != "drives"], True)
        over = self.used() - self.quota - self.slack
        if over > 0:
          self._free(over, [s for s in self.steps() if s[0] == "drives"], True)
      lacking = self.floor - self.free_space()
      if lacking > 0:  # somebody else's doing, perhaps: that is no reason to give up a drive
        self._free(lacking, [s for s in self.steps() if s[0] in ("trash", "originals")], True)

  def trim_cache(self) -> None:
    if tree_size(self.cache) > CACHE_LIMIT or self.free_space() < self.floor:
      self._drop_cache(CACHE_LIMIT // 2 if self.free_space() >= self.floor else 0)

  def _drop_cache(self, keep_bytes: int = 0) -> None:
    files = []
    for p in self.cache.rglob("*"):
      try:
        if p.is_file():
          files.append((p.parent.parent.name != "cut", p.stat().st_mtime, p.stat().st_size, p))
      except OSError:
        pass
    total = sum(size for *_, size, _ in files)
    for *_, size, path in sorted(files, key=lambda f: f[:2]):
      if total <= keep_bytes:
        break
      total -= size
      try:
        path.unlink()
      except OSError:
        pass

  def encoding(self) -> bool:
    """Whether encode.py is at work, so that waiting for it makes sense."""
    return now() - read_json(self.root / "encoder.json", {}).get("at", 0) < ENCODER_LOST

  def _copied(self, drive: str, rel: str) -> bool:
    minute, _, name = rel.partition("/")
    view = ORIGINALS.get(name)
    return view is not None and (self.drives / drive / "view" / minute / f"{view}.hd.h264").is_file()

  def _given_up(self, drive: str, rel: str) -> bool:
    minute, _, name = rel.partition("/")
    return (self.drives / drive / "view" / minute / f"{ORIGINALS.get(name)}.failed").is_file()

  def _sizes(self, what: str, name: str, rels: list) -> list:
    if what != "hd":
      files = self.meta(name)["files"]
      return [(rel, files[rel]["size"]) for rel in rels]
    return [(rel, (self.drives / name / rel).stat().st_size) for rel in rels]

  def steps(self, when: float = 1e12, except_for: str = "") -> list:
    """What can make room, in the order in which it goes: (what, drive, files or None for all of it, bytes).

    trash      deleted drives
    originals  full-size videos that have a compressed copy, those of kept drives last and only if they are on the PC
    failed     full-size videos that no copy can be made of
    uncopied   full-size videos without one yet. Only for small files, or if nobody is making copies
    surplus    full logs, as far as all of them have more than their share
    hd         the larger compressed copies
    logs       the other full logs
    drives     whole drives, those without any driving first. Only for small files
    Each the oldest first, and only of drives before when: but originals with a copy of any drive, as nothing is lost with them that can be watched.
    """
    found: dict = {name: [] for name in ("trash", "originals", "kept", "failed", "uncopied", "surplus", "hd", "logs", "drives")}
    for name, _ in reversed(self.trashed()):
      found["trash"].append(("trash", name, None, tree_size(self.trash / name)))
    drives = sorted((self.when(name, meta), name, meta) for name in self.names() if (meta := self.meta(name)))
    surplus = sum(f["size"] for *_, meta in drives for rel, f in meta.get("files", {}).items() if rel.rsplit("/", 1)[-1] in LOGS) - self.quota // LOGS_SHARE
    for t, name, meta in drives:
      files, saved = meta.get("files", {}), meta.get("archived", {})
      large = {rel: f for rel, f in files.items() if rel.rsplit("/", 1)[-1] in ORIGINALS}
      copied = sorted((rel for rel in large if self._copied(name, rel)), key=lambda rel: (FIRST.index(rel.split("/")[1]), int(rel.split("/")[0])))
      if meta.get("keep"):
        there = [rel for rel in copied if saved.get(rel) == files[rel]["sha256"]]
        if there:
          found["kept"].append(("originals", name, there, sum(files[rel]["size"] for rel in there)))
        continue
      if copied:
        found["originals"].append(("originals", name, copied, sum(files[rel]["size"] for rel in copied)))
      if t >= when or name == except_for:
        continue
      for what, failed in (("failed", True), ("uncopied", False)):
        rest = [rel for rel in large if rel not in copied and self._given_up(name, rel) == failed]
        if rest:
          found[what].append((what, name, rest, sum(files[rel]["size"] for rel in rest)))
      hd = sorted((self.drives / name / "view").glob("*/*.hd.h264"), key=lambda p: (p.name.startswith("road"), int(p.parent.name)))
      if hd:
        found["hd"].append(("hd", name, [p.relative_to(self.drives / name).as_posix() for p in hd], sum(p.stat().st_size for p in hd)))
      logs = [rel for rel in files if rel.rsplit("/", 1)[-1] in LOGS]
      if logs:
        size = sum(files[rel]["size"] for rel in logs)
        found["surplus" if surplus > 0 else "logs"].append(("logs", name, logs, size))
        surplus -= size
      driven = read_json(self.drives / name / "files" / "record.json", {}).get("summary")
      parked = isinstance(driven, dict) and driven.get("meters") == 0
      gone = [*large.values(), *(files[rel] for rel in logs)]
      left = tree_size(self.drives / name) - sum(f["size"] for f in gone) - sum(p.stat().st_size for p in hd)
      found["drives"].append((not parked, ("drives", name, None, max(0, left))))
    found["drives"] = [d for _, d in sorted(found["drives"], key=lambda d: d[0])]
    return [step for steps in found.values() for step in steps]

  def _free(self, over: int, steps: list, partly: bool = False) -> bool:
    """Carries out as much of these steps as is needed, or nothing if all of them wouldn't be enough."""
    spare = self.quota // 250  # pictures and indexes that would be made again at once
    freed, chosen = max(0, tree_size(self.cache) - spare), []
    for what, name, rels, size in steps:
      wanted = over + (self.quota // MORE if what in ("originals", "hd") else 0) - freed
      if freed >= over and (wanted <= 0 or not chosen or chosen[-1][0] != what):  # a little more, but only of what has to go anyway
        continue
      if rels is not None and size > wanted:  # some of its files are enough
        some, size = [], 0
        for rel, more in self._sizes(what, name, rels):
          if size >= wanted:
            break
          some.append(rel)
          size += more
        rels = some
      chosen.append((what, name, rels, size))
      freed += size
    if freed < over:
      freed += min(spare, tree_size(self.cache))
      spare = 0
      if freed < over and not partly:
        return False
    self._drop_cache(spare)
    for what, name, rels, size in chosen:
      if what == "trash":
        shutil.rmtree(self.trash / name, ignore_errors=True)
        self.event("emptied", "", name=name)
      elif what == "drives":
        self.remove(name, "pruned")
      else:
        self._strip(what, name, rels, size)
    return freed >= over

  def _strip(self, what: str, name: str, rels: list, size: int) -> None:
    meta = self.meta(name)
    for rel in rels:
      path = self.drives / name / (rel if what == "hd" else f"files/{rel}")
      try:
        path.unlink()
      except OSError:
        pass
      if what == "hd":  # or it would be made again
        path.with_name(path.name.split(".")[0] + ".failed").write_text('{"why": "its room was needed"}')
      elif rel in meta["files"]:
        about = meta["files"].pop(rel)
        meta.setdefault("given", {})[rel] = {"size": about["size"], "sha256": about["sha256"]}  # so that the device doesn't send it again
    if what != "hd":
      meta["stripped"] = True
    self._save_meta(name, meta)
    self.event("cleaned", name, what=what, bytes=size, files=len(rels))

  def _unsaved(self) -> int:
    """The full-size videos of kept drives that the PC doesn't have, and that therefore can't make room."""
    return sum(f["size"] for meta in map(self.meta, self.names()) if meta.get("keep") for rel, f in meta.get("files", {}).items()
               if rel.rsplit("/", 1)[-1] in ORIGINALS and meta.get("archived", {}).get(rel) != f["sha256"])

  def make_room(self, size: int, drive: str, when: float, large: bool = False, keep: bool = False) -> None:
    """Room for size more bytes of this drive: within the quota, and leaving the floor of free space.

    The device sends the newest drive first, and must not push it out with an older one: newer drives only give full-size videos that have a compressed
    copy. Nothing is deleted if that wouldn't be enough either, as when something else has filled the disk.

    A full-size file waits rather than cost anything that can be watched of a newer drive, or a whole drive, or a full-size video that still waits for its
    compressed copy: the 3X holds on to it, and asks again later. It also waits if many of those are here, because they make room when they have it. Those
    of kept drives get half of the quota until the PC has them, as they can't make room.
    A small file, which is what makes a drive one that can be watched at all, gets in for as long as the disk has room.
    """
    # free space already lacks what partials hold, but not yet what they are still to receive
    pending = sum(max(0, info["size"] - (part.stat().st_size if part.exists() else 0)) for part, info in self._partials())
    used, free = self.used() + size, self.free_space() - pending - size  # with it
    if large and keep and self._unsaved() + size > self.quota // 2:
      raise Refused(507, "no room yet: the PC doesn't have the full-size videos of the kept drives")
    over = max(used - self.quota + (min(RESERVE, self.quota // 8) if large else 0), self.floor - free)
    if over <= 0:
      return
    steps = self.steps(when, drive)
    if large and self.encoding():
      if self._free(over, [s for s in steps if s[0] in ("trash", "originals", "failed")]):
        return
      if sum(s[3] for s in self.steps() if s[0] == "uncopied") > self.quota // AT_ONCE:
        raise Refused(507, "no room yet: the full-size videos that are here are still being compressed")
      steps = [s for s in steps if s[0] != "uncopied"]
    if self._free(over, [s for s in steps if s[0] != "drives"]):
      return
    if not large:
      over = max(used - self.quota, self.floor - free) - self.slack
      if over <= 0 or self._free(over, steps):
        return
    raise Refused(507, "no room: only newer and kept drives are left, or something else fills the disk")

  def room_for(self, size: int) -> None:
    """Room for the video of a link. Only deleted drives and originals with a compressed copy make way for it: no drive is given up for a link."""
    with self.lock:
      over = max(self.used() + size - self.quota, self.floor + size - self.free_space())
      if over > 0 and not self._free(over, [s for s in self.steps() if s[0] in ("trash", "originals")]):
        raise Refused(507, "There is no room for this video. Choose a smaller format or a shorter part, or end a link that nobody needs.")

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
      meta = self.meta(drive)
      have = meta.get("files", {}).get(rel) or meta.get("given", {}).get(rel)
      if have is None and meta.get("stripped") and not meta.get("keep") and self._copied(drive, rel):  # given up before it was noted which files were
        have = {"size": size, "sha256": sha}
        self.change(drive, given={**meta.get("given", {}), rel: have})
      if have and have["size"] == size and have["sha256"] == sha and not have.get("bad"):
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
        meta = self.meta(drive)
        self.make_room(size, drive, when or meta.get("time") or now(), rel.rsplit("/", 1)[-1] in LARGE, keep or bool(meta.get("keep")))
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
      self.received += length - left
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
      meta.get("given", {}).pop(rel, None)
      if keep and not meta.get("deviceKeep"):  # said once: it may have been changed here since
        meta["keep"] = meta["deviceKeep"] = True
      if when:
        meta["time"] = when
      minute = rel.split("/", maxsplit=1)[0]
      if duration is not None:
        meta["durations"][minute] = duration
        for cached in (f"strip/{minute}.jpg", "thumb.jpg"):
          try:
            (self.cache / drive / cached).unlink()
          except OSError:
            pass
      if rel.rsplit("/", 1)[-1] in ORIGINALS:  # a new original may be one that can be compressed
        try:
          (self.drives / drive / "view" / minute / f"{ORIGINALS[rel.rsplit('/', 1)[-1]]}.failed").unlink()
        except OSError:
          pass
      meta["changed"] = now()
      new_drive = not (self.drives / drive / "meta.json").exists()
      self._save_meta(drive, meta)
      if new_drive:
        self.event("arrived", drive)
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

  # *** looking after itself ***

  def back_up(self, name: str = "") -> Path:
    """The account with its passkeys, the settings, the links, and what is known about each drive. No tokens of the servers and no sessions: those are
    made anew. One with a name isn't one of the daily ones, and stays."""
    folder = self.root / "backups"
    folder.mkdir(exist_ok=True, mode=0o700)
    target = folder / (f"{name}.tar.gz" if name else time.strftime("state-%Y%m%d.tar.gz", time.gmtime(now())))
    new = target.with_name("." + target.name)
    with tarfile.open(new, "w:gz") as tar:
      for state in BACKED_UP:
        if (self.root / state).is_file():
          tar.add(self.root / state, state)
      for path in sorted(self.settings.glob("*.json")):
        tar.add(path, f"settings/{path.name}")
      for drive in self.names():
        for rel in ("meta.json", "files/record.json"):
          if (self.drives / drive / rel).is_file():
            tar.add(self.drives / drive / rel, f"drives/{drive}/{rel}")
    os.replace(new, target)
    for old in self.backups()[BACKUPS_KEPT:]:
      old.unlink()
    return target

  def backup_due(self) -> bool:
    """Every day, and when the account, a format, a link or what is known about a drive has changed since the newest one: that of the day is replaced."""
    newest = self.backups()[:1]
    if not newest or now() - newest[0].stat().st_mtime > 86000:
      return True
    made = newest[0].stat().st_mtime
    paths = [*(self.root / state for state in BACKED_UP), *self.settings.glob("*.json"), *(self.drives / drive / "meta.json" for drive in self.names())]
    return any(p.stat().st_mtime > made for p in paths if p.is_file())

  def restore_state(self, backup: BinaryIO, over: bool = False) -> dict:
    """What back_up() wrote, put into a folder that has lost it: for a new server, while nothing else runs on it. What is there already stays, unless
    over. The videos aren't in a backup: each drive comes back with its name, its notes and its story, and the 3X sends the files that it still has."""
    texts: dict = {}
    with tarfile.open(fileobj=backup, mode="r|gz") as tar:
      for member in tar:
        what = BACKUP_PATH.fullmatch(member.name)
        if what and member.isfile() and member.size <= BACKUP_LIMIT and (what["drive"] is None or DRIVE.fullmatch(what["drive"])):
          texts[member.name] = tar.extractfile(member).read()  # type: ignore[union-attr]
    values: dict = {}
    for name, text in texts.items():
      if name != "events.jsonl":
        try:
          values[name] = json.loads(text)
          assert isinstance(values[name], dict)
        except (ValueError, AssertionError):
          raise Refused(400, f"This backup is damaged: {name}") from None
    if "account.json" not in values and not any(name.startswith("drives/") for name in values):
      raise Refused(400, "That isn't a backup of WhiskersCloud.")
    told = {"drives": 0, "links": 0, "account": False, "kept": []}  # kept: what was here already, and stayed
    with self.lock:
      for name, value in values.items():
        drive = BACKUP_PATH.fullmatch(name)["drive"]  # type: ignore[index]
        if drive:
          continue
        if (self.root / name).exists() and not over:
          told["kept"].append(name)
          continue
        if name == "shares.json":
          for share in value.get("shares", {}).values():
            if share.get("source") == "cloud" and "ended" not in share:
              share["lost"] = True  # its video was on the old server. shares.py says so until its owner has it made again
          told["links"] = len(value.get("shares", {}))
        told["account"] = told["account"] or name == "account.json"
        write_json(self.root / name, value)
      if "events.jsonl" in texts and (over or not (self.root / "events.jsonl").exists()):
        (self.root / "events.jsonl").write_bytes(texts["events.jsonl"])
      for name, value in values.items():
        drive = BACKUP_PATH.fullmatch(name)["drive"]  # type: ignore[index]
        if not drive or not name.endswith("/meta.json") or (self.drives / drive / "meta.json").exists():
          continue
        value.update(files={}, durations={}, given={}, stripped=False)
        record = values.get(f"drives/{drive}/files/record.json")
        if record is not None:
          text = texts[f"drives/{drive}/files/record.json"]
          path = self.drives / drive / "files" / "record.json"
          path.parent.mkdir(parents=True, exist_ok=True)
          path.write_bytes(text)
          value["files"]["record.json"] = {"size": len(text), "sha256": hashlib.sha256(text).hexdigest()}
        self._save_meta(drive, value)
        told["drives"] += 1
    return told

  def backups(self) -> list:
    """The newest first."""
    return sorted((self.root / "backups").glob("state-*.tar.gz"), reverse=True)

  def check_files(self, stop: threading.Event | None = None, pace: float = CHECK_PACE) -> dict:
    """Reads everything and compares the hashes, slowly. What is damaged is asked for again from the 3X."""
    checked = bad = 0
    for drive in self.names():
      for rel, about in self.meta(drive).get("files", {}).items():
        if stop is not None and stop.is_set():
          return {}
        path, begin, digest = self.drives / drive / "files" / rel, time.monotonic(), hashlib.sha256()
        try:
          with open(path, "rb") as f:
            for block in iter(lambda f=f: f.read(1 << 20), b""):
              digest.update(block)
              ahead = f.tell() / pace - (time.monotonic() - begin)
              if ahead > 0:
                time.sleep(ahead)
          right = digest.hexdigest() == about["sha256"]
        except FileNotFoundError:
          right = False
        checked += 1
        with self.lock:
          meta = self.meta(drive)
          current = meta.get("files", {}).get(rel)
          if current is None or current["sha256"] != about["sha256"] or right == (not current.get("bad")):
            continue  # changed since, or nothing new
          if right:
            current.pop("bad")
          else:
            current["bad"] = True
            bad += 1
            self.event("damaged", drive, file=rel)
          self._save_meta(drive, meta)
    result = {"at": now(), "files": checked, "bad": bad}
    write_json(self.root / "checked.json", result)
    return result

  def last_check(self) -> dict:
    return read_json(self.root / "checked.json", {})


def main() -> None:
  """For cloud_deploy.py restore-state, on the server, while the services are stopped. The backup comes over the input."""
  parser = argparse.ArgumentParser(description=main.__doc__)
  parser.add_argument("command", choices=("restore-state",))
  parser.add_argument("--data", type=Path, required=True)
  parser.add_argument("--over", action="store_true", help="also replace what is there")
  args = parser.parse_args()
  store = Store(args.data)
  try:
    if store.names() or (store.root / "account.json").exists():
      print("what was there before:", store.back_up("before-restoring"))
    print(json.dumps(store.restore_state(io.BytesIO(sys.stdin.buffer.read()), args.over)))
  except (Refused, tarfile.TarError, EOFError) as e:
    raise SystemExit(str(e) or "That isn't a backup of WhiskersCloud.") from e


if __name__ == "__main__":
  main()
