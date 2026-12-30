"""What got better, for the Improvements page: a list with short clips and pictures, from a private folder of this computer. Clips of real drives show
real places, so nothing of it is in the repository, and public.py gives it only to who is signed in. improvement_clips.py makes the folder.

Read from the disk by whoever answers, never through the list of sessions: that must not get slower for it.
"""

from __future__ import annotations

import re
from pathlib import Path

from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.ops.sources import read_json

FOLDER = hosts.LAB / "improvements"
KINDS = {".mp4": "video/mp4", ".webp": "image/webp"}
NAME = re.compile(r"[a-z0-9-]{1,80}-[0-9a-f]{10}\.(?:mp4|webp)")  # the end is of the content: a changed clip has another name
MOST = 20_000_000  # bytes. Clips are for a phone
KEPT = {"Cache-Control": "private, max-age=604800, immutable", "Accept-Ranges": "bytes"}


def listing() -> dict:
  """With only the clips that are there: a missing one would be a player that never starts."""
  value = read_json(FOLDER / "improvements.json")
  items = [i for i in value.get("items", []) if isinstance(i, dict)]
  for item in items:
    for group in item.get("groups", []):
      group["clips"] = [c for c in group.get("clips", []) if all(find(c[k]) for k in ("src", "poster") if k in c)]
    item["groups"] = [g for g in item.get("groups", []) if g["clips"]]
  return {"updated": value.get("updated"), "warning": value.get("warning", ""), "versions": value.get("versions", []), "items": items}


def find(name) -> Path | None:
  path = FOLDER / "media" / name if isinstance(name, str) and NAME.fullmatch(name) else None
  return path if path and path.is_file() and path.stat().st_size <= MOST else None


def media(name: str, wanted: str | None) -> tuple[int, bytes, str, dict[str, str]] | None:
  """Status, content, kind and headers. wanted is the Range header: an iPhone plays no video from a server that doesn't know it."""
  if (path := find(name)) is None:
    return None
  size, kind = path.stat().st_size, KINDS[path.suffix]
  m = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", (wanted or "").strip())
  if m is None or not (m[1] or m[2]):  # none, or one that may be ignored, such as several at once
    return 200, path.read_bytes(), kind, KEPT
  first, last = (int(m[1]), min(int(m[2] or size - 1), size - 1)) if m[1] else (max(size - int(m[2]), 0), size - 1)
  if first > last:
    return 416, b"", kind, {"Content-Range": f"bytes */{size}"}
  with open(path, "rb") as f:
    f.seek(first)
    return 206, f.read(last - first + 1), kind, KEPT | {"Content-Range": f"bytes {first}-{last}/{size}"}
