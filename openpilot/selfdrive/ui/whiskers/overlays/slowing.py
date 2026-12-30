"""Why the car slows down, in a few words below the speed (WhiskersPilot).

Only for what this fork's own rule decides (whiskers/approach.py). When the driving model or the lead planner brakes by itself it says nothing: they
don't tell why.
"""
from __future__ import annotations

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.stop_ahead import label
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.whiskers import theme

FONT_SIZE = 46
AFTER = 0.4      # s that a reason has to last before it is shown
STAYS = 1.5      # s that it stays, so that it can be read
BACKGROUND = rl.Color(0, 0, 0, 166)
WORDS = {"curve": tr_noop("Slowing for a curve"), "lead": tr_noop("Slowing for the car ahead"), "stop": tr_noop("Stopping"),
         "sign": tr_noop("Slowing for a stop sign"), "junction": tr_noop("Slowing for a crossing"), "even": tr_noop("Slowing down early")}


class Reason:
  """What to show, from whiskersSpeedPlan"""

  def __init__(self):
    self.since: float | None = None
    self.text, self.until = "", 0.0

  def update(self, sm, now: float, metric: bool) -> str:
    plan = sm['whiskersSpeedPlan'].approach
    fresh = sm.alive['whiskersSpeedPlan'] and sm.valid['whiskersSpeedPlan'] and sm['selfdriveState'].enabled
    # a car that stands has the alert that asks for the gas pedal
    words = WORDS.get(plan.reason) if fresh and not plan.holding else None
    if not fresh or plan.holding:
      self.since, self.text = None, ""
      return ""
    if words is None:
      self.since = None
      return self.text if now < self.until else ""
    self.since = now if self.since is None else self.since
    if now - self.since >= AFTER:
      distance = plan.signDistance if plan.reason == "sign" else plan.stopDistance if plan.reason == "stop" else 0.0
      self.text, self.until = tr(words) + (f", {label(distance, metric)}" if distance > 20.0 else ""), now + STAYS
    return self.text if now < self.until else ""


class SlowingReason(Overlay):
  PARAMS = ("WhiskersSlowingReason",)
  UNDER_ALERTS = True

  def __init__(self, view):
    super().__init__(view)
    self.reason = Reason()
    self._font = None

  def render(self, zones: Zones) -> None:
    text = self.reason.update(ui_state.sm, self.view.clock(), ui_state.is_metric)
    if not text:
      return
    if self._font is None:
      self._font = gui_app.font(FontWeight.SEMI_BOLD)
    size = measure_text_cached(self._font, text, FONT_SIZE)
    zone = zones.stopped_timer  # that one is for a standing car, this for a moving one
    box = rl.Rectangle(zone.x + (zone.width - size.x - 60) / 2, zone.y, size.x + 60, size.y + 20)
    rl.draw_rectangle_rounded(box, 0.5, 10, BACKGROUND)
    rl.draw_text_ex(self._font, text, rl.Vector2(box.x + 30, box.y + 10), FONT_SIZE, 0, theme.TEXT)
