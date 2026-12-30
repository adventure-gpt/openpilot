"""Pictures and boxes for training the sign network (WhiskersPilot).

Two sources, in $WHISKERS_LAB/signs (never in the repository):
* public/: pictures with stop signs and traffic lights of COCO 2017 and Open Images V7 (annotations CC BY 4.0), fetched by `label.py public`
* frames/: pictures of your own drives and of comma10k (MIT) with the boxes of a big detector, `label.py teacher` and `label.py comma10k`, and what a
  person said about them, review.json

A training picture is 960 x 544 pixels of a road picture at full size, in the camera's own color format, with everything the network should say.
"""
from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np
import torch
from torch.utils.data import Dataset

from openpilot.whiskers.road_signs import CELL, KINDS, LAMPS

W, H = 960, 544
cv2.setNumThreads(1)  # the loader has its own processes

SMALLEST = 7.0        # pixels. A smaller one is neither right nor wrong
SURE, MAYBE = 0.45, 0.15  # of the big detector's boxes: one, and neither right nor wrong
UNKNOWN = -1
NOT = 2               # a Thing's kind, next to those of KINDS: looks like one of them, but isn't


def lamp_of(crop: np.ndarray) -> int:
  """Which lamp of a traffic light is lit, from its picture in RGB: an index of LAMPS, or UNKNOWN. Careful: UNKNOWN is cheap, a wrong color isn't."""
  h, w = crop.shape[:2]
  if h < 12 or w < 5:
    return UNKNOWN
  hue, saturation, value = cv2.split(cv2.cvtColor(crop, cv2.COLOR_RGB2HSV))
  lit = (value > 150) & (saturation > 90)
  shares, middles = [], []
  rows = np.arange(h)[:, None] + 0.5
  for color in ((hue < 12) | (hue > 168), (hue >= 12) & (hue < 34) & (value > 225), (hue >= 42) & (hue < 100)):
    here = lit & color
    shares.append(float(here.mean()))
    middles.append(float((here * rows).sum() / max(here.sum(), 1) / h))
  painted = float(((hue >= 10) & (hue < 38) & (saturation > 90) & (value > 60)).mean())
  if painted > 0.4 or shares[1] > 0.3:  # the housing is yellow, as most are here
    if shares[1] > max(shares[0], shares[2]):
      return UNKNOWN
    shares[1] = 0.0
  best = int(np.argmax(shares))
  rest = max(s for i, s in enumerate(shares) if i != best)
  if shares[best] < 0.012:
    return LAMPS.index("other") if h >= 20 and shares[best] < 0.001 and float((value > 200).mean()) < 0.02 else UNKNOWN
  if rest > 0.45 * shares[best]:
    return UNKNOWN
  if h > 1.6 * w and not ((0.0, 0.5), (0.25, 0.75), (0.5, 1.0))[best][0] <= middles[best] <= ((0.0, 0.5), (0.25, 0.75), (0.5, 1.0))[best][1]:
    return UNKNOWN
  return best


class Thing:
  __slots__ = ("box", "hard", "ignore", "kind", "lamp")

  def __init__(self, kind: int, box, lamp: int = UNKNOWN, ignore: bool = False, hard: bool = False):
    self.kind, self.box, self.lamp, self.ignore, self.hard = kind, tuple(map(float, box)), lamp, ignore, hard


def redness(crop: np.ndarray) -> float:
  """The share of red in the middle of a picture in RGB. A stop sign that faces you has more than half, its back has none."""
  h, w = crop.shape[:2]
  hue, saturation, value = cv2.split(cv2.cvtColor(crop[int(h * 0.12):int(h * 0.88) + 1, int(w * 0.12):int(w * 0.88) + 1], cv2.COLOR_RGB2HSV))
  return float((((hue < 12) | (hue > 165)) & (saturation > 70) & (value > 35)).mean())


def redder(crop: np.ndarray) -> float:
  """How much redder than gray the middle of a picture in RGB is. In rain and at dusk too, a stop sign's face has more than 0.1 and its back less than 0,
  where redness() can have none for a pale face."""
  h, w = crop.shape[:2]
  r, g, b = crop[int(h * 0.15):int(h * 0.85) + 1, int(w * 0.15):int(w * 0.85) + 1].astype(np.float32).transpose(2, 0, 1)
  return float((3 * (r - np.maximum(g, b)) / (r + g + b + 30)).mean())


