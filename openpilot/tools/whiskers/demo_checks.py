"""Looks at the drawn frames of replay_demo.py for what a person would call wrong (WhiskersPilot).

Every piece of text the UI draws is recorded with its box, color and clip region. From those and the pixels: text cut off or shortened, text
on top of other text, text too faint against what is behind it, and whether the screen shows what it should in this state.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from openpilot.selfdrive.navigation.route import RouteTracker, local_meters

CLIP_SLACK = 3.0  # px a box may reach past its clip region before it counts
OVERLAP_SHARE = 0.25  # of the smaller box
EDGE_OFFSET = 6  # px
MAP_PLACE_SLACK = 75.0  # m between the panel's place on the route and the GPS fix: it goes on by the speed between fixes
# WCAG 2.1: 3:1 for large text (from about 24 px on a phone; all of the 3X's driving text is larger), 4.5:1 for small
LARGE_TEXT = 40.0
MIN_LARGE_CONTRAST, MIN_SMALL_CONTRAST = 3.0, 4.5


def map_in_place(tracker: RouteTracker | None, longitude: float, latitude: float) -> bool:
  """Whether the navigation panel's map is where the car is. Near the route it draws at the car's progress along it, which only
  goes forward; off the route, or before it has a progress, it goes by the fix."""
  if tracker is None or not np.isfinite(tracker.progress) or tracker.distance_from(longitude, latitude) > MAP_PLACE_SLACK:
    return True
  shown = tracker.pose(tracker.progress)[:2]
  return bool(np.linalg.norm(local_meters(shown, (longitude, latitude))) <= MAP_PLACE_SLACK)


@dataclass(frozen=True)
class TextBox:
  text: str
  x: float
  y: float
  width: float
  height: float
  color: tuple[int, int, int, int]
  clip: tuple[float, float, float, float] | None = None  # x, y, width, height of the scissor region it was drawn in


@dataclass(frozen=True)
class Finding:
  kind: str  # clipped, shortened, overlap, contrast, missing, wrong-state, panel
  severity: str  # fail or note
  detail: str

  def as_dict(self) -> dict:
    return asdict(self)


def clipped(box: TextBox, screen: tuple[int, int]) -> bool:
  """Does part of it fall outside the screen or its clip region? The line height's empty padding top and bottom doesn't count."""
  if not box.text.strip():
    return False
  pad = box.height * 0.12
  x, y, w, h = box.clip if box.clip is not None else (0., 0., float(screen[0]), float(screen[1]))
  left, right = max(x, 0), min(x + w, screen[0])
  top, bottom = max(y, 0), min(y + h, screen[1])
  return (box.x < left - CLIP_SLACK or box.x + box.width > right + CLIP_SLACK or
          box.y + pad < top - CLIP_SLACK or box.y + box.height - pad > bottom + CLIP_SLACK)


def shortened(box: TextBox) -> bool:
  return box.text.endswith("...") and len(box.text) > 3


def overlap_share(a: TextBox, b: TextBox) -> float:
  """Intersection over the smaller box, with the line height's padding taken off."""
  def core(box):
    pad = box.height * 0.12
    return box.x, box.y + pad, box.x + box.width, box.y + box.height - pad
  ax0, ay0, ax1, ay1 = core(a)
  bx0, by0, bx1, by1 = core(b)
  area = max(0.0, min(ax1, bx1) - max(ax0, bx0)) * max(0.0, min(ay1, by1) - max(ay0, by0))
  smaller = min((ax1 - ax0) * (ay1 - ay0), (bx1 - bx0) * (by1 - by0))
  return area / smaller if smaller > 0 else 0.0


def overlaps(boxes: list[TextBox]) -> list[tuple[TextBox, TextBox]]:
  """Pairs of different texts drawn over each other. Outlines and shadows (the same text twice) don't count."""
  found = []
  boxes = [b for b in boxes if b.text.strip()]
  for i, a in enumerate(boxes):
    for b in boxes[i + 1:]:
      if a.text != b.text and overlap_share(a, b) > OVERLAP_SHARE:
        found.append((a, b))
  return found


def luminance(rgb) -> float:
  c = np.asarray(rgb, dtype=np.float64) / 255
  linear = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
  return float(linear @ (0.2126, 0.7152, 0.0722))


