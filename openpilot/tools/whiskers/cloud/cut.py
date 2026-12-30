"""Video in a chosen format: which cameras, how they are arranged, size, codec, quality, sound, and from when to when. docs/whiskerspilot/SHARE.md

media.py only repacks what was recorded. Here ffmpeg makes new pictures, three seconds at a time and only when somebody wants to see them, and media.py
packs those in the same way. So a format plays wherever a drive plays, can begin and end at any picture, and nothing outside of what was chosen is in it.

Nothing is made that is there already. A format of one camera that looks like a compressed copy of encode.py gets the pictures of that copy as they are:
its keyframes are where pieces begin, so only the first piece of a part, up to the next keyframe, is made anew. And an arrangement of several cameras can be
watched before it is made: tracks() offers each camera as such a video of its own, and the browser puts them where they belong.

  recipe   what to make, checked by recipe(). It travels in addresses, as spec_of() writes it, so that the PC with the archive needs no list of formats
  part     from when to when, checked by part(): start and end, and "then", the parts after that one. What lies between them isn't in the video
  Cut      a recipe for a drive, worked out: its pieces, and when each is due
  Kitchen  runs ffmpeg: in this process, or in the one of encode.py, which Far asks over a socket. The pages' own process has no room for it
  Cutter   what the servers use

cache/<drive>/cut/<key>/<minute>-<from>-<to>-<cameras>.cut is a piece: a line of JSON, then its pictures as in an MP4. Only the standard library, and
Python 3.8.
"""
# ruff: noqa: B905, RUF007 - the server has Python 3.8, without zip(strict) and pairwise
from __future__ import annotations

import base64
import bisect
import hashlib
import json
import math
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

try:
  from openpilot.tools.whiskers.cloud import media
  from openpilot.tools.whiskers.cloud.store import DRIVE, MB, Refused, read_json, write_json
  from openpilot.tools.whiskers.cloud.story import Stories
except ImportError:  # on the server, where this folder is all there is
  import media  # ty: ignore[import-not-found]
  from store import DRIVE, MB, Refused, read_json, write_json  # ty: ignore[import-not-found]
  from story import Stories  # ty: ignore[import-not-found]

CLOCK, FPS = media.CLOCK, media.FPS
CAMERAS = tuple(media.VIEWS)
LAYOUTS = ("single", "pip", "side", "stack", "grid")
CODECS, RATES, FITS, CORNERS = ("h264", "hevc"), (20, 10, 5), ("fill", "fit"), ("bottom-right", "bottom-left", "top-right", "top-left")
SIDE, AREA = (160, 2560), 1920 * 1200  # the most that every phone plays
QUALITY, KBPS, INSET = (18, 36), (150, 20000), (15, 45)
MUTED_PARTS = PARTS = 40
WHEN = ("start", "end", "then", "muted")  # of a recipe: which part of the drive, and what is heard of it. The rest is the format
SHAPE = (1928, 1208)  # of every camera
STEP = 3 * FPS  # pictures of a piece. They begin at the same places in every cut of a minute, so that moving an end makes only one piece anew
# up to which width which recordings are good enough, in the order in which they are taken
ENOUGH = ((540, ("small", "sd", "hd", "original")), (700, ("sd", "hd", "original", "small")), (1540, ("hd", "original", "sd", "small")),
          (1e9, ("original", "hd", "sd", "small")))
# the compressed copies of encode.py: how wide they are, and x264's quality, where lower is better. Their pieces and those made here play as one video only
# if both are made in the same way, so what x264 is told about them stands here
COPIES = {"hd": (1280, 25), "sd": (640, 26)}
GROUP = STEP  # pictures from keyframe to keyframe. A piece begins at one, except the first
SHORTEST = FPS  # a piece that would be shorter goes with its neighbor
ROUNDED = CLOCK // 1000  # times come in thousandths of a second
VERSION = 1  # changes when the same recipe gives other pictures
LONGEST = 180  # seconds that ffmpeg may take for a piece
CACHE = 600 * MB
THREADS = 2  # of ffmpeg for a piece, for each camera and for the video. The decoders of an old ffmpeg take turns, so that one alone leaves processors idle
GENTLY: int = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)  # on Windows, where the archive is
SOCKET = "cut.sock"
NOW, SOON, LATER = 0, 1, 2  # somebody waits for it, they will in a moment, or it is for a link or a file
ALIVE = 90.0  # seconds that a video is still made after somebody last asked how far it is


def gently() -> list:
  if os.name != "posix":
    return []
  return [*(["nice", "-n", "19"] if shutil.which("nice") else []), *(["ionice", "-c", "3"] if shutil.which("ionice") else [])]


# *** recipes ***

def number(value, low: float, high: float, what: str):
  if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
    raise Refused(400, f"{what} has to be between {low} and {high}.")
  return value


def one_of(value, allowed: tuple, what: str):
  if not isinstance(value, (str, int)) or isinstance(value, bool) or value not in allowed:
    raise Refused(400, f"{what} has to be one of: {', '.join(map(str, allowed))}.")
  return value


def recipe(value) -> dict:
  """Everything that decides what a video looks and sounds like, checked and in a fixed form. Refused, in words for people, if it can't be made."""
  if not isinstance(value, dict):
    raise Refused(400, "That isn't a video format.")
  cameras = value.get("cameras", ["road"])
  if not isinstance(cameras, list) or not cameras or any(not isinstance(c, str) or c not in CAMERAS for c in cameras) or len(set(cameras)) != len(cameras):
    raise Refused(400, "Choose at least one camera, each only once.")
  layout = one_of(value.get("layout", "single"), LAYOUTS, "The layout")
  if layout == "single":
    cameras = cameras[:1]
  sizes = []
  for name, what in (("width", "The width"), ("height", "The height")):
    size = number(value.get(name, {"width": 1280, "height": 800}[name]), *SIDE, what)
    if size != int(size) or size % 2:
      raise Refused(400, f"{what} has to be an even number.")
    sizes.append(int(size))
  if sizes[0] * sizes[1] > AREA:
    raise Refused(400, "That is larger than phones can play. 1920 by 1200, or as many pixels in another shape, is the most.")
  kbps = value.get("kbps") or 0
  return {"layout": layout, "cameras": list(cameras), "width": sizes[0], "height": sizes[1],
          "fps": one_of(value.get("fps", FPS), RATES, "Pictures per second"), "codec": one_of(value.get("codec", "h264"), CODECS, "The codec"),
          "quality": int(number(value.get("quality", 24), *QUALITY, "The quality")), "kbps": int(number(kbps, *KBPS, "The data rate")) if kbps else 0,
          "fit": one_of(value.get("fit", "fill"), FITS, "The fit"), "corner": one_of(value.get("corner", "bottom-right"), CORNERS, "The corner"),
          "inset": int(number(value.get("inset", 28), *INSET, "The small pictures' width")), "sound": bool(value.get("sound", True))}


