import time
import raylib_nb as rl
from enum import IntEnum
from openpilot.common.params import Params
from openpilot.whiskers import theme
from openpilot.whiskers.drives import apply_time_zone
from openpilot.whiskers.policy import COMMA_ACCOUNT, FORK_NAME, FORK_VERSION, comma_allowed
from openpilot.selfdrive.ui.widgets.offroad_alerts import UpdateAlert, OffroadAlert
from openpilot.selfdrive.ui.widgets.prime import PrimeWidget
from openpilot.selfdrive.ui.widgets.setup import SetupWidget
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.drive_card import DriveCard
from openpilot.selfdrive.ui.whiskers.home_card import DrivesCard, NavigationCard, PairCard
from openpilot.selfdrive.ui.whiskers.setup_card import SetupCard
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.application import gui_app, FontWeight, MousePos, TextAlignment
from openpilot.system.ui.lib.multilang import tr, trn
from openpilot.system.ui.widgets.label import gui_label
from openpilot.system.ui.widgets import Widget

HEADER_HEIGHT = 110  # WhiskersPilot: room for the logo
LOGO_SIZE = 110
HEAD_BUTTON_FONT_SIZE = 40
CONTENT_MARGIN = 40
SPACING = 25
RIGHT_COLUMN_WIDTH = 640  # WhiskersPilot: 750
REFRESH_INTERVAL = 10.0
SETUP_REFRESH_INTERVAL = 2.0  # WhiskersPilot: it answers to plugging the device in


class HomeLayoutState(IntEnum):
  HOME = 0
  UPDATE = 1
  ALERTS = 2


