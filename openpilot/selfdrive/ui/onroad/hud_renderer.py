import raylib_nb as rl
from dataclasses import dataclass
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.whiskers import large_text, night
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget

# Constants
SET_SPEED_NA = 255
KM_TO_MILE = 0.621371
CRUISE_DISABLED_CHAR = '–'


@dataclass(frozen=True)
class UIConfig:
  header_height: int = 300
  set_speed_width_metric: int = 200
  set_speed_width_imperial: int = 172
  set_speed_height: int = 204


@dataclass(frozen=True)
class FontSizes:
  current_speed: int = 176
  speed_unit: int = 66
  max_speed: int = 40
  set_speed: int = 90


@dataclass(frozen=True)
class Colors:
  WHITE = rl.WHITE
  DISENGAGED = rl.Color(160, 170, 164, 255)  # WhiskersPilot: lighter, readable in the box over a bright sky
  OVERRIDE = rl.Color(160, 170, 164, 255)  # Added
  ENGAGED = rl.Color(128, 216, 166, 255)
  GREY = rl.Color(166, 166, 166, 255)
  DARK_GREY = rl.Color(140, 140, 140, 255)  # WhiskersPilot: the dash was hard to see
  BLACK_TRANSLUCENT = rl.Color(0, 0, 0, 200)  # WhiskersPilot: MAX stays readable over a white sky
  WHITE_TRANSLUCENT = rl.Color(255, 255, 255, 200)
  BORDER_TRANSLUCENT = rl.Color(255, 255, 255, 75)
  HEADER_GRADIENT_START = rl.Color(0, 0, 0, 114)
  HEADER_GRADIENT_END = rl.BLANK
  TEXT_EDGE = rl.Color(0, 0, 0, 90)  # WhiskersPilot


UI_CONFIG = UIConfig()
FONT_SIZES = FontSizes()
COLORS = Colors()


def draw_edged_text(font: rl.Font, text: str, position: rl.Vector2, size: float, color: rl.Color) -> None:
  """WhiskersPilot: with a soft dark edge. The header's shade ends about where the unit is, and a white sky begins."""
  for dx, dy in ((-3, 0), (3, 0), (0, -3), (0, 4)):
    rl.draw_text_ex(font, text, rl.Vector2(position.x + dx, position.y + dy), size, 0, COLORS.TEXT_EDGE)
  rl.draw_text_ex(font, text, position, size, 0, color)


