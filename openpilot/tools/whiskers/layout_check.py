"""Checks the layout of every screen that the headless screenshots draw (WhiskersPilot).

It wraps raylib's text and rectangle calls, so that it knows what was written where in the last frame, and finds
  - text that leaves the screen, or is cut off at the side by the area it is drawn in,
  - text that sticks out of the card, button or box it stands on,
  - text that something drawn later partly covers, such as a button over a long title,
  - two texts on top of each other.

Use, after gui_app.init_window (which replaces rl.draw_text_ex itself):

  checker = LayoutCheck(gui_app.width, gui_app.height)
  checker.install()
  ... next(frames) ...
  checker.check("name of the screen")   # collects what is wrong with the frame just drawn
  checker.problems                      # ["name: what is wrong", ...]

Text that was shortened with "..." is listed in `elided`: it fits, but the reader doesn't get all of it. An alert box, or anything that covers
a third of the screen, starts a new layer: what it covers on purpose is not reported. A known and intended case goes into ALLOWED.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import raylib_nb as rl

# (screen name starts with, part of the text): reported nowhere. Say why.
ALLOWED: tuple[tuple[str, str], ...] = ()

TOLERANCE = 3        # pixels a text may stick out
INSET = 0.15         # of a line's height, above and below, that no letter reaches
OPAQUE = 200         # alpha from which a rectangle hides what is under it
NEW_LAYER = 0.33     # of the screen: what is bigger than this is a new screen or a dialog, not something that covers by mistake


@dataclass(frozen=True)
class Box:
  x: float
  y: float
  w: float
  h: float

  @property
  def area(self) -> float:
    return max(self.w, 0) * max(self.h, 0)

  def clip(self, other: Box) -> Box:
    x, y = max(self.x, other.x), max(self.y, other.y)
    return Box(x, y, max(min(self.x + self.w, other.x + other.w) - x, 0), max(min(self.y + self.h, other.y + other.h) - y, 0))

  def contains_point(self, x: float, y: float) -> bool:
    return self.x <= x <= self.x + self.w and self.y <= y <= self.y + self.h


@dataclass
class Text:
  text: str
  box: Box          # of the letters, not clipped
  seen: Box         # what of it can be seen
  container: Box | None


class LayoutCheck:
  def __init__(self, width: int, height: int, log: Path | None = None):
    self._log = log  # each problem goes there when it is found, so a later crash doesn't lose it
    if log is not None:
      log.parent.mkdir(parents=True, exist_ok=True)
      log.write_text("")
    self.screen = Box(0, 0, width, height)
    self.problems: list[str] = []
    self.elided: set[str] = set()
    self._texts: list[Text] = []
    self._rects: list[Box] = []
    self._covered: list[tuple[str, str]] = []
    self._scissor: Box | None = None
    self._originals: dict = {}

  # *** recording ***
  def clear(self) -> None:
    self._texts, self._rects, self._covered, self._scissor = [], [], [], None

  def _on_text(self, font, text, position, font_size, spacing, tint) -> None:
    from openpilot.system.ui.lib.text_measure import measure_text_cached
    if not text.strip() or tint.a < 40 or font_size <= 0:
      return
    size = measure_text_cached(font, text, font_size, spacing)
    inset = size.y * INSET
    box = Box(position.x, position.y + inset, size.x, size.y - 2 * inset)
    area = self._scissor or self.screen
    seen = box.clip(area).clip(self.screen)
    center = (box.x + box.w / 2, box.y + box.h / 2)
    if not area.contains_point(*center) and self._scissor is not None:
      return  # scrolled out of its list
    holders = [r for r in self._rects if r.contains_point(*center)]
    self._texts.append(Text(text, box, seen, min(holders, key=lambda r: r.area) if holders else None))

  def _on_rect(self, x: float, y: float, width: float, height: float, alpha: int) -> None:
    if alpha < 40:
      return
    box = Box(x, y, width, height).clip(self._scissor or self.screen)
    if box.area <= 0:
      return
    if box.area >= NEW_LAYER * self.screen.area:
      if alpha >= 100:
        self.new_layer(box)
      return
    self._rects.append(box)
    if alpha >= OPAQUE:
      for t in self._texts:
        hidden = t.seen.clip(box)
        if hidden.w > TOLERANCE and hidden.h > TOLERANCE and hidden.area > 0.1 * t.seen.area:
          self._covered.append((t.text, f"something drawn over it at {round(box.x)},{round(box.y)} {round(box.w)}x{round(box.h)}"))

  def new_layer(self, box: Box) -> None:
    """What is under this is covered on purpose."""
    self._texts = [t for t in self._texts if t.seen.clip(box).area <= 0]
    self._covered = [(text, why) for text, why in self._covered if any(t.text == text for t in self._texts)]

  def install(self) -> None:
    check = self

    def wrap(name, before):
      original = self._originals[name] = getattr(rl, name)

      def wrapped(*args):
        before(*args)
        return original(*args)
      setattr(rl, name, wrapped)

    def scissor(x, y, width, height):
      check._scissor = Box(x, y, width, height)

    def end_scissor():
      check._scissor = None

    wrap('begin_drawing', check.clear)
    wrap('draw_text_ex', check._on_text)
    wrap('begin_scissor_mode', scissor)
    wrap('end_scissor_mode', end_scissor)
    wrap('draw_rectangle_rounded', lambda rec, roundness, segments, color: check._on_rect(rec.x, rec.y, rec.width, rec.height, color.a))
    wrap('draw_rectangle_rec', lambda rec, color: check._on_rect(rec.x, rec.y, rec.width, rec.height, color.a))
    wrap('draw_rectangle', lambda x, y, width, height, color: check._on_rect(x, y, width, height, color.a))

    from openpilot.selfdrive.ui.onroad.alert_renderer import AlertRenderer
    draw_background = self._originals['alert'] = AlertRenderer._draw_background

    def alert_background(renderer, rect, alert):
      check.new_layer(Box(rect.x, rect.y, rect.width, rect.height))
      draw_background(renderer, rect, alert)
    AlertRenderer._draw_background = alert_background

  def uninstall(self) -> None:
    from openpilot.selfdrive.ui.onroad.alert_renderer import AlertRenderer
    for name, original in self._originals.items():
      if name == 'alert':
        AlertRenderer._draw_background = original
      else:
        setattr(rl, name, original)
    self._originals = {}

  # *** judging ***
  def check(self, name: str) -> list[str]:
    """What is wrong with the frame drawn last. Also added to problems."""
    found: list[tuple[str, str]] = list(self._covered)
    for t in self._texts:
      if t.text.endswith(('...', '…')):
        self.elided.add(f"{name}: {t.text}")
      area = self.screen
      if t.box.x < area.x - TOLERANCE or t.box.x + t.box.w > area.x + area.w + TOLERANCE:
        found.append((t.text, "leaves the screen at the side"))
      elif t.seen.w < t.box.w - TOLERANCE:
        found.append((t.text, "is cut off at the side"))
      # what can be seen of the text against what can be seen of its box: a row half scrolled out of its list is fine
      c, s = t.container, t.seen
      if c is not None and s.area > 0 and (s.x < c.x - TOLERANCE or s.x + s.w > c.x + c.w + TOLERANCE or
                                           s.y < c.y - TOLERANCE or s.y + s.h > c.y + c.h + TOLERANCE):
        found.append((t.text, f"sticks out of its box at {round(c.x)},{round(c.y)} {round(c.w)}x{round(c.h)}, " +
                              f"it is at {round(t.box.x)},{round(t.box.y)} {round(t.box.w)}x{round(t.box.h)}"))
    for i, a in enumerate(self._texts):
      for b in self._texts[i + 1:]:
        both = a.seen.clip(b.seen)
        same = a.text == b.text and abs(a.box.x - b.box.x) < 8 and abs(a.box.y - b.box.y) < 8  # a shadow
        if both.w > 2 * TOLERANCE and both.h > 2 * TOLERANCE and not same:
          found.append((a.text, f"overlaps the text \"{b.text[:40]}\" in {round(both.w)}x{round(both.h)} pixels at {round(both.x)},{round(both.y)}"))
    new = []
    for text, why in found:
      if not any(name.startswith(screen) and part in text for screen, part in ALLOWED):
        line = f"{name}: \"{text[:60]}\" {why}"
        if line not in new and line not in self.problems:
          new.append(line)
    self.problems += new
    if new:
      print(*new, sep="\n", file=sys.stderr, flush=True)
      if self._log is not None:
        with self._log.open("a") as f:
          f.write("\n".join(new) + "\n")
    return new

  def report(self) -> str:
    lines = [f"{len(self.problems)} layout problems", *self.problems, "", f"{len(self.elided)} texts shortened with ...", *sorted(self.elided)]
    return "\n".join(lines) + "\n"
