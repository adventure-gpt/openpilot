"""Recordings for the tests of WhiskersCloud, made here: a real one shows where somebody was. Only the standard library."""
from __future__ import annotations

import struct

SPS = bytes.fromhex("67640015acb2010857d49808800000030080000014078b1724")  # 526x330, as in qcamera.ts
PPS = bytes.fromhex("68ebc3cb22c0")
VPS_HEVC = bytes.fromhex("40010c01ffff01600000030090000003000003003f928090")
SPS_HEVC = bytes.fromhex("42010101600000030090000003000003003fa004220151d49964a924caf0168080000003008000000a04")
PPS_HEVC = bytes.fromhex("4401c172b46240")
START = b"\0\0\0\1"
CLOCK = 90000


def pes(kind: int, time: int, body: bytes) -> bytes:
  time %= 1 << 33
  stamp = bytes([0x21 | (time >> 30 & 7) << 1, time >> 22 & 0xFF, 1 | (time >> 15 & 0x7F) << 1, time >> 7 & 0xFF, 1 | (time & 0x7F) << 1])
  length = len(body) + 8 if kind != 0xE0 else 0
  return b"\0\0\1" + bytes([kind]) + struct.pack(">H", length) + b"\x80\x80\x05" + stamp + body


def packets(pid: int, payload: bytes, counters: dict) -> bytes:
  out, first = [], True
  while payload:
    piece, payload = payload[:184], payload[184:]
    counters[pid] = (counters.get(pid, -1) + 1) % 16
    fill = 184 - len(piece)
    adaptation = b"" if not fill else b"\0" if fill == 1 else bytes([fill - 1, 0]) + b"\xff" * (fill - 2)
    out.append(bytes([0x47, (0x40 if first else 0) | pid >> 8, pid & 0xFF, (0x30 if fill else 0x10) | counters[pid]]) + adaptation + piece)
    first = False
  return b"".join(out)


def picture(i: int, key: bool, size: int = 300, minute: int = 0) -> bytes:
  return bytes([0x65 if key else 0x41, 0x88 if key else 0x9A]) + bytes([1 + (i * 7 + k + minute) % 250 for k in range(size)])


def qcamera(minute: int = 0, frames: int = 1200, start: float = 3000.0, sound: bool = True, size: int = 300) -> bytes:
  """A minute as loggerd writes it: its clock runs on from the one before."""
  counters: dict = {}
  first = round((start + 60 * minute) * CLOCK)
  pat = b"\0" + bytes.fromhex("00b00d0001c100000001e1f0") + b"\0" * 4
  streams = bytes.fromhex("1be100f000") + (bytes.fromhex("0fe101f000") if sound else b"")
  pmt = b"\0" + b"\x02" + struct.pack(">H", 0xB000 | 9 + len(streams) + 4) + bytes.fromhex("0001c10000e100f000") + streams + b"\0" * 4
  out = [packets(0, pat, counters), packets(0x1F0, pmt, counters)]
  seconds, heard = frames / 20, 0
  for i in range(frames):
    key = i % 15 == 0
    body = START + b"\x09\xf0" + (START + SPS + START + PPS if key else b"") + START + picture(i, key, size, minute)
    out.append(packets(0x100, pes(0xE0, first + i * CLOCK // 20, body), counters))
    while sound and heard * 0.064 - 0.064 <= (i + 1) / 20 and heard * 0.064 < seconds + 0.064:
      frame = bytes([heard % 200 + 1]) * 40
      adts = bytes([0xFF, 0xF1, 0x60, 0x40, (len(frame) + 7) >> 3, ((len(frame) + 7) & 7) << 5 | 0x1F, 0xFC])
      out.append(packets(0x101, pes(0xC0, first + round((heard * 0.064 - 0.064) * CLOCK), adts + frame), counters))
      heard += 1
  return b"".join(out)


def hevc(frames: int = 1200, size: int = 900) -> bytes:
  out = []
  for i in range(frames):
    if i % 30 == 0:
      out.append(START + VPS_HEVC + START + SPS_HEVC + START + PPS_HEVC)
    out.append(START + bytes([38 if i % 30 == 0 else 2, 1, 0xAF]) + bytes([1 + (i + k) % 250 for k in range(size)]))
  return b"".join(out)


def h264(frames: int = 1200, size: int = 500) -> bytes:
  return b"".join((START + SPS + START + PPS if i % 60 == 0 else b"") + START + picture(i, i % 60 == 0, size) for i in range(frames))


def boxes(data: bytes, at: int = 0, end: int | None = None):
  """(kind, content) of each box."""
  end = len(data) if end is None else end
  while at < end:
    size, kind = struct.unpack_from(">I4s", data, at)
    head = 8
    if size == 1:
      size, head = struct.unpack_from(">Q", data, at + 8)[0], 16
    assert size >= head and at + size <= end, (kind, size)
    yield kind.decode(), data[at + head:at + size]
    at += size


def find(data: bytes, *path: str) -> list:
  found = [data]
  for kind in path:
    found = [content for part in found for k, content in boxes(part) if k == kind]
  return found
