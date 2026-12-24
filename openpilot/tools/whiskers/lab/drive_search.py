#!/usr/bin/env python3
"""Search your drives by words: "a truck beside me", "rain", "tunnel", "traffic cones".

  python -m openpilot.tools.whiskers.lab.drive_search index ~/Videos/WhiskersPilot       # while the computer is idle
  python -m openpilot.tools.whiskers.lab.drive_search search ~/Videos/WhiskersPilot "a truck beside me" "heavy rain"

One picture a second from every minute of road video goes through SigLIP 2 (google/siglip2-so400m-patch14-384, Apache-2.0; on a computer
without a graphics card, the smaller google/siglip2-base-patch16-224). The index is in .whiskers_search next to the drives, grows with new
drives only, and can be stopped at any time. The model is downloaded once, after asking; nothing about the drives leaves this computer.
The camera that looks into the car is never read.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.idle import measure, wait_until_idle

# Apache-2.0, pinned
MODELS = {"large": ("google/siglip2-so400m-patch14-384", "e8e487298228002f3d8a82e0cd5c8ea9c567f57f", "4.5 GB"),
          "small": ("google/siglip2-base-patch16-224", "75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2", "1.5 GB")}
FOLDER = ".whiskers_search"
BATCH = 16
SAME_MOMENT = 15  # seconds: hits closer than this are shown once


class Siglip:
  def __init__(self, size: str, yes: bool = False, device: str | None = None):
    import torch
    from huggingface_hub import try_to_load_from_cache
    from transformers import AutoModel, AutoProcessor
    name, revision, gigabytes = MODELS[size]
    here = isinstance(try_to_load_from_cache(name, "model.safetensors", revision=revision), str)
    library.ask_to_download(f"the model {name} (Apache-2.0, from Hugging Face)", gigabytes, yes, here)
    self.torch = torch
    self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    self.processor = AutoProcessor.from_pretrained(name, revision=revision)
    self.model = AutoModel.from_pretrained(name, revision=revision, dtype=torch.float16 if self.device == "cuda" else torch.float32).to(self.device).eval()

  def _unit(self, features) -> np.ndarray:
    features = getattr(features, "pooler_output", features)  # newer transformers wrap it
    features = features.float()
    return (features / features.norm(dim=-1, keepdim=True)).cpu().numpy()

  def images(self, pictures: list[np.ndarray]) -> np.ndarray:
    inputs = self.processor(images=pictures, return_tensors="pt").to(self.device)
    with self.torch.inference_mode():
      return self._unit(self.model.get_image_features(pixel_values=inputs["pixel_values"].to(self.model.dtype)))

  def texts(self, words: list[str]) -> np.ndarray:
    # the model learned from lower case captions, padded to 64 tokens
    inputs = self.processor(text=[f"a photo of {w.lower()}." for w in words], padding="max_length", max_length=64, truncation=True,
                            return_tensors="pt").to(self.device)
    with self.torch.inference_mode():
      return self._unit(self.model.get_text_features(**inputs))

  @property
  def memory_mb(self) -> float:
    return self.torch.cuda.memory_reserved() / 1e6 + 500 if self.device == "cuda" else 0.0


class Index:
  """A file of pictures' fingerprints for every minute of video, and a list of what they are from."""

  def __init__(self, root: Path, model: str):
    self.root, self.folder = root, root / FOLDER
    self.list = self.folder / "index.json"
    try:
      data = json.loads(self.list.read_text())
    except (OSError, ValueError):
      data = {}
    # fingerprints of another model can't be compared with this one's: start again
    self.model = model
    self.files: dict[str, dict] = data.get("files", {}) if data.get("model") == model else {}

  def stamp(self, path: Path) -> list[int]:
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]

  def key(self, path: Path) -> str:
    return path.relative_to(self.root).as_posix()

  def has(self, path: Path) -> bool:
    entry = self.files.get(self.key(path))
    return entry is not None and entry["stamp"] == self.stamp(path) and (self.folder / entry["vectors"]).is_file()

  def add(self, path: Path, drive: str, minute: int, seconds: list[float], vectors: np.ndarray) -> None:
    key = self.key(path)
    name = hashlib.sha256(key.encode()).hexdigest()[:20] + ".npy"
    self.folder.mkdir(parents=True, exist_ok=True)
    partial = self.folder / (name + ".partial")
    with open(partial, "wb") as f:
      np.save(f, vectors.astype(np.float16))
    partial.replace(self.folder / name)
    self.files[key] = {"stamp": self.stamp(path), "drive": drive, "minute": minute, "seconds": seconds, "vectors": name}
    library.write_json(self.list, {"model": self.model, "files": self.files})

  def forget_gone(self) -> None:
    for key in [k for k in self.files if not (self.root / k).is_file()]:
      (self.folder / self.files.pop(key)["vectors"]).unlink(missing_ok=True)
      library.write_json(self.list, {"model": self.model, "files": self.files})

  def search(self, query: np.ndarray, top: int = 20) -> list[dict]:
    hits = []
    for key, entry in self.files.items():
      scores = np.load(self.folder / entry["vectors"]).astype(np.float32) @ query
      for second, score in zip(entry["seconds"], scores, strict=True):
        hits.append({"file": key, "drive": entry["drive"], "minute": entry["minute"], "second": second, "score": float(score)})
    hits.sort(key=lambda h: -h["score"])
    out: list[dict] = []
    for hit in hits:
      at = 60 * hit["minute"] + hit["second"]
      if not any(o["drive"] == hit["drive"] and abs(60 * o["minute"] + o["second"] - at) < SAME_MOMENT for o in out):
        out.append(hit)
      if len(out) == top:
        break
    return out


