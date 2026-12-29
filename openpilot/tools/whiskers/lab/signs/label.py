#!/usr/bin/env python3
"""Labels for the sign network: a big detector looks first, a person only at what is in doubt (WhiskersPilot). docs/whiskerspilot/ROAD-SIGNS.md

  label.py public                                # pictures of COCO 2017 and Open Images V7 with stop signs or traffic lights
  label.py comma10k /path/to/comma10k            # comma's 10,000 road pictures (MIT), a clone of github.com/commaai/comma10k
  label.py teacher /path/to/<drive>/files/*/fcamera.hevc
  label.py todo stopSign                         # sheets of what is in doubt, numbered, the most useful first
  label.py say 3=wrong 4-9=yes 12=red 5=wrong,yes  # what you see on them; a word for each picture of one that is two things

The loop after new drives: teacher, watch.py with the network of today, todo, say, train.py. "todo" asks about things that
* the big detector saw and the small one missed, or the other way around: mistakes of one of them,
* neither is sure of,
and leaves out what both agree on, so that a drive of half an hour is a few minutes of looking. Everything stays in $WHISKERS_LAB/signs: pictures of
your drives show where you live. The big detector is D-FINE-L (Apache-2.0), run on the whole picture and on parts of it at full size. It needs a
graphics card, and transformers 4.57.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import threading
import time
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.signs.data import UNKNOWN, lamp_of, redder
from openpilot.whiskers.road_signs import KINDS, LAMPS, overlap

TEACHER = "ustc-community/dfine-large-obj2coco-e25"
STEP = 10                 # of the road camera's pictures, 20 a second
TILE, SIZE = 760, 640     # pixels of the picture that make one input of the big detector, and its size
KEEP = 0.15               # of its score
LONGEST = 1024            # pixels of a public picture
WORDS = ("yes", "wrong", "unclear", *LAMPS)
CROP, ACROSS, DOWN = 84, 8, 14
TILE_SEEN = 98
TEST_SHARE = 6            # one in so many of comma10k's devices is only for testing


# *** public pictures ***

def _get(session, name: str, url: str, folder: Path) -> bool:
  target = folder / f"{name}.jpg"
  if target.exists():
    return True
  try:
    r = session.get(url, timeout=30)
    r.raise_for_status()
    picture = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    scale = LONGEST / max(picture.shape[:2])
    if scale < 1:
      picture = cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return cv2.imwrite(str(target), picture, [cv2.IMWRITE_JPEG_QUALITY, 90])
  except Exception:  # some are gone from the web, a few hundred of thousands don't matter
    return False


def public(folder: Path) -> None:
  import requests
  (folder / "img").mkdir(parents=True, exist_ok=True)
  session = requests.Session()
  for scheme in ("http://", "https://"):
    session.mount(scheme, requests.adapters.HTTPAdapter(pool_maxsize=32, max_retries=3))

  labels: dict[str, list] = {}
  archive = folder / "annotations_trainval2017.zip"
  if not archive.exists():
    with session.get("http://images.cocodataset.org/annotations/annotations_trainval2017.zip", stream=True, timeout=60) as r, open(archive, "wb") as f:
      for chunk in r.iter_content(1 << 20):
        f.write(chunk)
  for split in ("train", "val"):
    with zipfile.ZipFile(archive).open(f"annotations/instances_{split}2017.json") as f:
      notes = json.load(f)
    size = {i["id"]: (i["width"], i["height"]) for i in notes["images"]}
    for n in notes["annotations"]:
      if n["category_id"] in (10, 13):
        (w, h), (x, y, bw, bh) = size[n["image_id"]], n["bbox"]
        labels.setdefault(f"coco_{split}_{n['image_id']:012d}", []).append(
          ["light" if n["category_id"] == 10 else "stop", x / w, y / h, (x + bw) / w, (y + bh) / h, n["iscrowd"]])
  _fetch(session, folder, "coco", labels, lambda k: f"http://images.cocodataset.org/{k[1]}2017/{k[2]}.jpg")

  labels = {}
  kinds = {"/m/02pv19": "stop", "/m/015qff": "light"}
  base = "https://storage.googleapis.com/openimages"
  for split, url in (("train", f"{base}/v6/oidv6-train-annotations-bbox.csv"), ("validation", f"{base}/v5/validation-annotations-bbox.csv"),
                     ("test", f"{base}/v5/test-annotations-bbox.csv")):
    with session.get(url, stream=True, timeout=60) as r:
      for line in r.iter_lines(1 << 20, decode_unicode=True):
        c = line.split(",", 11)
        if c[2] in kinds:  # ImageID, Source, LabelName, Confidence, XMin, XMax, YMin, YMax, IsOccluded, IsTruncated, IsGroupOf
          labels.setdefault(f"oi_{split}_{c[0]}", []).append([kinds[c[2]], float(c[4]), float(c[6]), float(c[5]), float(c[7]), int(c[10])])
  _fetch(session, folder, "oi", labels, lambda k: f"https://open-images-dataset.s3.amazonaws.com/{k[1]}/{k[2]}.jpg")


def _fetch(session, folder: Path, part: str, labels: dict[str, list], url) -> None:
  (folder / f"{part}.json").write_text(json.dumps(labels))
  with ThreadPoolExecutor(16) as pool:
    got = sum(pool.map(lambda name: _get(session, name, url(name.split("_")), folder / "img"), labels))
  print(f"{part}: {got} of {len(labels)} pictures, {dict(Counter(b[0] for v in labels.values() for b in v))}", flush=True)


# *** the big detector ***

def tiles(w: int, h: int) -> list[tuple[int, int, int, int]]:
  """The whole picture, and overlapping squares at full size around the horizon, where far away things are"""
  top = min(max(int(h * 0.5) - TILE * 65 // 100, 0), max(h - TILE, 0))
  count = max(math.ceil((w - TILE) / (TILE * 0.52)) + 1, 1)
  lefts = [round(i * (w - TILE) / max(count - 1, 1)) for i in range(count)]
  return [(0, 0, w, h)] + [(x, top, min(x + TILE, w), min(top + TILE, h)) for x in lefts]


class Teacher:
  """Boxes for a picture: rows of kind (0 a traffic light, 1 a stop sign), score, left, top, right, bottom"""
  def __init__(self):
    import torch
    from transformers import AutoModelForObjectDetection
    self.torch, self.lock = torch, threading.Lock()
    self.model = AutoModelForObjectDetection.from_pretrained(TEACHER, torch_dtype=torch.float16).to("cuda").eval()
    names = {n.lower(): i for i, n in self.model.config.id2label.items()}
    self.kinds = torch.tensor([names["traffic light"], names["stop sign"]], device="cuda")

  def __call__(self, picture: np.ndarray) -> np.ndarray:
    torch, (h, w) = self.torch, picture.shape[:2]
    from torchvision.ops import batched_nms
    with self.lock, torch.inference_mode():
      parts = tiles(w, h)
      full = torch.from_numpy(picture).to("cuda").permute(2, 0, 1)[None].half() / 255
      batch = torch.cat([torch.nn.functional.interpolate(full[:, :, y0:y1, x0:x1], (SIZE, SIZE), mode="bilinear", antialias=True)
                         for x0, y0, x1, y1 in parts])
      out = self.model(pixel_values=batch)
      scores, kinds = out.logits.sigmoid()[..., self.kinds].float().max(-1)
      found = []
      for i, (x0, y0, x1, y1) in enumerate(parts):
        keep = scores[i] > KEEP
        cx, cy, bw, bh = out.pred_boxes.float()[i][keep].T
        box = torch.stack([(cx - bw / 2) * (x1 - x0) + x0, (cy - bh / 2) * (y1 - y0) + y0,
                           (cx + bw / 2) * (x1 - x0) + x0, (cy + bh / 2) * (y1 - y0) + y0], 1)
        # cut off by the edge of a part that isn't the edge of the picture: another part has it whole
        cut = (((box[:, 0] < x0 + 3) & (x0 > 0)) | ((box[:, 2] > x1 - 3) & (x1 < w)) |
               ((box[:, 1] < y0 + 3) & (y0 > 0)) | ((box[:, 3] > y1 - 3) & (y1 < h)))
        found.append(torch.cat([kinds[i][keep][~cut, None].float(), scores[i][keep][~cut, None], box[~cut]], 1))
      rows = torch.cat(found)
      return rows[batched_nms(rows[:, 2:], rows[:, 1], rows[:, 0], 0.5)].cpu().numpy()


def _save(folder: Path, name: str, rows: list, **more) -> None:
  boxes = np.array(rows, np.float32).reshape(-1, 7)
  lamps, reds = colors(folder / name, boxes)
  np.savez(folder / f"{name}.npz", boxes=boxes, lamps=lamps, reds=reds, **more)


def teacher(videos: list[Path], folder: Path) -> None:
  """For each minute <drive>--<n>.npz with boxes in the camera's pixels, and the pictures without their lowest rows, as the network gets them"""
  import av

  from openpilot.tools.whiskers.lab.signs.watch import name_of
  look = Teacher()

  def one(video: Path) -> None:
    name = name_of(video)
    if (folder / f"{name}.npz").exists():
      return
    (folder / name).mkdir(parents=True, exist_ok=True)
    start, rows, n = time.monotonic(), [], 0
    with av.open(str(video)) as container:
      for n, frame in enumerate(container.decode(video=0), 1):
        i = n - 1
        if i % STEP:
          continue
        picture = frame.to_ndarray(format="rgb24")
        found = look(picture)
        rows += [[i, *r] for r in found]
        if len(found) or i % (2 * STEP) == 0:
          cv2.imwrite(str(folder / name / f"{i:04d}.jpg"), picture[:1088, 4:1924, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 85])
    _save(folder, name, rows, frames=n)
    print(f"{name}: {n} pictures, {len(rows)} boxes, {time.monotonic() - start:.0f} s", flush=True)
  with ThreadPoolExecutor(4) as pool:
    list(pool.map(one, videos))


