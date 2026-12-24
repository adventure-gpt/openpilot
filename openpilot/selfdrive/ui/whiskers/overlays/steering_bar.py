"""How much of the car's steering is in use (WhiskersPilot).

The torque bar of the small screen (selfdrive/ui/mici/onroad/torque_bar.py, comma, MIT), sized for the big one. How much is in use is computed there.
Here: the drawing. How full it is, is also a length against two end marks, so that it can be read without the colors.
"""
from __future__ import annotations

import math

import numpy as np
import raylib_nb as rl

from openpilot.selfdrive.ui.mici.onroad import blend_colors
from openpilot.selfdrive.ui.mici.onroad.torque_bar import TorqueBar, arc_bar_pts
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.system.ui.lib.polygon import draw_polygon
from openpilot.whiskers import theme

RADIUS = 3600  # px: flat enough for the bottom edge
THIN, THICK = 22, 38  # px, below half and at full
NEARLY_FULL = 0.75  # from here on it turns amber
SERVICES = ('carState', 'controlsState', 'carControl', 'carOutput')


def steering(sm) -> bool:
  """Whether WhiskersPilot is steering, as far as fresh messages say."""
  return all(sm.alive[s] and sm.valid[s] for s in SERVICES) and sm['carControl'].latActive


class Bar(TorqueBar):
  def reset(self) -> None:
    self._torque_filter.x = 0.0

  @property
  def used(self) -> float:
    """-1 to 1, to the left is negative."""
    return self._torque_filter.x

  def _render(self, rect: rl.Rectangle) -> None:
    used = self.used
    thickness = float(np.interp(abs(used), [0.5, 1.0], [THIN, THICK]))
    half_span = math.degrees(math.asin(min(rect.width / 2 / RADIUS, 1.0)))
    sag = RADIUS * (1 - math.cos(math.radians(half_span)))
    center = np.array([rect.x + rect.width / 2, rect.y + rect.height - sag - THICK / 2 - 4 + RADIUS], dtype=np.float32)
    top = -90.0

    def arc(a0: float, a1: float, width: float, color: rl.Color) -> None:
      points = arc_bar_pts(RADIUS, width, a0, a1, max_points=160, cap_radius=12) + center
      draw_polygon(rect, points.astype(np.float32), color=color)

    arc(top - half_span, top + half_span, thickness + 10, rl.Color(0, 0, 0, 120))  # a dark edge, to be seen on a bright road
    arc(top - half_span, top + half_span, thickness, rl.Color(255, 255, 255, 70))
    if abs(used) > 0.01:
      amber = float(np.clip((abs(used) - NEARLY_FULL) / (1 - NEARLY_FULL) * 2, 0.0, 1.0))
      arc(top, top + half_span * used, thickness, blend_colors(rl.Color(255, 255, 255, 235), theme.AMBER, amber))
    for angle in (top - half_span, top, top + half_span):  # the ends say where full is, the middle where nothing is
      a = math.radians(angle)
      inner, outer = RADIUS - THICK / 2 - 4, RADIUS + THICK / 2 + 4
      rl.draw_line_ex(rl.Vector2(center[0] + math.cos(a) * inner, center[1] + math.sin(a) * inner),
                      rl.Vector2(center[0] + math.cos(a) * outer, center[1] + math.sin(a) * outer), 5, rl.Color(255, 255, 255, 220))


class SteeringBar(Overlay):
  PARAMS = ("WhiskersSteeringBar",)
  UNDER_ALERTS = True

  def __init__(self, view):
    super().__init__(view)
    self.bar: Bar | None = None

  def render(self, zones: Zones) -> None:
    if self.bar is None:
      self.bar = Bar()
    if not steering(ui_state.sm):
      self.bar.reset()
      return
    self.bar.render(zones.steering_bar)