def index_drives(root: Path, model, name: str, say: Callable[[str], None] = print, wait: Callable[[], None] = lambda: None,
                 limit: int | None = None) -> tuple[int, int]:
  """Fingerprint what isn't yet. Returns (files done now, files left)."""
  index = Index(root, name)
  index.forget_gone()
  todo = [(path, drive, minute) for path, drive, minute in library.videos(root) if not index.has(path)]
  done = 0
  for path, drive, minute in todo:
    if limit is not None and done >= limit:
      break
    wait()
    seconds, vectors, batch = [], [], []
    try:
      for second, picture in library.pictures(path):
        seconds.append(second)
        batch.append(picture)
        if len(batch) == BATCH:
          wait()
          vectors.append(model.images(batch))
          batch = []
      if batch:
        vectors.append(model.images(batch))
    except ValueError as e:  # not a video, or cut off
      say(f"{index.key(path)}: {e}")
      continue
    if not seconds:
      continue
    index.add(path, drive, minute, seconds, np.concatenate(vectors))
    done += 1
    say(f"{done} of {len(todo)}: {index.key(path)}, {len(seconds)} pictures")
  return done, len(todo) - done


def clock(hit: dict) -> str:
  at = int(60 * hit["minute"] + hit["second"])
  return f"{at // 60}:{at % 60:02d}"


def page(root: Path, found: dict[str, list[dict]]) -> str:
  """An HTML page of its own: the pictures are inside it, and it loads nothing."""
  style = ("body{font:15px system-ui;margin:2em;background:#111;color:#eee}a{color:#8cf}img{width:320px;border-radius:6px}" +
           "figure{display:inline-block;margin:0 1em 1em 0;width:320px;vertical-align:top}")
  parts = [f"<!doctype html><meta charset=utf-8><title>Drive search</title><style>{style}</style>"]
  for words, hits in found.items():
    parts.append(f"<h2>{html.escape(words)}</h2>")
    for hit in hits:
      path = root / hit["file"]
      try:
        picture = library.picture_at(path, hit["second"])
        image = f'<img src="data:image/jpeg;base64,{base64.b64encode(library.jpeg(picture)).decode()}">' if picture is not None else ""
      except (OSError, ValueError):
        image = ""
      link = html.escape(path.resolve().as_uri())
      caption = f'{html.escape(hit["drive"])}<br>{clock(hit)} into the drive, match {hit["score"]:.2f}<br>'
      parts.append(f'<figure>{image}<figcaption>{caption}<a href="{link}">video</a>, {hit["second"]:.0f} s in</figcaption></figure>')
  return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("command", choices=("index", "search"))
  p.add_argument("drives", type=Path)
  p.add_argument("words", nargs="*", help="what to search for, each in quotes")
  p.add_argument("--size", choices=list(MODELS), help="default: large with a graphics card, else small")
  p.add_argument("--yes", action="store_true", help="download the model without asking")
  p.add_argument("--now", action="store_true", help="don't wait for the computer to be idle")
  p.add_argument("--top", type=int, default=20)
  p.add_argument("--out", type=Path, help="default: search.html in the index folder")
  args = p.parse_args(argv)
  if not args.drives.is_dir():
    p.error(f"{args.drives} isn't a folder")
  root = args.drives.resolve()

  if args.size is None:
    import torch
    args.size = "large" if torch.cuda.is_available() else "small"
  name = MODELS[args.size][0]
  if args.command == "search":
    index = Index(root, name)
    if not args.words:
      p.error("say what to search for")
    if not index.files:
      print(f"nothing indexed for {name} yet: drive_search index {args.drives}")
      return 1
  elif not args.now:
    wait_until_idle()
  model = Siglip(args.size, args.yes)
  if args.command == "index":
    wait = (lambda: None) if args.now else (lambda: wait_until_idle(check=lambda: measure(model.memory_mb)))
    done, left = index_drives(root, model, name, wait=wait)
    print(f"{done} minutes indexed, {left} left")
    return 0

  queries = model.texts(args.words)
  found = {words: index.search(query, args.top) for words, query in zip(args.words, queries, strict=True)}
  for words, hits in found.items():
    print(f"{words}:")
    for hit in hits:
      print(f"  {hit['score']:.3f}  {hit['drive']}  {clock(hit)}  {hit['file']}")
  out = args.out or root / FOLDER / "search.html"
  out.parent.mkdir(parents=True, exist_ok=True)
  out.write_text(page(root, found), encoding="utf-8")
  print(out)
  return 0


if __name__ == "__main__":
  sys.exit(main())