def ranges(value, most: int, many: str, wrong: str) -> list:
  """Pairs of seconds, in order and without overlap."""
  if not isinstance(value, list) or len(value) > most:
    raise Refused(400, many)
  found: list = []
  for pair in sorted(p if isinstance(p, list) and len(p) == 2 and all(isinstance(x, (int, float)) for x in p) else [0, 0] for p in value):
    a, b = (round(float(number(x, 0, 1e6, "The time")), 3) for x in pair)
    if b <= a:
      raise Refused(400, wrong)
    if found and a <= found[-1][1]:
      found[-1][1] = max(b, found[-1][1])
    else:
      found.append([a, b])
  return found


def part(value: dict) -> dict:
  """From when to when, in seconds of the drive, and where nothing may be heard. "then" are the further parts of a video that leaves something out. A program
  from before there were any doesn't look at it and shows the first part alone, never what was left out."""
  start, end = (round(float(number(value.get(name) or 0, 0, 1e6, "The time")), 3) for name in ("start", "end"))
  if end and end - start < 1 / FPS:
    raise Refused(400, "The end has to come after the start.")
  muted = ranges(value.get("muted") or [], MUTED_PARTS, f"At most {MUTED_PARTS} parts can be muted.", "A muted part has to end after it starts.")
  then = value.get("then") or []
  if not then:
    return {"start": start, "end": end, "muted": muted}
  if not end:
    raise Refused(400, "The first part needs an end.")
  if not isinstance(then, list) or len(then) >= PARTS:
    raise Refused(400, f"A video can have at most {PARTS} parts.")
  found = ranges([[start, end], *then], PARTS, f"A video can have at most {PARTS} parts.", "Each part has to end after it starts.")
  if any(b - a < 1 / FPS for a, b in found):
    raise Refused(400, "Each part has to end after it starts.")
  first, *rest = found
  return {"start": first[0], "end": first[1], "muted": muted, **({"then": rest} if rest else {})}


def parts_of(value: dict) -> list:
  """All parts of a recipe. The end is 0 if it goes on to the end of the drive."""
  return [[value["start"], value["end"]], *value.get("then", [])]


def whole_recipe(value) -> dict:
  return {**recipe(value), **part(value)}


def spec_of(value: dict) -> str:
  """A recipe as a part of an address."""
  return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).decode().rstrip("=")


def from_spec(spec: str) -> dict:
  try:
    value = json.loads(base64.b64decode(spec + "=" * (-len(spec) % 4), altchars=b"-_", validate=True))
  except (ValueError, RecursionError):
    raise Refused(400, "That isn't a video format.") from None
  return whole_recipe(value)


def pictures_of(value: dict) -> dict:
  """The part of a recipe that the pictures depend on."""
  return {name: v for name, v in value.items() if name != "sound" and name not in WHEN}


def key_of(pictures: dict) -> str:
  return hashlib.sha256(f"{VERSION} {json.dumps(pictures, sort_keys=True)}".encode()).hexdigest()[:20]


def copy_of(pictures: dict) -> str:
  """Which compressed copy already is what this asks for, or nothing. New pictures are made from that copy anyway and would only lose something."""
  if len(pictures["cameras"]) == 1 and pictures["codec"] == "h264" and pictures["fps"] == FPS and not pictures["kbps"]:
    for name, (width, quality) in COPIES.items():
      height = width * SHAPE[1] / SHAPE[0]
      if pictures["width"] == width and abs(pictures["height"] - height) <= height / 100 and pictures["quality"] <= quality + 1:
        return name if name == "hd" or pictures["cameras"] != ["road"] else ""  # the road has no small copy
  return ""


def copy_options(name: str) -> list:
  return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(COPIES[name][1]), "-bf", "0", "-g", str(GROUP), "-sc_threshold", "0"]


def hides(value: dict) -> bool:
  """Whether a format cuts off more than the rim of a camera's picture. Who only has a link must not get the camera's own video then."""
  return value["fit"] == "fill" and any(abs(w * SHAPE[1] / (h * SHAPE[0]) - 1) > 0.03 for _, _, _, w, h in tiles(value))


def track_of(value: dict, camera: str) -> dict:
  """The recipe of one camera of an arrangement, as large as it is needed there. The sound is with the first one."""
  width = next(w for c, _, _, w, _ in tiles(value) if c == camera)
  wide, quality = COPIES["sd" if camera != "road" and width <= 700 else "hd"]
  return {**value, "layout": "single", "cameras": [camera], "width": wide, "height": wide * 5 // 8, "quality": quality, "codec": "h264", "fps": FPS, "kbps": 0,
          "fit": "fill", "sound": value["sound"] and camera == value["cameras"][0]}


def even(value: float) -> int:
  return int(value) // 2 * 2


