#!/usr/bin/env python3
"""Makes the clips for the Improvements page of the agents page (ops/improvements.py), from a recipe that stays on this computer.

  python openpilot/tools/whiskers/pipeline/improvement_clips.py [--folder ~/whiskers-lab/improvements]

recipe.json is what the page shows, only that each clip says where it comes from ("from") instead of which file it is:

  {"kind": "real", "drive": "0000000e--3c650926a1", "start": 130, "end": 152}   the road camera, start and end in seconds of the drive's video
  {"kind": "loop", "trace": "x.npz", "drive": ..., "start": 600, "end": 700}    a run of longfix-tools/loop3.py, start and end in meters of the road: recorded
                                                                             pictures in the order in which the simulated car came by them
  {"kind": "film", "path": "x.mp4", "start": 0, "end": 9}                       a film of WhiskersSim
  {"kind": "picture", "path": "x.png"}

Every clip says on its picture what it is, SIM or REAL DRIVE, so that it still does in full screen. No sound. The cabin camera is never read.
Needs numpy, Pillow and ffmpeg. Few threads, low priority: a game may be running.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

LAB = Path.home() / "whiskers-lab"
WIDTH, FPS, SEGMENT = 640, 20, 1200  # a minute of a drive has 1200 pictures
MPH = 2.23694
FONT = Path("C:/Windows/Fonts/segoeuib.ttf")
COLORS = {"SIM": (236, 60, 196), "REAL DRIVE": (240, 244, 252)}
LOW = {"creationflags": 0x00004000} if sys.platform == "win32" else {}  # BELOW_NORMAL_PRIORITY_CLASS


def decoded(command: list[str], height: int) -> Iterator[np.ndarray]:
  size = WIDTH * height * 3
  p = subprocess.Popen(["ffmpeg", "-v", "error", "-threads", "3", *command, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE,
                       stdin=subprocess.DEVNULL, bufsize=size, **LOW)  # fmt: skip
  assert p.stdout is not None
  while len(raw := p.stdout.read(size)) == size:
    yield np.frombuffer(raw, np.uint8).reshape(height, WIDTH, 3)
  p.stdout.close()
  p.wait()


def road(drive: str, first: int, last: int) -> dict[int, np.ndarray]:
  """Pictures of a drive by their number. The full recording where it is here, else the small one."""
  out = {}
  for n in range(first // SEGMENT, last // SEGMENT + 1):
    folder = LAB / "drives" / f"{drive}--{n}"
    a, b = max(first - n * SEGMENT, 0), min(last - n * SEGMENT, SEGMENT - 1)
    full = folder / "fcamera.hevc"
    source = ["-f", "hevc", "-r", str(FPS), "-i", str(full)] if full.is_file() else ["-i", str(folder / "qcamera.ts")]
    # by number, not by time: seeking in these files gives pictures from seconds away
    cut = f"select='between(n,{a},{b})',scale={WIDTH}:402:flags=lanczos,crop={WIDTH}:400"
    for i, picture in enumerate(decoded([*source, "-vf", cut, "-fps_mode", "passthrough", "-frames:v", str(b - a + 1)], 400)):
      out[n * SEGMENT + a + i] = picture
  if len(out) < last - first:
    raise SystemExit(f"{drive}: only {len(out)} of {last - first + 1} pictures from {first} on")
  return out


@cache
def recorded(drive: str) -> tuple[np.ndarray, dict[str, np.ndarray]] | None:
  """Time in the drive's video, and speed, who drove and pedals then. None if nobody has taken them out of the log yet."""
  path = LAB / "drives" / "work" / f"{drive[:8]}.npz"
  if not path.is_file():
    return None
  z = np.load(path)
  d = {str(c): z["rows"][:, i] for i, c in enumerate(z["cols"])}
  n = d["n"].astype(int)
  begins = {k: d["t"][np.argmax(n == k)] for k in np.unique(n)}
  begins[0] = begins[1] - 60  # the log is there before the first picture's number
  return np.array([k * 60 + t - begins[k] for k, t in zip(n, d["t"], strict=True)]), d


