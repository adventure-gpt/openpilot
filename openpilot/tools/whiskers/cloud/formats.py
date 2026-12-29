"""The video formats that can be chosen wherever a video is played, shared or saved. docs/whiskerspilot/SHARE.md

formats.json holds them once somebody has changed one; before that there are the ones below. Each is a recipe (cut.py) with a name. All can be changed and
removed, and the ones below can be brought back. A link keeps its own copy, so that changing a format here never changes what was sent.
Only the standard library, and Python 3.8.
"""
from __future__ import annotations

import secrets
import threading
from pathlib import Path

try:
  from openpilot.tools.whiskers.cloud.cut import data_rate, recipe
  from openpilot.tools.whiskers.cloud.store import Refused, read_json, write_json
except ImportError:  # on the server, where this folder is all there is
  from cut import data_rate, recipe  # ty: ignore[import-not-found]
  from store import Refused, read_json, write_json  # ty: ignore[import-not-found]

FILE = "formats.json"
MOST, NAME = 40, 40
FIRST = (
  {"id": "standard", "name": "Standard", "cameras": ["road"], "width": 1280, "height": 800, "quality": 24},
  {"id": "all-cameras", "name": "All cameras", "layout": "pip", "cameras": ["road", "wide", "cabin"], "width": 1280, "height": 800, "quality": 24},
  {"id": "upright", "name": "Upright for phones", "layout": "stack", "cameras": ["road", "cabin"], "width": 720, "height": 1280, "quality": 25},
  {"id": "small", "name": "Small file", "cameras": ["road"], "width": 640, "height": 400, "quality": 28},
  {"id": "best", "name": "Best quality", "cameras": ["road"], "width": 1920, "height": 1200, "quality": 20},
)


def checked(value: dict, known: list) -> dict:
  name = " ".join(str(value.get("name") or "").split())
  if not 1 <= len(name) <= NAME or not name.isprintable():
    raise Refused(400, f"Give the format a name of up to {NAME} characters.")
  if any(f["name"].casefold() == name.casefold() for f in known):
    raise Refused(409, f"There is a format called “{name}” already.")
  return {"name": name, **recipe(value)}


class Formats:
  def __init__(self, root: Path):
    self.path, self.lock = Path(root) / FILE, threading.Lock()

  def load(self) -> dict:
    """What can't be read is left out, so that one odd entry never takes the others along."""
    kept, found = read_json(self.path, {}), []
    for value in kept.get("formats", FIRST) if isinstance(kept.get("formats", []), list) else FIRST:
      try:
        found.append({"id": str(value["id"]), **checked(value, found)})
      except (Refused, KeyError, TypeError, AttributeError):
        continue
    found = found or [{"id": f["id"], **checked(f, [])} for f in FIRST[:1]]
    favorite = kept.get("favorite")
    return {"formats": found, "favorite": favorite if any(f["id"] == favorite for f in found) else found[0]["id"]}

  def list(self) -> dict:
    found = self.load()
    return {**found, "formats": [{**f, "rate": data_rate(f)} for f in found["formats"]], "missing": len(self.gone(found["formats"]))}

  @staticmethod
  def gone(formats: list) -> list:
    """Which of the first ones aren't there anymore."""
    ids, names = {f["id"] for f in formats}, {f["name"].casefold() for f in formats}
    return [f for f in FIRST if f["id"] not in ids and f["name"].casefold() not in names]

  def save(self, value, which: str | None = None) -> str:
    """A new one, or another one in the place of which."""
    if not isinstance(value, dict):
      raise Refused(400, "That isn't a video format.")
    with self.lock:
      state = self.load()
      formats = state["formats"]
      at = next((i for i, f in enumerate(formats) if f["id"] == which), None)
      if which is not None and at is None:
        raise Refused(404, "This format was removed.")
      if at is None and len(formats) >= MOST:
        raise Refused(409, f"{MOST} formats are the most. Remove one that you don't use.")
      made = {"id": which or secrets.token_hex(6), **checked(value, [f for f in formats if f["id"] != which])}
      if at is None:
        formats.append(made)
      else:
        formats[at] = made
      write_json(self.path, state)
      return made["id"]

  def remove(self, which: str) -> None:
    with self.lock:
      state = self.load()
      left = [f for f in state["formats"] if f["id"] != which]
      if len(left) == len(state["formats"]):
        raise Refused(404, "This format was removed.")
      if not left:
        raise Refused(409, "This is the last format. Make another one first.")
      write_json(self.path, {"formats": left, "favorite": state["favorite"] if state["favorite"] != which else left[0]["id"]})

  def favor(self, which: str) -> None:
    with self.lock:
      state = self.load()
      if all(f["id"] != which for f in state["formats"]):
        raise Refused(404, "This format was removed.")
      write_json(self.path, {**state, "favorite": which})

  def restore(self) -> None:
    """Brings back the first ones that were removed. The others stay as they are."""
    with self.lock:
      state = self.load()
      state["formats"] += [{"id": f["id"], **checked(f, state["formats"])} for f in self.gone(state["formats"])]
      write_json(self.path, state)
