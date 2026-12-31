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
STATE = "state.json"  # what progress.py found out
KINDS = {".mp4": "video/mp4", ".webp": "image/webp"}
NAME = re.compile(r"[a-z0-9-]{1,80}-[0-9a-f]{10}\.(?:mp4|webp)")  # the end is of the content: a changed clip has another name
MOST = 20_000_000  # bytes. Clips are for a phone
KEPT = {"Cache-Control": "private, max-age=604800, immutable", "Accept-Ranges": "bytes"}


def listing() -> dict:
  """With only the clips that are there: a missing one would be a player that never starts. Words and clips are written by hand, where each improvement
  is now comes from progress.py."""
  value, now = read_json(FOLDER / "improvements.json"), read_json(FOLDER / STATE)
  items = [i for i in value.get("items", []) if isinstance(i, dict)]
  status, filmed = now.get("status", {}), now.get("filmed", {})
  for item in items:
    item["status"] = status.get(item["id"]) or ("testing" if item.get("commits") else "open")
    switch = item.pop("switch", "")  # the 3X says how it is set, until then what it will be set to
    item["switched"] = (now.get("set", {}).get(switch, "") if item["status"] == "car" else "") or now.get("switched", {}).get(switch, "")
    item["comes"], item["since"] = now.get("comes", {}).get(item["id"], ""), now.get("since", {}).get(item["id"], 0)
    item["driven"], item["overtaken"] = (item["id"] in now.get(k, []) for k in ("driven", "overtaken"))
    item["off"] = item["id"] in now.get("off", [])
    for group in item.get("groups", []):
      there = [c for c in group.get("clips", []) if all(find(c[k]) for k in ("src", "poster") if k in c)]
      group["clips"] = [c | {"beside": filmed.get(c.get("version"), "")} for c in there]
    item["groups"] = [g for g in item.get("groups", []) if g["clips"]]
  about = {k: now.get(k) for k in ("at", "car", "next", "cloud")}
  about |= {k: now.get(k) or [] for k in ("versions", "branches", "found", "problems", "builds", "mismatch", "undescribed")}
  return about | {"items": items, "asked": value.get("asked", [])}


def goals() -> dict:
  """How far the big things are, for the Sessions page. Short: a phone gets it with the first page."""
  now = read_json(FOLDER / STATE)
  return {"at": now.get("at"), "goals": now.get("goals") or []}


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
