"""The 3X onroad view with the navigation panel beside the camera (WhiskersPilot)."""
from __future__ import annotations

import time

import raylib_nb as rl

from openpilot.cereal import log
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.onroad.alert_renderer import critical_alert, get_alert
from openpilot.selfdrive.ui.onroad.augmented_road_view import AugmentedRoadView
from openpilot.selfdrive.ui.ui_state import UIStatus, ui_state
from openpilot.selfdrive.ui.whiskers import night
from openpilot.selfdrive.ui.whiskers.drive_start import DriveStart
from openpilot.selfdrive.ui.whiskers.home_card import NavigationCard
from openpilot.selfdrive.ui.whiskers.nav_panel import BANNER, NavigationPanel, draw_maneuver
from openpilot.selfdrive.ui.whiskers.overlays import Overlays
from openpilot.system.ui.lib.application import FontWeight, MousePos, TextAlignment
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets.label import gui_label
from openpilot.whiskers import theme
from openpilot.whiskers.factory_aeb import switched_off

PANEL_FRACTION = 0.42
CARD_FRACTION = 0.5  # before the car is driven
CARD_MARGIN = 30  # as wide as the border around the camera
MIN_CAMERA_WIDTH = 900
BUTTON_SIZE = 132
BUTTON_MARGIN = 60
AEB_WIDTH, AEB_HEIGHT = 880, 150  # the note about the car's own emergency braking


