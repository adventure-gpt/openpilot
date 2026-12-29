"""The video of a moment, and what the car did around it. From the archive's small road video, without re-encoding and without the cabin's sound."""

from __future__ import annotations

import functools
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.pipeline import archive, facts, hosts
from openpilot.tools.whiskers.pipeline.dream import HOME, places
from openpilot.tools.whiskers.pipeline.facts import DT, Signals, num

BEFORE, AFTER = 9.0, 7.0  # s
CLIPS = HOME / "clips"
CURVES = {
  "v": 3,
  "a": 2,
  "plan_accel": 2,
  "m_accel": 2,
  "set_speed": 2,
  "lead_d": 1,
  "line_l": 2,
  "line_r": 2,
  "line_l_p": 2,
  "line_r_p": 2,
  "stop_d": 1,
  "limit": 2,
  "curvature": 5,
}
SWITCHES = ("long_on", "lat_on", "gas", "brake", "steer_pressed", "blinker_l", "blinker_r", "plan_stop")


def small_video(drive: str, minute: int) -> Path | None:
  """The minute's small video: from the archive, or else from WhiskersCloud."""
  try:
    path = archive.root() / drive / "files" / str(minute) / "qcamera.ts"
    if path.is_file():
      return path
  except archive.NotReady:
    pass
  kept = HOME / "video" / drive / f"{minute}.ts"
  if kept.is_file():
    return kept
  host = hosts.oracle()
  if host is None:
    return None
  try:
    data = host.raw(f"{host.reader}cat {host.drives}/{drive}/files/{int(minute)}/qcamera.ts", timeout=60)
  except (hosts.Unreachable, RuntimeError):
    return None
  kept.parent.mkdir(parents=True, exist_ok=True)
  kept.write_bytes(data)
  return kept


def clip(drive: str, minute: int, second: float, again: bool = False) -> Path | None:
  """An .mp4 from nine seconds before a moment to seven after it. None without the video."""
  out = CLIPS / drive / f"{minute}-{second:04.1f}.mp4"
  if out.is_file() and not again:
    return out
  exe = shutil.which("ffmpeg")
  if exe is None:
    return None
  start, end = minute * 60 + second - BEFORE, minute * 60 + second + AFTER
  start = max(start, 0.0)
  parts = {m: small_video(drive, m) for m in range(int(start // 60), int(end // 60) + 1)}
  if parts.get(minute) is None:
    return None
  first = int(start // 60)
  if parts.get(first) is None:  # the minute before is missing
    first, start = minute, minute * 60.0
  use = [parts[m] for m in range(first, int(end // 60) + 1) if parts.get(m) is not None]
  out.parent.mkdir(parents=True, exist_ok=True)
  partial = out.with_suffix(".partial.mp4")
  # the clock of the video goes on from one minute to the next, so the files can be read as one
  done = subprocess.run(
    [exe, "-nostdin", "-v", "error", "-y", "-threads", "1", "-ss", f"{start - first * 60:.2f}", "-i", "concat:" + "|".join(p.as_posix() for p in use)]
    + ["-t", f"{end - start:.2f}", "-map", "0:v:0", "-an", "-c", "copy", "-movflags", "+faststart", str(partial)],
    capture_output=True,
    timeout=60,
    creationflags=hosts.NO_WINDOW | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
  )
  if done.returncode or not partial.is_file() or partial.stat().st_size < 5000:
    partial.unlink(missing_ok=True)
    return None
  os.replace(partial, out)
  return out


@functools.lru_cache(maxsize=3)
def _signals(folder: Path, drive: str, _changed: int) -> Signals | None:
  """A drive is read once for all the moments that somebody looks at."""
  arrays, _ = facts.load(folder)
  if not arrays:
    return None
  s = Signals(arrays)
  places.add_to(s, drive)
  return s


def around(drive: str, t: float, before: float = BEFORE, after: float = AFTER, signals: Path | None = None) -> dict | None:
  """The signals around a moment, for the page: no positions in it."""
  folder = (signals or hosts.HOME / "signals") / drive
  s = _signals(folder, drive, max((p.stat().st_mtime_ns for p in folder.glob("*.npz")), default=0))
  if s is None:
    return None
  a, b = max(int((t - before) / DT), 0), min(int((t + after) / DT), s.n)
  if a >= b:
    return None

  def column(x: np.ndarray, digits: int) -> list:
    return [num(value, digits) for value in x[a:b]]

  out: dict = {"start": round(a * DT - t, 1), "dt": DT}
  out |= {name: column(getattr(s, name), digits) for name, digits in CURVES.items() if np.isfinite(getattr(s, name)[a:b]).any()}
  out |= {name: s.on(name)[a:b].astype(int).tolist() for name in SWITCHES}
  return out
