"""The distance to the car ahead, and whether radar or camera says so (WhiskersPilot)."""
from __future__ import annotations

import time

import raylib_nb as rl

from opendbc.car.hyundai.values import has_camera_objects
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.onroad.alert_renderer import AlertSize, get_alert
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.car_data import LIGHT_RED, Held, centered, current, plate, text_size
from openpilot.selfdrive.ui.whiskers.overlays.voice import answer
from openpilot.whiskers import theme

FEET_PER_METER = 3.28084
HOLD_SECONDS = 0.5
UPDATE_SECONDS = 0.25  # how often the numbers change, so they can be read
CLOSING_SHOWN = 1.5  # m/s. Slower than this is following, and isn't worth a number
SOON, NOW = 4.0, 2.0  # s until contact at this closing speed: amber, red
BELOW = 90  # pixels below the point on the road, under openpilot's own triangle
BELOW_ALONE = 24  # where there is no triangle: the car's own cruise control follows
ABOVE = 16  # pixels above it, when there is no room below
# the picture above this is the speed and the set speed, below this the steering bar
TOP, BOTTOM = 460, 100


class LeadMarker(Overlay):
  PARAMS = ("WhiskersLeadMarker",)

  def __init__(self, view):
    super().__init__(view)
    self.lead = Held(HOLD_SECONDS)
    self.shown: tuple[str, str, bool, rl.Color] | None = None
    self.shown_at = 0.0
    self.position: tuple[float, float] | None = None
    self.above = False

  def render(self, zones: Zones) -> None:
    lead, alert = self.lead(self._lead()), get_alert(ui_state.sm)
    if lead is None or (alert is not None and alert.size == AlertSize.full):
      self.shown = self.position = None
      return
    d_rel, y_rel, v_rel, radar = lead
    point = self._project(d_rel, y_rel)
    if point is None:
      return

    now = time.monotonic()
    if self.shown is None or now - self.shown_at >= UPDATE_SECONDS or self.shown[2] != radar:
      self.shown, self.shown_at = self._describe(d_rel, v_rel, radar), now
    distance, closing, radar, color = self.shown

    source = "Camera" if not radar else "Car's Camera" if ui_state.CP is not None and has_camera_objects(ui_state.CP) else "Radar"
    width = max(text_size(distance, 46).x + text_size(source, 36).x + 20, text_size(closing, 34).x if closing else 0) + 40
    height = 104 if closing else 66
    picture = zones.picture
    bottom = picture.y + picture.height - BOTTOM
    if alert is not None:
      bottom = min(bottom, self.view.alert_renderer._get_alert_rect(picture, alert.size).y - 10)
    elif answer(ui_state.sm):
      bottom = min(bottom, zones.voice.y - 10)
    lowest = max(bottom - height, picture.y + TOP)
    below = BELOW if ui_state.has_longitudinal_control or self.view.model_renderer.calm > 0.5 else BELOW_ALONE  # as in its render_lead_indicator
    self.above = point[1] + below > lowest - (30 if self.above else 0)
    # follows the car smoothly
    x, y = point[0], point[1] - ABOVE - height if self.above else point[1] + below
    if self.position is not None and abs(x - self.position[0]) < 200:
      x, y = self.position[0] + 0.3 * (x - self.position[0]), self.position[1] + 0.3 * (y - self.position[1])
    self.position = (x, y)
    left = min(max(x - width / 2, picture.x + 60), picture.x + picture.width - 60 - width)
    top = min(max(y, picture.y + TOP), lowest)
    for square in zones.side_views:
      if top < square.y + square.height and top + height > square.y:
        at_left = square.x + square.width / 2 < picture.x + picture.width / 2
        left = max(left, square.x + square.width + 10) if at_left else min(left, square.x - 10 - width)

    plate(rl.Rectangle(left, top, width, height))
    first = left + (width - text_size(distance, 46).x - 20 - text_size(source, 36).x) / 2
    centered(distance, first, text_size(distance, 46).x, top + 10, 46, color)
    centered(source, first + text_size(distance, 46).x + 20, text_size(source, 36).x, top + 16, 36, theme.CYAN if radar else theme.SOFT)
    if closing:
      centered(closing, left, width, top + 60, 34, color)

  @staticmethod
  def _lead():
    radar_state = current('radarState')
    if radar_state is None or not radar_state.leadOne.present:
      return None
    lead = radar_state.leadOne
    return lead.dRel, lead.yRel, lead.vRel, lead.radar

  def _project(self, d_rel: float, y_rel: float) -> tuple[float, float] | None:
    """Where on the screen the road under that car is, with openpilot's own projection."""
    renderer = self.view.model_renderer
    path = renderer._path.raw_points
    if len(path) == 0 or not ui_state.received_since_started('extrinsicsCalibration'):
      return None
    z = path[renderer._get_path_length_idx(path[:, 0], d_rel), 2]
    return renderer._map_to_screen(d_rel, -y_rel, z + renderer._path_offset_z)

  @staticmethod
  def _describe(d_rel: float, v_rel: float, radar: bool) -> tuple[str, str, bool, rl.Color]:
    metric = ui_state.is_metric
    meters = max(0.0, d_rel)
    distance = f"{round(meters)} m" if metric else f"{5 * round(meters * FEET_PER_METER / 5)} ft"
    closing = -v_rel
    words, color = "", theme.TEXT
    if closing >= CLOSING_SHOWN:
      words = f"closing {round(closing * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH))} {'km/h' if metric else 'mph'}"
      seconds = meters / closing
      color = LIGHT_RED if seconds < NOW else theme.AMBER if seconds < SOON else theme.TEXT
    return distance, words, radar, color