class WhiskersRoadView(AugmentedRoadView):
  """Shows the panel while there is a destination. Tapping the map hides it; the round button brings it back.
  Before the car is driven (drive_start.py) the other half asks where to go, and tapping the map leads back to that.
  A critical alert always gets the whole screen."""

  def __init__(self, drive_start: DriveStart | None = None):
    super().__init__()
    self._drive_start = drive_start  # without one, as in the drive preview, the car is being driven
    self.card = NavigationCard(on_map=self._show_map)
    self.clock = time.monotonic  # what the time at a stop goes by
    self.navigation = NavigationPanel()
    self.overlays = Overlays(self)
    self.night = night.NightScreen()  # the calm screen in the dark
    self._night_drive = 0.0
    self.hidden = False
    self._had_destination = self._was_routing = self._was_parked = False
    self._panel_rect: rl.Rectangle | None = None
    self._card_rect: rl.Rectangle | None = None
    self._button_rect: rl.Rectangle | None = None

  @property
  def available(self) -> bool:
    return ui_state.navigation_enabled and (ui_state.nav_destination_set or self.navigation.routing)

  @property
  def parked(self) -> bool:
    return self._drive_start is not None and self._drive_start.parked

  def hide_event(self):
    super().hide_event()
    self._card_rect = None  # the next time it is new again, with what is saved by then

  def _show_map(self) -> None:
    self.hidden = False

  def _render(self, rect: rl.Rectangle):
    parked, destination = self.parked, ui_state.nav_destination_set
    if (self.available and not self._was_routing) or (destination and not self._had_destination):
      self.hidden = False  # a new destination always shows itself
    if self._was_parked and not parked:
      self.hidden = False  # the card was in the map's place: that didn't put it away for the drive
    self._was_routing, self._had_destination, self._was_parked = self.available, destination, parked

    card_shown = self._card_rect is not None
    self._panel_rect = self._card_rect = self._button_rect = None
    beside = None
    if not critical_alert():
      if self.available and not self.hidden:
        beside = self._panel_rect = self._right(rect, min(rect.width * PANEL_FRACTION, rect.width - MIN_CAMERA_WIDTH))
      elif parked:
        beside = self._card_rect = self._right(rect, rect.width * CARD_FRACTION)
    camera = rect if beside is None else rl.Rectangle(rect.x, rect.y, rect.width - beside.width, rect.height)
    self._update_night()
    super()._render(camera)
    if self.aeb_note:
      self._draw_aeb_note(camera)
    if self._panel_rect is not None:
      p = self._panel_rect
      rl.begin_scissor_mode(int(p.x), int(p.y), int(p.width), int(p.height))
      self.navigation.render(p)
      rl.end_scissor_mode()
    else:
      self.navigation._update_state()  # keep the route and pose current while hidden
      if self._card_rect is not None:
        self._draw_card(self._card_rect, not card_shown)
      elif self.available and ui_state.started and ui_state.sm['selfdriveState'].alertSize == log.SelfdriveState.AlertSize.none:
        self._draw_button(rect)  # never on top of an alert

  @property
  def aeb_note(self) -> bool:
    """Until the car is driven, and never in the place of an alert."""
    return (self._drive_start is not None and self._drive_start.before_driving and get_alert(ui_state.sm) is None and
            ui_state.CP is not None and switched_off(ui_state.CP))

  @staticmethod
  def _draw_aeb_note(camera: rl.Rectangle) -> None:
    width = min(AEB_WIDTH, camera.width - 2 * BUTTON_MARGIN)
    r = rl.Rectangle(camera.x + (camera.width - width) / 2, camera.y + camera.height - BUTTON_MARGIN - AEB_HEIGHT, width, AEB_HEIGHT)
    rl.draw_rectangle_rounded(r, 0.25, 10, theme.INK)
    gui_label(rl.Rectangle(r.x + 20, r.y + 14, r.width - 40, 64), tr("The car's own emergency braking is off"), 38, theme.TEXT, FontWeight.BOLD,
              alignment=TextAlignment.CENTER)
    gui_label(rl.Rectangle(r.x + 20, r.y + 78, r.width - 40, 54), tr("Also when you drive by hand"), 34, theme.SOFT, alignment=TextAlignment.CENTER)

  @staticmethod
  def _right(rect: rl.Rectangle, width: float) -> rl.Rectangle:
    return rl.Rectangle(rect.x + rect.width - width, rect.y, width, rect.height)

  def _draw_card(self, rect: rl.Rectangle, new: bool):
    rl.draw_rectangle_rec(rect, theme.INK)
    try:
      if new:
        self.card.show_event()
      self.card.render(rl.Rectangle(rect.x + CARD_MARGIN, rect.y + CARD_MARGIN, rect.width - 2 * CARD_MARGIN, rect.height - 2 * CARD_MARGIN))
    except Exception:  # a saved place that can't be read, or a full disk: the screen would restart, and three of those are a failed start
      self._drive_start.fail()

  def _update_night(self):
    """How calm the screen is in this frame. The camera, the path and the speed follow it; alerts and the outline don't."""
    if ui_state.started_time != self._night_drive:
      self._night_drive = ui_state.started_time
      self.night.reset()
    if self.parked:
      self.night.reset()  # not before the car is driven: whoever chooses where to go sees what is around the car
      self._hud_renderer.calm = self.model_renderer.calm = 0.0
      return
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

  def _draw_button(self, rect: rl.Rectangle):
    r = rl.Rectangle(rect.x + rect.width - BUTTON_SIZE - BUTTON_MARGIN, rect.y + rect.height - BUTTON_SIZE - BUTTON_MARGIN, BUTTON_SIZE, BUTTON_SIZE)
    rl.draw_circle_v(rl.Vector2(r.x + r.width / 2, r.y + r.height / 2), BUTTON_SIZE / 2, BANNER)
    ni = ui_state.sm['navInstruction']
    draw_maneuver(rl.Rectangle(r.x + 34, r.y + 34, r.width - 68, r.height - 68), ni.maneuverType, ni.maneuverModifier, rl.WHITE)
    self._button_rect = r

  def _handle_mouse_press(self, mouse_pos: MousePos):
    point = rl.Vector2(mouse_pos.x, mouse_pos.y)
    only_woke = self.night.tap(time.monotonic())
    if self._card_rect is not None and rl.check_collision_point_rec(point, self._card_rect):
      return  # the card's own: behind it is no camera to tap
    if self._panel_rect is not None and rl.check_collision_point_rec(point, self._panel_rect):
      self.hidden = True
    elif self._button_rect is not None and rl.check_collision_point_rec(point, self._button_rect):
      self.hidden = False
    elif not only_woke and not self.overlays.tap(mouse_pos.x, mouse_pos.y):  # the first touch of a calm screen only brings the picture back
      super()._handle_mouse_press(mouse_pos)
