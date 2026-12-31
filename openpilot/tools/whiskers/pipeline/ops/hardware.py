"""The engineering projects for the car, for the Hardware page: what each is for, its parts and prices, what is decided and what is open.

web/hardware.json is written by hand from the documents that it names, with the contents that each of them had then. progress.py looks at the branches over
and over, so the page can say by itself which document has changed since. Adding up is left to the page: a total that is typed in is wrong sooner or later.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from openpilot.tools.whiskers.pipeline.ops import improvements
from openpilot.tools.whiskers.pipeline.ops.sources import read_json

FILE = Path(__file__).resolve().parent / "web" / "hardware.json"
MORE = {"computers": FILE.with_name("computers.json"), "sensors": FILE.with_name("sensors.json")}  # every computer and every sensor that was compared


def newer(git: Callable[..., str]) -> list[str]:
  """The documents that say something else by now. One whose branch is gone says nothing."""
  out = []
  for name, s in read_json(FILE).get("sources", {}).items():
    try:
      now = git("rev-parse", "--verify", "-q", f"refs/remotes/origin/{s['branch']}:{s['path']}").strip()
    except subprocess.CalledProcessError:
      continue
    if now != s["blob"]:
      out.append(name)
  return out


def listing() -> dict:
  return read_json(FILE) | {name: read_json(path) for name, path in MORE.items()} | {"newer": read_json(improvements.FOLDER / improvements.STATE).get("documents", [])}
