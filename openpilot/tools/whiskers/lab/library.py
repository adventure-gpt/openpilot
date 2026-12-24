"""Finding drives, logs and pictures on this computer, for the lab's tools.

The tools read whatever layout a drive came in: lab/pull_drives.py ($WHISKERS_LAB/drives/<drive>--<minute>/), the dashcam sync
(<date> (<drive>)/000.ts), or public test segments (<route>/<minute>/). Everything they write stays on this computer, next to the drives.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

LAB = Path(os.environ.get("WHISKERS_LAB", Path.home() / "whiskers-lab"))
LOG_NAMES = ("rlog.zst", "rlog.bz2", "rlog")  # never qlog: it keeps only one in ten of what these tools read
ROAD_VIDEOS = ("qcamera.ts", "fcamera.hevc", "video.mp4")  # for looking at pictures, the small one first
DASHCAM_MINUTE = re.compile(r"(\d{3,})\.ts")
MINUTE_FOLDER = re.compile(r"(.+--.+)--(\d+)")
RAW_FPS = 20  # loggerd's .hevc files carry no times of their own


@dataclass
class Minute:
  """One logged minute of a drive: a folder with a log and maybe video."""
  folder: Path
  drive: str
  number: int
  log: Path | None = None
  video: dict[str, Path] = field(default_factory=dict)  # "road", "wide", "small"


def drive_of(folder: Path, root: Path) -> tuple[str, int]:
  """The drive a segment folder belongs to, and its minute."""
  if m := MINUTE_FOLDER.fullmatch(folder.name):
    return m[1], int(m[2])
  if folder.name.isdigit() and folder != root:
    return folder.parent.name, int(folder.name)
  return folder.name, 0


def minutes(root: Path) -> list[Minute]:
  """Every segment folder under root (or root itself) that has a log or road video, in order."""
  root = Path(root)
  out = []
  folders = [root] + sorted(p for p in root.rglob("*") if p.is_dir()) if root.is_dir() else []
  for folder in folders:
    log = next((folder / n for n in LOG_NAMES if (folder / n).is_file()), None)
    video = {kind: folder / n for kind, n in (("road", "fcamera.hevc"), ("wide", "ecamera.hevc"), ("small", "qcamera.ts")) if (folder / n).is_file()}
    if log is None and not video:
      continue
    drive, number = drive_of(folder, root)
    out.append(Minute(folder, drive, number, log, video))
  return sorted(out, key=lambda m: (m.drive, m.number))


def drives(root: Path) -> dict[str, list[Minute]]:
  out: dict[str, list[Minute]] = {}
  for minute in minutes(root):
    out.setdefault(minute.drive, []).append(minute)
  return out


def drive_folder(parts: list[Minute]) -> Path:
  """Where what is about a whole drive goes: the folder that is the drive's alone, else its first minute's."""
  parents = {m.folder.parent for m in parts}
  if len(parents) == 1 and next(iter(parents)).name == parts[0].drive:
    return next(iter(parents))
  return parts[0].folder


def videos(root: Path) -> list[tuple[Path, str, int]]:
  """(road video, drive, minute) for searching: one per minute, and never the camera that looks into the car."""
  found: dict[tuple[str, int], Path] = {}
  for m in minutes(root):
    for name in ROAD_VIDEOS:
      if (m.folder / name).is_file():
        found[(m.drive, m.number)] = m.folder / name
        break
  root = Path(root)
  for path in sorted(root.rglob("*.ts")):  # the dashcam sync's copies
    if DASHCAM_MINUTE.fullmatch(path.name):
      drive = path.parent.name
      if "(" in drive:
        drive = drive.rsplit("(", 1)[1].rstrip(")")
      found.setdefault((drive, int(path.stem)), path)
  return [(path, drive, minute) for (drive, minute), path in sorted(found.items())]


def ffmpeg() -> str:
  if exe := shutil.which("ffmpeg"):
    return exe
  raise SystemExit("ffmpeg isn't installed: sudo apt install ffmpeg")


def video_size(path: Path) -> tuple[int, int]:
  out = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True, errors="replace").stderr
  if m := re.search(r"Video:[^\n]*?\b(\d{2,5})x(\d{2,5})\b", out):
    return int(m[1]), int(m[2])
  raise ValueError(f"no video in {path}")


def _decode(path: Path, pix_fmt: str, size: int, before: tuple[str, ...] = (), after: tuple[str, ...] = ()) -> Iterator[bytes]:
  rate = ("-framerate", str(RAW_FPS)) if path.suffix == ".hevc" else ()
  command = [ffmpeg(), "-v", "error", *before, *rate, "-i", str(path), *after, "-f", "rawvideo", "-pix_fmt", pix_fmt, "-"]
  process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
  assert process.stdout is not None
  try:
    while len(data := process.stdout.read(size)) == size:
      yield data
  finally:
    process.kill()
    process.communicate()


def planes(path: Path) -> Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]:
  """Every frame as (y, u, v)."""
  w, h = video_size(path)
  for data in _decode(path, "yuv420p", w * h * 3 // 2, after=("-fps_mode", "passthrough")):
    flat = np.frombuffer(data, dtype=np.uint8)
    y = flat[:w * h].reshape(h, w)
    u = flat[w * h:w * h * 5 // 4].reshape(h // 2, w // 2)
    v = flat[w * h * 5 // 4:].reshape(h // 2, w // 2)
    yield y, u, v


def pictures(path: Path, every: float = 1.0) -> Iterator[tuple[float, np.ndarray]]:
  """(seconds into the file, RGB picture), one every `every` seconds."""
  w, h = video_size(path)
  for i, data in enumerate(_decode(path, "rgb24", w * h * 3, after=("-vf", f"fps={1 / every}:round=up"))):
    yield i * every, np.frombuffer(data, dtype=np.uint8).reshape(h, w, 3)


def picture_at(path: Path, seconds: float) -> np.ndarray | None:
  for _, picture in pictures_from(path, seconds):
    return picture
  return None


def pictures_from(path: Path, seconds: float) -> Iterator[tuple[float, np.ndarray]]:
  w, h = video_size(path)
  for i, data in enumerate(_decode(path, "rgb24", w * h * 3, after=("-ss", f"{max(seconds, 0):.2f}"))):
    yield seconds + i / RAW_FPS, np.frombuffer(data, dtype=np.uint8).reshape(h, w, 3)


def jpeg(rgb: np.ndarray, width: int = 320) -> bytes:
  """A small JPEG of a picture, for the pages the tools write."""
  h, w = rgb.shape[:2]
  return subprocess.run([ffmpeg(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-i", "-", "-vf", f"scale={width}:-2",
                         "-frames:v", "1", "-f", "image2", "-c:v", "mjpeg", "-q:v", "5", "-"], input=rgb.tobytes(), capture_output=True, check=True).stdout


def write_json(path: Path, value) -> None:
  """All of it or nothing, so that a stopped run never leaves half a file."""
  path.parent.mkdir(parents=True, exist_ok=True)
  partial = path.with_name(path.name + ".partial")
  partial.write_text(json.dumps(value, indent=1))
  os.replace(partial, path)


def ask_to_download(what: str, size: str, yes: bool, here: bool) -> None:
  """The only thing these tools get from the internet is a model, once, and only with a yes."""
  if here or yes:
    return
  print(f"This needs {what} ({size}), downloaded once. Nothing about your drives is sent.")
  if input("Download it now? [y/N] ").strip().lower() not in ("y", "yes"):
    raise SystemExit("not downloaded")
