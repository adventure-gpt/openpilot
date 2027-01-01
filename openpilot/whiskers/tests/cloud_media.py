"""Recordings for the tests of WhiskersCloud, made here: a real one shows where somebody was. Only the standard library."""
from __future__ import annotations

import bz2
import functools
import os
import shutil
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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


def qlog(stretches: list, begin: float, length: float, which: int = 128, presses: dict | None = None) -> bytes:
  """A small log (qlog.bz2) that only says whether openpilot was engaged, ten times a second: Event.selfdriveState as cereal writes it. Times are the
  device's own, in seconds, like those of the small video. test_cloud_media.py reads it with cereal.
  presses: stretches in which "gas", "brake" or "steering" were pressed, or the wheel was turned "left" or "right" (with their torque);
  then there is an Event.carState at each time as well."""
  out = []
  for i in range(round(10 * length)):
    t = begin + i / 10
    on = any(a - 0.001 <= t < b - 0.001 for a, b in stretches)
    event = struct.pack("<IHHQH6x", 0, 2, 1, round(t * 1e9), which)  # a pointer to two words of numbers and one pointer, and these numbers
    out.append(struct.pack("<II", 0, 5) + event + struct.pack("<IHHHBx4x", 0, 1, 0, 0, on))
    if presses is not None:
      now_ = {kind for kind, held in presses.items() if any(a - 0.001 <= t < b - 0.001 for a, b in held)}
      flags = (1 if "gas" in now_ else 0) + (2 if "brake" in now_ else 0) + (4 if now_ & {"steering", "left", "right"} else 0)
      torque = -200.0 if "right" in now_ else 200.0 if "left" in now_ else 0.0
      car = struct.pack("<IHHQH6x", 0, 2, 1, round(t * 1e9), 21)
      out.append(struct.pack("<II", 0, 7) + car + struct.pack("<IHHf4xB11xf", 0, 3, 0, 0.0, flags, torque))
  return bz2.compress(b"".join(out))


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


# *** real videos, for what ffmpeg has to read. Each picture says which camera's it is, by its color, and which one it is, by the bars at its top ***

COLORS = {"road": (176, 32, 32), "wide": (32, 144, 32), "cabin": (32, 32, 192)}
BARS = 12
QUIET: int = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)


def ffmpeg(program: str, *arguments: str, stdin: bytes | None = None) -> bytes:
  done = subprocess.run([program, "-nostdin" if stdin is None else "-hide_banner", "-v", "error", "-y", *arguments], input=stdin, capture_output=True,
                        timeout=120, creationflags=QUIET)
  if done.returncode:
    raise AssertionError(done.stderr.decode(errors="replace")[-600:])
  return done.stdout


def complete() -> str | None:
  """An ffmpeg that can make films and take them apart. openpilot's own comes first in its environment, but can't write h264 and draws no boxes."""
  for folder in [*os.environ.get("PATH", "").split(os.pathsep), "/usr/bin"]:
    program = shutil.which("ffmpeg", path=folder) if folder else None
    try:
      if program:
        for codec, kind in (("libx264", "h264"), ("libx265", "hevc")):
          ffmpeg(program, "-f", "lavfi", "-i", "color=s=128x128:r=20:d=0.1,drawbox=w=8:h=8", "-c:v", codec, "-f", kind, os.devnull)
        return program
    except (AssertionError, OSError, subprocess.TimeoutExpired):
      pass
  return None