def public_items(folder: Path) -> list[tuple[Path, list]]:
  """(picture, [(kind, box, what of it)]). COCO's annotators also drew boxes around the backs of stop signs, which are for others, and Open Images'
  around no-entry and no-parking signs. public_review.json has what a person said about each that isn't mostly red: "yes", "not", or "unclear"."""
  review = json.loads(Path(__file__).with_name("public_review.json").read_text())
  items = []
  for part in ("coco", "oi"):
    for name, boxes in json.loads((folder / f"{part}.json").read_text()).items():
      said = review.get(name, {})
      items.append((folder / "img" / f"{name}.jpg", [(0 if kind == "stop" else 1, box, "unclear" if crowd else said.get(str(n), ""))
                                                    for n, (kind, *box, crowd) in enumerate(boxes)]))
  return items


def held_out(minute: str, without: Sequence[str] = ()) -> bool:
  """Not for training: a drive left out for testing, and the test share of comma10k, always"""
  drive, _, _ = minute.partition("--")
  return drive.startswith(tuple(without)) or (drive.startswith("comma10k") and drive.endswith("t"))


def drive_items(folder: Path, review: dict | None = None, without: Sequence[str] = (),
                include_held_out: bool = False) -> list[tuple[Path, list[Thing]]]:
  """Pictures with the big detector's boxes, your drives' and comma10k's. Its kinds: 0 a traffic light, 1 a stop sign.
  review: what a person said about them, see label.py. What isn't one, such as the back of a stop sign, comes back as a NOT."""
  items = []
  for boxes_file in sorted(folder.glob("*.npz")):
    if held_out(boxes_file.stem, without) and not include_held_out:
      continue
    said = (review or {}).get(boxes_file.stem, {})
    with np.load(boxes_file) as saved:
      rows, lamps, reds = saved["boxes"], saved["lamps"], saved["reds"]
    by_frame: dict[int, list[Thing]] = {int(p.stem): [] for p in (folder / boxes_file.stem).glob("*.jpg")}
    told = [(*row, said.get(str(n), ""), int(lamps[n]), float(reds[n])) for n, row in enumerate(rows.tolist())]
    told += [(frame, kind, 1.0, *box, word, UNKNOWN, 1.0) for frame, kind, word, *box in said.get("more", [])]
    for n, (frame, kind, score, x0, y0, x1, y1, word, lamp, red) in enumerate(told):
      if int(frame) not in by_frame:
        continue
      if kind == 1 and red < 0 and not word and score > 0.3:
        word = "wrong" if y1 - y0 >= 14 else ""  # the back of a sign, or no sign at all: the big detector likes both
        score = 0.0
      lamp = LAMPS.index(word) if word in LAMPS else lamp
      thing = NOT if word == "wrong" else 1 - int(kind)
      by_frame[int(frame)].append(Thing(thing, (x0 - 4, y0, x1 - 4, y1), lamp, word == "unclear" or (score < SURE and not word),
                                         thing == NOT and n >= len(rows)))  # the pictures start 4 in
    items += [(folder / boxes_file.stem / f"{frame:04d}.jpg", things) for frame, things in sorted(by_frame.items())]
  return items


