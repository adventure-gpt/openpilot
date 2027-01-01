"""What happened in a drive, out of the small logs (qlog): speed, where openpilot was driving, where the driver touched the wheel or a pedal, and the way it
went, in step with the video.

The server has neither a Python package for zstd nor one for Cap'n Proto. The first is used straight from the system's library, or on Windows, where the
archive is (pipeline/archive_service.py), from Python's package after all. Of the second only as much
is here as it takes to read a few numbers; test_cloud_media.py compares the positions below with cereal's own definitions.
"""
from __future__ import annotations

import bz2
import ctypes
import ctypes.util
import io
import json
import math
import os
import struct
import threading
from pathlib import Path

try:
  from openpilot.tools.whiskers.cloud import media
except ImportError:  # on the server, where this folder is all there is
  import media  # ty: ignore[import-not-found]

LIMIT = 200_000_000  # unpacked
STORY = 3  # changes when a story has to be made again
LOGS = ("qlog.zst", "qlog.bz2", "qlog")

# cereal: which member of Event it is, and where the numbers are in it. Byte offsets; for a yes or no, the bit
EVENT_WHICH, EVENT_TIME = 8, 0
CAR_STATE, SELFDRIVE_STATE, GPS_EXTERNAL, GPS = 21, 128, 47, 20
V_EGO, ENABLED = 0, 16
PRESSES = {"gas": 64, "brake": 65, "steering": 66}
TORQUE = 20  # steeringTorque, a float: positive turns the wheel to the left, as desire_helper takes it for a lane change
KINDS = ("left", "right", "gas", "brake")  # a hand on the wheel is told by the way it pushed
LATITUDE, LONGITUDE, HAS_FIX = 8, 16, 480
# The driver's touches that count are those while WhiskersPilot was on, as in drive_summary: the brake ends it at once, so a moment after still counts
ENGAGED_HOLD = 0.7
AFTER = 2.0  # how much of a press of the brake is shown after it switched WhiskersPilot off
ONE = 1.0    # presses of the same kind that are closer than this are one
SAMPLE = 0.1  # the small log has ten of them a second


class _Buffer(ctypes.Structure):
  _fields_ = [("at", ctypes.c_void_p), ("size", ctypes.c_size_t), ("pos", ctypes.c_size_t)]


_zstd = None


def zstd():
  global _zstd
  if _zstd is None:
    lib = ctypes.CDLL(ctypes.util.find_library("zstd") or "libzstd.so.1")
    lib.ZSTD_createDStream.restype = ctypes.c_void_p
    lib.ZSTD_freeDStream.argtypes = [ctypes.c_void_p]
    lib.ZSTD_decompressStream.restype = ctypes.c_size_t
    lib.ZSTD_decompressStream.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Buffer), ctypes.POINTER(_Buffer)]
    lib.ZSTD_isError.argtypes = [ctypes.c_size_t]
    _zstd = lib
  return _zstd


def unzstd(data: bytes) -> bytes:
  """As much as there is: a log may end in the middle, as when the power went."""
  try:
    lib = zstd()
  except OSError:
    return unzstd_package(data)
  stream = lib.ZSTD_createDStream()
  out, target = [], ctypes.create_string_buffer(1 << 20)
  source = ctypes.create_string_buffer(data, len(data))
  given = _Buffer(ctypes.cast(source, ctypes.c_void_p), len(data), 0)
  total = 0
  try:
    while True:
      got, before = _Buffer(ctypes.cast(target, ctypes.c_void_p), len(target), 0), given.pos
      if lib.ZSTD_isError(lib.ZSTD_decompressStream(stream, ctypes.byref(got), ctypes.byref(given))):
        break
      out.append(ctypes.string_at(target, got.pos))
      total += got.pos
      if total > LIMIT or (got.pos < got.size and given.pos >= given.size) or (not got.pos and given.pos == before):
        break
  finally:
    lib.ZSTD_freeDStream(stream)
  return b"".join(out)


def unzstd_package(data: bytes) -> bytes:
  try:
    import zstandard
  except ImportError:  # a drive without its speeds and its way is better than none
    return b""
  out, total = [], 0
  with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data), read_across_frames=True) as reader:
    while total <= LIMIT:
      try:
        block = reader.read(1 << 20)
      except zstandard.ZstdError:
        break
      if not block:
        break
      out.append(block)
      total += len(block)
  return b"".join(out)


def unpack(path: Path) -> bytes:
  data = path.read_bytes()
  if path.name.endswith(".zst"):
    return unzstd(data)
  return bz2.BZ2Decompressor().decompress(data, LIMIT) if path.name.endswith(".bz2") else data


