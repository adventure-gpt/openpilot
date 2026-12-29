#!/usr/bin/env python3
"""Simulated drives, in the files loggerd would write, to try the drives screen and the desktop sync without a car.

  python openpilot/tools/whiskers/fake_drives.py add             a dozen drives where this device keeps its own
  python openpilot/tools/whiskers/fake_drives.py add --root out/
  python openpilot/tools/whiskers/fake_drives.py remove          take exactly those away again

The pictures say SIMULATED and carry the number of the picture as a bar code. The full-resolution files are empty but have a real one's size; they
take no space.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

try:
  import ffmpeg
  FFMPEG = os.path.join(ffmpeg.BIN_DIR, "ffmpeg")
except ImportError:  # WhiskersCloud's checks run without openpilot's own packages
  FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

WIDTH, HEIGHT, FPS = 526, 330, 20  # loggerd's qcamera
HORIZON = 140
BITS, BLOCK = 16, 10  # the bar code
NAME = re.compile(r"[0-9a-f]{8}--fa4ed41e[0-9a-f]{2}--\d+")
FULL_SIZES = {"fcamera.hevc": 75_000_000, "ecamera.hevc": 75_000_000, "rlog.zst": 9_000_000, "qlog.zst": 600_000}

#        sky at the top, at the horizon, grass, asphalt, lines
LOOKS = {"day": ((88, 140, 205), (196, 214, 226), (92, 122, 62), (112, 112, 116), (236, 236, 230)),
         "dusk": ((38, 42, 92), (236, 142, 88), (52, 58, 44), (70, 66, 76), (214, 200, 180)),
         "night": ((6, 8, 18), (20, 24, 42), (12, 16, 14), (34, 34, 40), (178, 178, 170)),
         "rain": ((118, 126, 134), (158, 164, 168), (74, 88, 70), (82, 86, 92), (200, 204, 206))}
#        when it ended (days ago, hour), how many minutes, look
DRIVES = ((0, 17.7, 3.4, "dusk"), (0, 8.1, 24.2, "day"), (1, 21.3, 11.6, "night"), (1, 17.9, 26.0, "dusk"), (1, 8.2, 23.8, "rain"), (3, 13.5, 64.5, "day"),
          (4, 18.0, 27.1, "dusk"), (6, 22.6, 8.3, "night"), (9, 12.2, 41.7, "rain"), (12, 9.4, 0.4, "day"), (20, 15.0, 18.9, "day"))


def pictures(count: int, look: str, first: int = 0):
  """A straight road at 15 m/s, as RGB."""
  from PIL import Image, ImageDraw
  sky, haze, grass, asphalt, line = (np.array(color, np.float32) for color in LOOKS[look])
  picture = np.empty((HEIGHT, WIDTH, 3), np.uint8)
  picture[:HORIZON] = (sky + (haze - sky) * np.linspace(0, 1, HORIZON)[:, None] ** 1.5)[:, None]
  label = Image.new("L", (90, 14))
  ImageDraw.Draw(label).text((0, 0), "SIMULATED", fill=255)
  picture[10:24, 12:102] = np.maximum(picture[10:24, 12:102], np.asarray(label)[..., None] // 5 * 4)

  below = np.arange(HORIZON, HEIGHT) - HORIZON + 1.5
  distance = 330 / below[:, None]
  side = (np.arange(WIDTH) - WIDTH / 2) * distance / 260
  part = np.select([np.abs(np.abs(side) - 1.8) < 0.08, np.abs(np.abs(side) - 5.6) < 0.09, np.abs(side) < 6.2], [2, 3, 1], 0)
  # each part's color over 12 m of road, darker and lighter so that it visibly moves
  phase = np.arange(120)
  wave = np.where(phase // 30 % 2 == 0, 1.05, 0.95)[:, None]
  colors = np.stack((grass * wave, asphalt * (1 + (wave - 1) / 3), np.where((phase < 40)[:, None], line, asphalt), np.broadcast_to(line, (120, 3))))
  fade = np.clip(distance / 130, 0, 1)[..., None]
  colors = np.clip(colors, 0, 255).astype(np.float32)
  rng = np.random.default_rng(1)
  grain = rng.normal(0, 2.0, (HEIGHT - HORIZON, WIDTH, 1)).astype(np.float32)
  for n in range(first, first + count):
    travelled = n / FPS * 15
    road = colors[part, ((distance + travelled) % 12 * 10).astype(np.int32) % 120]
    picture[HORIZON:] = np.clip(road * (1 - fade) + haze * fade + grain, 0, 255)
    size = int(40 + 9 * np.sin(n / 90))  # the car ahead
    x, y = WIDTH // 2 + int(5 * np.sin(n / 60)) - size // 2, HORIZON + 26
    picture[y:y + size * 3 // 4, x:x + size] = (44, 48, 58)
    picture[y + 4:y + size // 3, x + 5:x + size - 5] = (92, 106, 122)
    for lamp in (x + 2, x + size - 10):
      picture[y + size // 3 + 2:y + size // 3 + 8, lamp:lamp + 8] = (226, 40, 40)
    for bit in range(BITS):
      left = 12 + bit * BLOCK
      picture[HEIGHT - 12 - BLOCK:HEIGHT - 12, left:left + BLOCK] = 235 if n >> bit & 1 else 16
    yield picture


def number_of(luma: np.ndarray) -> int:
  """The number in the bar code of a picture, from its brightness."""
  y = HEIGHT - 12 - BLOCK // 2
  return sum(1 << bit for bit in range(BITS) if luma[y - 2:y + 2, 12 + bit * BLOCK + 3:12 + bit * BLOCK + 7].mean() > 128)


def write_video(path: Path, seconds: float, look: str = "day", first: int = 0, started: float = 1000.0) -> None:
  """As loggerd's qcamera.ts: its size, rate, bitrate and keyframes, and times that count from the start of the device."""
  command = [FFMPEG, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "pipe:0", "-c:v",
             "libx264", "-preset", "veryfast", "-bf", "0", "-g", "15", "-b:v", "256k", "-maxrate", "256k", "-bufsize", "256k", "-pix_fmt", "yuv420p",
             "-output_ts_offset", str(started), "-f", "mpegts", "-y", str(path)]
  with subprocess.Popen(command, stdin=subprocess.PIPE) as process:
    assert process.stdin is not None
    for picture in pictures(round(seconds * FPS), look, first):
      process.stdin.write(picture.tobytes())
  assert process.returncode == 0