def comma10k(clone: Path, folder: Path) -> None:
  """comma's pictures in the same form: comma10k<which>--<n>, where which is a for training, t for testing. The older devices' and the wide camera's
  pictures get an i or w, for data.py: a sign is smaller there."""
  look = Teacher()
  # not imgsd: they show drivers
  pictures = [(p, "i") for p in sorted((clone / "imgs").glob("*.png"))]
  pictures += [(p, "w" if p.name.split("_")[1] == "e" else "n") for p in sorted((clone / "imgs2").glob("*.png"))]
  groups: dict[str, list[Path]] = {}
  for path, camera in pictures:
    device = path.name.split("_")[1 if camera == "i" else 2]
    part = "t" if int(hashlib.md5(device.encode()).hexdigest(), 16) % TEST_SHARE == 0 else "a"
    groups.setdefault(f"comma10k{camera}{part}", []).append(path)
  order = ("na", "nt", "it", "wa", "wt", "ia")  # the 3X's own camera first, then what the testing needs, so that a part of it is useful too
  jobs = [(f"comma10k{part}--{n // 500}", paths[n:n + 500]) for part in order for paths in [groups.get(f"comma10k{part}", [])]
          for n in range(0, len(paths), 500)]

  def one(job: tuple[str, list[Path]]) -> None:
    name, paths = job
    if (folder / f"{name}.npz").exists():
      return
    (folder / name).mkdir(parents=True, exist_ok=True)
    rows: list = []
    for i, path in enumerate(paths):
      picture = cv2.imread(str(path), cv2.IMREAD_COLOR)
      if picture is None:
        continue
      found = look(picture[..., ::-1].copy())
      if picture.shape[1] == 1928:
        picture = picture[:1088, 4:1924]
      else:
        found[:, [2, 4]] += 4  # as if the picture began 4 pixels in, like the others
      rows += [[i, *r] for r in found]
      cv2.imwrite(str(folder / name / f"{i:04d}.jpg"), picture, [cv2.IMWRITE_JPEG_QUALITY, 90])
    _save(folder, name, rows, frames=len(paths), names=np.array([p.name for p in paths]))
    print(f"{name}: {len(paths)} pictures, {len(rows)} boxes", flush=True)
  with ThreadPoolExecutor(4) as pool:
    list(pool.map(one, jobs))