def struct_at(segments: list, segment: int, at: int) -> tuple | None:
  """Follows a pointer to a struct: (segment, where its numbers begin, how many bytes they have)."""
  for _ in range(3):
    if not 0 <= segment < len(segments) or at < 0 or at + 8 > len(segments[segment]):
      return None
    low, high = struct.unpack_from("<iI", segments[segment], at)
    if low & 3 == 0:
      begin, size = at + 8 + 8 * (low >> 2), 8 * (high & 0xFFFF)
      if (low, high) == (0, 0) or begin < 0 or begin + size > len(segments[segment]):
        return None
      return segment, begin, size, high >> 16
    if low & 3 != 2 or low & 4:  # neither a struct nor a simple way to another segment
      return None
    segment, at = high, 8 * ((low & 0xFFFFFFFF) >> 3)
  return None


def events(data: bytes, wanted: set):
  """(which, time in nanoseconds, the numbers of the struct) of each message that is wanted."""
  view, at, total = memoryview(data), 0, len(data)
  while at + 8 <= total:
    count = struct.unpack_from("<I", data, at)[0] + 1
    head = (4 * (count + 1) + 7) // 8 * 8
    if count > 512 or at + head > total:
      return
    sizes = struct.unpack_from(f"<{count}I", data, at + 4)
    begin = at + head
    at = begin + 8 * sum(sizes)
    if at > total:
      return
    segments = []
    for size in sizes:
      segments.append(view[begin:begin + 8 * size])
      begin += 8 * size
    root = struct_at(segments, 0, 0)
    if root is None or root[2] < 16:
      continue
    segment, where, size, pointers = root
    which = struct.unpack_from("<H", segments[segment], where + EVENT_WHICH)[0]
    if which not in wanted or not pointers:
      continue
    found = struct_at(segments, segment, where + size)
    if found is not None:
      yield which, struct.unpack_from("<Q", segments[segment], where + EVENT_TIME)[0], segments[found[0]][found[1]:found[1] + found[2]]


def number(numbers, kind: str, at: int):
  """What isn't there has its default, as in an older log."""
  return struct.unpack_from(kind, numbers, at)[0] if at + struct.calcsize(kind) <= len(numbers) else 0


def bit(numbers, at: int) -> bool:
  return at // 8 < len(numbers) and bool(numbers[at // 8] >> at % 8 & 1)


def read_minute(path: Path) -> dict:
  """Twice a second the speed, once a second the place, when openpilot was switched on and off, and while the wheel and the pedals were pressed.
  Times are the device's own, in seconds."""
  speeds, places, engaged, last = [], [], [], None
  presses: dict = {kind: [] for kind in KINDS}
  for which, nanos, numbers in events(unpack(path), {CAR_STATE, SELFDRIVE_STATE, GPS, GPS_EXTERNAL}):
    t = round(nanos / 1e9, 2)
    if which == CAR_STATE:
      v = number(numbers, "<f", V_EGO)
      if math.isfinite(v) and (not speeds or t - speeds[-1][0] >= 0.5):
        speeds.append([t, round(max(0.0, v), 1)])
      for kind, at in PRESSES.items():
        if bit(numbers, at):
          if kind == "steering":
            kind = "left" if number(numbers, "<f", TORQUE) > 0 else "right"
          held = presses[kind]
          if held and t - held[-1][1] < 0.3:
            held[-1][1] = round(t + SAMPLE, 2)
          else:
            held.append([t, round(t + SAMPLE, 2)])
    elif which == SELFDRIVE_STATE:
      on = bit(numbers, ENABLED)
      if on != last:
        engaged.append([t, on])
        last = on
    else:
      latitude, longitude = number(numbers, "<d", LATITUDE), number(numbers, "<d", LONGITUDE)
      if bit(numbers, HAS_FIX) and abs(latitude) <= 90 and abs(longitude) <= 180 and (latitude or longitude) and (not places or t - places[-1][0] >= 0.9):
        places.append([t, round(latitude, 5), round(longitude, 5)])
  return {"speed": speeds, "places": places, "engaged": engaged, "presses": presses}