def tiles(value: dict) -> list:
  """Where each camera's picture goes: (camera, x, y, width, height). web/formats.js has the same rules, for what is shown while somebody arranges it."""
  width, height, cameras = value["width"], value["height"], value["cameras"]
  layout, count = value["layout"], len(cameras)
  if count == 1 or layout == "single":
    return [(cameras[0], 0, 0, width, height)]
  if layout in ("side", "stack"):
    edges = [even((width if layout == "side" else height) * i // count) for i in range(count)] + [width if layout == "side" else height]
    return [(c, a, 0, b - a, height) if layout == "side" else (c, 0, a, width, b - a) for c, a, b in zip(cameras, edges, edges[1:])]
  if layout == "grid":  # the first one large, the others in a row below it
    top = even(height * 2 // 3)
    edges = [even(width * i // (count - 1)) for i in range(count - 1)] + [width]
    return [(cameras[0], 0, 0, width, top), *((c, a, top, b - a, height - top) for c, a, b in zip(cameras[1:], edges, edges[1:]))]
  wide = even(width * value["inset"] // 100)
  high = min(even(wide * SHAPE[1] // SHAPE[0]), even(height * 45 // 100))
  margin = even(min(width, height) * 2 // 100)
  down, across = value["corner"].split("-")
  y = margin if down == "top" else even(height - high - margin)
  ends = {"left": margin, "right": even(width - wide - margin)}
  other = "left" if across == "right" else "right"
  return [(cameras[0], 0, 0, width, height), *((c, ends[side], y, wide, high) for c, side in zip(cameras[1:], (across, other)))]


def data_rate(value: dict) -> int:
  """About how many bits a second it takes: what was asked for, or what drives took so far."""
  if value["kbps"]:
    return 1000 * value["kbps"]
  area = value["width"] * value["height"]
  bits = 0.085 * 2 ** ((23 - value["quality"]) / 6) * (1024000 / area) ** 0.2 * (FPS / value["fps"]) ** 0.4
  return round(area * value["fps"] * bits * (0.75 if value["codec"] == "hevc" else 1))


# *** ffmpeg ***

def scaled(source: tuple, box: tuple, fill: bool) -> tuple:
  """How large a camera's picture becomes so that it fills its place, or fits into it."""
  ratio = (max if fill else min)(box[0] / source[0], box[1] / source[1])
  width, height = (max(2, round(side * ratio / 2) * 2) for side in source)
  return (max(width, box[0]), max(height, box[1])) if fill else (min(width, box[0]), min(height, box[1]))


def encoder_options(value: dict) -> list:
  """The same headers for every piece, so that they play as one: neither codec may put anything about the piece itself in them."""
  rate = ["-b:v", f"{value['kbps']}k", "-maxrate", f"{value['kbps'] * 3 // 2}k", "-bufsize", f"{value['kbps']}k"] if value["kbps"] else []
  if value["codec"] == "hevc":
    options = "bframes=0:keyint=250:scenecut=0:pools=none:frame-threads=1:log-level=error:repeat-headers=1:info=0"
    return ["-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *(rate or ["-crf", str(value["quality"])]), "-x265-params", options, "-f", "hevc"]
  return ["-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-pix_fmt", "yuv420p", "-bf", "0", "-g", "250", "-sc_threshold", "0",
          "-threads", str(THREADS), *(rate or ["-crf", str(value["quality"])]), "-x264-params", "stitchable=1", "-f", "h264"]


def chain(value: dict, inputs: list, count: int) -> str:
  """inputs: (box, size of its pictures, how many of them come before the first one that is wanted, and how many are wanted) of each camera there is.
  [s0] and so on have a tiny first picture of each, if there is one."""
  fps, step, fill = value["fps"], FPS // value["fps"], value["fit"] == "fill"
  found, last = [f"color=c=black:s={value['width']}x{value['height']}:r={fps}:d={count / fps + 1:.2f},format=yuv420p[b0]"], "b0"
  for i, ((x, y, width, height), source, before, wanted) in enumerate(inputs):
    w, h = scaled(source, (width, height), fill)
    crop = f",crop={width}:{height}" if fill and (w, h) != (width, height) else ""
    x, y = x + (0 if fill else even((width - w) // 2)), y + (0 if fill else even((height - h) // 2))
    found.append(f"[{i}:v]trim=start_frame={before}:end_frame={before + wanted},select='not(mod(n\\,{step}))',setpts=N/({fps}*TB),"
                 + f"scale={w}:{h}:flags=bicubic{crop},setsar=1,format=yuv420p,split[c{i}][t{i}];[t{i}]select='eq(n\\,0)',scale=2:2[s{i}]")
    found.append(f"[{last}][c{i}]overlay={x}:{y}:eof_action=repeat[b{i + 1}]")
    last = f"b{i + 1}"
  return ";".join([*found, f"[{last}]setsar=1,format=yuv420p[out]"])


class Failed(Exception):
  """ffmpeg couldn't make it."""


class Kitchen:
  """Makes pieces, a few at once, and what somebody waits for first."""

  def __init__(self, videos: media.Media, ffmpeg: str | None = None, at_once: Callable = lambda: 2):
    self.media, self.ffmpeg, self.at_once = videos, ffmpeg or shutil.which("ffmpeg"), at_once
    self.changed = threading.Condition()
    self.waiting: list = []  # [level, number] of each that waits for its turn
    self.running = self.number = 0
    self.making: dict = {}  # target -> what went wrong, or None while it is being made
    self.watching = -1e9  # when somebody last waited for a piece, or was about to

  def place(self, drive: str, pictures: dict, minute: int, a: int, b: int, there: str) -> Path:
    return self.media.cache / drive / "cut" / key_of(pictures) / f"{minute}-{a}-{b}-{there}.cut"

  def head_place(self, pictures: dict) -> Path:
    if pictures.get("copy"):
      return self.media.cache / "heads" / f"copy-{pictures['copy']}.json"
    return self.media.cache / "heads" / f"{key_of({**pictures, 'cameras': [], 'layout': ''})}.json"

  def turn(self, level: int) -> None:
    with self.changed:
      self.number += 1
      me = [level, self.number]
      self.waiting.append(me)
      while min(self.waiting) != me or self.running >= max(1, self.at_once()):
        self.watching = time.monotonic() if level < LATER else self.watching
        self.changed.wait(1)
      self.watching = time.monotonic() if level < LATER else self.watching
      self.waiting.remove(me)
      self.running += 1
      self.changed.notify_all()

  def once(self, target: Path, level: int, make: Callable, quick: bool = False) -> None:
    """Two that want the same wait for the same. Refused if it can't be made. quick: it is hardly any work, and doesn't wait behind what is."""
    if target.is_file():
      return
    with self.changed:
      mine = str(target) not in self.making
      state = self.making.setdefault(str(target), {"done": False, "problem": ""})
      while not mine and not state["done"]:
        self.changed.wait(1)
    if mine:
      try:
        if quick:
          make()
        else:
          self.turn(level)
          try:
            if not target.is_file():
              make()
          finally:
            with self.changed:
              self.running -= 1
      except (Failed, media.Bad, OSError, subprocess.SubprocessError) as e:
        state["problem"] = (str(e) or type(e).__name__)[-300:]
        print(f"cut: {target.parent.name}/{target.name}: {state['problem']}", file=sys.stderr, flush=True)
      except BaseException:
        state["problem"] = "it broke off"
        raise
      finally:
        with self.changed:
          state["done"] = True
          self.making.pop(str(target), None)
          self.changed.notify_all()
    if state["problem"]:
      raise Refused(500, "This part of the video couldn't be made.", unmade=True)

  def run(self, arguments: list, folder: Path) -> None:
    if self.ffmpeg is None:
      raise Failed("there is no ffmpeg")
    done = subprocess.run([*gently(), self.ffmpeg, "-nostdin", "-v", "error", "-y", *arguments], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          timeout=LONGEST, creationflags=GENTLY, cwd=folder)
    if done.returncode:
      raise Failed(done.stderr.decode(errors="replace").strip()[-300:] or "ffmpeg failed")

  def workplace(self, target: Path) -> Path:
    folder = self.media.root / "encoding" / f"cut-{os.getpid()}-{threading.get_ident()}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, mode=0o700)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder

  # *** what can be made ***

  def head(self, pictures: dict, level: int = NOW) -> dict:
    """The headers of a format's video, from two black pictures: known before anything else of it is made. Those of a compressed copy are its own."""
    target = self.head_place(pictures)
    if pictures.get("copy"):
      return read_json(target, {})

    def make():
      folder = self.workplace(target)
      try:
        size = f"{pictures['width']}x{pictures['height']}"
        self.run(["-f", "lavfi", "-i", f"color=c=black:s={size}:r={pictures['fps']}", "-vf", "setsar=1,format=yuv420p", "-frames:v", "2",
                  *encoder_options(pictures), "head"], folder)
        index = media.index_bytes((folder / "head").read_bytes(), pictures["codec"] == "hevc")
        write_json(target, {name: index[name] for name in ("codec", "config", "width", "height")})
      finally:
        shutil.rmtree(folder, ignore_errors=True)
    self.once(target, level, make)
    return read_json(target, {})

  def matches(self, drive: str, minute: int, source: str, pictures: dict, level: int = NOW) -> bool:
    """Whether pictures that are made here from this recording can stand between those of the compressed copies: only if they get the same headers, and
    another ffmpeg may have made the copies. Tried once for each kind of recording."""
    target = self.matching_place(source, pictures)

    def make():
      folder = self.workplace(target)
      try:
        same = self.anew(drive, pictures, minute, source, 0, 2, folder)[0]["config"] == self.head(pictures).get("config")
        write_json(target, {"same": same})
      finally:
        shutil.rmtree(folder, ignore_errors=True)
    self.once(target, level, make)
    return bool(read_json(target, {}).get("same"))

  def matching_place(self, source: str, pictures: dict) -> Path:
    return self.media.cache / "heads" / f"copy-{pictures['copy']}-{source.rpartition('-')[2]}.json"

  def anew(self, drive: str, pictures: dict, minute: int, source: str, a: int, b: int, folder: Path) -> tuple:
    """Pictures made in the way of encode.py: what media.py finds in them, and they themselves."""
    before, wanted, size = self.take(drive, minute, source, a, b, folder / "in")
    chain = [f"trim=start_frame={before}:end_frame={before + wanted}", f"setpts=N/({FPS}*TB)",
             *([f"scale={pictures['width']}:{pictures['height']}:flags=bilinear"] if size != (pictures["width"], pictures["height"]) else []), "format=yuv420p",
             *([f"tpad=stop_mode=clone:stop={b - a - wanted}"] if wanted < b - a else [])]
    self.run(["-threads", str(THREADS), "-r", str(FPS), "-f", "hevc" if source.endswith("original") else "h264", "-i", "in", "-vf", ",".join(chain),
              "-frames:v", str(b - a), *copy_options(copy_of(pictures)), "-threads", str(THREADS), "-f", "h264", "out"], folder)
    data = (folder / "out").read_bytes()
    return media.index_bytes(data, False), data

  def copied(self, target: Path, folder: Path, drive: str, pictures: dict, minute: int, a: int, b: int) -> None:
    """A piece of what a compressed copy already is. Its pictures stay as they are; those before its first keyframe are made anew, as they can't be shown
    without the ones before them, and nothing that wasn't chosen may be in the video."""
    began, config, (camera,) = time.monotonic(), self.head(pictures).get("config"), pictures["cameras"]
    source = f"{camera}-{copy_of(pictures)}"
    index = self.media.playable(drive, minute, source)
    if index is None or index["config"] != config or b > len(index["sizes"]):
      source, first = recording(self.media, drive, minute, camera, pictures["width"]) or source, b
    else:
      first = min(b, next((k for k in index["keys"] if k >= a), b))
    sizes, keys, content = [], [], []
    if first > a:
      made, data = self.anew(drive, pictures, minute, source, a, first, folder)
      if len(made["sizes"]) != first - a:
        raise Failed(f"{len(made['sizes'])} of {first - a} pictures")
      if made["config"] != config:
        raise Failed("its headers aren't those of the compressed copies")
      at = made["offsets"]
      sizes, keys, content = made["sizes"], made["keys"], [media.sample(data[x:y], False) for x, y in zip(at, at[1:])]
    if first < b:
      keys = [*keys, *(first - a + k - first for k in index["keys"] if first <= k < b)]
      sizes, content = [*sizes, *index["sizes"][first:b]], [*content, *self.media.content(drive, minute, source, index, first, b)]
    self.keep(target, folder, sizes, keys, content, time.monotonic() - began, (b - a) / FPS)

  def piece(self, drive: str, pictures: dict, minute: int, a: int, b: int, there: str, level: int = NOW) -> Path:
    """there: which of the cameras have this minute, as r, w and c. The others stay black."""
    target = self.place(drive, pictures, minute, a, b, there)
    head = self.head(pictures, level)

    def make():
      began, step = time.monotonic(), FPS // pictures["fps"]
      count, folder = math.ceil((b - a) / step), self.workplace(target)
      try:
        if pictures.get("copy"):
          return self.copied(target, folder, drive, pictures, minute, a, b)
        inputs, arguments = [], []
        for i, (camera, *box) in enumerate(tiles(pictures)):
          width = scaled(SHAPE, (box[2], box[3]), pictures["fit"] == "fill")[0]
          source = recording(self.media, drive, minute, camera, width) if camera[0] in there else None
          if source is None:
            continue
          before, wanted, size = self.take(drive, minute, source, a, b, folder / f"in{i}")
          arguments += ["-threads", str(THREADS), "-r", str(FPS), "-f", "hevc" if source.endswith("original") else "h264", "-i", f"in{i}"]
          inputs.append((tuple(box), size, before, wanted))
        self.run([*arguments, "-filter_complex_threads", "1", "-filter_complex", chain(pictures, inputs, count), "-map", "[out]", "-frames:v", str(count),
                  *encoder_options(pictures), "out", *(x for i in range(len(inputs)) for x in ("-map", f"[s{i}]", "-f", "rawvideo", f"seen{i}"))], folder)
        if not all((folder / f"seen{i}").stat().st_size for i in range(len(inputs))):  # to newer versions of ffmpeg that is a video too, a black one
          raise Failed("a camera's pictures can't be read")
        self.put(target, folder, count, head, pictures["codec"] == "hevc", time.monotonic() - began, (b - a) / FPS)
      finally:
        shutil.rmtree(folder, ignore_errors=True)
    self.once(target, level, make, bool(pictures.get("copy")) and self.is_there(drive, pictures, minute, b))
    return target

  def is_there(self, drive: str, pictures: dict, minute: int, b: int) -> bool:
    """Whether the compressed copy has this minute, so that at most three seconds at the beginning of a part have to be made anew."""
    index = self.media.playable(drive, minute, f"{pictures['cameras'][0]}-{copy_of(pictures)}")
    return index is not None and index["config"] == self.head(pictures).get("config") and b <= len(index["sizes"])

  def take(self, drive: str, minute: int, source: str, a: int, b: int, target: Path) -> tuple:
    """The recorded pictures from the keyframe before the first one that is wanted, for ffmpeg to read. How many are too many at the front, how many are
    wanted, and their size. A camera that has fewer than the others ends with its last one."""
    index = self.media.playable(drive, minute, source)
    if index is None:
      raise media.Bad("the recording is gone")
    count = len(index["sizes"])
    first, last = min(a, count - 1), min(b, count)
    key = index["keys"][bisect.bisect_right(index["keys"], first) - 1]
    if source == "small":
      data = b"".join(map(media.with_start_codes, self.media.content(drive, minute, source, index, key, last)))
    else:
      with open(self.media.path(drive, minute, source), "rb") as f:
        f.seek(index["offsets"][key])
        data = f.read(index["offsets"][last] - index["offsets"][key])
    target.write_bytes(media.start_codes(index) + data)
    return first - key, max(1, last - first), (index["width"], index["height"])

  def put(self, target: Path, folder: Path, count: int, head: dict, hevc: bool, took: float, seconds: float) -> None:
    data = (folder / "out").read_bytes()
    index = media.index_bytes(data, hevc)
    if len(index["sizes"]) != count:
      raise Failed(f"{len(index['sizes'])} of {count} pictures")
    if index["config"] != head.get("config"):
      raise Failed("its headers aren't those of its format")
    at = index["offsets"]
    self.keep(target, folder, index["sizes"], index["keys"], [media.sample(data[x:y], hevc) for x, y in zip(at, at[1:])], took, seconds)

  @staticmethod
  def keep(target: Path, folder: Path, sizes: list, keys: list, content: list, took: float, seconds: float) -> None:
    line = json.dumps({"sizes": sizes, "keys": keys, "took": round(took, 2), "seconds": seconds}).encode() + b"\n"
    new = folder / "new"
    new.write_bytes(line + b"".join(content))
    os.replace(new, target)

  def still(self, drive: str, pictures: dict, minute: int, a: int, b: int, there: str, which: int, width: int, level: int = NOW) -> Path:
    """One picture of a piece, exactly as it looks in the video."""
    piece, head = self.piece(drive, pictures, minute, a, b, there, level), self.head(pictures, level)
    target = piece.with_name(f"{piece.stem}-{which}-{width}.jpg")

    def make():
      folder, hevc = self.workplace(target), pictures["codec"] == "hevc"
      try:
        about, content = read_piece(piece)
        (folder / "in").write_bytes(media.start_codes(head) + media.with_start_codes(content[:sum(about["sizes"][:which + 1])]))
        self.run(["-threads", "1", "-f", "hevc" if hevc else "h264", "-i", "in", "-vf", f"select=eq(n\\,{which}),scale='min({width},iw)':-2,format=yuvj420p",
                  "-frames:v", "1", "-q:v", "4", "-f", "image2", "-update", "1", "out.jpg"], folder)
        os.replace(folder / "out.jpg", target)
      finally:
        shutil.rmtree(folder, ignore_errors=True)
    self.once(target, level, make)
    return target


def recording(videos: media.Media, drive: str, minute: int, camera: str, width: int) -> str | None:
  """The smallest recording of a camera that is good enough for pictures of this width, or the best there is."""
  order = next(kinds for most, kinds in ENOUGH if width <= most)
  names = ["small" if kind == "small" else f"{camera}-{kind}" for kind in order if kind != "small" or camera == "road"]
  return next((s for s in names if videos.playable(drive, minute, s)), None)


def read_piece(path: Path) -> tuple:
  try:
    with open(path, "rb") as f:
      return json.loads(f.readline()), f.read()
  except (OSError, ValueError):
    raise media.Bad("a part of this video was just cleaned up, try again") from None


def sizes_of(path: Path) -> dict | None:
  """What the first line of a piece says. None: it isn't made."""
  try:
    with open(path, "rb") as f:
      return json.loads(f.readline())
  except (OSError, ValueError):
    return None


# *** a kitchen in another process ***

class Far(Kitchen):
  """Asks the one that encode.py runs. The files are where both can read them."""

  def __init__(self, videos: media.Media, path: Path):
    super().__init__(videos, "elsewhere")
    self.path = path

  def ask(self, what: str, level: int, **more) -> None:
    try:
      with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(str(self.path))
        s.settimeout(3 * LONGEST)
        s.sendall(json.dumps({"what": what, "level": level, **more}).encode() + b"\n")
        with s.makefile("rb") as f:
          answer = json.loads(f.readline(65536))
    except (OSError, ValueError):
      raise Refused(500, "Videos can't be made at the moment. Try again in a minute.") from None
    if answer.get("problem"):
      raise Refused(int(answer.get("status", 500)), str(answer["problem"]), **({"unmade": True} if answer.get("unmade") else {}))

  def matches(self, drive: str, minute: int, source: str, pictures: dict, level: int = NOW) -> bool:
    target = self.matching_place(source, pictures)
    if not target.is_file():
      self.ask("match", level, drive=drive, pictures=pictures, minute=minute, source=source)
    return bool(read_json(target, {}).get("same"))

  def head(self, pictures: dict, level: int = NOW) -> dict:
    target = self.head_place(pictures)
    if not target.is_file() and not pictures.get("copy"):
      self.ask("head", level, pictures=pictures)
    return read_json(target, {})

  def piece(self, drive: str, pictures: dict, minute: int, a: int, b: int, there: str, level: int = NOW) -> Path:
    target = self.place(drive, pictures, minute, a, b, there)
    if not target.is_file():
      self.ask("piece", level, drive=drive, pictures=pictures, minute=minute, a=a, b=b, there=there)
    return target

  def still(self, drive: str, pictures: dict, minute: int, a: int, b: int, there: str, which: int, width: int, level: int = NOW) -> Path:
    piece = self.place(drive, pictures, minute, a, b, there)
    target = piece.with_name(f"{piece.stem}-{which}-{width}.jpg")
    if not target.is_file():
      self.ask("still", level, drive=drive, pictures=pictures, minute=minute, a=a, b=b, there=there, which=which, width=width)
    return target


def serve(kitchen: Kitchen, path: Path):
  """Offers a kitchen to other processes of this user on this machine. Everything in a request is checked again."""
  class Request(socketserver.StreamRequestHandler):
    timeout = 30

    def handle(self):
      try:
        asked = json.loads(self.rfile.readline(65536))
        pictures, level = pictures_of(recipe(asked["pictures"])), int(asked["level"])
        if re.fullmatch(r"[0-9a-f]{12}", str(asked["pictures"].get("copy")), re.ASCII) and copy_of(pictures):
          pictures["copy"] = asked["pictures"]["copy"]
        if asked["what"] == "head":
          kitchen.head(pictures, level)
        elif asked["what"] == "match":
          if not DRIVE.fullmatch(str(asked["drive"])) or asked["source"] not in media.SOURCES or "copy" not in pictures:
            raise ValueError("not a recording")
          kitchen.matches(asked["drive"], int(asked["minute"]), asked["source"], pictures, level)
        else:
          drive, numbers, there = str(asked["drive"]), [int(asked[n]) for n in ("minute", "a", "b")], str(asked["there"])
          if not DRIVE.fullmatch(drive) or not 0 <= numbers[1] < numbers[2] <= numbers[1] + 4 * STEP or not set(there) <= {c[0] for c in CAMERAS}:
            raise ValueError("not a piece")
          if asked["what"] == "still":
            kitchen.still(drive, pictures, *numbers, there, int(asked["which"]), int(asked["width"]), level)
          else:
            kitchen.piece(drive, pictures, *numbers, there, level)
        answer = {"problem": ""}
      except Refused as e:
        answer = {"problem": str(e), "status": e.status, **e.extra}
      except (ValueError, KeyError, TypeError):
        answer = {"problem": "That isn't a video format.", "status": 400}
      except OSError:
        return
      try:
        self.wfile.write(json.dumps(answer).encode() + b"\n")
      except OSError:
        pass  # whoever asked doesn't wait any longer. The piece is there for the next one

  class Offer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 64
  try:
    path.unlink()
  except OSError:
    pass
  return Offer(str(path), Request)


# *** cuts ***

class Cut:
  """A recipe for one drive, worked out."""

  def __init__(self, videos: media.Media, drive: str, value: dict, copies: bool = True):
    """copies: whether the pictures of the compressed copies may be in it as they are."""
    self.media, self.drive, self.recipe = videos, drive, value
    parts = [(a * CLOCK, (b or 1e6) * CLOCK) for a, b in parts_of(value)]
    have = {(m, source) for source in media.SOURCES for m in videos.minutes(drive, source)
            if any(a / CLOCK - 120 <= 60 * m <= b / CLOCK + 60 for a, b in parts)}
    first_ones = {(m, next((s for s in self.sources(c) if (m, s) in have), None)) for m, _ in have for c in value["cameras"]}
    videos.ready(drive, [(drive, m, source) for m, source in sorted(first_ones, key=str) if source])
    clock = sorted(videos.clock(drive).items())
    found = []
    for which, (start, end) in enumerate(parts):
      for m, (begin, length) in clock:
        if min(end, begin + length) - max(start, begin) < media.FRAME // 2:  # not even one picture
          continue
        there = "".join(c[0] for c in value["cameras"] if any(videos.playable(drive, m, s) for s in self.sources(c)))
        if there:
          found.append((which, start, end, m, begin, length, there))
    self.cameras = [c for c in value["cameras"] if any(c[0] in there for *_, there in found)]
    if not self.cameras:
      raise Refused(404, "There is no video from these cameras at that time.")
    self.lacking = [c for c in value["cameras"] if c not in self.cameras]
    self.pictures = {**pictures_of(value), "cameras": self.cameras, "layout": value["layout"] if len(self.cameras) > 1 else "single"}
    self.head: dict = {}  # of the compressed copies, if its pictures are theirs
    self.made_of: dict = {}  # then: each kind of recording that something may be made anew from -> a minute that has it
    self.rate = 0  # and how many bits a second they take
    if copies:
      self.take_copies(sorted({m for _, _, _, m, *_ in found}))
    self.pieces: list = []  # (minute, first picture, picture after the last, which cameras, when it is due in the cut, how long it takes)
    self.minutes: list = []  # [minute, when it begins in the drive, when in the cut, how long, "cut"]. A minute can be there twice, with something left out
    self.whole: list = []  # of each part of which there is something: from when to when, in seconds of the drive
    self.about: list = []  # of each of these: when it begins in the cut, which can be before its start; when in the drive; when its pictures
    # are due; from when to when it is there
    self.within: list = []  # which of them a piece belongs to
    self.joins: set = set()  # which of them begin a further part
    self.shifts: list = []
    at, before = 0, None
    for which, start, end, m, begin, length, there in found:
      main = next(i for c in self.cameras for s in self.sources(c) if (i := videos.playable(drive, m, s)))
      times = videos.times(drive, m, main, length)
      a = min(max(0, bisect.bisect_right(times, start - begin + ROUNDED) - 1), len(times) - 2)  # the one that is seen at that time
      b = max(a + 1, bisect.bisect_left(times, end - begin - ROUNDED, 0, len(times) - 1))
      edges = [a, *(e for e in range(STEP, b, STEP) if e - a >= SHORTEST and b - e >= SHORTEST), b]
      self.pieces += [(m, x, y, there, at + times[x] - times[a], times[y] - times[x]) for x, y in zip(edges, edges[1:])]
      self.within += [len(self.about)] * (len(edges) - 1)
      self.about.append((at - times[a], begin, times, times[a], times[b]))
      first, last = (begin + times[a]) / CLOCK, (begin + times[b]) / CLOCK
      self.minutes.append([m, first, at / CLOCK, (times[b] - times[a]) / CLOCK, "cut"])
      if which != before:
        if self.whole:
          self.joins.add(len(self.about) - 1)
        self.whole.append([first, last])
      self.whole[-1][1], before = last, which
      at += times[b] - times[a]
    self.length = at
    self.engaged: dict | None = None  # Cutter.engaged()
    asc = videos.sound(drive)
    self.has_sound = bool(asc)  # the drive, whatever was chosen
    quiet = not value["sound"] or all(any(a <= first + 0.001 and b >= last - 0.001 for a, b in value["muted"]) for first, last in self.whole)
    self.asc = b"" if quiet else asc  # then there is no sound track at all
    self.version = hashlib.sha256(repr((VERSION, value, self.pictures, self.pieces)).encode()).hexdigest()[:12]

  def take_copies(self, minutes: list) -> None:
    kind, (camera, *_) = copy_of(self.pictures), self.cameras
    if not kind:
      return
    source = f"{camera}-{kind}"
    self.media.ready(self.drive, [(self.drive, m, source) for m in self.media.minutes(self.drive, source) if m in minutes])
    copies = {m: self.media.playable(self.drive, m, source) for m in minutes}
    there, recordings = [i for i in copies.values() if i], {}
    if len({i["config"] for i in there}) != 1 or there[0]["width"] != self.pictures["width"] or abs(there[0]["height"] - self.pictures["height"]) > 8:
      return
    for m, index in copies.items():
      used = source if index else recording(self.media, self.drive, m, camera, self.pictures["width"])
      if used in (None, "small"):  # it was scaled in another way
        return
      recordings.setdefault(used, m)
    self.head, self.made_of = {name: there[0][name] for name in ("codec", "config", "width", "height")}, recordings
    self.rate = round(8 * sum(sum(i["sizes"]) for i in there) * FPS / sum(len(i["sizes"]) for i in there))
    # always in the same words, so that one piece does for every format that it fits
    self.pictures = {**pictures_of(recipe({"cameras": self.cameras, "width": there[0]["width"], "height": there[0]["height"], "quality": COPIES[kind][1]})),
                     "copy": hashlib.sha256(there[0]["config"].encode()).hexdigest()[:12]}

  @staticmethod
  def sources(camera: str) -> tuple:
    return (*(("small",) if camera == "road" else ()), f"{camera}-hd", f"{camera}-sd", f"{camera}-original")

  def due(self, n: int) -> list:
    """How long each picture of a piece is shown."""
    _, a, b, *_ = self.pieces[n]
    times, step = self.about[self.within[n]][2], FPS // self.pictures["fps"]
    return [max(1, times[min(i + step, b)] - times[i]) for i in range(a, b, step)]

  def sound(self, n: int) -> tuple:
    if not self.asc:
      return [], 0
    minute, a, b, *_ = self.pieces[n]
    at, begin, times, *_ = self.about[self.within[n]]
    parts = parts_of(self.recipe)  # what was left out must not be in the file either
    muted = tuple((x * CLOCK - begin, y * CLOCK - begin) for x, y in [*self.recipe["muted"], *([p[1], q[0]] for p, q in zip(parts, parts[1:]))])
    return self.media.sound_between(self.drive, minute, self.asc, times[a], times[b], at, muted, self.shift(self.within[n]))

  def shift(self, which: int) -> int:
    """How much later than its pictures the sound of one of the minutes is due, at most 512 samples. Where something was left out, the packets after it would
    begin somewhere within the last one before it. Players go wrong at such an overlap, or wait at a gap; so they keep to the rhythm of those before."""
    while len(self.shifts) <= which:
      n, before = len(self.shifts), self.shifts[-1] if self.shifts else 0
      if n in self.joins:
        rate = media.sound_of(self.asc)[0]
        last, first = ([t for t, _ in self.media.taken_apart(self.drive, self.minutes[i][0])["sound"]] for i in (n - 1, n))
        i, j = bisect.bisect_left(last, self.about[n - 1][4]) - 1, bisect.bisect_left(first, self.about[n][3])
        if i >= 0 and j < len(first):
          goes, comes = (self.about[n - 1][0] + last[i] + before) * rate / CLOCK, (self.about[n][0] + first[j]) * rate / CLOCK
          before = round(((goes - comes + 512) % 1024 - 512) * CLOCK / rate)
      self.shifts.append(before)
    return self.shifts[which]


class Cutter:
  """Videos in any format, for the pages, for links and for downloads."""

  def __init__(self, videos: media.Media, kitchen: Kitchen, limit: int = CACHE, stories: Stories | None = None):
    self.media, self.kitchen, self.limit, self.stories = videos, kitchen, limit, stories
    self.lock = threading.Lock()
    self._cuts: OrderedDict = OrderedDict()
    self._ahead: set = set()
    self._making: dict = {}  # cut -> {asked: when somebody last wanted to know how far it is, running, problem}
    self._files: OrderedDict = OrderedDict()
    self.made = 0

  def cut(self, drive: str, value: dict) -> Cut:
    key = (drive, spec_of(value))
    with self.lock:
      known = self._cuts.get(key)
      if known and time.monotonic() - known[0] < 30:  # a drive can still be arriving
        self._cuts.move_to_end(key)
        return known[1]
    found = Cut(self.media, drive, value)
    if found.head and not self.joins(found):
      found = Cut(self.media, drive, value, False)
    with self.lock:
      self._cuts[key] = (time.monotonic(), found)
      while len(self._cuts) > 40:
        self._cuts.popitem(last=False)
    return found

  def joins(self, cut: Cut) -> bool:
    """Whether what has to be made anew goes with the compressed copies."""
    target = self.kitchen.head_place(cut.pictures)
    try:
      if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_json(target, cut.head)
      return all(self.kitchen.matches(cut.drive, minute, source, cut.pictures) for source, minute in cut.made_of.items())
    except (Refused, OSError):  # nobody can make anything at the moment
      return False

  def track(self, cut: Cut, camera: str) -> Cut:
    """One camera of an arrangement, as a video that is as long as the arrangement."""
    if len(cut.cameras) < 2 or camera not in cut.cameras:
      raise Refused(404, "no such thing")
    return self.cut(cut.drive, track_of({**cut.recipe, "cameras": cut.cameras, "layout": cut.pictures["layout"]}, camera))

  def tracks(self, cut: Cut) -> list:
    """An arrangement as a browser can make it itself, out of videos that are there already: each camera, and where it belongs, in parts of the whole.
    Empty if a camera lacks something, or would have to be made anew as well."""
    everywhere, (width, height) = {c[0] for c in cut.cameras}, (cut.pictures["width"], cut.pictures["height"])
    if len(everywhere) < 2 or any(set(there) != everywhere for _, _, _, there, _, _ in cut.pieces):
      return []
    try:
      if not all(self.track(cut, c).head for c in cut.cameras):
        return []
    except (Refused, media.Bad, OSError) as e:
      if getattr(e, "status", 0) == 409:  # the PC still looks through them, and says so
        raise
      return []
    return [{"view": c, "at": [round(x / width, 5), round(y / height, 5), round(w / width, 5), round(h / height, 5)]}
            for c, x, y, w, h in tiles(cut.pictures)]

  def place(self, cut: Cut, n: int) -> Path:
    return self.kitchen.place(cut.drive, cut.pictures, *cut.pieces[n][:4])

  def make(self, cut: Cut, n: int, level: int = NOW) -> Path:
    path = self.place(cut, n)
    if not path.is_file():
      path = self.kitchen.piece(cut.drive, cut.pictures, *cut.pieces[n][:4], level)
      with self.lock:
        self.made += 1
        tidy = self.made % 25 == 0
      if tidy:
        trim(self.media.cache, self.limit)
    return path

  def header(self, cut: Cut) -> dict:
    head = self.kitchen.head(cut.pictures)
    if not head:
      raise Refused(500, "Videos can't be made at the moment. Try again in a minute.")
    return head

  def init(self, cut: Cut) -> bytes:
    return media.init(self.header(cut), cut.asc)

  def about(self, cut: Cut, n: int, path: Path) -> dict | None:
    """What a piece consists of: (duration, size, keyframe) of each picture, and its sound with its content."""
    said = sizes_of(path)
    if said is None:
      return None
    keys, (sound, sound_start) = set(said["keys"]), cut.sound(n)
    return {"video": [(d, size, i in keys) for i, (d, size) in enumerate(zip(cut.due(n), said["sizes"]))], "start": cut.pieces[n][4],
            "sound": [(d, len(c)) for d, c in sound], "sound_start": sound_start, "said": sound}

  def fragment(self, cut: Cut, n: int, level: int = NOW, ahead: int = 0) -> bytes:
    if not 0 <= n < len(cut.pieces):
      raise Refused(404, "no such piece")
    path = self.make(cut, n, level)
    said, content = read_piece(path)
    try:
      os.utime(path)  # trim() goes by it
    except OSError:
      pass
    pictures, at, keys = [], 0, set(said["keys"])
    for i, (duration, size) in enumerate(zip(cut.due(n), said["sizes"])):
      pictures.append((duration, i in keys, content[at:at + size]))
      at += size
    sound, sound_start = cut.sound(n)
    if ahead:
      self.ahead(cut, n + 1, ahead)
    return media.fragment(n + 1, pictures, cut.pieces[n][4], sound, sound_start)

  def ahead(self, cut: Cut, first: int, count: int, level: int = SOON) -> None:
    """What somebody who watches will ask for next, or what a link or a file needs next: two at once take less time than one after the other."""
    for n in range(first, min(first + count, len(cut.pieces))):
      path = self.place(cut, n)
      with self.lock:
        if str(path) in self._ahead or path.is_file():
          continue
        self._ahead.add(str(path))

      def work(n: int = n, path: Path = path):
        try:
          self.make(cut, n, level)
        except (Refused, media.Bad, OSError):
          pass  # whoever asks for it gets to hear it
        finally:
          with self.lock:
            self._ahead.discard(str(path))
      threading.Thread(target=work, daemon=True).start()

  # *** what the pages ask for ***

  def stream(self, cut: Cut, prefix: str = "") -> dict:
    """As Media.stream(), so that the same player plays it."""
    head, rate = self.header(cut), cut.rate or data_rate(cut.pictures)
    pieces = [[round(at / CLOCK, 5), round(length / CLOCK, 5), f"{prefix}{n}.m4s?v={cut.version}", 0, round(rate * length / CLOCK / 8)]
              for n, (*_, at, length) in enumerate(cut.pieces)]
    return {"view": "cut", "quality": "cut", "seconds": cut.length / CLOCK, "minutes": cut.minutes,
            "headers": [{"url": f"{prefix}init.mp4?v={cut.version}", "codec": head["codec"], "width": head["width"], "height": head["height"]}],
            "pieces": pieces, "sound": f"mp4a.40.{cut.asc[0] >> 3}" if cut.asc else "", "bitrate": rate + (36000 if cut.asc else 0), "missing": [],
            "qualities": [], "fps": cut.pictures["fps"]}

  def engaged(self, cut: Cut) -> dict:
    """Where openpilot was driving, in the time of this video, or nothing if nobody can say."""
    if cut.engaged is None:
      try:
        cut.engaged = self.stories.engaged(cut.drive, cut.minutes) if self.stories else {}
      except (Refused, media.Bad, OSError):  # not looked through yet
        return {}
    return cut.engaged

  def state(self, cut: Cut, make: bool = False) -> dict:
    """How far it is, how large it will be, and what is in it. make: go on until all of it is there, as long as somebody asks."""
    said = [sizes_of(self.place(cut, n)) for n in range(len(cut.pieces))]
    ready = [s for s in said if s]
    seconds, size = sum(s["seconds"] for s in ready), sum(sum(s["sizes"]) for s in ready)
    rate = cut.rate or (8 * size / seconds if seconds else data_rate(cut.pictures))
    if make and len(ready) < len(said):
      self.go_on(cut)
    problem = self._making.get(cut.version, {}).get("problem", "")
    return {"of": len(said), "made": len(ready), "seconds": cut.length / CLOCK, "start": cut.whole[0][0], "end": cut.whole[0][1], "then": cut.whole[1:],
            "bitrate": round(rate) + (32000 if cut.asc else 0), "size": round((rate + (32000 if cut.asc else 0)) * cut.length / CLOCK / 8),
            "measured": bool(ready or cut.rate), "tracks": self.tracks(cut) if len(ready) < len(said) else [], "fit": cut.pictures["fit"],
            "pace": round(sum(s["took"] for s in ready) / seconds, 2) if seconds else None, "sound": bool(cut.asc),
            "hasSound": cut.has_sound, "cameras": cut.cameras, "lacking": cut.lacking, "width": cut.recipe["width"], "height": cut.recipe["height"],
            "problem": problem, **self.engaged(cut)}

  def go_on(self, cut: Cut) -> None:
    with self.lock:
      state = self._making.setdefault(cut.version, {"running": False, "problem": "", "asked": 0.0})
      if state["problem"] and time.monotonic() - state["asked"] < ALIVE:  # it won't work any better right away
        return
      state["asked"] = time.monotonic()
      if state["running"]:
        return
      state.update(running=True, problem="")

    def work():
      problem = "it broke off"
      try:
        for n in range(len(cut.pieces)):
          if time.monotonic() - state["asked"] > ALIVE:
            break
          self.ahead(cut, n + 1, 1, LATER)
          self.make(cut, n, LATER)
        problem = ""
      except (Refused, media.Bad, OSError) as e:
        problem = str(e) or type(e).__name__
      finally:
        with self.lock:
          state.update(running=False, problem=problem, asked=time.monotonic())
          if not problem:
            self._making.pop(cut.version, None)
    threading.Thread(target=work, daemon=True).start()

  def whole(self, cut: Cut) -> media.Joined:
    """As one MP4. Refused with how far it is while pieces are missing."""
    with self.lock:
      known = self._files.get(cut.version)
    if known:
      return known
    abouts = [self.about(cut, n, self.place(cut, n)) for n in range(len(cut.pieces))]
    if not all(abouts):
      self.go_on(cut)
      raise Refused(409, "This video is still being made.", preparing=sum(a is None for a in abouts), of=len(abouts))
    sounds = [b"".join(c for _, c in a.pop("said")) for a in abouts]

    def read(n: int) -> bytes:
      return read_piece(self.make(cut, n))[1] + sounds[n]
    for about in abouts:
      about["content"] = (0, sum(v[1] for v in about["video"]) + sum(s[1] for s in about["sound"]))
    found = media.Joined([self.init(cut)], [(0, about) for about in abouts], read)
    with self.lock:
      self._files[cut.version] = found
      while len(self._files) > 4:
        self._files.popitem(last=False)
    return found

  def still(self, cut: Cut, at: float = 0.0, width: int = 1280, level: int = NOW) -> Path:
    """The picture that is seen after so many seconds of the cut."""
    ticks = min(max(0, round(at * CLOCK)), cut.length - 1)
    n = bisect.bisect_right([p[4] for p in cut.pieces], ticks) - 1
    minute, a, b, there, due, _ = cut.pieces[n]
    times = [due + sum(cut.due(n)[:i]) for i in range(len(cut.due(n)))]
    which = bisect.bisect_right(times, ticks) - 1
    return self.kitchen.still(cut.drive, cut.pictures, minute, a, b, there, which, width, level)


def trim(cache: Path, limit: int) -> None:
  """The pieces that nobody made or watched for the longest time go first."""
  found = []
  for path in cache.glob("*/cut/*/*"):
    try:
      stat = path.stat()
      found.append((stat.st_mtime, stat.st_size, path))
    except OSError:
      pass
  total = sum(size for _, size, _ in found)
  for _, size, path in sorted(found, key=lambda f: f[0]):
    if total <= limit:
      break
    total -= size
    try:
      path.unlink()
    except OSError:
      pass
