#!/usr/bin/env python3
"""Makes the clips for the Improvements page of the agents page (ops/improvements.py), from a recipe that stays on this computer.

  python openpilot/tools/whiskers/pipeline/improvement_clips.py [--folder ~/whiskers-lab/improvements]

recipe.json is what the page shows, only that each clip says where it comes from ("from") instead of which file it is:

  {"kind": "real", "drive": "0000000e--3c650926a1", "start": 130, "end": 152}   the road camera, start and end in seconds of the drive's video
  {"kind": "loop", "trace": "x.npz", "drive": ..., "start": 600, "end": 700}    a run of longfix-tools/loop3.py, start and end in meters of the road: recorded
                                                                             pictures in the order in which the simulated car came by them
  {"kind": "film", "path": "x.mp4", "start": 0, "end": 9}                       a film of WhiskersSim
  {"kind": "compare", "drive": ..., "line": 11254.3, "back": 70, "what": "line", "runs": [{"name": "Your drive"}, {"name": "Before", "trace": "x.npz"}, ...]}
                                                                             the same piece of road, once for each run, one above the other and begun at the
                                                                             same place: "line" is that place, in meters driven since the drive began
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
ARCHIVE = Path("D:/WhiskersArchive")
WIDTH, FPS, SEGMENT = 640, 20, 1200  # a minute of a drive has 1200 pictures
MPH = 2.23694
BUMPER = 1.52  # meters from the camera to it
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
    if not folder.is_dir():  # only the archive has it
      folder = ARCHIVE / drive / "files" / str(n)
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
    path = LAB / "improvements" / "logs" / f"{drive[:8]}.npz"  # from the compact log: four values a second
  if not path.is_file():
    return None
  z = np.load(path)
  rows = z["rows"]
  d = {str(c): rows[:, i] for i, c in enumerate(z["cols"])}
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


def simulated(trace: str, drive: str) -> tuple[np.ndarray, dict[str, np.ndarray]]:
  """Which moment of the drive's video it was at, and everything the run wrote down."""
  z = np.load(LAB / trace)
  if str(z["drive"]) != drive:
    raise SystemExit(f"{trace} is of {z['drive']}")
  rows = z["rows"]
  r = {str(c): rows[:, i] for i, c in enumerate(z["cols"])}
  first = int(z["first"])
  begin = 0.0
  if first == 0:  # its clock starts with the driving model, a few seconds after the first picture
    log = recorded(drive)
    assert log is not None
    begin = float(np.interp(float(z["t0"]), log[1]["t"], log[0]))
  return first * 60 + begin + r["t_rec"], r


def loop(source: dict) -> Iterator[tuple[np.ndarray, float | None, str]]:
  seconds, r = simulated(source["trace"], source["drive"])
  at = np.rint(seconds * FPS).astype(int)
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


STRIP, GRAPH, HOLD = 180, 200, 2.5  # heights, and for how many seconds the end stays
RUNS = ((240, 244, 252), (255, 178, 62), (54, 214, 240))  # the drive, before, now
FEET = 3.28084


SIDE = 282  # the words' share of the width