def targets(things: list[Thing]) -> dict[str, np.ndarray]:
  gh, gw = H // CELL, W // CELL
  heat = np.zeros((len(KINDS), gh, gw), np.float32)
  care = np.ones((len(KINDS), gh, gw), np.float32)
  box, lamp, inside = np.zeros((4, gh, gw), np.float32), np.full((gh, gw), UNKNOWN, np.int64), np.zeros((gh, gw), np.float32)
  yy, xx = np.mgrid[0:gh, 0:gw]
  cy, cx = (yy + 0.5) * CELL, (xx + 0.5) * CELL
  for t in sorted(things, key=lambda t: -(t.box[3] - t.box[1])):
    if t.kind == NOT:
      continue
    x0, y0, x1, y1 = t.box
    w, h = x1 - x0, y1 - y0
    u, v = (x0 + x1) / 2, (y0 + y1) / 2
    if t.ignore or h < SMALLEST:
      pad = 6
      care[t.kind][(cx > x0 - pad) & (cx < x1 + pad) & (cy > y0 - pad) & (cy < y1 + pad)] = 0
      continue
    if not (0 <= u < W and 0 <= v < H):
      continue
    sigma = max(0.12 * math.sqrt(w * h), 0.45 * CELL)
    bump = np.exp(-((cx - u) ** 2 + (cy - v) ** 2) / (2 * sigma ** 2))
    i, j = int(v // CELL), int(u // CELL)
    bump[i, j] = 1.0
    heat[t.kind] = np.maximum(heat[t.kind], bump)
    care[t.kind][i, j] = 1.0
    near = (np.abs(cx - u) < max(0.3 * w, 0.75 * CELL)) & (np.abs(cy - v) < max(0.3 * h, 0.75 * CELL))
    near[i, j] = True
    box[:, near] = np.stack([cx - x0, cy - y0, x1 - cx, y1 - cy])[:, near]
    inside[near] = 1.0
    lamp[near] = t.lamp if t.kind == 1 else UNKNOWN
  return {"heat": heat, "care": care, "box": np.maximum(box, 0.5), "lamp": lamp, "inside": inside}


class Pictures(Dataset):
  """public: public_items. drives: drive_items, comma10k's and your own mixed"""
  def __init__(self, public: list, drives: list, length: int, drive_share: float = 0.65, own_share: float = 0.55, seed: int = 0):
    self.public, self.length, self.share, self.seed = public, length, drive_share if drives else 0.0, seed
    self.stops = [i for i, (_, b) in enumerate(public) if any(k == 0 and word in ("", "yes") for k, _, word in b)]
    self.nots = [i for i, (_, b) in enumerate(public) if any(word == "not" for _, _, word in b)]
    self.drives, self.own = drives, own_share
    # for your own drives and for others': all pictures, and those with a stop sign, a light, something else that looks like one, and
    # something that an earlier network fell for
    self.pools = []
    for others in (False, True):
      mine = [i for i, (path, _) in enumerate(drives) if path.parent.name.startswith("comma10k") == others]
      self.pools.append([mine] + [[i for i in mine if any(t.kind == kind and not t.ignore for t in drives[i][1])] for kind in (0, 1, NOT)] +
                        [[i for i in mine if any(t.hard for t in drives[i][1])]])

  def __len__(self) -> int:
    return self.length

  def __getitem__(self, i: int) -> dict:
    rng = np.random.default_rng((self.seed, i, torch.initial_seed() % 2**32))
    for _ in range(10):
      made = self._drive(rng) if rng.random() < self.share else self._public(rng)
      if made is not None:
        break
    else:
      made = np.full((H, W, 3), 114, np.uint8), []
    picture, things = made
    if rng.random() < 0.5 and not any(t.kind == 0 for t in things):  # a mirrored STOP isn't one
      picture = picture[:, ::-1].copy()
      things = [Thing(t.kind, (W - t.box[2], t.box[1], W - t.box[0], t.box[3]), t.lamp, t.ignore) for t in things]
    if rng.random() < 0.3:
      picture = cv2.imdecode(cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(25, 85))])[1], cv2.IMREAD_COLOR)
    return {"picture": np.ascontiguousarray(picture.transpose(2, 0, 1)), **targets(things)}

  def _window(self, path: Path, things: list[Thing], anchor: tuple | None, scale: float, rng,
              behind: tuple[np.ndarray, list[Thing]] | None = None) -> tuple[np.ndarray, list[Thing]] | None:
    """960 x 544 pixels of the picture at this scale, with the anchor's box somewhere in it, on another picture if it doesn't fill them"""
    picture = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if picture is None:
      return None
    ph, pw = picture.shape[:2]
    if anchor is not None:
      u, v = (anchor[0] + anchor[2]) / 2 * scale, (anchor[1] + anchor[3]) / 2 * scale
      left, top = u - rng.uniform(0.1, 0.9) * W, v - rng.uniform(0.1, 0.9) * H
    else:
      left, top = rng.uniform(0, max(pw * scale - W, 1)), rng.uniform(0, max(ph * scale - H, 1))
    if pw * scale >= W:
      left = float(np.clip(left, 0, pw * scale - W))
    if ph * scale >= H:
      top = float(np.clip(top, 0, ph * scale - H))
    move = np.array([[scale, 0, -left], [0, scale, -top]], np.float64)
    if scale < 0.6:  # no jagged edges
      half = 0.5 if scale > 0.3 else 0.25
      picture = cv2.resize(picture, None, fx=half, fy=half, interpolation=cv2.INTER_AREA)
      move[:, :2] /= half
    moved = [Thing(t.kind, (t.box[0] * scale - left, t.box[1] * scale - top, t.box[2] * scale - left, t.box[3] * scale - top), t.lamp, t.ignore)
             for t in things]
    moved = [m for m in (self._cut(t) for t in moved) if m is not None]
    if behind is None:
      return cv2.warpAffine(picture, move, (W, H), flags=cv2.INTER_LINEAR, borderValue=(114, 114, 114))[..., ::-1].copy(), moved
    canvas, others = behind
    canvas = canvas[..., ::-1].copy()
    cv2.warpAffine(picture, move, (W, H), dst=canvas, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_TRANSPARENT)
    x0, y0, x1, y1 = max(-left, 0), max(-top, 0), min(pw * scale - left, W), min(ph * scale - top, H)
    for t in others:
      a, b, c, d = t.box
      covered = max(min(c, x1) - max(a, x0), 0) * max(min(d, y1) - max(b, y0), 0) / max((c - a) * (d - b), 1e-6)
      if covered < 0.9:
        moved.append(Thing(t.kind, t.box, t.lamp, t.ignore or covered > 0.05))
    return canvas[..., ::-1].copy(), moved

  @staticmethod
  def _cut(t: Thing) -> Thing | None:
    x0, y0, x1, y1 = max(t.box[0], 0.0), max(t.box[1], 0.0), min(t.box[2], W), min(t.box[3], H)
    if x1 <= x0 or y1 <= y0:
      return None
    left = (x1 - x0) * (y1 - y0) / max((t.box[2] - t.box[0]) * (t.box[3] - t.box[1]), 1e-6)
    return Thing(t.kind, (x0, y0, x1, y1), t.lamp, t.ignore or left < 0.6)

  def _public(self, rng, behind: bool = True) -> tuple[np.ndarray, list[Thing]] | None:
    dice = rng.random()
    pool = self.stops if dice < 0.45 else self.nots if dice < 0.6 else None
    i = int(rng.choice(pool)) if pool else int(rng.integers(len(self.public)))
    path, boxes = self.public[i]
    picture = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if picture is None:
      return None
    ph, pw = picture.shape[:2]
    things, nots = [], []
    for kind, (x0, y0, x1, y1), word in boxes:
      box = (x0 * pw, y0 * ph, x1 * pw, y1 * ph)
      if word == "not":
        nots.append(box)
        continue
      a, b, c, d = (max(int(round(x)), 0) for x in box)
      lamp, unclear = UNKNOWN, word == "unclear"
      if d - b >= 8 and c - a >= 5 and not unclear:
        crop = picture[b:d, a:c, ::-1].copy()
        if kind == 1:
          lamp = lamp_of(crop)
        elif word != "yes":
          unclear = redness(crop) < 0.5
      things.append(Thing(kind, box, lamp, unclear or d - b < 8))
    good = [t for t in things if not t.ignore]
    signs = [t.box for t in good if t.kind == 0]
    choices = nots if pool is self.nots else signs or [t.box for t in good]
    if not choices:
      return None
    anchor = choices[int(rng.integers(len(choices)))]
    want = math.exp(rng.uniform(math.log(9), math.log(150)))
    scale = float(np.clip(want / (anchor[3] - anchor[1]), 0.12, 2.0))
    filled = pw * scale >= W and ph * scale >= H
    other = None if filled or not behind else self._drive(rng) if self.drives and rng.random() < 0.6 else self._public(rng, False)
    return self._window(path, things, anchor, scale, rng, other)

  def _drive(self, rng) -> tuple[np.ndarray, list[Thing]] | None:
    own, others = self.pools
    pools = own if own[0] and (not others[0] or rng.random() < self.own) else others
    kind = int(rng.choice(5, p=(0.28, 0.28, 0.24, 0.08, 0.12)))  # nothing special, a stop sign, a light, something that looks like one, a hard one
    pool = pools[kind] or pools[0]
    path, things = self.drives[pool[int(rng.integers(len(pool)))]]
    good = [t for t in things if not t.ignore and t.kind == (0, 0, 1, NOT, NOT)[kind] and (kind < 4 or t.hard)] if kind else []
    anchor = good[int(rng.integers(len(good)))].box if good else None
    smaller = path.parent.name.startswith(("comma10ki", "comma10kw"))  # the lens sees wider, so everything is smaller
    scale = rng.uniform(math.log(0.85), math.log(2.4)) if smaller else rng.normal(0, 0.22)
    return self._window(path, things, anchor, float(np.exp(scale)), rng)


