#!/usr/bin/env python3
"""Can everybody read it? The contrast of every color pair the fork uses for text and state, also with color blindness (WhiskersPilot).

  python openpilot/tools/whiskers/color_check.py                    the table; fails if a pair falls short
  python openpilot/tools/whiskers/color_check.py --pictures in out  screenshots as seen with each kind of color blindness

The colors are read from the source files, so this needs no raylib and runs anywhere, and a changed color is checked as it is.

WCAG 2: text needs 4.5:1, large text 3:1 (from 24 px bold at arm's length; here: the alerts and the speed, from 80 px), a sign or a control 3:1.
Color blindness is simulated with Machado et al. (2009) at full strength. States must never differ by hue alone: each set of states here differs
in brightness for every kind of sight, or names what else tells them apart (and the check that can be made of that is made).
"""
from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]  # openpilot/
SOURCES = {
  "theme": "whiskers/theme.py",
  "hud": "selfdrive/ui/onroad/hud_renderer.py",
  "alert": "selfdrive/ui/onroad/alert_renderer.py",
  "road": "selfdrive/ui/onroad/augmented_road_view.py",
  "nav": "selfdrive/ui/whiskers/nav_panel.py",
  "map": "selfdrive/ui/whiskers/map_view.py",
}
TEXT, LARGE, SIGN = 4.5, 3.0, 3.0
DIFFERENT = 1.5  # contrast between two states' colors from which brightness alone tells them apart

# Machado, Oliveira, Fernandes 2009, severity 1.0, on linear RGB
VISION = {
  "normal": np.eye(3),
  "protan": np.array([[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]]),
  "deutan": np.array([[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.011820, 0.042940, 0.968881]]),
  "tritan": np.array([[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.303900]]),
}
NAMED = {"WHITE": (255, 255, 255, 255), "BLACK": (0, 0, 0, 255), "BLANK": (0, 0, 0, 0)}


def _colors(source: str, theme: dict) -> dict:
  """NAME or CLASS.NAME or DICT[key] to (r, g, b, a), from rl.Color(...), theme.NAME, rl.WHITE and (r, g, b) tuples."""
  found: dict = {}

  def value(node) -> tuple | None:
    if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "Color" and all(isinstance(a, ast.Constant) for a in node.args):
      return tuple(a.value for a in node.args)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
      if node.value.id == "theme":
        return theme.get(node.attr)
      if node.value.id == "rl":
        return NAMED.get(node.attr)
    if isinstance(node, ast.Tuple) and len(node.elts) == 3 and all(isinstance(e, ast.Constant) and isinstance(e.value, int) for e in node.elts):
      return (*(e.value for e in node.elts), 255)
    if isinstance(node, ast.Name):
      return found.get(node.id)
    return None

  def walk(body, prefix: str) -> None:
    for node in body:
      if isinstance(node, ast.ClassDef):
        walk(node.body, f"{node.name}.")
      if not isinstance(node, ast.Assign) or not isinstance(node.targets[0], ast.Name):
        continue
      name = prefix + node.targets[0].id
      if isinstance(node.value, ast.Dict):
        for key, item in zip(node.value.keys, node.value.values, strict=True):
          if (color := value(item)) is not None and key is not None:
            found[f"{name}[{getattr(key, 'attr', None) or getattr(key, 'id', None) or getattr(key, 'value', '')}]"] = color
      elif (color := value(node.value)) is not None:
        found[name] = color
      elif isinstance(node.value, ast.Constant):
        found[name] = node.value.value
  walk(ast.parse(source).body, "")
  return found


def load(root: Path = ROOT) -> dict:
  theme = _colors((root / SOURCES["theme"]).read_text(encoding="utf-8"), {})
  found = {f"theme.{name}": color for name, color in theme.items()}
  for key, path in SOURCES.items():
    if key != "theme":
      found |= {f"{key}.{name}": color for name, color in _colors((root / path).read_text(encoding="utf-8"), theme).items()}
  return found


def linear(rgb) -> np.ndarray:
  c = np.asarray(rgb, dtype=np.float64) / 255
  return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def over(color: tuple, under: tuple) -> tuple:
  """A color with alpha on top of an opaque one."""
  a = color[3] / 255
  return tuple(color[i] * a + under[i] * (1 - a) for i in range(3)) + (255,)