class HudRenderer(Widget):
  def __init__(self):
    super().__init__()
    """Initialize the HUD renderer."""
    self.is_cruise_set: bool = False
    self.is_cruise_available: bool = True
    self.set_speed: float = SET_SPEED_NA
    self.speed: float = 0.0
    self.v_ego_cluster_seen: bool = False
    self.calm: float = 0.0  # WhiskersPilot: the night screen

    self._font_semi_bold: rl.Font = gui_app.font(FontWeight.SEMI_BOLD)
    self._font_bold: rl.Font = gui_app.font(FontWeight.BOLD)
    self._font_medium: rl.Font = gui_app.font(FontWeight.MEDIUM)

  def _update_state(self) -> None:
    """Update HUD state based on car state and controls state."""
    sm = ui_state.sm
    if not ui_state.received_since_started("carState"):
      self.is_cruise_set = False
      self.set_speed = SET_SPEED_NA
      self.speed = 0.0
      return

    car_state = sm['carState']

    self.set_speed = car_state.vCruiseCluster
    self.is_cruise_set = 0 < self.set_speed < SET_SPEED_NA
    self.is_cruise_available = self.set_speed != -1

    if self.is_cruise_set and not ui_state.is_metric:
      self.set_speed *= KM_TO_MILE

    v_ego_cluster = car_state.vEgoCluster
    self.v_ego_cluster_seen = self.v_ego_cluster_seen or v_ego_cluster != 0.0
    v_ego = v_ego_cluster if self.v_ego_cluster_seen else car_state.vEgo
    speed_conversion = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
    self.speed = max(0.0, v_ego * speed_conversion)

  def _render(self, rect: rl.Rectangle) -> None:
    """Render HUD elements to the screen."""
    # Draw the header background
    rl.draw_rectangle_gradient_v(
      int(rect.x),
      int(rect.y),
      int(rect.width),
      UI_CONFIG.header_height,
      COLORS.HEADER_GRADIENT_START,
      COLORS.HEADER_GRADIENT_END,
    )

    if self.is_cruise_available:
      self._draw_set_speed(rect)

    self._draw_current_speed(rect)

  def _draw_set_speed(self, rect: rl.Rectangle) -> None:
    """Draw the MAX speed indicator box."""
    set_speed_width = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
    x = rect.x + 60 + (UI_CONFIG.set_speed_width_imperial - set_speed_width) // 2
    y = rect.y + 45
    set_speed_height, max_y, value_y = UI_CONFIG.set_speed_height, 27, 77
    if large_text.on():  # WhiskersPilot: a bigger box, which still ends above the speed limit's place
      set_speed_width, x = UI_CONFIG.set_speed_width_metric, rect.x + 60
      set_speed_height, max_y, value_y = 225, 20, 80

    set_speed_rect = rl.Rectangle(x, y, set_speed_width, set_speed_height)
    rl.draw_rectangle_rounded(set_speed_rect, 0.35, 10, COLORS.BLACK_TRANSLUCENT)
    rl.draw_rectangle_rounded_lines_ex(set_speed_rect, 0.35, 10, 6, COLORS.BORDER_TRANSLUCENT)

    max_color = COLORS.GREY
    set_speed_color = COLORS.DARK_GREY
    if self.is_cruise_set:
      set_speed_color = COLORS.WHITE
      if ui_state.status == UIStatus.ENGAGED:
        max_color = COLORS.ENGAGED
      elif ui_state.status == UIStatus.DISENGAGED:
        max_color = COLORS.DISENGAGED
      elif ui_state.status == UIStatus.OVERRIDE:
        max_color = COLORS.OVERRIDE

    max_text = tr("MAX")
    max_size = large_text.size(FONT_SIZES.max_speed)
    max_text_width = measure_text_cached(self._font_semi_bold, max_text, max_size).x
    rl.draw_text_ex(
      self._font_semi_bold,
      max_text,
      rl.Vector2(x + (set_speed_width - max_text_width) / 2, y + max_y),
      max_size,
      0,
      max_color,
    )

    set_speed_text = CRUISE_DISABLED_CHAR if not self.is_cruise_set else str(round(self.set_speed))
    value_size = large_text.size(FONT_SIZES.set_speed)
    speed_text_width = measure_text_cached(self._font_bold, set_speed_text, value_size).x
    value_size = large_text.fit(value_size, speed_text_width, set_speed_width - 16)  # WhiskersPilot: three digits
    speed_text_width = measure_text_cached(self._font_bold, set_speed_text, value_size).x
    rl.draw_text_ex(
      self._font_bold,
      set_speed_text,
      rl.Vector2(x + (set_speed_width - speed_text_width) / 2, y + value_y),
      value_size,
      0,
      night.calm_color(set_speed_color, self.calm),
    )

  def _draw_current_speed(self, rect: rl.Rectangle) -> None:
    """Draw the current vehicle speed and unit."""
    speed_text = str(round(self.speed))
    big = large_text.on()  # WhiskersPilot
    size, unit_size = (210, 80) if big else (FONT_SIZES.current_speed, FONT_SIZES.speed_unit)
    speed_y, unit_y = (168, 300) if big else (180, 290)
    speed_text_size = measure_text_cached(self._font_bold, speed_text, size)
    speed_pos = rl.Vector2(rect.x + rect.width / 2 - speed_text_size.x / 2, speed_y - speed_text_size.y / 2)
    draw_edged_text(self._font_bold, speed_text, speed_pos, size, night.calm_color(COLORS.WHITE, self.calm))

    unit_text = tr("km/h") if ui_state.is_metric else tr("mph")
    unit_text_size = measure_text_cached(self._font_medium, unit_text, unit_size)
    unit_pos = rl.Vector2(rect.x + rect.width / 2 - unit_text_size.x / 2, unit_y - unit_text_size.y / 2)
    draw_edged_text(self._font_medium, unit_text, unit_pos, unit_size, night.calm_color(COLORS.WHITE_TRANSLUCENT, self.calm))