def beside(picture: np.ndarray) -> Image.Image:
  """The whole width of the road next to the words, not below them."""
  wide = WIDTH - SIDE
  small = Image.fromarray(picture).resize((wide, wide * picture.shape[0] // picture.shape[1]), Image.Resampling.LANCZOS)
  top = (small.height - STRIP + 3) // 2
  return small.crop((0, top, wide, top + STRIP - 3))


def feet(m: float) -> str:
  return f"{abs(m) * FEET:.0f} ft"


def on_the_road(source: dict) -> tuple[list[dict], dict]:
  """The recorded drive, and runs of the software on its pictures. All of them begin at the same place."""
  log = recorded(source["drive"])
  assert log is not None
  seconds, d = log
  place = np.concatenate([[0], np.cumsum(d["v"][1:].clip(0) * np.diff(d["t"]).clip(0, 0.5))])  # meters driven
  mark = source.get("what", "line")
  line, back, beyond = source["line"] - (BUMPER if mark == "line" else 0), source["back"], source.get("beyond", 10)
  runs = []
  for one in source["runs"]:
    if "trace" in one:
      video, r = simulated(one["trace"], source["drive"])
      p, t, v = np.interp(video, seconds, place), r["t"], r["v"]
    else:
      video, p, t, v = seconds, place, d["t"], d["v"]
    begin, end = int(np.argmax(p > line - back)), int(np.argmax(p > line + beyond)) or len(p) - 1
    still = np.flatnonzero(v[begin:end] * MPH < 0.5)
    if len(still):
      end = begin + int(still[0])
    clock = np.arange(t[begin], t[end], 1 / FPS)
    mph, to = np.interp(clock, t, v) * MPH, line - np.interp(clock, t, p)
    if len(still):
      ends = f"Stops {feet(to[-1])} {'past' if to[-1] < 0 else 'before'} the {mark}"
    else:
      ends = f"Rolls through, {mph.min():.0f} mph" if mark == "line" else f"Goes on, {mph.min():.0f} mph at least"
    slow = np.cumsum(mph < 10) / FPS
    runs.append({"name": one["name"], "kind": "SIM" if "trace" in one else "REAL DRIVE", "at": np.rint(np.interp(clock, t, video) * FPS).astype(int),
                 "v": mph, "x": -to, "stands": bool(len(still)), "ends": ends, "says": [f"{s:.1f} s under 10 mph" for s in slow],
                 "where": [f"{feet(m)} {'past' if m < 0 else 'to'} the {mark}" for m in to]})  # fmt: skip
  pictures = road(source["drive"], int(min(r["at"].min() for r in runs)), int(max(r["at"].max() for r in runs)))
  for r in runs:
    r["pictures"] = [pictures[min(int(k), max(pictures))] for k in r["at"]]
  return runs, {"from": -back, "to": beyond, "mark": 0.0, "called": mark, "title": "Speed in mph on the same piece of road"}


def in_the_simulator(source: dict) -> tuple[list[dict], dict]:
  """The same drawn scene with several versions, as WhiskersSim filmed and measured them."""
  runs, thing = [], source.get("thing", "")
  for one in source["runs"]:
    film_, z = LAB / one["path"], np.load((LAB / one["path"]).with_suffix(".npz"))
    m = json.loads(film_.with_suffix(".json").read_text(encoding="utf-8"))["metrics"]
    first = float(source.get("start", 0))
    clock = np.arange(first, min(float(source.get("end", 99)), float(z["t"][-1])), 1 / FPS)
    mph, s = np.interp(clock, z["t"], z["v"]) * MPH, np.interp(clock, z["t"], z["s"])
    gap = z["gap"][np.searchsorted(z["t"], clock).clip(0, len(z["t"]) - 1)]
    stop = m["stops"][0] if m["stops"] else None
    if m["collision"]:
      ends = f"Hits it, {m['impact_mph']:.0f} mph faster"
    elif stop:
      ends = f"Stops {feet(stop['stood_before_m'])} before the line" if stop["stood_before_m"] else f"Drives through at {stop['slowest_near_mph']:.0f} mph"
    elif source["result"] == "lane":
      ends = f"Leaves its lane by {feet(m['line_least_m'])}" if m["line_least_m"] < 0 else "Stays in its lane"
    else:
      ends = f"Stops {feet(m['closest_m'])} behind it" if m["slowest_mph"] < 1 else f"Stays {feet(m['closest_m'])} away"
    room = np.minimum(z["line_left"], z["line_right"])[np.searchsorted(z["t"], clock).clip(0, len(z["t"]) - 1)]
    if source["result"] == "lane":
      where = [("" if np.isnan(r) else f"{feet(r)} {'outside' if r < 0 else 'to the edge of'} the lane") for r in room]
    else:
      where = [f"{feet(g)} to the {thing}" if g == g else "" for g in gap] if thing else [""] * len(clock)
    runs.append({"name": one["name"], "kind": "SIM", "v": mph, "x": s, "stands": bool(mph[-1] < 1), "ends": ends, "where": where, "says": [""] * len(clock),
                 "pictures": cut_film(film_, first)})  # fmt: skip
  first, last = min(r["x"][0] for r in runs), max(r["x"][-1] for r in runs) + 3
  return runs, {"from": first, "to": last, "mark": None, "called": "", "title": "Speed in mph along the same road"}


def cut_film(path: Path, first: float) -> list[np.ndarray]:
  return list(decoded(["-i", str(path), "-vf", f"trim={first},setpts=PTS-STARTPTS,crop=960:540:0:0,scale={WIDTH}:360,fps={FPS}"], 360))


def compare(source: dict) -> Iterator[bytes]:
  """One film of several runs: only what begins at the same place and runs at the same time can be compared by eye. The speeds are drawn below."""
  runs, axis = (in_the_simulator if "result" in source else on_the_road)(source)
  most = max(float(r["v"].max()) for r in runs) + 3
  large, middle, small = (ImageFont.truetype(str(FONT), s) for s in (50, 21, 18))
  height, span = STRIP * len(runs) + GRAPH, axis["to"] - axis["from"]
  x = lambda m: 44 + (m - axis["from"]) / span * (WIDTH - 60)  # noqa: E731
  y = lambda mph: height - 30 - mph / most * (GRAPH - 62)  # noqa: E731
  below = Image.new("RGB", (WIDTH, height), (5, 9, 22))
  draw = ImageDraw.Draw(below)
  for mph in range(0, int(most) + 1, 10):
    draw.line((44, y(mph), WIDTH - 16, y(mph)), fill=(38, 50, 84), width=1)
    draw.text((36, y(mph)), str(mph), font=small, fill=(180, 191, 216), anchor="rm")
  draw.text((44, STRIP * len(runs) + 14), axis["title"], font=small, fill=(180, 191, 216), anchor="lm")
  zero = axis["mark"] if axis["mark"] is not None else axis["from"]
  step = 100 if span * FEET > 260 else 50
  for ft in range(-10 * step, 60 * step, step):
    if ft and x(zero + ft / FEET) > 60 and x(zero + ft / FEET) < WIDTH - 30:
      draw.text((x(zero + ft / FEET), height - 14), f"{abs(ft)} ft", font=small, fill=(180, 191, 216), anchor="mm")
  if axis["mark"] is not None:
    draw.line((x(axis["mark"]), y(most) + 6, x(axis["mark"]), y(0)), fill=(255, 90, 110), width=3)
    draw.text((x(axis["mark"]), height - 14), axis["called"], font=small, fill=(255, 140, 155), anchor="mm")
  for k in range(max(len(r["v"]) for r in runs) + round(HOLD * FPS)):
    image = below.copy()
    draw = ImageDraw.Draw(image)
    for n, r in enumerate(runs):
      i, above, done = min(k, len(r["v"]) - 1), STRIP * n, k >= len(r["v"])
      image.paste(beside(r["pictures"][min(i, len(r["pictures"]) - 1)]), (SIDE, above))
      draw.rectangle((0, above, 7, above + STRIP - 3), fill=RUNS[n + 3 - len(runs)])
      wide = draw.textlength(r["kind"], font=small)
      draw.rounded_rectangle((18, above + 8, 32 + wide, above + 32), 6, fill=COLORS[r["kind"]])
      draw.text((25, above + 20), r["kind"], font=small, fill=(5, 9, 22), anchor="lm")
      draw.text((18, above + 48), r["name"], font=middle, fill="white", anchor="lm")
      mph = 0 if done and r["stands"] else r["v"][i]
      draw.text((18, above + 112), f"{mph:.0f}", font=large, fill="white", anchor="ls")
      draw.text((26 + draw.textlength(f"{mph:.0f}", font=large), above + 111), "mph", font=middle, fill=(180, 191, 216), anchor="ls")
      draw.text((18, above + 134), r["ends"] if done else r["where"][i], font=small, fill=RUNS[n + 3 - len(runs)] if done else "white", anchor="lm")
      draw.text((18, above + 158), r["says"][i], font=small, fill="white", anchor="lm")
      if i:
        draw.line([(x(m), y(s)) for m, s in zip(r["x"][: i + 1], r["v"][: i + 1], strict=True)], fill=RUNS[n + 3 - len(runs)], width=4)
      px, py = x(r["x"][i]), y(mph)
      draw.ellipse((px - 6, py - 6, px + 6, py + 6), fill=RUNS[n + 3 - len(runs)])
    yield image.tobytes()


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
  source = clip["from"]
  files = [f for one in (source, *source.get("runs", [])) if (f := one.get("path") or one.get("trace"))]
  times = [(LAB / f).stat().st_mtime for f in files]
  key = json.dumps([name, clip.get("line"), source, times if len(times) > 1 else times[0] if times else 0], sort_keys=True)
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
  if source["kind"] == "compare":
    kind = "SIM" if "result" in source else "REAL DRIVE + SIM"
    frames = list(compare(source))
  else:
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