class Stories:
  def __init__(self, videos: media.Media):
    self.media, self.lock = videos, threading.Lock()

  def minute(self, drive: str, minute: int, make: bool = True) -> dict | None:
    """None: there is no log. Without make also if nobody has read it yet."""
    folder = self.media.drives / drive / "files" / str(minute)
    path = next((folder / name for name in LOGS if (folder / name).is_file()), None)
    if path is None:
      return None
    try:
      stat = path.stat()
      stamp = [STORY, stat.st_size, stat.st_mtime_ns]
      saved = self.media.cache / drive / "story" / f"{minute}.json"
      try:
        kept = json.loads(saved.read_text())
        if kept["stamp"] == stamp:
          return kept
      except (OSError, ValueError, KeyError, TypeError):
        pass
      if not make:
        return None
      with self.lock:  # one at a time: a log is some megabytes when unpacked
        try:
          found = read_minute(path)
        except (struct.error, IndexError, ValueError):
          found = {"speed": [], "places": [], "engaged": [], "presses": {}}
      found["stamp"] = stamp
    except OSError:
      return None  # deleted just now
    try:
      saved.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
      new = saved.with_name(f".{saved.name}.{threading.get_ident()}")
      new.write_text(json.dumps(found, separators=(",", ":")))
      os.replace(new, saved)
    except OSError:
      pass  # then it is read again the next time
    return found

  def story(self, drive: str) -> dict:
    """Times in seconds of the drive, as in media.Media.stream's minutes."""
    clock = self.media.clock(drive)
    speed, places, engaged, known, open_since, last = [], [], [], [], None, None
    presses: dict = {kind: [] for kind in KINDS}
    for m, (begin, length) in sorted(clock.items()):
      found, small = self.minute(drive, m), self.media.playable(drive, m, "small")
      if found is None or small is None:
        if open_since is not None and last is not None:
          engaged.append([open_since, last])
          open_since = None
        continue

      def when(t: float, begin=begin, first=small["first"]) -> float:
        since = (round(t * media.CLOCK) - first) % media.WRAP
        return round((begin + (since if since < media.WRAP // 2 else since - media.WRAP)) / media.CLOCK, 1)
      speed += [[when(t), v] for t, v in found["speed"]]
      places += [[when(t), a, o] for t, a, o in found["places"]]
      for kind, held in found["presses"].items():
        presses[kind] += [[when(a), when(b)] for a, b in held]
      start, last = begin / media.CLOCK, round((begin + length) / media.CLOCK, 1)
      changes = [[max(start, when(t)), on] for t, on in found["engaged"]]
      if changes:
        changes[0][0] = start if changes[0][0] - start < 1.5 else changes[0][0]  # the first word of a minute only says how things are
        if known and start - known[-1][1] < 0.5:
          known[-1][1] = last
        else:
          known.append([round(start, 1), last])
      for t, on in changes:
        if on and open_since is None:
          open_since = round(t, 1)
        elif not on and open_since is not None:
          engaged.append([open_since, round(t, 1)])
          open_since = None
    if open_since is not None and last is not None:
      engaged.append([open_since, last])
    engaged = [e for e in engaged if e[1] > e[0]]
    touches = {kind: touched(kind, held, engaged) for kind, held in presses.items()}
    return {"speed": speed, "places": places, "engaged": engaged, "known": known, "touches": touches}

  def engaged(self, drive: str, minutes: list) -> dict:
    """Where openpilot was driving in a video that shows these minutes of a drive (cut.Cut.minutes), in the video's own time: nothing is said about what
    isn't in it. unsure: where no log says so. touches: [from, to, "left", "right", "gas" or "brake"], where the driver touched the wheel or a pedal
    meanwhile."""
    told = self.story(drive)
    engaged, known = as_shown(told["engaged"], minutes), as_shown(told["known"], minutes)
    unsure, at, end = [], 0.0, sum(m[3] for m in minutes)
    for a, b in [*known, [end, end]]:
      if a - at > 1:
        unsure.append([round(at, 2), round(a, 2)])
      at = max(at, b)
    touches = sorted([a, b, kind] for kind, held in told["touches"].items() for a, b in as_shown(held, minutes))
    return {"engaged": engaged, "unsure": unsure, "touches": touches}


def touched(kind: str, held: list, engaged: list) -> list:
  """Of the presses of one kind, in the drive's time, those that the driver made while WhiskersPilot was on. A hand on the wheel counts while it is on. A
  pedal has to be pressed anew while it is on, or just after: who engages with the foot still on the gas hasn't stepped in."""
  joined: list = []
  for a, b in sorted(held):
    if joined and a - joined[-1][1] < 0.3:  # over the end of a minute
      joined[-1][1] = max(joined[-1][1], b)
    else:
      joined.append([a, b])
  found: list = []
  for a, b in joined:
    for on, off in engaged:
      if kind in ("left", "right") and a < off and b > on:
        begin, end = max(a, on), min(b, off)
      elif kind in ("gas", "brake") and on <= a < off + ENGAGED_HOLD:
        begin, end = a, min(b, off + AFTER)
      else:
        continue
      if found and begin - found[-1][1] < ONE:
        found[-1][1] = round(max(found[-1][1], end), 1)
      else:
        found.append([round(begin, 1), round(end, 1)])
      break
  return found


def as_shown(stretches: list, minutes: list) -> list:
  """Stretches of a drive in the time of a video of parts of it. What goes on over a minute's end, or over something that was cut out, is one stretch."""
  found: list = []
  for _, first, at, length, *_ in minutes:
    for a, b in stretches:
      begin, end = at + max(a, first) - first, at + min(b, first + length) - first
      if end - begin < 0.05:
        continue
      if found and begin - found[-1][1] < 0.11:  # the drive's own times are only given in tenths
        found[-1][1] = round(end, 2)
      else:
        found.append([round(begin, 2), round(end, 2)])
  return found