def light(pictures: torch.Tensor) -> torch.Tensor:
  """Other light, weather and cameras, without changing what color something is. RGB, (n, 3, h, w), 0 to 1, on the graphics card"""
  n = len(pictures)

  def some(share: float) -> torch.Tensor:
    return (torch.rand(n, 1, 1, 1, device=pictures.device) < share).float()

  def between(low: float, high: float) -> torch.Tensor:
    return low + (high - low) * torch.rand(n, 1, 1, 1, device=pictures.device)

  def normal(sigma: float, channels: int = 1) -> torch.Tensor:
    return sigma * torch.randn(n, channels, 1, 1, device=pictures.device)

  p = pictures.clamp(min=1e-3)
  do = some(0.8)
  p = p ** (normal(0.35) * do).exp() * (normal(0.18) * do).exp()
  grey = p.mean(1, keepdim=True)
  p = grey + (p - grey) * (1 + some(0.5) * (between(0.55, 1.35) - 1))
  p = p * (1 + some(0.4) * normal(0.06, 3))
  veil = some(0.3) * between(0.05, 0.45)  # rain, fog, a dirty windshield
  p = (p * (1 - veil) + veil * between(0.3, 0.8)).clamp(0, 1)
  x = torch.arange(-3, 4, device=p.device, dtype=p.dtype)
  sigma = between(0.4, 1.6)[:, :, 0]
  kernel = torch.exp(-x ** 2 / (2 * sigma ** 2))
  kernel = kernel / kernel.sum(-1, keepdim=True)
  flat = torch.nn.functional.pad(p.reshape(1, 3 * n, *p.shape[2:]), (3, 3, 3, 3), mode="replicate")
  each = kernel.repeat(1, 3, 1).reshape(3 * n, 1, 7)
  soft = torch.nn.functional.conv2d(torch.nn.functional.conv2d(flat, each[:, :, None], groups=3 * n), each[..., None], groups=3 * n).reshape(p.shape)
  p = torch.lerp(p, soft, some(0.3))
  return (p + torch.randn_like(p) * some(0.35) * between(0.008, 0.035)).clamp(0, 1)


def to_camera(pictures: torch.Tensor) -> torch.Tensor:
  """RGB, 0 to 1, as the camera's color format: (n, h * 3 / 2, w), 0 to 255, like cv2.COLOR_RGB2YUV_I420"""
  r, g, b = (pictures * 255).unbind(1)
  y = 0.257 * r + 0.504 * g + 0.098 * b + 16
  half = torch.nn.functional.avg_pool2d(pictures * 255, 2)
  r, g, b = half.unbind(1)
  u, v = -0.148 * r - 0.291 * g + 0.439 * b + 128, 0.439 * r - 0.368 * g - 0.071 * b + 128
  n, h, w = y.shape
  return torch.cat([y, u.reshape(n, h // 4, w), v.reshape(n, h // 4, w)], 1).round()