def ratio(a: float, b: float) -> float:
  return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def contrast(box: TextBox, background: np.ndarray, edge: tuple[int, int, int, int] | None = None) -> float | None:
  """Against what is behind it, the worse tenth of it: a number on the sky may vanish only in part. `background` is the same screen
  drawn without any text, so nothing has to be guessed. `edge` is the color of an outline under the text. None if it is off the picture."""
  height, width = background.shape[:2]
  x0, y0 = max(int(box.x), 0), max(int(box.y), 0)
  x1, y1 = min(int(box.x + box.width + 1), width), min(int(box.y + box.height + 1), height)
  if x1 <= x0 or y1 <= y0:
    return None
  region = background[y0:y1, x0:x1].reshape(-1, 3).astype(np.float64)
  region = region[::max(1, len(region) // 400)]
  if edge is not None:
    region = region * (1 - edge[3] / 255) + np.array(edge[:3]) * edge[3] / 255
  color, alpha = np.array(box.color[:3]), box.color[3] / 255
  return float(np.percentile([ratio(luminance(color * alpha + behind * (1 - alpha)), luminance(behind)) for behind in region], 10))


def copies(box: TextBox, boxes: list[TextBox]) -> list[TextBox]:
  """The same text a few pixels away: a soft edge or a shadow is drawn that way."""
  return [b for b in boxes if b is not box and b.text == box.text and abs(b.x - box.x) <= EDGE_OFFSET and abs(b.y - box.y) <= EDGE_OFFSET]


def check_texts(boxes: list[TextBox], size: tuple[int, int], where: str, background: np.ndarray | None = None) -> list[Finding]:
  width, height = size
  out = []
  for box in boxes:
    if clipped(box, (width, height)):
      place = f"x={box.x:.0f}, y={box.y:.0f}, {box.width:.0f}x{box.height:.0f}"
      out.append(Finding("clipped", "fail", f"{where}: '{box.text}' reaches past its area at {place}"))
    if shortened(box):
      out.append(Finding("shortened", "note", f"{where}: '{box.text}' is shortened to fit"))
    others = copies(box, boxes)
    under = [b for b in others if luminance(b.color[:3]) < luminance(box.color[:3])]
    value = None  # an edge is not there to be read itself
    if background is not None and len(under) == len(others):
      value = contrast(box, background, under[0].color if under else None)
    needed = MIN_LARGE_CONTRAST if box.height >= LARGE_TEXT else MIN_SMALL_CONTRAST
    if value is not None and value < needed and box.text.strip():
      out.append(Finding("contrast", "note", f"{where}: '{box.text}' has {value:.1f}:1 against its background in places (want {needed}:1)"))
  for a, b in overlaps(boxes):
    out.append(Finding("overlap", "fail", f"{where}: '{a.text}' and '{b.text}' are drawn over each other"))
  return out


def dedupe(findings: list[Finding]) -> list[tuple[Finding, int]]:
  """The same thing in many frames is one finding, with how often: numbers and positions change, the fault doesn't."""
  def key(f: Finding) -> tuple[str, str]:
    text = f.detail.split(": ", 1)[-1]
    if "'" in text:
      text = "".join("#" if c.isdigit() else c for c in text.split("' ")[0] + "' " + text.split("' ", 1)[-1].split(" at ")[0])
    return f.kind, "".join("#" if c.isdigit() else c for c in text)

  seen: dict[tuple[str, str], list] = {}
  for f in findings:
    if (k := key(f)) in seen:
      seen[k][1] += 1
    else:
      seen[k] = [f, 1]
  return [(f, n) for f, n in seen.values()]


def near(pixel, color, tolerance: int = 8) -> bool:
  return bool(np.abs(np.asarray(pixel, dtype=np.int32) - np.asarray(color[:3], dtype=np.int32)).max() <= tolerance)


def count_color(image: np.ndarray, color: tuple[int, int, int], tolerance: int = 24) -> int:
  return int((np.abs(image.astype(np.int32) - np.array(color)).max(axis=-1) <= tolerance).sum())


def verdict(findings: list[tuple[Finding, int]]) -> str:
  return "FAIL" if any(f.severity == "fail" for f, _ in findings) else "PASS"


def report_markdown(data: dict) -> str:
  lines = ["# Replay demo: visual validation", "",
           f"Verdict of the automated checks: **{data['verdict']}**. A note is something to look at, a fail is a fault.", "",
           "## What was played", ""]
  lines += [f"- {key}: {value}" for key, value in data["inputs"].items()]
  lines += ["", "## Checks", "", "| variant | check | result |", "|---|---|---|"]
  lines += [f"| {c['variant']} | {c['check']} | {'ok' if c['ok'] else 'FAIL'}: {c['detail']} |" for c in data["checks"]]
  lines += ["", "## Findings", ""]
  if not data["findings"]:
    lines.append("None.")
  lines += [f"- **{f['severity']}** ({f['kind']}, {f['frames']}x): {f['detail']}" for f in data["findings"]]
  lines += ["", "## Model", ""]
  lines += [f"- {key}: {value}" for key, value in data["model"].items()]
  lines.append("")
  return "\n".join(lines)
