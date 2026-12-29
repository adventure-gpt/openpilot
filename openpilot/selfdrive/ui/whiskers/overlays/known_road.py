"""A small sign on a road that this car remembers: how often it was driven, and what comes next (WhiskersPilot), see whiskers/road_memory.py.

Only what several drives have in common. A place where every drive has stopped is drawn as a stop by stop_ahead.py.
"""
from __future__ import annotations

import math
import time

import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.stop_ahead import label
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.whiskers import theme

SHOW_SECONDS = 12.0     # how far ahead, at the speed of the car
STALE_SECONDS = 3.0
SLOWER = 2.0            # m/s below the car's speed, for a curve to be worth a word
PADDING = 22


def next_thing(memory, age: float, v_ego: float) -> tuple[str, float, float] | None:
  """(what, meters, m/s for a curve) of the next thing worth saying: "stop", "curve" or "rough"."""
  reach, gone = max(v_ego * SHOW_SECONDS, 60.0), v_ego * age
  found = [("stop", s.distance - gone, 0.0) for s in memory.stops if s.seen.times > 1 and not s.sure and 2 * s.seen.times >= s.seen.passes]
  found += [("curve", c.tight - gone, c.speed) for c in memory.curves if c.seen.times > 1 and 0 < c.speed < v_ego - SLOWER]
  found += [("rough", s.start - gone, 0.0) for s in memory.spots if s.kind == 'rough']
  return min((x for x in found if math.isfinite(x[1]) and 0.0 < x[1] <= reach), key=lambda x: x[1], default=None)


class KnownRoad(Overlay):
  PARAMS = ("WhiskersKnownRoad",)
  UNDER_ALERTS = True  # a middle one covers its second line

  def __init__(self, view):
    super().__init__(view)
    self.bold, self.regular = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.NORMAL)

  def render(self, zones: Zones) -> None:
    sm = ui_state.sm
    age = time.monotonic() - sm.recv_time['whiskersRoadMemory']
    if not sm.valid['whiskersRoadMemory'] or not ui_state.received_since_started('whiskersRoadMemory') or age > STALE_SECONDS:
      return
    memory = sm['whiskersRoadMemory']
    if memory.here.passes < 2:
      return
    title = tr("{} drives").format(memory.here.passes)
    thing = next_thing(memory, age, max(sm['carState'].vEgo, 0.0))
    detail = self._words(*thing) if thing is not None else ""
    zone = zones.known_road
    rect = zone if detail else rl.Rectangle(zone.x, zone.y, zone.width, 74)
    theme.card(rect)
    self._road(rect.x + PADDING, rect.y + 19)
    self._text(self.bold, title, rect.x + PADDING + 54, rect.y + 37, rect.width - 2 * PADDING - 54, 38, theme.TEXT)
    if detail:
      self._text(self.regular, detail, rect.x + PADDING, rect.y + 92, rect.width - 2 * PADDING, 36, theme.SOFT)

  def _words(self, what: str, meters: float, speed: float) -> str:
    where = label(meters, ui_state.is_metric)
    if what == "curve":
      there = f"{round(speed * CV.MS_TO_KPH)} km/h" if ui_state.is_metric else f"{round(speed * CV.MS_TO_MPH)} mph"
      return tr("Curve, {}").format(there)
    return (tr("Often a stop, {}") if what == "stop" else tr("Rough road, {}")).format(where)

  @staticmethod
  def _road(x: float, y: float) -> None:
    """A road going away from you."""
    for near, far in ((0, 13), (38, 25)):
      rl.draw_line_ex(rl.Vector2(x + near, y + 36), rl.Vector2(x + far, y), 5, theme.CYAN)
    for top, bottom in ((4, 11), (19, 32)):
      rl.draw_line_ex(rl.Vector2(x + 19, y + bottom), rl.Vector2(x + 19, y + top), 4, theme.SOFT)

  @staticmethod
  def _text(font, text: str, x: float, middle: float, width: float, size: int, color) -> None:
    extent = measure_text_cached(font, text, size)
    if extent.x > width:
      size = int(size * width / extent.x)
      extent = measure_text_cached(font, text, size)
    rl.draw_text_ex(font, text, rl.Vector2(x, middle - extent.y / 2), size, 0, color)
