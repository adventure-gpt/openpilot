""""Speed test today?" while the car stands, before "Test Angle Steering Above 25 mph" does anything (WhiskersPilot).

The setting stays on from one drive to the next, and somebody else may drive the car. So a trial waits for one tap here. Not tapping is a no. The yes
counts until the car is switched off (the params are cleared then), and a second tap takes it back. card says whether there is a trial to do at all.
"""
from __future__ import annotations

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.car_data import centered, current, plate
from openpilot.system.ui.lib.multilang import tr
from openpilot.whiskers import theme
from openpilot.whiskers.spas_steering import SPEED_ASKS, SPEED_ONE, SPEED_TODAY


class SpeedTestAsk(Overlay):
  PARAMS = (SPEED_ONE,)
  UNDER_ALERTS = True

  def __init__(self, view, params: Params | None = None):
    super().__init__(view)
    self.params = params or Params()
    self.shown: rl.Rectangle | None = None  # where it is in this frame
    self.yes = False

  def render(self, zones: Zones) -> None:
    car = current('carState')
    if car is None or not car.standstill or not self.params.get_bool(SPEED_ASKS):
      return
    self.yes = self.params.get_bool(SPEED_TODAY)
    box = self.shown = zones.speed_test
    plate(box, theme.CYAN)
    title = tr("Speed test is on") if self.yes else tr("Speed test today?")
    below = tr("Tap to switch it off") if self.yes else tr("Tap for yes. The warning light can flash.")
    centered(title, box.x + 16, box.width - 32, box.y + 24, 60, theme.ON_CYAN)
    centered(below, box.x + 16, box.width - 32, box.y + 100, 34, theme.ON_CYAN)

  def tap(self, x: float, y: float) -> bool:
    box = self.shown
    if box is None or not (box.x <= x <= box.x + box.width and box.y <= y <= box.y + box.height):
      return False
    self.yes = not self.yes
    self.params.put_bool(SPEED_TODAY, self.yes, block=True)
    return True
