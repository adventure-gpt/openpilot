"""Continuous video out of the one-minute files that the 3X sends: fragmented MP4 in short pieces, HLS playlists, and one MP4 of a whole drive.

Nothing is converted here. The pictures and the sound are taken out of the recorded files as they are and put into MP4 boxes when somebody asks for
them, on one timeline for the whole drive. Only the standard library, and Python 3.8.

  qcamera.ts                 H.264 526x330 with AAC sound, in a transport stream. Its clock runs on from one minute to the next
  fcamera/ecamera/dcamera    HEVC 1928x1208 without a container, 10 Mbit/s each: the originals
  view/<minute>/*.h264       the compressed copies of those that encode.py makes: "hd" and "sd"

A minute's index (sizes, keyframes, times) is worked out once and kept in cache/<drive>/index/.
"""
# ruff: noqa: B905, RUF007 - the server has Python 3.8, without zip(strict) and pairwise
from __future__ import annotations

import json
import os
import re
import struct
import threading
from collections import OrderedDict
from collections.abc import Iterator
from pathlib import Path

CLOCK, FPS = 90000, 20
FRAME = CLOCK // FPS
PIECE = 6 * FPS  # pictures: six seconds, what Apple recommends for HLS
PACKET = 188
WRAP = 1 << 33
INDEX = 3  # changes when an index has to be made again

VIEWS = {"road": "fcamera.hevc", "wide": "ecamera.hevc", "cabin": "dcamera.hevc"}
# source -> where it is, below the drive's folder. "small" has the sound of every other one
SOURCES = {"small": "files/{m}/qcamera.ts", **{f"{view}-original": f"files/{{m}}/{name}" for view, name in VIEWS.items()},
           **{f"{view}-{size}": f"view/{{m}}/{view}.{size}.h264" for view in VIEWS for size in ("hd", "sd")}}
# what is played for each choice, the best that a minute has. HEVC isn't mixed with H.264: not every browser can play it
QUALITIES = {view: {"hd": (f"{view}-hd", f"{view}-sd", *(("small",) if view == "road" else ())),
                    "sd": (*(("small",) if view == "road" else ()), f"{view}-sd", f"{view}-hd"),
                    "original": (f"{view}-original",)} for view in VIEWS}


class Bad(Exception):
  """This isn't a video that can be played."""


# *** bits ***

class Bits:
  def __init__(self, data: bytes):
    data = data.replace(b"\0\0\3", b"\0\0")
    self.value, self.left = int.from_bytes(data, "big"), 8 * len(data)

  def u(self, n: int) -> int:
    if n > self.left:
      raise Bad("a damaged header")
    self.left -= n
    return self.value >> self.left & ((1 << n) - 1)

  def ue(self) -> int:
    zeros = 0
    while not self.u(1):
      zeros += 1
      if zeros > 31:
        raise Bad("a damaged header")
    return (1 << zeros) - 1 + self.u(zeros)

  def se(self) -> int:
    v = self.ue()
    return (v + 1) // 2 if v % 2 else -(v // 2)


def h264_size(sps: bytes) -> tuple:
  b = Bits(sps[1:])
  profile = b.u(8)
  b.u(16)
  b.ue()
  chroma = 1
  if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128):
    chroma = b.ue()
    if chroma == 3:
      b.u(1)
    b.ue()
    b.ue()
    b.u(1)
    if b.u(1):
      for i in range(12 if chroma == 3 else 8):
        if b.u(1):
          last = following = 8
          for _ in range(16 if i < 6 else 64):
            if following:
              following = (last + b.se()) % 256
            last = following or last
  b.ue()
  order = b.ue()
  if order == 0:
    b.ue()
  elif order == 1:
    b.u(1)
    b.se()
    b.se()
    for _ in range(b.ue()):
      b.se()
  b.ue()
  b.u(1)
  width, height = 16 * (b.ue() + 1), 16 * (b.ue() + 1)
  frames_only = b.u(1)
  height *= 2 - frames_only
  if not frames_only:
    b.u(1)
  b.u(1)
  if b.u(1):
    left, right, top, bottom = b.ue(), b.ue(), b.ue(), b.ue()
    x, y = (2 if chroma in (1, 2) else 1), (2 if chroma == 1 else 1) * (2 - frames_only)
    width, height = width - x * (left + right), height - y * (top + bottom)
  return width, height


def hevc_size(sps: bytes) -> tuple:
  b = Bits(sps[2:])
  b.u(4)
  layers = b.u(3)
  b.u(1)
  if layers:
    raise Bad("HEVC with layers")
  b.u(96)
  b.ue()
  chroma = b.ue()
  if chroma == 3:
    b.u(1)
  width, height = b.ue(), b.ue()
  if b.u(1):
    left, right, top, bottom = b.ue(), b.ue(), b.ue(), b.ue()
    x, y = (2 if chroma in (1, 2) else 1), (2 if chroma == 1 else 1)
    width, height = width - x * (left + right), height - y * (top + bottom)
  return width, height


# *** what is in the recorded files ***

def nal_starts(data: bytes) -> list:
  found, at = [], data.find(b"\0\0\1")
  while at >= 0:
    found.append(at + 3)
    at = data.find(b"\0\0\1", at + 3)
  return found


def nals(data: bytes) -> list:
  starts = nal_starts(data)
  return [n for n in (data[a:(b - 3 if b else None)].rstrip(b"\0") for a, b in zip(starts, [*starts[1:], None])) if n]


def is_header(nal: bytes, hevc: bool) -> bool:
  """What goes into the MP4's own header, and access unit delimiters, which an MP4 doesn't need."""
  return nal[0] >> 1 & 0x3F in (32, 33, 34, 35) if hevc else nal[0] & 0x1F in (7, 8, 9)


def sample(data: bytes, hevc: bool) -> bytes:
  return b"".join(len(n).to_bytes(4, "big") + n for n in nals(data) if not is_header(n, hevc))


