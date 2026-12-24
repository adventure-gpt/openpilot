import raylib_nb as rl
import time
from dataclasses import dataclass
from collections.abc import Callable
from openpilot.cereal import log
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight, MousePos, FONT_SCALE
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget
from openpilot.whiskers import theme
from openpilot.whiskers.policy import COMMA_REMOTE, comma_uses_allowed
from openpilot.whiskers.setup_status import harness_seen

SIDEBAR_WIDTH = 300
METRIC_HEIGHT = 112  # WhiskersPilot: four of them; upstream has three, 126 high
METRIC_WIDTH = 240
METRIC_MARGIN = 30
METRIC_GAP = 24
METRICS_Y = 314  # the last one ends as far above the home button as the first one is below the network's name
FONT_SIZE = 35

SETTINGS_BTN = rl.Rectangle(50, 35, 200, 117)
HOME_BTN = rl.Rectangle(60, 860, 180, 180)

ThermalStatus = log.DeviceState.ThermalStatus
NetworkType = log.DeviceState.NetworkType


# Color scheme
class Colors:
  WHITE = theme.TEXT
  GRAY = theme.LINE

  # Status colors
  GOOD = theme.CYAN
  WARNING = theme.AMBER
  DANGER = theme.RED

  # UI elements
  METRIC_BORDER = theme.LINE
  BUTTON_NORMAL = rl.WHITE
  BUTTON_PRESSED = rl.Color(255, 255, 255, 166)


NETWORK_TYPES = {
  NetworkType.none: tr_noop("--"),
  NetworkType.wifi: tr_noop("Wi-Fi"),
  NetworkType.ethernet: tr_noop("ETH"),
  NetworkType.cell2G: tr_noop("2G"),
  NetworkType.cell3G: tr_noop("3G"),
  NetworkType.cell4G: tr_noop("LTE"),
  NetworkType.cell5G: tr_noop("5G"),
}


@dataclass(slots=True)
class MetricData:
  label: str
  value: str
  color: rl.Color

  def update(self, label: str, value: str, color: rl.Color):
    self.label = label
    self.value = value
    self.color = color


