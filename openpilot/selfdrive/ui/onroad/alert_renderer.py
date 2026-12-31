import time
import raylib_nb as rl
from dataclasses import dataclass
from openpilot.cereal import messaging, log
from opendbc.car.structs import car
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers import large_text
from openpilot.common.hardware import COMMA_HARDWARE
from openpilot.system.ui.lib.application import gui_app, FontWeight, TextAlignment, TextAlignmentVertical
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import Label

AlertSize = log.SelfdriveState.AlertSize
AlertStatus = log.SelfdriveState.AlertStatus

ALERT_MARGIN = 40
ALERT_PADDING = 60
ALERT_LINE_SPACING = 45
ALERT_BORDER_RADIUS = 30

ALERT_FONT_SMALL = 66
ALERT_FONT_MEDIUM = 74
ALERT_FONT_BIG = 88
ALERT_FONTS_TWO_LINES = (62, 46)  # WhiskersPilot: a small alert with a second line

ALERT_HEIGHTS = {
  AlertSize.small: 271,
  AlertSize.mid: 420,
}

SELFDRIVE_STATE_TIMEOUT = 5  # Seconds
SELFDRIVE_UNRESPONSIVE_TIMEOUT = 10  # Seconds

# Constants
ALERT_COLORS = {
  AlertStatus.normal: rl.Color(0x15, 0x15, 0x15, 0xF1),      # #151515 with alpha 0xF1
  AlertStatus.userPrompt: rl.Color(0xDA, 0x6F, 0x25, 0xF1),  # #DA6F25 with alpha 0xF1
  AlertStatus.critical: rl.Color(0xC9, 0x22, 0x31, 0xF1),    # #C92231 with alpha 0xF1
}


@dataclass
class Alert:
  text1: str = ""
  text2: str = ""
  size: int = 0
  status: int = 0
  visual_alert: int = car.CarControl.HUDControl.VisualAlert.none
  alert_type: str = ""


# Pre-defined alert instances
ALERT_STARTUP_PENDING = Alert(
  text1=tr("WhiskersPilot Unavailable"),
  text2=tr("Waiting to start"),
  size=AlertSize.mid,
  status=AlertStatus.normal,
)

ALERT_CRITICAL_TIMEOUT = Alert(
  text1=tr("TAKE CONTROL IMMEDIATELY"),
  text2=tr("System Unresponsive"),
  size=AlertSize.full,
  status=AlertStatus.critical,
)

ALERT_CRITICAL_REBOOT = Alert(
  text1=tr("System Unresponsive"),
  text2=tr("Reboot Device"),
  size=AlertSize.mid,
  status=AlertStatus.normal,
)


def get_alert(sm: messaging.SubMaster) -> Alert | None:
  """Generate the current alert based on selfdrive state."""
  ss = sm['selfdriveState']

  # Check if selfdriveState messages have stopped arriving
  if not sm.updated['selfdriveState']:
    time_since_onroad = time.monotonic() - ui_state.started_time

    # 1. Never received selfdriveState since going onroad
    waiting_for_startup = not ui_state.received_since_started('selfdriveState')
    if waiting_for_startup and time_since_onroad > 10:
      return ALERT_STARTUP_PENDING

    # 2. Lost communication with selfdriveState after receiving it
    if COMMA_HARDWARE and not waiting_for_startup:
      ss_missing = time.monotonic() - sm.recv_time['selfdriveState']
      if ss_missing > SELFDRIVE_STATE_TIMEOUT:
        if ss.enabled and (ss_missing - SELFDRIVE_STATE_TIMEOUT) < SELFDRIVE_UNRESPONSIVE_TIMEOUT:
          return ALERT_CRITICAL_TIMEOUT
        return ALERT_CRITICAL_REBOOT

  # No alert if size is none
  if ss.alertSize == 0:
    return None

  # Don't get old alert
  if not ui_state.received_since_started('selfdriveState'):
    return None

  # Return current alert
  return Alert(text1=ss.alertText1, text2=ss.alertText2, size=ss.alertSize.raw, status=ss.alertStatus.raw,
               visual_alert=ss.alertHudVisual, alert_type=ss.alertType)


def critical_alert() -> bool:
  """WhiskersPilot: the alert on the screen now is one that needs all of it."""
  alert = get_alert(ui_state.sm)
  return alert is not None and alert.status == AlertStatus.critical