def cut_out(picture: np.ndarray, box: Iterable[float]) -> np.ndarray:
  """The box's part of a saved picture, in RGB"""
  x0, y0, x1, y1 = box
  left, top, right, bottom = max(round(x0 - 4), 0), max(round(y0), 0), max(round(x1 - 4), 0), max(round(y1), 0)
  return picture[top:bottom, left:right, ::-1].copy()


def colors(pictures: Path, boxes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
  """Which lamp each light has lit, in a drive also by the pictures before and after: red, unclear, red is red. And how red each stop sign is."""
  lamps, reds = np.full(len(boxes), UNKNOWN, np.int8), np.zeros(len(boxes), np.float32)
  for frame in np.unique(boxes[:, 0]):
    picture = cv2.imread(str(pictures / f"{int(frame):04d}.jpg"), cv2.IMREAD_COLOR)
    if picture is None:
      continue
    for n in np.flatnonzero(boxes[:, 0] == frame):
      crop = cut_out(picture, boxes[n, 3:])
      if crop.size and boxes[n, 1] == 0:
        lamps[n] = lamp_of(crop)
      elif crop.size:
        reds[n] = redder(crop)
  if not pictures.name.startswith("comma10k"):
    for rows in link(boxes[boxes[:, 1] == 0]):
      rows = np.flatnonzero(boxes[:, 1] == 0)[rows]
      known = [i for i, n in enumerate(rows) if lamps[n] != UNKNOWN]
      for a, b in itertools.pairwise(known):
        if lamps[rows[a]] == lamps[rows[b]] and boxes[rows[b], 0] - boxes[rows[a], 0] <= 6 * STEP:
          lamps[rows[a:b]] = lamps[rows[a]]
  return lamps, reds


# *** what is in doubt ***

def link(boxes: np.ndarray, step: int = STEP) -> list[list[int]]:
  """The rows of one thing over the pictures of a minute, greedy by the nearest middle"""
  tracks: list[dict] = []
  for n in np.argsort(boxes[:, 0], kind="stable"):
    frame, kind, _, x0, y0, x1, y1 = boxes[n]
    u, v, h = (x0 + x1) / 2, (y0 + y1) / 2, y1 - y0
    best, best_miss = None, math.inf
    for t in tracks:
      dt = frame - t["frame"]
      if t["kind"] != kind or not 0 < dt <= 3 * step or not 0.55 < h / t["h"] < 1.9:
        continue
      miss = math.hypot(u - t["u"] - t["du"] * dt, v - t["v"] - t["dv"] * dt)
      if miss < max(1.6 * max(h, t["h"]), 26) + 2.0 * dt and miss < best_miss:
        best, best_miss = t, miss
    if best is None:
      tracks.append({"kind": kind, "frame": frame, "u": u, "v": v, "h": h, "du": 0.0, "dv": 0.0, "rows": [int(n)]})
      continue
    dt = frame - best["frame"]
    best.update(du=(best["du"] + (u - best["u"]) / dt) / 2, dv=(best["dv"] + (v - best["v"]) / dt) / 2, frame=frame, u=u, v=v, h=h)
    best["rows"].append(int(n))
  return [t["rows"] for t in tracks]


def doubts(folder: Path, looks: Path | None, kind: int, everything: bool) -> Iterator[dict]:
  """Things to ask about. kind: 0 a stop sign, 1 a light, as in KINDS"""
  review = load_review(folder)
  for file in sorted((folder / "frames").glob("*.npz")):
    with np.load(file) as saved:
      name, big, reds = file.stem, saved["boxes"], saved["reds"]
    said = review.get(name, {})
    single = name.startswith("comma10k")
    mine = np.zeros((0, 7), np.float32)
    if looks is not None and (looks / f"{name}.npz").exists():
      rows = np.load(looks / f"{name}.npz")["rows"]
      mine = np.c_[rows[:, 0], 1 - rows[:, 1], rows[:, 2], rows[:, 7] + 4, rows[:, 8], rows[:, 9] + 4, rows[:, 10]].astype(np.float32)
      mine = mine[((mine[:, 0] % STEP == 0) | single) & (mine[:, 2] > KEEP)]
    seen = {(int(b[0]), int(b[1])): [] for b in mine}
    for b in mine:
      seen[(int(b[0]), int(b[1]))].append(b)
    for source, boxes in (("big", big), ("small", mine)):
      others = seen if source == "big" else {}
      if source == "small":
        for b in big:
          others.setdefault((int(b[0]), int(b[1])), []).append(b)
      chosen = boxes[boxes[:, 1] == 1 - kind]
      index = np.flatnonzero(boxes[:, 1] == 1 - kind)
      if kind == 0 and source == "big":  # the others are backs, data.py knows
        index = index[reds[index] >= 0]
        chosen = boxes[index]
      for rows in [[i] for i in range(len(chosen))] if single else link(chosen):
        mine_rows = chosen[rows]
        best = float(mine_rows[:, 2].max())
        height = float(np.median(mine_rows[:, 6] - mine_rows[:, 4]))
        if best < 0.3 or height < 9 or (not single and len(rows) < 2) or (source == "big" and all(str(index[i]) in said for i in rows)):
          continue
        met = [max((float(o[2]) for o in others.get((int(b[0]), int(b[1])), []) if overlap(b[3:], o[3:]) > 0.5), default=0.0) for b in mine_rows]
        other = max(met)
        if source == "small" and (other > 0 or any(overlap(b[3:], m[3:]) > 0.5 and int(b[0]) == m[0] for m in said.get("more", []) for b in mine_rows)):
          continue  # the big one's turn has it, or it was asked before
        agree = min(best, other) > 0.6
        if agree and not everything:
          continue
        worth = math.sqrt(min(height, 60)) * (abs(best - other) + 0.5 * (1 - abs(2 * max(best, other) - 1)))
        yield {"minute": name, "source": source, "kind": kind, "worth": worth, "score": best, "other": other,
               "rows": [int(index[i]) for i in rows] if source == "big" else [], "boxes": [[float(x) for x in b] for b in mine_rows]}


def grid(folder: Path, things: list[dict], out: Path) -> int:
  """Things that were seen only once, 10 x 16 on a picture, each with its number"""
  tiles = []
  for number, thing in enumerate(things):
    frame, _, _, x0, y0, x1, y1 = thing["boxes"][0]
    picture = cv2.imread(str(folder / "frames" / thing["minute"] / f"{int(frame):04d}.jpg"), cv2.IMREAD_COLOR)
    scale = TILE_SEEN / (max(x1 - x0, y1 - y0) * 2.2 + 6)
    move = np.array([[scale, 0, TILE_SEEN / 2 - ((x0 + x1) / 2 - 4) * scale], [0, scale, TILE_SEEN / 2 - (y0 + y1) / 2 * scale]])
    tile = cv2.warpAffine(picture, move, (TILE_SEEN, TILE_SEEN), flags=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    tile = np.clip((tile / 255.0) ** 0.75 * 255, 0, 255).astype(np.uint8)
    cv2.rectangle(tile, (0, 0), (9 * len(str(number)) + 3, 14), (0, 0, 0), -1)
    cv2.putText(tile, str(number), (2, 11), 0, 0.42, (0, 255, 255), 1, cv2.LINE_AA)
    tiles.append(cv2.copyMakeBorder(tile, 0, 2, 0, 2, cv2.BORDER_CONSTANT))
  per = 10 * 16
  for n in range(0, len(tiles), per):
    page = tiles[n:n + per]
    page += [np.zeros_like(tiles[0])] * (-len(page) % 16)
    cv2.imwrite(str(out / f"todo_{n // per}.jpg"), np.vstack([np.hstack(page[i:i + 16]) for i in range(0, len(page), 16)]))
  return math.ceil(len(tiles) / per)


def sheets(folder: Path, things: list[dict], out: Path) -> int:
  """Up to 28 things on each picture, a row each: its number, then what it looked like, from far to near. Many more if they were seen only once"""
  strips, last, picture = [], None, None
  out.mkdir(parents=True, exist_ok=True)
  for old in out.glob("todo_*.jpg"):
    old.unlink()
  if things and all(len(t["boxes"]) == 1 for t in things):
    return grid(folder, things, out)
  for number, thing in enumerate(things):
    boxes = thing["boxes"]
    strip = np.zeros((CROP, 150 + ACROSS * CROP, 3), np.uint8)
    heights = f"{boxes[0][6] - boxes[0][4]:.0f}-{boxes[-1][6] - boxes[-1][4]:.0f} px"
    where = thing["minute"].split("--")
    texts = f"#{number}", f"{where[0].split('-')[0][-10:]}:{where[-1]}", f"{thing['source']} {thing['score']:.2f}/{thing['other']:.2f}", heights
    for i, text in enumerate(texts):
      cv2.putText(strip, text, (3, 17 + 20 * i), 0, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
    for slot, i in enumerate(np.unique(np.linspace(0, len(boxes) - 1, min(ACROSS, len(boxes))).round().astype(int))):
      frame, _, _, x0, y0, x1, y1 = boxes[i]
      path = folder / "frames" / thing["minute"] / f"{int(frame):04d}.jpg"
      if path != last:
        last, picture = path, cv2.imread(str(path), cv2.IMREAD_COLOR)
      if picture is None:
        continue
      scale = CROP / (max(x1 - x0, y1 - y0) * 1.7 + 6)
      move = np.array([[scale, 0, CROP / 2 - ((x0 + x1) / 2 - 4) * scale], [0, scale, CROP / 2 - (y0 + y1) / 2 * scale]])
      crop = cv2.warpAffine(picture, move, (CROP, CROP), flags=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
      strip[:, 150 + slot * CROP:150 + (slot + 1) * CROP] = np.clip((crop / 255.0) ** 0.75 * 255, 0, 255)
    strips.append(strip)
  per = 2 * DOWN
  for n in range(0, len(strips), per):
    page = strips[n:n + per] + [np.zeros_like(strips[0])] * (per - len(strips[n:n + per]))
    cv2.imwrite(str(out / f"todo_{n // per}.jpg"), np.hstack([np.vstack(page[:DOWN]), np.full((CROP * DOWN, 6, 3), 90, np.uint8), np.vstack(page[DOWN:])]))
  return math.ceil(len(strips) / per)


def load_review(folder: Path) -> dict:
  file = folder / "review.json"
  return json.loads(file.read_text()) if file.is_file() else {}


def say(folder: Path, words: list[str]) -> None:
  """review.json: {"<minute>": {"<row of its boxes>": word, "more": [[frame, kind, word, left, top, right, bottom], ...]}}"""
  things = json.loads((folder / "todo.json").read_text())
  review = load_review(folder)
  count: Counter = Counter()
  for part in words:
    numbers, _, answer = part.partition("=")
    said_words = answer.split(",")
    if any(word not in WORDS for word in said_words):
      raise SystemExit(f"{answer}: one of {', '.join(WORDS)}")
    first, _, last = numbers.partition("-")
    for number in range(int(first), int(last or first) + 1):
      thing = things[number]
      said = review.setdefault(thing["minute"], {})
      if len(said_words) not in (1, len(thing["boxes"])):
        raise SystemExit(f"{number} has {len(thing['boxes'])} pictures, not {len(said_words)}")
      each = said_words * len(thing["boxes"]) if len(said_words) == 1 else said_words
      if thing["rows"]:
        said.update({str(row): word for row, word in zip(thing["rows"], each, strict=True)})
      else:  # only the small network saw it
        said.setdefault("more", []).extend([int(b[0]), 1 - thing["kind"], word, *b[3:]] for b, word in zip(thing["boxes"], each, strict=True))
      count.update(set(each))
  part_file = folder / "review.part.json"
  part_file.write_text(json.dumps(review))
  os.replace(part_file, folder / "review.json")
  print(dict(count))


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--folder", type=Path, default=library.LAB / "signs")
  sub = p.add_subparsers(dest="what", required=True)
  sub.add_parser("public")
  a = sub.add_parser("comma10k")
  a.add_argument("clone", type=Path)
  a = sub.add_parser("teacher")
  a.add_argument("videos", nargs="+", type=Path)
  sub.add_parser("colors", help="the colors of lights and signs again, after a change to lamp_of or redder")
  a = sub.add_parser("todo")
  a.add_argument("kind", choices=KINDS)
  a.add_argument("--looks", type=Path, help="what watch.py found with the network of today")
  a.add_argument("--only", nargs="*", default=[], help="drives, by the start of their name")
  a.add_argument("--most", type=int, default=112)
  a.add_argument("--small", action="store_true", help="only what the small network sees and the big one doesn't: its false ones, to learn from")
  a.add_argument("--all", action="store_true", help="also what both agree on")
  a = sub.add_parser("say")
  a.add_argument("words", nargs="+")
  args = p.parse_args()
  cv2.setNumThreads(1)
  if args.what == "public":
    public(args.folder / "public")
  elif args.what == "comma10k":
    comma10k(args.clone, args.folder / "frames")
  elif args.what == "teacher":
    teacher(args.videos, args.folder / "frames")
  elif args.what == "colors":
    for file in sorted((args.folder / "frames").glob("*.npz")):
      with np.load(file) as saved:
        kept = dict(saved)
      kept["lamps"], kept["reds"] = colors(file.with_suffix(""), kept["boxes"])
      np.savez(file, **kept)
      print(file.stem, dict(Counter(LAMPS[n] if n != UNKNOWN else "?" for n in kept["lamps"][kept["boxes"][:, 1] == 0].tolist())), flush=True)
  elif args.what == "todo":
    things = [t for t in doubts(args.folder, args.looks, KINDS.index(args.kind), args.all)
              if (not args.only or t["minute"].startswith(tuple(args.only))) and (t["source"] == "small" or not args.small)]
    things = sorted(things, key=lambda t: -t["worth"])[:args.most]
    (args.folder / "todo.json").write_text(json.dumps(things))
    pages = sheets(args.folder, things, args.folder / "sheets")
    print(f"{len(things)} things on {pages} sheets in {args.folder / 'sheets'}")
  else:
    say(args.folder, args.words)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