def real(source: dict) -> Iterator[tuple[np.ndarray, float | None, str]]:
  first, last = round(source["start"] * FPS), round(source["end"] * FPS)
  pictures, log = road(source["drive"], first, last), recorded(source["drive"])
  for k in sorted(pictures):
    if log is None:
      yield pictures[k], None, source.get("note", "")
      continue
    t, d = log
    i = min(int(np.searchsorted(t, k / FPS)), len(t) - 1)
    who = "WhiskersPilot drives" if d["long"][i] else "driver brakes" if d["brake"][i] else "driver on the gas" if d["gas"][i] else "driver drives"
    yield pictures[k], float(d["v"][i]) * MPH, who


def loop(source: dict) -> Iterator[tuple[np.ndarray, float | None, str]]:
  z = np.load(LAB / source["trace"])
  if str(z["drive"]) != source["drive"]:
    raise SystemExit(f"{source['trace']} is of {z['drive']}")
  r = {str(c): z["rows"][:, i] for i, c in enumerate(z["cols"])}
  first = int(z["first"])
  begin = 0.0
  if first == 0:  # its clock starts with the driving model, a few seconds after the first picture
    log = recorded(source["drive"])
    assert log is not None
    begin = float(np.interp(float(z["t0"]), log[1]["t"], log[0]))
  at = np.rint((first * 60 + begin + r["t_rec"]) * FPS).astype(int)
  rows = np.flatnonzero((r["S"] >= source["start"]) & (r["S"] <= source["end"]))
  pictures = road(source["drive"], int(at[rows].min()), int(at[rows].max()))
  for i in rows:
    v = float(r["v"][i]) * MPH
    says = "stands still" if v < 0.3 else "brakes" if r["a"][i] < -0.25 else ""
    yield pictures[min(int(at[i]), max(pictures))], v, says


def film(source: dict) -> Iterator[tuple[np.ndarray, float | None, str]]:
  """Without its view from above, which nobody can read on a phone, and with our words over its title."""
  a, b = source.get("start", 0), source.get("end", 60)
  cut = f"trim={a}:{b},setpts=PTS-STARTPTS,crop=960:540:0:0,scale={WIDTH}:360,fps={FPS}"
  for picture in decoded(["-i", str(LAB / source["path"]), "-vf", cut], 360):
    yield picture, None, ""


def written(picture: np.ndarray, kind: str, line: str, speed: float | None, says: str) -> bytes:
  big, middle, small = (ImageFont.truetype(str(FONT), s) for s in (46, 19, 16))
  image = Image.fromarray(picture).convert("RGB")
  shade = Image.new("L", image.size, 0)
  draw, height = ImageDraw.Draw(shade), image.size[1]
  draw.rectangle((0, 0, WIDTH, 38), fill=170)
  if speed is not None:
    draw.rectangle((0, height - 62, WIDTH, height), fill=130)
  image.paste((5, 9, 22), mask=shade)
  draw = ImageDraw.Draw(image)
  wide = draw.textlength(kind, font=middle)
  draw.rounded_rectangle((8, 6, 24 + wide, 32), 6, fill=COLORS[kind])
  draw.text((16, 19), kind, font=middle, fill=(5, 9, 22), anchor="lm")
  draw.text((34 + wide, 19), line, font=small, fill=(240, 244, 252), anchor="lm")
  if speed is not None:
    draw.text((14, height - 12), f"{speed:.0f}", font=big, fill="white", anchor="ls")
    x = 22 + draw.textlength(f"{speed:.0f}", font=big)
    draw.text((x, height - 13), "mph", font=middle, fill=(180, 191, 216), anchor="ls")
    draw.text((x + 52, height - 13), says, font=middle, fill="white", anchor="ls")
  return image.tobytes()


def keep(media: Path, name: str, content: bytes, suffix: str) -> str:
  file = f"{name}-{hashlib.sha256(content).hexdigest()[:10]}{suffix}"
  if not (media / file).is_file():
    (media / f"{file}.new").write_bytes(content)
    os.replace(media / f"{file}.new", media / file)
  return file


def webp(image: Image.Image, quality: int) -> bytes:
  image.save(out := io.BytesIO(), "WEBP", quality=quality, method=6)
  return out.getvalue()