def luminance(color: tuple, vision: str) -> float:
  return float(np.clip(VISION[vision] @ linear(color[:3]), 0, 1) @ (0.2126, 0.7152, 0.0722))


def contrast(a: tuple, b: tuple, vision: str = "normal") -> float:
  light, dark = sorted((luminance(a, vision), luminance(b, vision)), reverse=True)
  return (light + 0.05) / (dark + 0.05)


def worst(a: tuple, b: tuple) -> tuple[float, str]:
  return min((contrast(a, b, vision), vision) for vision in VISION)


@dataclass(frozen=True)
class Pair:
  what: str
  front: str | tuple
  back: tuple[str | tuple, ...]  # from the top layer down: the last one is opaque
  needed: float = TEXT


W, SKY = (255, 255, 255, 255), (255, 255, 255, 255)  # a white sky is the worst the camera can put behind the set speed
MAP_BG = "map.BACKGROUND"
BOX = ("hud.Colors.BLACK_TRANSLUCENT", SKY)

PAIRS: tuple[Pair, ...] = (
  Pair("settings text", "theme.TEXT", ("theme.PANEL",)),
  Pair("settings descriptions", "theme.SOFT", ("theme.PANEL",)),
  Pair("settings sidebar, other tabs", "theme.MUTED", ("theme.PANEL",)),
  Pair("home and setup cards", "theme.SOFT", ("theme.CARD", SKY)),
  Pair("home card accent", "theme.CYAN", ("theme.CARD", SKY)),
  Pair("button", "theme.TEXT", ("theme.RAISED",)),
  Pair("button, pressed", "theme.TEXT", ("theme.RAISED_PRESSED",)),
  Pair("detail on a pressed row", "theme.SOFT", ("theme.RAISED_PRESSED",)),
  Pair("no video in a drive's tile", "theme.MUTED", ("theme.RAISED",)),
  Pair("chosen button", "theme.ON_CYAN", ("theme.CYAN",)),
  Pair("chosen button, pressed", "theme.ON_CYAN", ("theme.CYAN_PRESSED",)),
  Pair("red button and alert card", W, ("theme.RED",)),
  Pair("red button, pressed", W, ("theme.RED_PRESSED",)),
  # not listed: the thin red edge of a sidebar box. The words in the box say the same
  Pair("toggle's knob, on", W, ("theme.CYAN",), 1.6),  # the knob's place says it; the track differs from the off one
  Pair("toggle's knob, off", W, ("theme.RAISED",), SIGN),
  Pair("toggle, on", "theme.CYAN", ("theme.PANEL",), SIGN),
  Pair("MAX, engaged", "hud.Colors.ENGAGED", BOX),
  Pair("MAX, not set", "hud.Colors.GREY", BOX),
  Pair("MAX, disengaged", "hud.Colors.DISENGAGED", BOX),
  Pair("MAX, overriding", "hud.Colors.OVERRIDE", BOX),
  Pair("set speed, no cruise", "hud.Colors.DARK_GREY", BOX, LARGE),
  Pair("normal alert", W, ("alert.ALERT_COLORS[normal]", SKY)),
  Pair("orange alert", W, ("alert.ALERT_COLORS[userPrompt]", "theme.INK"), LARGE),
  Pair("red alert", W, ("alert.ALERT_COLORS[critical]", "theme.INK")),
  Pair("maneuver", "nav.WHITE", ("nav.BANNER",)),
  Pair("maneuver's second line", "nav.SOFT", ("nav.BANNER",)),
  Pair("tight turn note", "nav.AMBER", ("nav.BANNER",)),
  Pair("lane not to take", "nav.LANE_OFF", ("nav.BANNER",), SIGN),
  Pair("arrival", "nav.SOFT", ("nav.FOOTER",)),
  Pair("following the route", "nav.GREEN", ("nav.FOOTER",)),
  Pair("not following", "nav.AMBER", ("nav.FOOTER",)),
  Pair("route on the map", "map.ROUTE_COLOR", (MAP_BG,), SIGN),
  Pair("engaged outline, left", "theme.CYAN", ((0, 0, 0, 255),), SIGN),
  Pair("engaged outline, right", "theme.MAGENTA", ((0, 0, 0, 255),), SIGN),
  Pair("overriding outline", "road.BORDER_COLORS[OVERRIDE]", ((0, 0, 0, 255),), SIGN),
)


