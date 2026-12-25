"""The 3X onroad view with the navigation panel beside the camera (WhiskersPilot)."""
from __future__ import annotations

import time

import raylib_nb as rl

from openpilot.cereal import log
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.onroad.alert_renderer import get_alert
from openpilot.selfdrive.ui.onroad.augmented_road_view import AugmentedRoadView
from openpilot.selfdrive.ui.ui_state import UIStatus, ui_state
from openpilot.selfdrive.ui.whiskers import night
from openpilot.selfdrive.ui.whiskers.nav_panel import BANNER, NavigationPanel, draw_maneuver
from openpilot.selfdrive.ui.whiskers.overlays import Overlays
from openpilot.system.ui.lib.application import MousePos

PANEL_FRACTION = 0.42
MIN_CAMERA_WIDTH = 900
BUTTON_SIZE = 132
BUTTON_MARGIN = 60


class WhiskersRoadView(AugmentedRoadView):
  """Shows the panel while there is a destination. Tapping the map hides it; the round button brings it back.
  A critical alert always gets the whole screen."""

  def __init__(self):
    super().__init__()
    self.clock = time.monotonic  # what the time at a stop goes by
    self.navigation = NavigationPanel()
    self.overlays = Overlays(self)
    self.night = night.NightScreen()  # the calm screen in the dark
    self._night_drive = 0.0
    self.hidden = False
    self._had_destination = False
    self._panel_rect: rl.Rectangle | None = None
    self._button_rect: rl.Rectangle | None = None

  @property
  def available(self) -> bool:
    return ui_state.navigation_enabled and (ui_state.nav_destination_set or self.navigation.routing)

  def _render(self, rect: rl.Rectangle):
    if self.available and not self._had_destination:
      self.hidden = False  # a new destination always shows itself
    self._had_destination = self.available

    self._panel_rect = self._button_rect = None
    camera = rect
    if self.available and not self.hidden and not self._critical_alert():
      width = min(rect.width * PANEL_FRACTION, rect.width - MIN_CAMERA_WIDTH)
      camera = rl.Rectangle(rect.x, rect.y, rect.width - width, rect.height)
      self._panel_rect = rl.Rectangle(camera.x + camera.width, rect.y, width, rect.height)
    self._update_night()
    super()._render(camera)
    if self._panel_rect is not None:
      p = self._panel_rect
      rl.begin_scissor_mode(int(p.x), int(p.y), int(p.width), int(p.height))
      self.navigation.render(p)
      rl.end_scissor_mode()
    else:
      self.navigation._update_state()  # keep the route and pose current while hidden
      if self.available and ui_state.started and ui_state.sm['selfdriveState'].alertSize == log.SelfdriveState.AlertSize.none:
        self._draw_button(rect)  # never on top of an alert

  def _update_night(self):
    """How calm the screen is in this frame. The camera, the path and the speed follow it; alerts and the outline don't."""
    if ui_state.started_time != self._night_drive:
      self._night_drive = ui_state.started_time
      self.night.reset()
    try:
      lights, signal, turn_near = night.read_inputs(ui_state.sm)
      level = self.night.update(lights, ui_state.light_sensor, get_alert(ui_state.sm) is not None, signal, turn_near, time.monotonic())
    except Exception:
      cloudlog.exception("the night screen failed")
      level = 0.0
    self._hud_renderer.calm = self.model_renderer.calm = level

  def _frame_color(self):
    return night.camera_color(*super()._frame_color(), self._hud_renderer.calm)

  def _render_overlays(self, rect: rl.Rectangle):
    self.overlays.render(rect)

  def _border_status(self) -> UIStatus:
    # gray while the turn signal has paused the steering: the outline must not say that WhiskersPilot steers
    status = super()._border_status()
    return UIStatus.OVERRIDE if status == UIStatus.ENGAGED and self.overlays.signal_pause.paused else status

  @staticmethod
  def _critical_alert() -> bool:
    state = ui_state.sm['selfdriveState']
    return state.alertStatus == log.SelfdriveState.AlertStatus.critical and state.alertSize != log.SelfdriveState.AlertSize.none

  def _draw_button(self, rect: rl.Rectangle):
    r = rl.Rectangle(rect.x + rect.width - BUTTON_SIZE - BUTTON_MARGIN, rect.y + rect.height - BUTTON_SIZE - BUTTON_MARGIN, BUTTON_SIZE, BUTTON_SIZE)
    rl.draw_circle_v(rl.Vector2(r.x + r.width / 2, r.y + r.height / 2), BUTTON_SIZE / 2, BANNER)
    ni = ui_state.sm['navInstruction']
    draw_maneuver(rl.Rectangle(r.x + 34, r.y + 34, r.width - 68, r.height - 68), ni.maneuverType, ni.maneuverModifier, rl.WHITE)
    self._button_rect = r

  def _handle_mouse_press(self, mouse_pos: MousePos):
    point = rl.Vector2(mouse_pos.x, mouse_pos.y)
    only_woke = self.night.tap(time.monotonic())
    if self._panel_rect is not None and rl.check_collision_point_rec(point, self._panel_rect):
      self.hidden = True
    elif self._button_rect is not None and rl.check_collision_point_rec(point, self._button_rect):
      self.hidden = False
    elif not only_woke:  # the first touch of a calm screen only brings the picture back
      super()._handle_mouse_press(mouse_pos)