def make(media: Path, name: str, clip: dict, before: dict[str, dict]) -> dict:
  """The words that aren't on the picture may change without making it anew."""
  file = clip["from"].get("path") or clip["from"].get("trace")
  key = json.dumps([name, clip.get("line"), clip["from"], (LAB / file).stat().st_mtime if file else 0], sort_keys=True)
  made = before.get(key)
  if made is None or not all((media / made[k]).is_file() for k in ("src", "poster") if k in made):
    made = before[key] = render(media, name, clip)
  return {k: v for k, v in clip.items() if k not in ("from", "line")} | made


def render(media: Path, name: str, clip: dict) -> dict:
  source = clip["from"]
  if source["kind"] == "picture":
    image = Image.open(LAB / source["path"]).convert("RGB")
    image.thumbnail((1080, 1080))
    return {"kind": "SCREEN", "width": image.width, "height": image.height, "poster": keep(media, name, webp(image, 82), ".webp")}
  kind = "REAL DRIVE" if source["kind"] == "real" else "SIM"
  frames = [written(p, kind, clip["line"], v, s) for p, v, s in {"real": real, "loop": loop, "film": film}[source["kind"]](source)]
  height = len(frames[0]) // WIDTH // 3
  made = media / f"{name}.making.mp4"
  raw = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{height}", "-r", str(FPS), "-i", "-"]
  small = ["-an", "-c:v", "libx264", "-threads", "3", "-preset", "slow", "-crf", "28", "-maxrate", "900k", "-bufsize", "1800k", "-profile:v", "high"]
  fast = ["-pix_fmt", "yuv420p", "-g", "40", "-map_metadata", "-1", "-movflags", "+faststart"]  # starts before it is all there
  subprocess.run(["ffmpeg", "-v", "error", "-y", *raw, *small, *fast, str(made)], input=b"".join(frames), check=True, **LOW)
  content = made.read_bytes()
  made.unlink()
  k = min(round(source.get("poster", 0.5) * len(frames)), len(frames) - 1)
  poster = Image.frombytes("RGB", (WIDTH, height), frames[k])
  print(f"{name}: {len(frames) / FPS:.1f} s, {len(content) / 1e6:.2f} MB", flush=True)
  return {"kind": kind, "width": WIDTH, "height": height, "seconds": round(len(frames) / FPS, 1), "bytes": len(content),
          "src": keep(media, name, content, ".mp4"), "poster": keep(media, name, webp(poster, 72), ".webp")}  # fmt: skip


def main() -> None:
  p = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
  p.add_argument("--folder", type=Path, default=LAB / "improvements")
  folder = p.parse_args().folder
  recipe = json.loads((folder / "recipe.json").read_text(encoding="utf-8"))
  media = folder / "media"
  media.mkdir(exist_ok=True)
  known = folder / "made.json"
  before = json.loads(known.read_text(encoding="utf-8")) if known.is_file() else {}
  with ThreadPoolExecutor(4) as pool:
    for item in recipe["items"]:
      for g, group in enumerate(item.get("groups", [])):
        group["clips"] = [pool.submit(make, media, f"{item['id']}-{g + 1}-{c + 1}", clip, before) for c, clip in enumerate(group["clips"])]
    for item in recipe["items"]:
      for group in item.get("groups", []):
        group["clips"] = [f.result() for f in group["clips"]]
  known.write_text(json.dumps(before, indent=1), encoding="utf-8")
  new = folder / "improvements.json.new"
  new.write_text(json.dumps(recipe, indent=1), encoding="utf-8")
  os.replace(new, folder / "improvements.json")
  used = {c[k] for i in recipe["items"] for g in i.get("groups", []) for c in g["clips"] for k in ("src", "poster") if k in c}
  for old in media.iterdir():  # only what this made before
    if old.name not in used and old.suffix in (".mp4", ".webp"):
      old.unlink()
  print(f"{len(recipe['items'])} improvements, {len(used)} files, {sum((media / u).stat().st_size for u in used) / 1e6:.1f} MB")


if __name__ == "__main__":
  main()