@dataclass(frozen=True)
class States:
  what: str
  colors: tuple[str, ...]
  cue: str = ""  # what else tells them apart, if brightness doesn't


STATES: tuple[States, ...] = (
  States("outline: engaged and disengaged", ("theme.CYAN", "road.BORDER_COLORS[DISENGAGED]")),
  States("outline: engaged and disengaged, right end", ("theme.MAGENTA", "road.BORDER_COLORS[DISENGAGED]")),
  States("outline: overriding and disengaged", ("road.BORDER_COLORS[OVERRIDE]", "road.BORDER_COLORS[DISENGAGED]")),
  States("outline: engaged and overriding", ("theme.MAGENTA", "road.BORDER_COLORS[OVERRIDE]"), "a thinner line"),
  States("alerts: orange and red", ("alert.ALERT_COLORS[userPrompt]", "alert.ALERT_COLORS[critical]"), "text and sound"),
  States("alerts: normal and red", ("alert.ALERT_COLORS[normal]", "alert.ALERT_COLORS[critical]")),
  States("route used or not", ("nav.GREEN", "nav.AMBER"), "text"),
  States("sidebar: good, warning, danger", ("theme.CYAN", "theme.AMBER", "theme.RED"), "text"),
  States("setup step: done, open, problem", ("theme.CYAN", "theme.MUTED", "theme.AMBER"), "a tick, a ring or a mark"),
  States("toggle: on and off", ("theme.CYAN", "theme.RAISED")),
  States("chosen button and the others", ("theme.CYAN", "theme.RAISED")),
  States("lane to take or not", ("nav.WHITE", "nav.LANE_OFF")),
  States("route and other roads", ("map.ROUTE_COLOR", "map.ROAD_COLORS[MAJOR]")),
)


def check(colors: dict) -> tuple[list[str], list[str]]:
  """(the table, what falls short)."""
  table, failures = [], []

  def get(name) -> tuple:
    return name if isinstance(name, tuple) else colors[name]

  for pair in PAIRS:
    back = get(pair.back[-1])
    for layer in reversed(pair.back[:-1]):
      back = over(get(layer), back)
    ratio, vision = worst(over(get(pair.front), back), back)
    line = f"{pair.what:38} {ratio:5.2f}:1 ({vision:6}) needs {pair.needed}"
    table.append(line)
    if ratio < pair.needed:
      failures.append(line)
  for states in STATES:
    values = [get(c) for c in states.colors]
    ratio, vision = min(worst(a, b) for i, a in enumerate(values) for b in values[i + 1:])
    line = f"{states.what:44} {ratio:5.2f} apart ({vision}){' also: ' + states.cue if states.cue else ''}"
    table.append(line)
    if ratio < DIFFERENT and not states.cue:
      failures.append(line)
  if not colors["road.ENGAGED_LINE_WIDTH"] < 30 * 0.75:  # UI_BORDER_SIZE is 30: the cue for engaged against overriding
    failures.append("the engaged line is as wide as the other borders")
  return table, failures


def pictures(folder: Path, out: Path) -> None:
  """Every PNG as each kind of color blindness sees it."""
  from PIL import Image
  out.mkdir(parents=True, exist_ok=True)
  for path in sorted(folder.glob("*.png")):
    rgb = linear(np.asarray(Image.open(path).convert("RGB")))
    for name, matrix in VISION.items():
      if name != "normal":
        seen = np.clip(rgb @ matrix.T, 0, 1)
        seen = np.where(seen <= 0.0031308, seen * 12.92, 1.055 * seen ** (1 / 2.4) - 0.055)
        Image.fromarray(np.round(seen * 255).astype(np.uint8)).save(out / f"{path.stem}_{name}.png", compress_level=1)


def main(argv: list[str]) -> int:
  if argv[:1] == ["--pictures"]:
    pictures(Path(argv[1]), Path(argv[2]))
    return 0
  table, failures = check(load())
  print(*table, "", f"{len(failures)} fall short", *failures, sep="\n")
  return 1 if failures else 0


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