class Sidebar(Widget):
  def __init__(self):
    super().__init__()
    self._net_type = NETWORK_TYPES[NetworkType.none]
    self._net_strength = 0

    self._temp_status = MetricData(tr_noop("TEMP"), tr_noop("GOOD"), Colors.GOOD)
    # WhiskersPilot: the device's own panda and the car are two metrics. Nothing is claimed before the panda is heard.
    self._panda_status = MetricData(tr_noop("NO"), tr_noop("PANDA"), Colors.DANGER)
    self._vehicle_status = MetricData(tr_noop("NO"), tr_noop("HARNESS"), Colors.WARNING)
    self._connect_status = MetricData(tr_noop("COMMA"), tr_noop("OFF"), Colors.GOOD)
    self._metrics = (self._temp_status, self._panda_status, self._vehicle_status, self._connect_status)  # from top to bottom
    self._recording_audio = False

    self._home_img = gui_app.texture(theme.OFF_BADGE)  # WhiskersPilot: parked, in the place of comma's logo
    self._background = gui_app.texture(theme.BACKGROUND)
    self._flag_img = gui_app.texture("images/button_flag.png", HOME_BTN.width, HOME_BTN.height)
    self._settings_img = gui_app.texture("icons/settings.png", 70, 70)  # WhiskersPilot: on a button of its own color
    self._mic_img = gui_app.texture("icons/microphone.png", 30, 30)
    self._mic_indicator_rect = rl.Rectangle(0, 0, 0, 0)
    self._font_regular = gui_app.font(FontWeight.NORMAL)
    self._font_bold = gui_app.font(FontWeight.SEMI_BOLD)

    # Callbacks
    self._on_settings_click: Callable | None = None
    self._on_flag_click: Callable | None = None
    self._open_settings_callback: Callable | None = None

  def set_callbacks(self, on_settings: Callable | None = None, on_flag: Callable | None = None,
                    open_settings: Callable | None = None):
    self._on_settings_click = on_settings
    self._on_flag_click = on_flag
    self._open_settings_callback = open_settings

  def _render(self, rect: rl.Rectangle):
    # Background
    if ui_state.started:
      rl.draw_rectangle_rec(rect, rl.BLACK)
    else:  # WhiskersPilot: the home screen's picture goes on behind it
      rl.draw_texture_pro(self._background, rect, rect, rl.Vector2(0, 0), 0, rl.WHITE)
      rl.draw_rectangle_rec(rect, rl.Color(theme.INK.r, theme.INK.g, theme.INK.b, 120))

    self._draw_buttons(rect)
    self._draw_network_indicator(rect)
    self._draw_metrics(rect)

  def _update_state(self):
    sm = ui_state.sm
    if not sm.updated['deviceState']:
      return

    device_state = sm['deviceState']

    self._recording_audio = ui_state.recording_audio
    self._update_network_status(device_state)
    self._update_temperature_status(device_state)
    self._update_connection_status(device_state)
    self._update_panda_status()
    self._update_vehicle_status()

  def _update_network_status(self, device_state):
    self._net_type = NETWORK_TYPES.get(device_state.networkType.raw, tr_noop("Unknown"))
    strength = device_state.networkStrength
    self._net_strength = max(0, min(5, strength.raw + 1)) if strength.raw > 0 else 0

  def _update_temperature_status(self, device_state):
    thermal_status = device_state.thermalStatus

    if thermal_status == ThermalStatus.ok:
      self._temp_status.update(tr_noop("TEMP"), tr_noop("GOOD"), Colors.GOOD)
    else:
      self._temp_status.update(tr_noop("TEMP"), tr_noop("HIGH"), Colors.DANGER)

  def _update_connection_status(self, device_state):
    uses = comma_uses_allowed(ui_state.params)
    if COMMA_REMOTE not in uses:  # WhiskersPilot: only remote access has a connection that can be watched
      self._connect_status.update(tr_noop("COMMA"), tr_noop("ON") if uses else tr_noop("OFF"), Colors.GOOD)
      return
    last_ping = device_state.lastAthenaPingTime
    if last_ping == 0:
      self._connect_status.update(tr_noop("COMMA"), tr_noop("OFFLINE"), Colors.WARNING)
    elif time.monotonic_ns() - last_ping < 80_000_000_000:  # 80 seconds in nanoseconds
      self._connect_status.update(tr_noop("COMMA"), tr_noop("ONLINE"), Colors.GOOD)
    else:
      self._connect_status.update(tr_noop("COMMA"), tr_noop("ERROR"), Colors.DANGER)

  def _update_panda_status(self):
    if ui_state.panda_type == log.PandaState.PandaType.unknown:
      self._panda_status.update(tr_noop("NO"), tr_noop("PANDA"), Colors.DANGER)
    else:
      self._panda_status.update(tr_noop("PANDA"), tr_noop("OK"), Colors.GOOD)

  def _update_vehicle_status(self):
    # WhiskersPilot: upstream says online as soon as the device's own panda answers. Once it is silent, its last message is still there but no longer true
    if ui_state.sm.alive["pandaStates"] and harness_seen(ui_state.sm["pandaStates"]):
      self._vehicle_status.update(tr_noop("VEHICLE"), tr_noop("ONLINE"), Colors.GOOD)
    else:
      self._vehicle_status.update(tr_noop("NO"), tr_noop("HARNESS"), Colors.WARNING)

  def _handle_mouse_release(self, mouse_pos: MousePos):
    if rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), SETTINGS_BTN):
      if self._on_settings_click:
        self._on_settings_click()
    elif rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), HOME_BTN) and ui_state.started:
      if self._on_flag_click:
        self._on_flag_click()
    elif self._recording_audio and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), self._mic_indicator_rect):
      if self._open_settings_callback:
        self._open_settings_callback()

  def _draw_buttons(self, rect: rl.Rectangle):
    mouse_pos = rl.get_mouse_position()
    mouse_down = self.is_pressed and rl.is_mouse_button_down(rl.MouseButton.MOUSE_BUTTON_LEFT)

    # Settings button
    settings_down = mouse_down and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), SETTINGS_BTN)
    theme.card(SETTINGS_BTN, theme.RAISED_PRESSED if settings_down else theme.RAISED)
    rl.draw_texture_v(self._settings_img, rl.Vector2(SETTINGS_BTN.x + (SETTINGS_BTN.width - self._settings_img.width) / 2,
                                                     SETTINGS_BTN.y + (SETTINGS_BTN.height - self._settings_img.height) / 2), Colors.WHITE)

    # Home/Flag button
    flag_pressed = mouse_down and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), HOME_BTN)
    button_img = self._flag_img if ui_state.started else self._home_img

    tint = Colors.BUTTON_PRESSED if (ui_state.started and flag_pressed) else Colors.BUTTON_NORMAL
    x, y = HOME_BTN.x + (HOME_BTN.width - button_img.width) / 2, HOME_BTN.y + (HOME_BTN.height - button_img.height) / 2
    rl.draw_texture_ex(button_img, rl.Vector2(x, y), 0.0, 1.0, tint)

    # Microphone button
    if self._recording_audio:
      self._mic_indicator_rect = rl.Rectangle(rect.x + rect.width - 130, rect.y + 245, 75, 40)

      mic_pressed = mouse_down and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), self._mic_indicator_rect)
      bg_color = rl.Color(Colors.DANGER.r, Colors.DANGER.g, Colors.DANGER.b, int(255 * 0.65)) if mic_pressed else Colors.DANGER

      rl.draw_rectangle_rounded(self._mic_indicator_rect, 1, 10, bg_color)
      rl.draw_texture_ex(self._mic_img, rl.Vector2(self._mic_indicator_rect.x + (self._mic_indicator_rect.width - self._mic_img.width) / 2,
                         self._mic_indicator_rect.y + (self._mic_indicator_rect.height - self._mic_img.height) / 2), 0.0, 1.0, Colors.WHITE)

  def _draw_network_indicator(self, rect: rl.Rectangle):
    # Signal strength dots
    x_start = rect.x + 58
    y_pos = rect.y + 196
    dot_size = 27
    dot_spacing = 37

    for i in range(5):
      color = Colors.WHITE if i < self._net_strength else Colors.GRAY
      x = int(x_start + i * dot_spacing + dot_size // 2)
      y = int(y_pos + dot_size // 2)
      rl.draw_circle(x, y, dot_size // 2, color)

    # Network type text
    text_y = rect.y + 247
    text_pos = rl.Vector2(rect.x + 58, text_y)
    rl.draw_text_ex(self._font_regular, tr(self._net_type), text_pos, FONT_SIZE, 0, Colors.WHITE)

  def _draw_metrics(self, rect: rl.Rectangle):
    for i, metric in enumerate(self._metrics):
      self._draw_metric(rect, metric, rect.y + METRICS_Y + i * (METRIC_HEIGHT + METRIC_GAP))

  def _draw_metric(self, rect: rl.Rectangle, metric: MetricData, y: float):
    metric_rect = rl.Rectangle(rect.x + METRIC_MARGIN, y, METRIC_WIDTH, METRIC_HEIGHT)
    # Draw colored left edge (clipped rounded rectangle)
    edge_rect = rl.Rectangle(metric_rect.x + 4, metric_rect.y + 4, 100, metric_rect.height - 8)
    rl.begin_scissor_mode(int(metric_rect.x + 4), int(metric_rect.y), 18, int(metric_rect.height))
    rl.draw_rectangle_rounded(edge_rect, 0.3, 10, metric.color)
    rl.end_scissor_mode()

    # Draw border
    rl.draw_rectangle_rounded_lines_ex(metric_rect, 0.3, 10, 2, Colors.METRIC_BORDER)

    # Draw label and value
    labels = [tr(metric.label), tr(metric.value)]
    text_y = metric_rect.y + (metric_rect.height / 2 - len(labels) * FONT_SIZE * FONT_SCALE)
    for text in labels:
      text_size = measure_text_cached(self._font_bold, text, FONT_SIZE)
      text_y += text_size.y
      text_pos = rl.Vector2(
        metric_rect.x + 22 + (metric_rect.width - 22 - text_size.x) / 2,
        text_y
      )
      rl.draw_text_ex(self._font_bold, text, text_pos, FONT_SIZE, 0, Colors.WHITE)