def cut_video(path: Path, short: Path, seconds: float) -> None:
  count = str(round(seconds * FPS))
  subprocess.check_call([FFMPEG, "-nostdin", "-v", "error", "-copyts", "-i", str(path), "-c", "copy", "-frames:v", count, "-f", "mpegts", "-y", str(short)])


def write_drive(root: Path, name: str, videos: list[tuple[Path, float]], ended: float, full: bool = True) -> None:
  """videos: a finished video for each minute, and its length in seconds"""
  end = ended - sum(seconds for _, seconds in videos)
  for i, (video, seconds) in enumerate(videos):
    end += seconds
    folder = root / f"{name}--{i}"
    folder.mkdir(parents=True)
    shutil.copyfile(video, folder / "qcamera.ts")
    for file, size in FULL_SIZES.items() if full else ():
      with open(folder / file, "wb") as f:
        f.truncate(int(size * seconds / 60))
    for file in folder.iterdir():
      os.utime(file, (end, end))


def add(root: Path) -> list[str]:
  names = []
  now = time.time()  # noqa: TID251
  today = time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))
  with tempfile.TemporaryDirectory(dir=root) as folder:
    made = {(look, 60.0): Path(folder) / f"{look}.ts" for look in LOOKS}
    with ProcessPoolExecutor(min(len(made), max(1, (os.cpu_count() or 1) // 2))) as pool:
      list(pool.map(write_video, made.values(), [60.0] * len(made), LOOKS))
    for _, _, minutes, look in DRIVES:
      rest = round(minutes % 1 * 60, 1)
      if rest and (look, rest) not in made:
        made[look, rest] = Path(folder) / f"{look}{rest}.ts"
        cut_video(made[look, 60.0], made[look, rest], rest)
    for i, (days, hour, minutes, look) in enumerate(reversed(DRIVES)):
      lengths = [60.0] * int(minutes) + [s for s in [round(minutes % 1 * 60, 1)] if s]
      names.append(f"{i:08x}--fa4ed41e{i:02x}")
      write_drive(root, names[-1], [(made[look, seconds], seconds) for seconds in lengths], min(today - days * 86400 + hour * 3600, now - 600))
  return names


def remove(root: Path) -> int:
  folders = [folder for folder in root.iterdir() if NAME.fullmatch(folder.name) and folder.is_dir()]
  for folder in folders:
    shutil.rmtree(folder)
  return len(folders)


def main() -> int:
  from openpilot.common.hardware.hw import Paths
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("command", choices=("add", "remove"))
  parser.add_argument("--root", type=Path, default=Path(Paths.log_root()))
  args = parser.parse_args()
  args.root.mkdir(parents=True, exist_ok=True)
  print(f"{remove(args.root)} simulated minutes removed from {args.root}")
  if args.command == "add":
    print("\n".join(add(args.root)))
  return 0


if __name__ == "__main__":
  sys.exit(main())