class HomeLayout(Widget):
  def __init__(self):
    super().__init__()
    self.params = Params()

    self.update_alert = UpdateAlert()
    self.offroad_alert = OffroadAlert()

    self._layout_widgets = {HomeLayoutState.UPDATE: self.update_alert, HomeLayoutState.ALERTS: self.offroad_alert}

    self.current_state = HomeLayoutState.HOME
    self.last_refresh = 0

    self.update_available = False
    self.alert_count = 0
    self._version_text = ""
    self._prev_update_available = False
    self._prev_alerts_present = False
    self._notification_image: str | None = None

    self.header_rect = rl.Rectangle(0, 0, 0, 0)
    self.content_rect = rl.Rectangle(0, 0, 0, 0)
    self.left_column_rect = rl.Rectangle(0, 0, 0, 0)
    self.right_column_rect = rl.Rectangle(0, 0, 0, 0)

    self.update_notif_rect = rl.Rectangle(0, 0, 200, 80)
    self.alert_notif_rect = rl.Rectangle(0, 0, 220, 80)

    self._prime_widget = PrimeWidget()
    self._navigation_card = NavigationCard()  # WhiskersPilot
    self._setup_widget = SetupWidget()
    self._pair_card = PairCard(self._setup_widget._show_pairing)  # WhiskersPilot
    self._drives_card = DrivesCard()
    self._setup_card = SetupCard()
    self._drive_card = DriveCard()  # WhiskersPilot: how the last drive went
    self._last_setup_refresh = 0.0
    self._logo = gui_app.texture(theme.LOGO, LOGO_SIZE, LOGO_SIZE)
    self._background = gui_app.texture(theme.BACKGROUND)
    self._brand_width = 0.0

    self._setup_callbacks()

  def show_event(self):
    super().show_event()
    self.last_refresh = time.monotonic()
    self._refresh()

  def _setup_callbacks(self):
    self.update_alert.set_dismiss_callback(lambda: self._set_state(HomeLayoutState.HOME))
    self.offroad_alert.set_dismiss_callback(lambda: self._set_state(HomeLayoutState.HOME))

  def _set_state(self, state: HomeLayoutState):
    # propagate show/hide events
    if state != self.current_state:
      if state in self._layout_widgets:
        self._layout_widgets[state].show_event()
      if self.current_state in self._layout_widgets:
        self._layout_widgets[self.current_state].hide_event()

    self.current_state = state

  def _render(self, rect: rl.Rectangle):
    current_time = time.monotonic()
    if current_time - self.last_refresh >= REFRESH_INTERVAL:
      self._refresh()
      self.last_refresh = current_time
    if self._setup_card.status.shown and current_time - self._last_setup_refresh >= SETUP_REFRESH_INTERVAL:
      self._setup_card.refresh()
      self._last_setup_refresh = current_time

    rl.draw_texture_pro(self._background, rect, rect, rl.Vector2(0, 0), 0, rl.WHITE)  # WhiskersPilot: as large as the screen
    self._render_header()

    # Render content based on current state
    if self.current_state == HomeLayoutState.HOME:
      self._render_home_content()
    elif self.current_state == HomeLayoutState.UPDATE:
      self._render_update_view()
    elif self.current_state == HomeLayoutState.ALERTS:
      self._render_alerts_view()

  def _update_state(self):
    self.header_rect = rl.Rectangle(
      self._rect.x + CONTENT_MARGIN, self._rect.y + CONTENT_MARGIN, self._rect.width - 2 * CONTENT_MARGIN, HEADER_HEIGHT
    )

    content_y = self._rect.y + CONTENT_MARGIN + HEADER_HEIGHT + SPACING
    content_height = self._rect.height - CONTENT_MARGIN - HEADER_HEIGHT - SPACING - CONTENT_MARGIN

    self.content_rect = rl.Rectangle(
      self._rect.x + CONTENT_MARGIN, content_y, self._rect.width - 2 * CONTENT_MARGIN, content_height
    )

    left_width = self.content_rect.width - RIGHT_COLUMN_WIDTH - SPACING

    self.left_column_rect = rl.Rectangle(self.content_rect.x, self.content_rect.y, left_width, self.content_rect.height)

    self.right_column_rect = rl.Rectangle(
      self.content_rect.x + left_width + SPACING, self.content_rect.y, RIGHT_COLUMN_WIDTH, self.content_rect.height
    )

    # WhiskersPilot: after the logo and the name
    self._brand_width = LOGO_SIZE + 28 + measure_text_cached(gui_app.font(FontWeight.BOLD), FORK_NAME, 64).x + 44
    self.update_notif_rect.x = self.header_rect.x + self._brand_width
    self.update_notif_rect.y = self.header_rect.y + (self.header_rect.height - self.update_notif_rect.height) // 2

    notif_x = self.update_notif_rect.x + (220 if self.update_available else 0)
    self.alert_notif_rect.x = notif_x
    self.alert_notif_rect.y = self.header_rect.y + (self.header_rect.height - self.alert_notif_rect.height) // 2

  def _handle_mouse_release(self, mouse_pos: MousePos):
    super()._handle_mouse_release(mouse_pos)

    if self.update_available and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), self.update_notif_rect):
      self._set_state(HomeLayoutState.UPDATE)
    elif self.alert_count > 0 and rl.check_collision_point_rec(rl.Vector2(mouse_pos.x, mouse_pos.y), self.alert_notif_rect):
      self._set_state(HomeLayoutState.ALERTS)

  def _render_header(self):
    font = gui_app.font(FontWeight.MEDIUM)

    # WhiskersPilot
    rl.draw_texture_v(self._logo, rl.Vector2(self.header_rect.x, self.header_rect.y), rl.WHITE)
    name_rect = rl.Rectangle(self.header_rect.x + LOGO_SIZE + 28, self.header_rect.y, self._brand_width, self.header_rect.height)
    gui_label(name_rect, FORK_NAME, 64, theme.TEXT, FontWeight.BOLD)

    version_text_width = self.header_rect.width - self._brand_width

    # Update notification button
    if self.update_available:
      version_text_width -= self.update_notif_rect.width

      # Highlight if currently viewing updates
      highlight_color = theme.CYAN_PRESSED if self.current_state == HomeLayoutState.UPDATE else theme.CYAN
      rl.draw_rectangle_rounded(self.update_notif_rect, 0.3, 10, highlight_color)

      text = tr("UPDATE")
      text_size = measure_text_cached(font, text, HEAD_BUTTON_FONT_SIZE)
      text_x = self.update_notif_rect.x + (self.update_notif_rect.width - text_size.x) // 2
      text_y = self.update_notif_rect.y + (self.update_notif_rect.height - text_size.y) // 2
      rl.draw_text_ex(font, text, rl.Vector2(int(text_x), int(text_y)), HEAD_BUTTON_FONT_SIZE, 0, theme.ON_CYAN)

    # Alert notification button
    if self.alert_count > 0:
      version_text_width -= self.alert_notif_rect.width

      # Highlight if currently viewing alerts
      highlight_color = theme.RED_PRESSED if self.current_state == HomeLayoutState.ALERTS else theme.RED
      rl.draw_rectangle_rounded(self.alert_notif_rect, 0.3, 10, highlight_color)

      alert_text = trn("{} ALERT", "{} ALERTS", self.alert_count).format(self.alert_count)
      text_size = measure_text_cached(font, alert_text, HEAD_BUTTON_FONT_SIZE)
      text_x = self.alert_notif_rect.x + (self.alert_notif_rect.width - text_size.x) // 2
      text_y = self.alert_notif_rect.y + (self.alert_notif_rect.height - text_size.y) // 2
      rl.draw_text_ex(font, alert_text, rl.Vector2(int(text_x), int(text_y)), HEAD_BUTTON_FONT_SIZE, 0, rl.WHITE)

    # Version text (right aligned)
    if self.update_available or self.alert_count > 0:
      version_text_width -= SPACING * 1.5

    version_rect = rl.Rectangle(self.header_rect.x + self.header_rect.width - version_text_width, self.header_rect.y,
                                version_text_width, self.header_rect.height)
    gui_label(version_rect, self._version_text, 36, theme.SOFT, alignment=TextAlignment.RIGHT)

  def _render_home_content(self):
    if self._setup_card.status.shown and self._notification_image is None:  # WhiskersPilot
      self._render_setup()
      return
    self._render_left_column()
    self._render_right_column()

  def _render_setup(self):
    """WhiskersPilot: setup comes first until it is done, with navigation and the drives beside it."""
    self._setup_card.render(self.left_column_rect)
    right = self.right_column_rect
    cards = [self._navigation_card, self._drives_card] if ui_state.navigation_enabled else [self._drives_card]
    height = (right.height - (len(cards) - 1) * SPACING) / len(cards)
    for i, card in enumerate(cards):
      card.render(rl.Rectangle(right.x, right.y + i * (height + SPACING), right.width, height))

  def _render_update_view(self):
    self.update_alert.render(self.content_rect)

  def _render_alerts_view(self):
    self.offroad_alert.render(self.content_rect)

  def _render_left_column(self):
    if self._drive_card.shown and not ui_state.started:  # WhiskersPilot
      self._drive_card.render(self.left_column_rect)
    elif self._notification_image is not None:
      rl.draw_texture_ex(gui_app.texture(self._notification_image), rl.Vector2(self.left_column_rect.x, self.left_column_rect.y), 0.0, 1.0, rl.WHITE)
    elif ui_state.navigation_enabled:
      self._navigation_card.render(self.left_column_rect)
    elif comma_allowed(COMMA_ACCOUNT):  # WhiskersPilot
      self._prime_widget.render(self.left_column_rect)

  def _render_right_column(self):
    # WhiskersPilot: the drives are always there, with comma's account below what it still needs. Firehose has its page in the settings
    right, account = self.right_column_rect, comma_allowed(COMMA_ACCOUNT)
    if account and not ui_state.prime_state.is_paired():
      height = (right.height - SPACING) / 2
      self._pair_card.render(rl.Rectangle(right.x, right.y, right.width, height))
      self._drives_card.render(rl.Rectangle(right.x, right.y + height + SPACING, right.width, height))
    else:
      beside = ui_state.navigation_enabled or self._drive_card.shown or self._notification_image is not None or account
      self._drives_card.render(right if beside else self.content_rect)

  def _refresh(self):
    apply_time_zone(self.params)  # WhiskersPilot
    self._version_text = self._get_version_text()
    self._navigation_card.refresh()
    self._drives_card.refresh()
    self._setup_card.refresh()
    self._drive_card.refresh()
    update_available = self.update_alert.refresh()
    alert_count = self.offroad_alert.refresh()
    alerts_present = alert_count > 0

    # Show panels on transition from no alert/update to any alerts/update
    if not update_available and not alerts_present:
      self._set_state(HomeLayoutState.HOME)
    elif update_available and ((not self._prev_update_available) or (not alerts_present and self.current_state == HomeLayoutState.ALERTS)):
      self._set_state(HomeLayoutState.UPDATE)
    elif alerts_present and ((not self._prev_alerts_present) or (not update_available and self.current_state == HomeLayoutState.UPDATE)):
      self._set_state(HomeLayoutState.ALERTS)

    self.update_available = update_available
    self.alert_count = alert_count
    self._prev_update_available = update_available
    self._prev_alerts_present = alerts_present

    notifications = self.params.get("Notifications")
    self._notification_image = notifications[0]["image"] if notifications and comma_allowed(COMMA_ACCOUNT) else None  # WhiskersPilot

  def _get_version_text(self) -> str:
    return self.params.get("UpdaterCurrentDescription") or FORK_VERSION  # WhiskersPilot: the name is next to the logo