def film(program: str, folder: Path, seconds: list, sound: bool = True, views: tuple = ("road", "wide", "cabin"), originals: tuple = (),
         copies: dict | None = None) -> None:
  """A drive as it is on the server: the small video, the compressed copies, and the originals of some cameras. seconds: how long each minute is. copies: what
  the encoder is told for "hd" and "sd", or they are only something like the real ones."""
  jobs = []
  for minute, length in enumerate(seconds):
    for view in views:
      sizes = [("hd", 480, 300, f"view/{minute}/{view}.hd.h264")]
      sizes += [("small", 352, 220, f"files/{minute}/qcamera.ts")] if view == "road" else [("sd", 352, 220, f"view/{minute}/{view}.sd.h264")]
      letter = {"road": "f", "wide": "e", "cabin": "d"}[view]
      sizes += [("original", 480, 300, f"files/{minute}/{letter}camera.hevc")] if view in originals else []
      for kind, width, height, name in sizes:
        color = "0x" + bytes(COLORS[view]).hex()
        bars = ",".join(f"drawbox=x={width * k // BARS}:y=0:w={width // BARS}:h={height // 2}:color=white:t=fill:"
                        + f"enable='mod(floor((n+{minute * 1200})/{1 << k}),2)'" for k in range(BARS))
        arguments = ["-f", "lavfi", "-i", f"color=c={color}:s={width}x{height}:r=20:d={length},{bars}"]
        if kind == "small" and sound:
          arguments += ["-f", "lavfi", "-i", f"sine=f=1000:r=16000:d={length}", "-c:a", "aac", "-b:a", "32k", "-ac", "1"]
        keys = {"small": 15, "original": 30}.get(kind, 60)
        codec = ["libx265", "-x265-params", f"keyint={keys}:min-keyint={keys}:scenecut=0:bframes=0:log-level=error"] if kind == "original" else \
                ["libx264", "-g", str(keys), "-sc_threshold", "0", "-bf", "0"]
        shape = ["-f", "mpegts", "-muxdelay", "0", "-muxpreload", "0", "-output_ts_offset", str(60 * minute + 5)] if kind == "small" else \
                ["-f", "hevc" if kind == "original" else "h264"]
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        how = copies[kind] if copies and kind in copies else ["-c:v", *codec, "-preset", "ultrafast"]
        jobs.append([*arguments, *how, "-pix_fmt", "yuv420p", "-threads", "2", *shape, str(target)])
  with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
    list(pool.map(lambda arguments: ffmpeg(program, *arguments), jobs))


@functools.lru_cache(None)  # the server has Python 3.8
def as_they_are(program: str) -> tuple:
  """Every picture once, whatever its time. The server's ffmpeg 4 only knows the old name of this, and ffmpeg 9 only the new one."""
  return ("-vsync", "0") if b"-fps_mode" not in ffmpeg(program, "-h", "full") else ("-fps_mode", "passthrough")


def seen(program: str, video: Path, box: tuple | None = None) -> list:
  """(camera, number) of each picture of a video, in a part of it: x, y, width, height. The camera is None where it is black."""
  cut = f"crop={box[2]}:{box[3]}:{box[0]}:{box[1]}," if box else ""
  data = ffmpeg(program, "-i", str(video), "-an", "-vf", f"{cut}scale={BARS * 8}:32:flags=area", *as_they_are(program), "-f",
                 "rawvideo", "-pix_fmt", "rgb24", "pipe:1")
  size, found = BARS * 8 * 32 * 3, []

  def at(picture: bytes, x: int, y: int) -> tuple:
    return tuple(picture[3 * (y * BARS * 8 + x):][:3])
  for i in range(0, len(data), size):
    picture = data[i:i + size]
    color = at(picture, BARS * 4, 26)
    near = min(COLORS, key=lambda c: sum(abs(a - b) for a, b in zip(color, COLORS[c])))  # noqa: B905 - Python 3.8
    which = sum(1 << k for k in range(BARS) if min(at(picture, 8 * k + 4, 6)) > 120)
    found.append((None if max(color) < 40 else near, which))
  return found


def loudness(program: str, video: Path, every: float = 0.25) -> list:
  """How loud each quarter of a second is, from 0 to 1."""
  data = ffmpeg(program, "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1")
  values, step = struct.unpack(f"<{len(data) // 2}h", data), round(16000 * every)
  return [max(map(abs, values[i:i + step])) / 32768 for i in range(0, len(values) - step // 2, step)]


def tracks(video: bytes) -> list:
  return [find(trak, "mdia", "hdlr")[0][8:12].decode() for trak in find(video, "moov", "trak")]