class AlertRenderer(Widget):
  def __init__(self):
    super().__init__()
    self.font_regular: rl.Font = gui_app.font(FontWeight.NORMAL)
    self.font_bold: rl.Font = gui_app.font(FontWeight.BOLD)

    # font size is set dynamically
    self._full_text1_label = Label("", font_size=0, font_weight=FontWeight.BOLD, text_alignment=TextAlignment.CENTER,
                                   text_alignment_vertical=TextAlignmentVertical.TOP)
    self._full_text2_label = Label("", font_size=ALERT_FONT_BIG, text_alignment=TextAlignment.CENTER,
                                   text_alignment_vertical=TextAlignmentVertical.TOP)

  def _render(self, rect: rl.Rectangle):
    alert = get_alert(ui_state.sm)
    if not alert:
      return

    alert_rect = self._get_alert_rect(rect, alert.size)
    self._draw_background(alert_rect, alert)

    text_rect = rl.Rectangle(
      alert_rect.x + ALERT_PADDING,
      alert_rect.y + ALERT_PADDING,
      alert_rect.width - 2 * ALERT_PADDING,
      alert_rect.height - 2 * ALERT_PADDING
    )
    self._draw_text(text_rect, alert)

  def _get_alert_rect(self, rect: rl.Rectangle, size: int) -> rl.Rectangle:
    if size == AlertSize.full:
      return rect

    h = ALERT_HEIGHTS.get(size, rect.height)
    if size == AlertSize.mid and large_text.on():
      h += 40  # WhiskersPilot: room for the bigger second line
    return rl.Rectangle(rect.x + ALERT_MARGIN, rect.y + rect.height - h + ALERT_MARGIN,
                        rect.width - ALERT_MARGIN * 2, h - ALERT_MARGIN * 2)

  def _draw_background(self, rect: rl.Rectangle, alert: Alert) -> None:
    color = ALERT_COLORS.get(alert.status, ALERT_COLORS[AlertStatus.normal])

    if alert.size != AlertSize.full:
      roundness = ALERT_BORDER_RADIUS / (min(rect.width, rect.height) / 2)
      rl.draw_rectangle_rounded(rect, roundness, 10, color)
    else:
      rl.draw_rectangle_rec(rect, color)

  def _draw_text(self, rect: rl.Rectangle, alert: Alert) -> None:
    if alert.size == AlertSize.small and alert.text2:  # WhiskersPilot: upstream's small ones have no second line, and drew none
      first, second = map(large_text.size, ALERT_FONTS_TWO_LINES)
      gap = 10
      y = rect.y + (rect.height - first - gap - second) / 2
      self._draw_centered(alert.text1, rl.Rectangle(rect.x, y, rect.width, first), self.font_bold, first)
      self._draw_centered(alert.text2, rl.Rectangle(rect.x, y + first + gap, rect.width, second), self.font_regular, second)

    elif alert.size == AlertSize.small:
      self._draw_centered(alert.text1, rect, self.font_bold, large_text.size(ALERT_FONT_MEDIUM))

    elif alert.size == AlertSize.mid:
      big = large_text.size(ALERT_FONT_BIG)  # WhiskersPilot: larger text, shrunk again by _draw_centered where it doesn't fit
      self._draw_centered(alert.text1, rect, self.font_bold, big, center_y=False)
      size, lines = self._second_lines(alert.text2, rect.width - ALERT_PADDING)  # WhiskersPilot
      rect.y += big + (ALERT_LINE_SPACING if len(lines) == 1 else 15)
      for line in lines:
        self._draw_centered(line, rect, self.font_regular, size, center_y=False)
        rect.y += size

    else:
      # WhiskersPilot: beside the navigation panel a shorter one is too wide for the big size too
      is_long = len(alert.text1) > 15 or measure_text_cached(self.font_bold, alert.text1, 177).x > rect.width - 40
      font_size1 = 132 if is_long else 177

      top_offset = 200 if is_long or '\n' in alert.text1 else 270
      title_rect = rl.Rectangle(rect.x, rect.y + top_offset, rect.width, 600)
      self._full_text1_label.set_font_size(font_size1)
      self._full_text1_label.set_text(alert.text1)
      self._full_text1_label.render(title_rect)

      bottom_offset = 361 if is_long else 420
      subtitle_rect = rl.Rectangle(rect.x, rect.y + rect.height - bottom_offset, rect.width, 300)
      self._full_text2_label.set_font_size(large_text.size(ALERT_FONT_BIG))  # WhiskersPilot
      self._full_text2_label.set_text(alert.text2)
      self._full_text2_label.render(subtitle_rect)

  def _second_lines(self, text: str, width: float) -> tuple[int, list[str]]:
    """WhiskersPilot: the size and the lines of a middle alert's second text: two lines rather than one in small print."""
    size = large_text.size(ALERT_FONT_SMALL)
    if '\n' not in text and measure_text_cached(self.font_regular, text, size).x * 0.8 <= width:
      return size, [text]
    while len(lines := wrap_text(self.font_regular, text, size, width)) > 2 and size > 40:
      size -= 2
    return size, lines[:2]

  def _draw_centered(self, text, rect, font, font_size, center_y=True, color=rl.WHITE) -> None:
    text_size = measure_text_cached(font, text, font_size)
    # WhiskersPilot: the camera view is narrower beside the navigation panel; alerts must never be cut off
    if text_size.x > rect.width - ALERT_PADDING:
      font_size = int(font_size * (rect.width - ALERT_PADDING) / text_size.x)
      text_size = measure_text_cached(font, text, font_size)
    x = rect.x + (rect.width - text_size.x) / 2
    y = rect.y + ((rect.height - text_size.y) / 2 if center_y else 0)
    rl.draw_text_ex(font, text, rl.Vector2(x, y), font_size, 0, color)