def pes_time(head: bytes) -> int:
  return (head[9] >> 1 & 7) << 30 | head[10] << 22 | (head[11] >> 1) << 15 | head[12] << 7 | head[13] >> 1


def demux(data: bytes) -> dict:
  """A minute of qcamera.ts: pictures as (time, keyframe, sample), sound as (time, sample), and their headers."""
  streams: dict = {}  # packet identifier -> [kind, [pieces of each packet of the stream]]
  tables, sps, pps, asc = {0}, b"", b"", b""
  for i in range(0, len(data) - PACKET + 1, PACKET):
    if data[i] != 0x47:
      continue
    b1, b3 = data[i + 1], data[i + 3]
    pid = (b1 & 0x1F) << 8 | data[i + 2]
    start = i + 4 + (1 + data[i + 4] if b3 & 0x20 else 0)
    if not b3 & 0x10 or start >= i + PACKET:
      continue
    stream = streams.get(pid)
    if stream is not None:
      if b1 & 0x40:
        stream[1].append([])
      if stream[1]:
        stream[1][-1].append(data[start:i + PACKET])
    elif pid in tables and b1 & 0x40:
      table = data[start + 1 + data[start]:i + PACKET]
      if len(table) < 12:
        continue
      end = min(len(table), 3 + ((table[1] & 0x0F) << 8 | table[2]) - 4)
      if pid == 0:
        tables |= {(table[k + 2] & 0x1F) << 8 | table[k + 3] for k in range(8, end - 3, 4)}
      else:
        k = 12 + ((table[10] & 0x0F) << 8 | table[11])
        while k + 4 < end:
          if table[k] in (0x1B, 0x0F):
            streams.setdefault((table[k + 1] & 0x1F) << 8 | table[k + 2], ["video" if table[k] == 0x1B else "sound", []])
          k += 5 + ((table[k + 3] & 0x0F) << 8 | table[k + 4])
  video, sound, rate = [], [], 0
  for kind, packets in streams.values():
    for pieces in packets:
      pes = b"".join(pieces)
      if len(pes) < 14 or pes[:3] != b"\0\0\1" or not pes[7] & 0x80:
        continue
      time, body = pes_time(pes), pes[9 + pes[8]:]
      if kind == "video":
        units = nals(body)
        for n in units:
          sps, pps = (n if n[0] & 0x1F == 7 and not sps else sps), (n if n[0] & 0x1F == 8 and not pps else pps)
        content = b"".join(len(n).to_bytes(4, "big") + n for n in units if not is_header(n, False))
        if content:
          video.append((time, any(n[0] & 0x1F == 5 for n in units), content))
      else:
        at = n_th = 0
        while at + 7 <= len(body) and body[at] == 0xFF and body[at + 1] & 0xF6 == 0xF0:
          size = (body[at + 3] & 3) << 11 | body[at + 4] << 3 | body[at + 5] >> 5
          head = 7 if body[at + 1] & 1 else 9
          if size <= head or at + size > len(body):
            break
          kind_, which, channels = (body[at + 2] >> 6) + 1, body[at + 2] >> 2 & 15, (body[at + 2] & 1) << 2 | body[at + 3] >> 6
          if not asc and which < 12:
            asc = bytes([kind_ << 3 | which >> 1, (which & 1) << 7 | channels << 3])
            rate = RATES[which]
          if rate:
            sound.append((time + n_th * 1024 * CLOCK // rate, body[at + head:at + size]))
          at, n_th = at + size, n_th + 1
  if not video or not sps or not pps:
    raise Bad("no video in this file")
  while video and not video[0][1]:
    video.pop(0)
  if not video:
    raise Bad("no keyframe in this file")
  first = video[0][0]
  video = [((t - first) % WRAP, key, content) for t, key, content in video]
  video = [v for i, v in enumerate(video) if i == 0 or video[i - 1][0] < v[0] < 600 * CLOCK]
  # each minute has a sound encoder of its own: its first packet is only a run-up, and its last one the run-out
  sound = [(t if t < WRAP // 2 else t - WRAP, content) for t, content in (((t - first) % WRAP, c) for t, c in sound[1:-1])]
  return {"first": first, "video": video, "sound": sound, "sps": sps, "pps": pps, "asc": asc, "rate": rate}


RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000)


def avc_config(sps: bytes, pps: bytes) -> bytes:
  more = b"\xfd\xf8\xf8\0" if sps[1] in (100, 110, 122, 144) else b""
  return bytes([1, sps[1], sps[2], sps[3], 0xFF, 0xE1]) + struct.pack(">H", len(sps)) + sps + b"\1" + struct.pack(">H", len(pps)) + pps + more


def hevc_config(vps: bytes, sps: bytes, pps: bytes) -> bytes:
  about = sps.replace(b"\0\0\3", b"\0\0")[3:15]
  arrays = b"".join(bytes([0x80 | kind]) + struct.pack(">HH", 1, len(n)) + n for kind, n in ((32, vps), (33, sps), (34, pps)))
  return b"\1" + about + b"\xf0\0\xfc\xfd\xf8\xf8" + struct.pack(">H", 0) + b"\x0f" + b"\3" + arrays


def codec_name(config: bytes, hevc: bool) -> str:
  if not hevc:
    return "avc1." + config[1:4].hex()
  flags, constraints = int.from_bytes(config[2:6], "big"), config[6:12].rstrip(b"\0")
  turned = int(f"{flags:032b}"[::-1], 2)
  tier = "H" if config[1] & 0x20 else "L"
  return f"hvc1.{config[1] & 0x1F}.{turned:X}.{tier}{config[12]}" + "".join(f".{b:X}" for b in constraints)


def index_ts(path: Path) -> dict:
  found = demux(path.read_bytes())
  width, height = h264_size(found["sps"])
  config = avc_config(found["sps"], found["pps"])
  return {"codec": codec_name(config, False), "config": config.hex(), "width": width, "height": height, "first": found["first"],
          "times": [t for t, _, _ in found["video"]], "sizes": [len(c) for _, _, c in found["video"]],
          "keys": [i for i, v in enumerate(found["video"]) if v[1]],
          "sound": [[t, len(c)] for t, c in found["sound"]], "asc": found["asc"].hex(), "rate": found["rate"]}


INDEXING = threading.Lock()  # a minute of the originals is 75 MB, and is read at once


def index_raw(path: Path, hevc: bool) -> dict:
  """Where each picture starts in a file that is nothing but pictures, and how large it becomes in an MP4."""
  with INDEXING:
    return index_bytes(path.read_bytes(), hevc)


def index_bytes(data: bytes, hevc: bool) -> dict:
  offsets: list = []
  sizes: list = []
  keys: list = []
  headers: dict = {}
  opened, waiting = None, 0  # where what comes before the next picture began, and its size
  starts = nal_starts(data)
  for start, following in zip(starts, [*starts[1:], None]):
    end = len(data) if following is None else following - 3
    while end > start and data[end - 1] == 0:  # zeros in front of a start code belong to nobody
      end -= 1
    if end - start < 3:
      continue
    kind = data[start] >> 1 & 0x3F if hevc else data[start] & 0x1F
    picture = kind < 32 if hevc else kind in (1, 5)
    if opened is None and (not picture or data[start + (2 if hevc else 1)] & 0x80):  # the first part of a picture, or something that belongs to it
      opened, waiting = start - (4 if start > 3 and data[start - 4] == 0 else 3), 0
    if is_header(data[start:start + 1], hevc):
      headers.setdefault(kind, data[start:end])
    elif picture and opened is None:
      sizes[-1:] = [sizes[-1] + 4 + end - start] if sizes else []
    else:
      waiting += 4 + end - start
    if picture and opened is not None:
      if kind == 5 if not hevc else 16 <= kind <= 21:
        keys.append(len(offsets))
      offsets.append(opened)
      sizes.append(waiting)
      opened = None
  wanted = (32, 33, 34) if hevc else (7, 8)
  if not offsets or not keys or keys[0] or any(k not in headers for k in wanted):
    raise Bad("no video in this file")
  config = hevc_config(*(headers[k] for k in wanted)) if hevc else avc_config(*(headers[k] for k in wanted))
  width, height = (hevc_size if hevc else h264_size)(headers[33 if hevc else 7])
  return {"codec": codec_name(config, hevc), "config": config.hex(), "width": width, "height": height, "offsets": [*offsets, len(data)],
          "sizes": sizes, "keys": keys}


def start_codes(index: dict) -> bytes:
  """The headers of a video as they stand in a file without a container: what a decoder needs before it can begin in the middle of one."""
  config, found = bytes.fromhex(index["config"]), []
  if index["codec"].startswith("hvc1"):  # as hevc_config() made it: three lists with one entry each
    at = 23
    while at + 5 <= len(config):
      length = int.from_bytes(config[at + 3:at + 5], "big")
      found.append(config[at + 5:at + 5 + length])
      at += 5 + length
  else:
    length = int.from_bytes(config[6:8], "big")
    found.append(config[8:8 + length])
    at = 8 + length + 1
    found.append(config[at + 2:at + 2 + int.from_bytes(config[at:at + 2], "big")])
  return b"".join(b"\0\0\0\1" + n for n in found)


def with_start_codes(content: bytes) -> bytes:
  """A picture out of an MP4, as it stands in a file without a container."""
  found, at = [], 0
  while at + 4 <= len(content):
    length = int.from_bytes(content[at:at + 4], "big")
    found.append(b"\0\0\0\1" + content[at + 4:at + 4 + length])
    at += 4 + length
  return b"".join(found)


# *** boxes ***

def box(kind: bytes, *parts: bytes) -> bytes:
  body = b"".join(parts)
  return struct.pack(">I", len(body) + 8) + kind + body


def full_box(kind: bytes, version_flags: int, *parts: bytes) -> bytes:
  return box(kind, struct.pack(">I", version_flags), *parts)


MATRIX = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


def video_entry(index: dict) -> bytes:
  hevc = index["codec"].startswith("hvc1")
  return box(b"hvc1" if hevc else b"avc1", bytes(6), struct.pack(">H", 1), bytes(16),
             struct.pack(">HHIIIH", index["width"], index["height"], 0x480000, 0x480000, 0, 1),
             bytes(32), struct.pack(">Hh", 24, -1), box(b"hvcC" if hevc else b"avcC", bytes.fromhex(index["config"])))


def sound_entry(asc: bytes) -> bytes:
  rate, channels = sound_of(asc)

  def descriptor(tag: int, body: bytes) -> bytes:
    return bytes([tag, 0x80, 0x80, 0x80, len(body)]) + body
  config = descriptor(4, b"\x40\x15" + bytes(3) + struct.pack(">II", 128000, 64000) + descriptor(5, asc))
  esds = full_box(b"esds", 0, descriptor(3, struct.pack(">HB", 2, 0) + config + descriptor(6, b"\2")))
  return box(b"mp4a", bytes(6), struct.pack(">H", 1), bytes(8), struct.pack(">HHHHI", channels, 16, 0, 0, rate << 16), esds)


def sound_of(asc: bytes) -> tuple:
  which = (asc[0] & 7) << 1 | asc[1] >> 7
  if which >= len(RATES):
    raise Bad("sound that isn't known")
  return RATES[which], asc[1] >> 3 & 15


def silence(asc: bytes) -> bytes:
  return bytes.fromhex("00c800802380") if sound_of(asc)[1] == 1 else bytes.fromhex("210049900219002380")


def track(number: int, scale: int, duration: int, entries: list, tables: bytes, index: dict | None, movie_duration: int = 0, delay: int = 0) -> bytes:
  """index: of a picture track; None: sound. duration in the track's own scale, movie_duration and delay in thousandths of a second."""
  width, height = (index["width"], index["height"]) if index else (0, 0)
  head = full_box(b"tkhd", 7, struct.pack(">IIIII", 0, 0, number, 0, movie_duration), bytes(8),
                  struct.pack(">HHHH", 0, 0 if index else 1, 0 if index else 0x100, 0),
                  MATRIX, struct.pack(">II", width << 16, height << 16))
  edits = box(b"edts",
              full_box(b"elst", 0, struct.pack(">I", 2), struct.pack(">IiHH", delay, -1, 1, 0),
                       struct.pack(">IiHH", movie_duration - delay, 0, 1, 0))) if delay else b""
  handler = full_box(b"hdlr", 0, bytes(4), b"vide" if index else b"soun", bytes(12), b"Whiskers\0")
  about = full_box(b"vmhd", 1, bytes(8)) if index else full_box(b"smhd", 0, bytes(4))
  where = box(b"dinf", full_box(b"dref", 0, struct.pack(">I", 1), full_box(b"url ", 1)))
  stbl = box(b"stbl", full_box(b"stsd", 0, struct.pack(">I", len(entries)), *entries), tables)
  mdhd = full_box(b"mdhd", 0x1000000, struct.pack(">QQIQHH", 0, 0, scale, duration, 0x55C4, 0))
  return box(b"trak", head, edits, box(b"mdia", mdhd, handler, box(b"minf", about, where, stbl)))


NO_TABLES = full_box(b"stts", 0, bytes(4)) + full_box(b"stsc", 0, bytes(4)) + full_box(b"stsz", 0, bytes(8)) + full_box(b"stco", 0, bytes(4))


def boxes(data: bytes, at: int = 0, end: int | None = None) -> Iterator:
  """(kind, where its content begins, where it ends) of each box."""
  end = len(data) if end is None else end
  while at + 8 <= end:
    size, kind = struct.unpack_from(">I4s", data, at)
    if size < 8 or at + size > end:
      raise Bad("a damaged box")
    yield kind, at + 8, at + size
    at += size


def inside(data: bytes, *path: bytes) -> tuple:
  """Where the first box is that is found this way."""
  at, end = 0, len(data)
  for wanted in path:
    at, end = next(((a, b) for kind, a, b in boxes(data, at, end) if kind == wanted), (0, -1))
    if end < 0:
      raise Bad("a box is missing")
  return at, end


def movie_header(duration: int) -> bytes:
  return full_box(b"mvhd", 0, struct.pack(">IIII", 0, 0, 1000, duration), struct.pack(">IH", 0x10000, 0x100), bytes(10), MATRIX, bytes(24),
                  struct.pack(">I", 3))


def init(index: dict, asc: bytes) -> bytes:
  """What comes before the pieces."""
  tracks = [track(1, CLOCK, 0, [video_entry(index)], NO_TABLES, index)]
  extends = full_box(b"trex", 0, struct.pack(">IIIII", 1, 1, 0, 0, 0))
  if asc:
    tracks.append(track(2, sound_of(asc)[0], 0, [sound_entry(asc)], NO_TABLES, None))
    extends += full_box(b"trex", 0, struct.pack(">IIIII", 2, 1, 0, 0, 0))
  return box(b"ftyp", b"iso6", struct.pack(">I", 1), b"iso6cmfcmp41") + box(b"moov", movie_header(0), *tracks, box(b"mvex", extends))


KEY, OTHER = 0x02000000, 0x01010000


def fragment(number: int, video: list, start: int, sound: list, sound_start: int) -> bytes:
  """video: (duration, keyframe, content) of each picture, start in 1/90000 s. sound: (duration, content), sound_start in samples."""
  def traf(which: int, begins: int, run: bytes, count: int, flags: int, offset: int) -> bytes:
    return box(b"traf", full_box(b"tfhd", 0x020000, struct.pack(">I", which)), full_box(b"tfdt", 0x1000000, struct.pack(">Q", begins)),
               full_box(b"trun", flags, struct.pack(">Ii", count, offset), run))
  pictures = b"".join(struct.pack(">III", d, len(c), KEY if key else OTHER) for d, key, c in video)
  sounds = b"".join(struct.pack(">II", d, len(c)) for d, c in sound)

  def moof(first: int, second: int) -> bytes:
    parts = [full_box(b"mfhd", 0, struct.pack(">I", number)), traf(1, start, pictures, len(video), 0x701, first)]
    if sound:
      parts.append(traf(2, sound_start, sounds, len(sound), 0x301, second))
    return box(b"moof", *parts)
  size, length = len(moof(0, 0)) + 8, sum(len(c) for _, _, c in video)
  return moof(size, size + length) + box(b"mdat", *(c for _, _, c in video), *(c for _, c in sound))


def fragment_of(data: bytes) -> dict:
  """What fragment() put together, taken apart again: rows of (duration, size, keyframe) and where the sound starts. content: from where to where."""
  found: dict = {"video": [], "sound": [], "start": 0, "sound_start": 0, "content": inside(data, b"mdat")}
  moof = inside(data, b"moof")
  for kind, a, b in boxes(data, *moof):
    if kind != b"traf":
      continue
    parts = {k: (x, y) for k, x, y in boxes(data, a, b)}
    which, begins = struct.unpack_from(">I", data, parts[b"tfhd"][0] + 4)[0], struct.unpack_from(">Q", data, parts[b"tfdt"][0] + 4)[0]
    at = parts[b"trun"][0]
    count = struct.unpack_from(">I", data, at + 4)[0]
    if which == 1:
      found["start"], found["video"] = begins, [(d, size, flags == KEY) for d, size, flags in struct.iter_unpack(">III", data[at + 12:at + 12 + 12 * count])]
    else:
      found["sound_start"], found["sound"] = begins, list(struct.iter_unpack(">II", data[at + 12:at + 12 + 8 * count]))
  return found


# *** a drive ***

class Media:
  """What there is to play of the drives in a folder. root/drives and root/cache are store.py's."""

  def __init__(self, root: Path):
    self.root = Path(root)
    self.drives, self.cache = self.root / "drives", self.root / "cache"
    self.lock = threading.Lock()
    self._indexes: OrderedDict = OrderedDict()
    self._minutes: OrderedDict = OrderedDict()  # taken apart, as neighboring pieces come from the same one
    self._wholes: OrderedDict = OrderedDict()

  def path(self, drive: str, minute: int, source: str) -> Path:
    return self.drives / drive / SOURCES[source].format(m=minute)

  def index(self, drive: str, minute: int, source: str, make: bool = True) -> dict | None:
    """None: it isn't there. Without make also if nobody has worked it out yet, which takes a moment for an original."""
    path = self.path(drive, minute, source)
    try:
      stat = path.stat()
    except OSError:
      return None
    stamp = [INDEX, stat.st_size, stat.st_mtime_ns]
    key = (str(path), *stamp)
    with self.lock:
      if key in self._indexes:
        self._indexes.move_to_end(key)
        return self._indexes[key]
    saved = self.cache / drive / "index" / f"{minute}.{source}.json"
    index = None
    try:
      kept = json.loads(saved.read_text())
      if kept["stamp"] == stamp:
        index = kept
    except (OSError, ValueError, KeyError, TypeError):
      pass
    if index is None and not make:
      return None
    if index is None:
      try:
        index = index_ts(path) if source == "small" else index_raw(path, source.endswith("original"))
      except OSError:
        return None  # deleted just now
      except (Bad, IndexError, struct.error) as e:
        index = {"bad": str(e) or "damaged"}
      index["stamp"] = stamp
      try:
        saved.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        new = saved.with_name(f".{saved.name}.{threading.get_ident()}")
        new.write_text(json.dumps(index, separators=(",", ":")))
        os.replace(new, saved)
      except OSError:
        pass  # then it is worked out again
    with self.lock:
      self._indexes[key] = index
      while len(self._indexes) > 600:
        self._indexes.popitem(last=False)
    return index

  def playable(self, drive: str, minute: int, source: str) -> dict | None:
    index = self.index(drive, minute, source)
    return index if index and "bad" not in index else None

  def minutes(self, drive: str, source: str) -> list:
    """Where the file is; not whether it can be played."""
    place = self.drives / drive / ("view" if ".h264" in SOURCES[source] else "files")
    name = SOURCES[source].rsplit("/", 1)[1]
    try:
      return sorted(int(p.name) for p in place.iterdir() if p.name.isdigit() and (p / name).is_file())
    except OSError:
      return []

  def ready(self, drive: str, jobs: list) -> None:
    """Called before the drive's timeline and these (drive, minute, source) are looked at. Here nothing has to be prepared. The archive on the PC may need
    a while (archive_service.py)."""

  # *** the timeline ***

  def clock(self, drive: str) -> dict:
    """minute -> [when it begins in the drive, how long it is], in 1/90000 s. The recordings' own clock says so, where there is one."""
    small = {m: i for m in self.minutes(drive, "small") if (i := self.playable(drive, m, "small"))}
    every = sorted({*small, *(m for source in SOURCES for m in self.minutes(drive, source))})
    begin: dict = {}
    anchor = min(small, default=None)
    for m in every:
      begin[m] = m * 60 * CLOCK
      if m in small and anchor is not None:
        measured = anchor * 60 * CLOCK + (small[m]["first"] - small[anchor]["first"]) % WRAP
        if abs(measured - begin[m]) < CLOCK * (2 + m // 10):  # else the clock was set anew
          begin[m] = measured
    found = {}
    for m in every:
      if m in small:
        length = small[m]["times"][-1] + FRAME
      else:
        index = next((i for source in SOURCES if (i := self.playable(drive, m, source))), None)
        if index is None:
          continue
        length = len(index["sizes"]) * FRAME
      if m + 1 in begin and abs(begin[m] + length - begin[m + 1]) < CLOCK // 2:
        length = begin[m + 1] - begin[m]  # no gap in between, not even one of a thousandth of a second
      found[m] = [begin[m], length]
    return found

  def sound(self, drive: str) -> bytes:
    """How the sound of this drive is encoded. Empty: it has none."""
    for m in self.minutes(drive, "small"):
      index = self.playable(drive, m, "small")
      if index and index["sound"] and index["asc"]:
        return bytes.fromhex(index["asc"])
    return b""

  def stream(self, drive: str, view: str, quality: str) -> dict:
    """The minutes on one line without the ones that are missing, and the pieces they come in."""
    clock, asc = self.clock(drive), self.sound(drive)
    sources, others = QUALITIES[view][quality], QUALITIES[view]
    minutes, pieces, headers, known, at = [], [], [], {}, 0
    for m, (begin, length) in sorted(clock.items()):
      source = next((s for s in sources if self.playable(drive, m, s)), None)
      if source is None:
        continue
      index = self.playable(drive, m, source)
      if index is None:
        continue
      if index["config"] not in known:
        known[index["config"]] = len(headers)
        headers.append({"url": f"{m}/{source}/init.mp4?v={index['stamp'][1]}" + (f"&au={asc.hex()}" if asc else ""), "codec": index["codec"],
                        "width": index["width"], "height": index["height"]})
      minutes.append([m, begin / CLOCK, at / CLOCK, length / CLOCK, source])
      cuts = self.cuts(index)
      times = self.times(drive, m, index, length)
      for a, b in zip(cuts, cuts[1:]):
        start, end = times[a], times[b]
        pieces.append([round((at + start) / CLOCK, 5), round((end - start) / CLOCK, 5),
                       f"{m}/{source}/{a}-{b}.m4s?t={at}&e={length}&v={index['stamp'][1]}" + (f"&au={asc.hex()}" if asc else ""),
                       known[index["config"]], sum(index["sizes"][a:b])])
      at += length
    sizes = sum(p[4] for p in pieces)
    return {"view": view, "quality": quality, "seconds": at / CLOCK, "minutes": minutes, "headers": headers, "pieces": pieces,
            "sound": f"mp4a.40.{asc[0] >> 3}" if asc else "", "bitrate": round(8 * sizes / max(1, at / CLOCK)) + (36000 if asc else 0),
            "missing": [m for m in clock if m not in {x[0] for x in minutes}], "qualities": [q for q in others if q != "original"]}

  @staticmethod
  def cuts(index: dict) -> list:
    """Where the pieces begin: at the first keyframe after every six seconds."""
    count, found = len(index["sizes"]), [0]
    for key in index["keys"]:
      if key - found[-1] >= PIECE:
        found.append(key)
    if len(found) > 1 and count - found[-1] < FPS // 2:  # not a piece of a few pictures at the end
      found.pop()
    return [*found, count]

  def times(self, drive: str, minute: int, index: dict, length: int) -> list:
    """When each picture is due in its minute, and the end of the minute. The full-size cameras run in step with the small video."""
    count = len(index["sizes"])
    times = index.get("times")
    if times is None:
      small = self.playable(drive, minute, "small")
      times = small["times"] if small and len(small["times"]) == count else [min(i * FRAME, length - count + i) for i in range(count)]
    return [*times, max(length, times[-1] + 1)]

  # *** pieces ***

  def content(self, drive: str, minute: int, source: str, index: dict, a: int, b: int) -> list:
    if source == "small":
      return [v[2] for v in self.taken_apart(drive, minute)["video"][a:b]]
    offsets, hevc = index["offsets"], source.endswith("original")
    with open(self.path(drive, minute, source), "rb") as f:
      f.seek(offsets[a])
      data = f.read(offsets[b] - offsets[a])
    base = offsets[a]
    found = [sample(data[offsets[i] - base:offsets[i + 1] - base], hevc) for i in range(a, b)]
    if [len(c) for c in found] != index["sizes"][a:b]:
      raise Bad("the file has changed")
    return found

  def taken_apart(self, drive: str, minute: int) -> dict:
    path = self.path(drive, minute, "small")
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with self.lock:
      if key in self._minutes:
        self._minutes.move_to_end(key)
        return self._minutes[key]
    found = demux(path.read_bytes())
    with self.lock:
      self._minutes[key] = found
      while len(self._minutes) > 8:
        self._minutes.popitem(last=False)
    return found

  def sound_between(self, drive: str, minute: int, asc: bytes, begin: int, end: int, at: int, muted: tuple = (),
                    shift: int = 0) -> tuple:
    """The sound from begin to end of a minute that is at on the timeline: (duration, content) of each packet, and when the first starts, in samples.
    Silence where there is none, or a player would wait for it. muted: from when to when nothing may be heard, in the minute's time. A packet also holds a
    part of the 1024 samples after its own, so that the one before a muted part goes too: what is muted must not be in the file at all. shift: how much
    later the packets are due than their pictures, so that they go on in the same rhythm where a part of the video follows on another."""
    rate = sound_of(asc)[0]
    small = self.playable(drive, minute, "small")
    found = []
    if small and small["asc"] == asc.hex():
      packets = self.taken_apart(drive, minute)["sound"]
      reach, quiet = 2048 * CLOCK // rate, silence(asc)
      found = [(round((at + t + shift) * rate / CLOCK), quiet if any(t < b and t + reach > a for a, b in muted) else c)
               for t, c in packets if begin <= max(t + shift, 0) < end and at + t + shift >= 0]
    first, last = round((at + begin) * rate / CLOCK), round((at + end) * rate / CLOCK)
    lines, position = [], first
    if found and found[0][0] - first < 2048:
      position = found[0][0]
    for start, content in [*found, (last, None)]:
      while start - position >= 1024:
        lines.append([position, silence(asc)])
        position += 1024
      if content is not None:
        if lines and start < lines[-1][0] + 1024 and start <= lines[-1][0]:
          continue
        lines.append([start, content])
        position = start + 1024
    return [((lines[i + 1][0] - s) if i + 1 < len(lines) else 1024, c) for i, (s, c) in enumerate(lines)], (lines[0][0] if lines else first)

  def header(self, drive: str, minute: int, source: str, asc: bytes) -> bytes:
    index = self.playable(drive, minute, source)
    if index is None:
      raise Bad("not here")
    return init(index, asc)

  def piece(self, drive: str, minute: int, source: str, a: int, b: int, at: int, length: int, asc: bytes) -> bytes:
    index = self.playable(drive, minute, source)
    if index is None:
      raise Bad("not here")
    if not 0 <= a < b <= len(index["sizes"]) or b - a > 6 * PIECE:
      raise Bad("no such piece")
    times = self.times(drive, minute, index, length)
    keys = set(index["keys"])
    pictures = [(max(1, times[i + 1] - times[i]), i in keys, c) for i, c in zip(range(a, b), self.content(drive, minute, source, index, a, b))]
    sound, sound_start = self.sound_between(drive, minute, asc, times[a], times[b], at) if asc else ([], 0)
    return fragment((at + times[a]) // FRAME + 1, pictures, at + times[a], sound, sound_start)

  # *** playlists ***

  def playlist(self, stream: dict, prefix: str = "") -> str:
    """Apple's kind. Everything is on one timeline, so that no break has to be announced, except where the picture's own size changes."""
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", f"#EXT-X-TARGETDURATION:{int(max((p[1] for p in stream['pieces']), default=6) + 0.99999)}",
             "#EXT-X-PLAYLIST-TYPE:VOD",
             "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-INDEPENDENT-SEGMENTS"]
    header = None
    for _, seconds, url, which, _ in stream["pieces"]:
      if which != header:
        if header is not None:
          lines.append("#EXT-X-DISCONTINUITY")
        lines.append(f'#EXT-X-MAP:URI="{prefix}{stream["headers"][which]["url"]}"')
        header = which
      lines += [f"#EXTINF:{seconds:.5f},", prefix + url]
    return "\n".join([*lines, "#EXT-X-ENDLIST", ""])

  def master(self, drive: str, view: str) -> str:
    """Both H.264 sizes, for the phone to choose by its connection."""
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-INDEPENDENT-SEGMENTS"]
    seen = set()
    for quality in ("sd", "hd"):
      stream = self.stream(drive, view, quality)
      pieces = [p[2] for p in stream["pieces"]]
      if not pieces or tuple(pieces) in seen or (seen and len({h["codec"] for h in stream["headers"]}) + len(stream["headers"]) > 2):
        continue  # the same, or a mixture, whose breaks aren't where the other one has them
      seen.add(tuple(pieces))
      peak = max(round(8 * (p[4] / max(p[1], 0.05))) for p in stream["pieces"]) + 40000
      best = max(stream["headers"], key=lambda h: h["width"])
      codecs = ",".join(filter(None, (best["codec"], stream["sound"])))
      lines += [f'#EXT-X-STREAM-INF:BANDWIDTH={peak},AVERAGE-BANDWIDTH={stream["bitrate"]},' +
                f'CODECS="{codecs}",RESOLUTION={best["width"]}x{best["height"]},FRAME-RATE=20.000',
                f"{quality}.m3u8"]
    return "\n".join([*lines, ""])

  # *** one file ***

  def whole(self, drive: str, view: str, quality: str, begin: float = 0, end: float = 1e9) -> Whole:
    """begin and end in seconds of the drive. The last two are kept: a browser fetches one in many parts, and two hours take seconds to put in order."""
    stream = self.stream(drive, view, quality)
    key = (drive, view, quality, begin, end, tuple(p[2] for p in stream["pieces"]))  # the addresses say which version of each file it is
    with self.lock:
      if key in self._wholes:
        self._wholes.move_to_end(key)
        return self._wholes[key]
    found = Whole(self, drive, stream, begin, end)
    with self.lock:
      self._wholes[key] = found
      while len(self._wholes) > 2:
        self._wholes.popitem(last=False)
    return found

  def views(self, drive: str) -> dict:
    """How many minutes there are of each view, in each quality."""
    have = {source: set(self.minutes(drive, source)) for source in SOURCES}
    small = {view: have["small"] if view == "road" else have[f"{view}-sd"] for view in VIEWS}
    return {view: {"original": len(have[f"{view}-original"]), "hd": len(have[f"{view}-hd"]), "sd": len(small[view]),
                   "any": len(have[f"{view}-original"] | have[f"{view}-hd"] | small[view])} for view in VIEWS}


class Whole:
  """A drive, or a part of it, as one ordinary MP4 that is put together while it is sent. size and read() are enough for a browser to ask for any part."""

  def __init__(self, media: Media, drive: str, stream: dict, begin: float, end: float):
    self.media, self.drive = media, drive
    asc = media.sound(drive)
    self.asc = asc
    parts = []  # minute, source, index, pictures a to b, the minute's place on the new timeline, its length
    origin = None
    for m, starts, at, length, source in stream["minutes"]:
      if starts >= end or starts + length <= begin:
        continue
      index, ticks = media.playable(drive, m, source), round(length * CLOCK)
      if index is None:
        continue
      times, cuts = media.times(drive, m, index, ticks), media.cuts(index)
      if begin > starts or end < starts + length:
        a = max((k for k in index["keys"] if times[k] / CLOCK <= max(0.0, begin - starts) + 0.001), default=0)
        b = next((i for i, t in enumerate(times) if t / CLOCK >= end - starts), len(times) - 1)
        inner = [k for k in cuts if a < k < b]
        cuts = [a, *inner, b]
      at_ticks = round(at * CLOCK)
      if origin is None:
        origin = at_ticks + times[cuts[0]]
      parts += [(m, source, index, a, b, at_ticks - origin, times, ticks) for a, b in zip(cuts, cuts[1:]) if b > a]
    if not parts:
      raise Bad("nothing to play there")
    self.parts = parts
    entries, entry_of = [], {}
    durations, sizes, sync, chunks, sound_durations, sound_sizes, sound_chunks = [], [], [], [], [], [], []
    self.chunks = []  # where each part begins in the file's content, and how long it is
    where = number = 0
    self.sound_begins = None
    before = None  # where the sound was up to
    for m, _source, index, a, b, at, times, _ in parts:
      if index["config"] not in entry_of:
        entry_of[index["config"]] = len(entries) + 1
        entries.append(video_entry(index))
      keys = set(index["keys"])
      sync += [number + i - a + 1 for i in range(a, b) if i in keys]
      durations += [max(1, times[i + 1] - times[i]) for i in range(a, b)]
      sizes += index["sizes"][a:b]
      number += b - a
      length = sum(index["sizes"][a:b])
      chunks.append((where, b - a, entry_of[index["config"]]))
      size = length
      if asc:
        sound, starts = media.sound_between(drive, m, asc, times[a], times[b], at) if at + times[a] >= 0 else ([], 0)
        if sound:
          if self.sound_begins is None:
            self.sound_begins = max(0, starts)
          elif before is not None and sound_durations:
            sound_durations[-1] = max(1, sound_durations[-1] + starts - before)
          before = starts + sum(d for d, _ in sound)
          sound_chunks.append((where + length, len(sound), 1))
          sound_durations += [d for d, _ in sound]
          sound_sizes += [len(c) for _, c in sound]
          size += sum(len(c) for _, c in sound)
      self.chunks.append((where, size))
      where += size
    self.seconds = sum(durations) / CLOCK
    movie = round(self.seconds * 1000)
    first = parts[0][2]

    def moov(shift: int) -> bytes:
      tracks = [track(1, CLOCK, sum(durations), entries, tables(durations, sizes, chunks, shift, sync), first, movie)]
      if sound_sizes:
        rate = sound_of(asc)[0]
        tracks.append(track(2, rate, sum(sound_durations), [sound_entry(asc)], tables(sound_durations, sound_sizes, sound_chunks, shift, None), None, movie,
                            round(1000 * (self.sound_begins or 0) / rate)))
      return box(b"moov", movie_header(movie), *tracks)
    kind = box(b"ftyp", b"isom", struct.pack(">I", 512), b"isomiso2mp41")
    length = len(kind) + len(moov(0)) + 16
    self.head = kind + moov(length) + struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", where + 16)
    self.size = length + where

  def chunk(self, i: int) -> bytes:
    m, source, index, a, b, at, times, _ = self.parts[i]
    data = b"".join(self.media.content(self.drive, m, source, index, a, b))
    if self.asc:
      data += b"".join(c for _, c in self.media.sound_between(self.drive, m, self.asc, times[a], times[b], at)[0]) if at + times[a] >= 0 else b""
    if len(data) != self.chunks[i][1]:
      raise Bad("the file has changed")
    return data

  def read(self, start: int, end: int) -> Iterator:
    """The bytes from start up to end, in pieces."""
    if start < len(self.head):
      yield self.head[start:end]
    for i, (where, size) in enumerate(self.chunks):
      where += len(self.head)
      if where + size <= start or where >= end:
        continue
      yield self.chunk(i)[max(0, start - where):end - where]


class Joined:
  """Pieces that exist already, as one ordinary MP4 with its table of contents in front. As Whole: size and read() are all that a browser needs."""

  def __init__(self, headers: list, pieces: list, read):
    """headers: what comes before the pieces (init). pieces: which header each has, and what fragment_of() says of it. read(i): all bytes of a piece."""
    self.content, self.pieces = read, pieces
    entries, sizes_ = [], []
    sound_entry_ = rate = None
    for header in headers:
      for kind, a, b in boxes(header, *inside(header, b"moov")):
        if kind != b"trak":
          continue
        track_ = header[a:b]
        about = inside(track_, b"mdia", b"minf", b"stbl", b"stsd")
        entry = track_[about[0] + 8:about[1]]
        if entry[4:8] == b"mp4a":
          sound_entry_, rate = entry, struct.unpack_from(">I", track_, inside(track_, b"mdia", b"mdhd")[0] + 20)[0]
        else:
          entries.append(entry)
          sizes_.append(struct.unpack_from(">HH", entry, 32))
    durations, sizes, sync, chunks, sound_durations, sound_sizes, sound_chunks = [], [], [], [], [], [], []
    self.chunks = []
    where, begins, before = 0, None, None
    for which, about in pieces:
      sync += [len(sizes) + i + 1 for i, v in enumerate(about["video"]) if v[2]]
      durations += [v[0] for v in about["video"]]
      sizes += [v[1] for v in about["video"]]
      length = sum(v[1] for v in about["video"])
      chunks.append((where, len(about["video"]), which + 1))
      if about["sound"]:
        if begins is None:
          begins = about["sound_start"]
        elif before is not None:
          sound_durations[-1] = max(1, sound_durations[-1] + about["sound_start"] - before)
        before = about["sound_start"] + sum(s[0] for s in about["sound"])
        sound_chunks.append((where + length, len(about["sound"]), 1))
        sound_durations += [s[0] for s in about["sound"]]
        sound_sizes += [s[1] for s in about["sound"]]
        length += sum(s[1] for s in about["sound"])
      self.chunks.append((where, length))
      where += length
    if not sizes:
      raise Bad("nothing to play there")
    self.seconds = sum(durations) / CLOCK
    movie, size_ = round(self.seconds * 1000), {"width": sizes_[0][0], "height": sizes_[0][1]}

    def moov(shift: int) -> bytes:
      tracks = [track(1, CLOCK, sum(durations), entries, tables(durations, sizes, chunks, shift, sync), size_, movie)]
      if sound_sizes and sound_entry_ and rate:
        tracks.append(track(2, rate, sum(sound_durations), [sound_entry_], tables(sound_durations, sound_sizes, sound_chunks, shift, None), None, movie,
                            round(1000 * (begins or 0) / rate)))
      return box(b"moov", movie_header(movie), *tracks)
    kind = box(b"ftyp", b"isom", struct.pack(">I", 512), b"isomiso2mp41")
    length = len(kind) + len(moov(0)) + 16
    self.head = kind + moov(length) + struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", where + 16)
    self.size = length + where

  def read(self, start: int, end: int) -> Iterator:
    if start < len(self.head):
      yield self.head[start:end]
    for i, (where, size) in enumerate(self.chunks):
      where += len(self.head)
      if where + size <= start or where >= end:
        continue
      a, b = self.pieces[i][1]["content"]
      data = self.content(i)[a:b]
      if len(data) != size:
        raise Bad("the file has changed")
      yield data[max(0, start - where):end - where]


def tables(durations: list, sizes: list, chunks: list, shift: int, sync: list | None) -> bytes:
  runs: list = []
  for d in durations:
    if runs and runs[-1][1] == d:
      runs[-1][0] += 1
    else:
      runs.append([1, d])
  groups: list = []
  for i, (_, count, entry) in enumerate(chunks):
    if not groups or groups[-1][1:] != [count, entry]:
      groups.append([i + 1, count, entry])
  return (full_box(b"stts", 0, struct.pack(">I", len(runs)), b"".join(struct.pack(">II", *r) for r in runs))
          + (full_box(b"stss", 0, struct.pack(f">I{len(sync)}I", len(sync), *sync)) if sync is not None else b"")
          + full_box(b"stsc", 0, struct.pack(">I", len(groups)), b"".join(struct.pack(">III", *g) for g in groups))
          + full_box(b"stsz", 0, struct.pack(f">II{len(sizes)}I", 0, len(sizes), *sizes))
          + full_box(b"co64", 0, struct.pack(f">I{len(chunks)}Q", len(chunks), *(c[0] + shift for c in chunks))))


PIECE_NAME = re.compile(r"(\d{1,5})-(\d{1,5})\.m4s")
