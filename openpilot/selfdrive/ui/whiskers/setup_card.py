"""Setup and calibration on the 3X (WhiskersPilot): the home screen's first card until it is done, and always in Settings, Whiskers."""
from __future__ import annotations

from itertools import pairwise

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.nav_text import display_text
from openpilot.system.ui.lib.application import FONT_SCALE, FontWeight, TextAlignment, gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button
from openpilot.system.ui.widgets.label import gui_label
from openpilot.whiskers import theme
from openpilot.whiskers.setup_status import LATER_PARAM, SetupStatus, State, Step, setup_status

PADDING = 60
LATER_BUTTON = (380, 110)
STEPS_WIDTH = 620  # up to the picture, and the cat's whiskers reach far
INDENT = 84

TITLES = {
  "car": tr_noop("Car"),
  "calibration": tr_noop("Camera Calibration"),
  "route_model": tr_noop("Route Model"),
  "map": tr_noop("Map"),
}

DETAILS = {
  "recognized": tr_noop("{car}, connected."),
  "recognized_unplugged": tr_noop("{car}. Not plugged in right now."),
  "no_panda": tr_noop("The car interface doesn't answer. Restart the device."),
  "no_harness": tr_noop("No harness seen. Plug the device into the car."),
  "not_recognized": tr_noop("Harness connected, but the car was not recognized."),
  "harness_only": tr_noop("Harness connected. Start the car to identify it."),
  "calibrated": tr_noop("Done."),
  "not_started": tr_noop("Not started. It runs by itself while you drive above {speed}."),
  "calibrating": tr_noop("{percent}% done. Drive above {speed}."),
  "recalibrating": tr_noop("The device was moved. {percent}% done, drive above {speed}."),
  "bad_mount": tr_noop("Not straight. Remount it, then reset the calibration."),
  "stock_only": tr_noop("Not used. Driving Model is set to Stock."),
  "not_built": tr_noop("Not on this device. Driving uses the stock model."),
  "crashed": tr_noop("Crashed on this device. Driving uses the stock model."),
  "failed": tr_noop("Didn't start on the last drive: {error}"),
  "not_tried": tr_noop("Installed, for the next drive."),
  "works": tr_noop("Loaded on the last drive."),
  "navigation_off": tr_noop("Not needed: Navigation is off."),
  "no_map": tr_noop("None yet. Copy one from your computer to follow routes."),
  "offline_map": tr_noop("Offline map: {name}"),
  "map_server": tr_noop("From your map server."),
  "mapbox_map": tr_noop("From Mapbox, while there is a connection."),
}

COLORS = {State.DONE: theme.CYAN, State.READY: theme.CYAN, State.OFF: theme.MUTED, State.ACTIVE: theme.AMBER, State.TODO: theme.MUTED,
          State.PROBLEM: theme.AMBER}


def step_detail(step: Step) -> str:
  data = {key: display_text(value) if isinstance(value, str) else value for key, value in step.data.items()}
  return tr(DETAILS[step.reason]).format(speed="25 km/h" if ui_state.is_metric else "15 mph", **data)


def current_status(params: Params) -> SetupStatus:
  sm = ui_state.sm
  return setup_status(params, sm['pandaStates'] if sm.alive['pandaStates'] else None)


def draw_mark(x: float, y: float, radius: float, state: State) -> None:
  """Told apart by shape as well as color: a check, a dash, an exclamation mark, or an open ring."""
  color, center = COLORS[state], rl.Vector2(x, y)
  if state in (State.DONE, State.READY):
    rl.draw_circle_v(center, radius, color)
    points = [rl.Vector2(x + radius * dx, y + radius * dy) for dx, dy in ((-0.45, 0.02), (-0.12, 0.36), (0.48, -0.34))]
    for a, b in pairwise(points):
      rl.draw_line_ex(a, b, radius * 0.24, theme.ON_CYAN)
      rl.draw_circle_v(b, radius * 0.12, theme.ON_CYAN)
    rl.draw_circle_v(points[0], radius * 0.12, theme.ON_CYAN)
    return
  rl.draw_ring(center, radius * 0.82, radius, 0, 360, 36, color)
  if state == State.OFF:
    rl.draw_line_ex(rl.Vector2(x - radius * 0.4, y), rl.Vector2(x + radius * 0.4, y), radius * 0.2, color)
  elif state == State.PROBLEM:
    rl.draw_line_ex(rl.Vector2(x, y - radius * 0.5), rl.Vector2(x, y + radius * 0.12), radius * 0.22, color)
    rl.draw_circle_v(rl.Vector2(x, y + radius * 0.44), radius * 0.13, color)
  elif state == State.ACTIVE:
    rl.draw_circle_v(center, radius * 0.4, color)


def detail_lines(step: Step, width: float) -> list[str]:
  return wrap_text(gui_app.font(FontWeight.NORMAL), step_detail(step), 35, int(width - INDENT))


def draw_steps(steps: tuple[Step, ...], x: float, y: float, width: float, height: float) -> None:
  """The checklist, spread over the height."""
  radius = 26
  row = height / len(steps)
  for i, step in enumerate(steps):
    top = y + i * row
    draw_mark(x + radius, top + 32, radius, step.state)
    gui_label(rl.Rectangle(x + INDENT, top, width - INDENT, 62), tr(TITLES[step.key]), 46, theme.TEXT, FontWeight.SEMI_BOLD)
    font = gui_app.font(FontWeight.NORMAL)
    for j, line in enumerate(detail_lines(step, width)[:2]):
      rl.draw_text_ex(font, line, rl.Vector2(x + INDENT, top + 58 + j * 35 * FONT_SCALE), 35, 0, theme.SOFT)


class SetupCard(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._art = gui_app.texture(theme.SETUP_ART)
    self._later = self._child(Button(lambda: tr("Finish Later"), self._on_later, font_size=44))
    self.status = current_status(self._params)

  def refresh(self) -> None:
    self.status = current_status(self._params)

  def _on_later(self) -> None:
    self._params.put_bool(LATER_PARAM, True, block=True)
    self.refresh()

  def _render(self, rect: rl.Rectangle):
    theme.card(rect)
    rl.draw_texture_v(self._art, rl.Vector2(rect.x + rect.width - self._art.width, rect.y + rect.height - self._art.height), rl.WHITE)
    x, width = rect.x + PADDING, rect.width - 2 * PADDING
    done = sum(step.resolved for step in self.status.steps)
    gui_label(rl.Rectangle(x, rect.y + 48, width - 260, 100), tr("Almost there") if self.status.can_drive else tr("Let's get set up"), 84, theme.TEXT,
              FontWeight.BOLD)
    gui_label(rl.Rectangle(x + width - 260, rect.y + 48, 260, 100), tr("{} of {}").format(done, len(self.status.steps)), 46, theme.SOFT,
              alignment=TextAlignment.RIGHT)
    theme.brand_line(x, rect.y + 164, 170, 6)
    top = 204
    draw_steps(self.status.steps, x, rect.y + top, min(width, STEPS_WIDTH), rect.height - top - 20)
    if self.status.can_drive:
      w, h = LATER_BUTTON
      self._later.render(rl.Rectangle(rect.x + rect.width - PADDING - w, rect.y + top, w, h))
