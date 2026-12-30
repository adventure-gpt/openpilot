"""Below the speed limit: the set speed that one press of the button on the steering wheel takes, and which button. Or for a moment the new one, when it
follows the limit by itself (WhiskersPilot)."""
from __future__ import annotations

import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.car_data import centered, current, plate
from openpilot.system.ui.lib.multilang import tr
from openpilot.whiskers import limit_press, theme

TOP, HEIGHT = 158, 70  # from the top of the sign's zone: capital letters 2.6 mm high, to be read at a glance
BADGE = 23  # radius of the button's sign


def offered() -> float:
  """km/h, 0 if nothing is"""
  car = current('whiskersCarState')
  return car.setSpeedOffer if car is not None else 0.0


def by_itself() -> bool:
  car = current('whiskersCarState')
  return car is not None and car.setSpeedByLimit


class SetSpeedOffer(Overlay):
  PARAMS = (limit_press.PARAM, limit_press.AUTO_PARAM)

  def render(self, zones: Zones) -> None:
    offer, car = offered(), current('carState')
    if car is None:
      return
    if not offer:
      if by_itself():
        zone = zones.speed_limit
        box = rl.Rectangle(zone.x, zone.y + TOP, zone.width, HEIGHT)
        plate(box, theme.CYAN)
        number = round(car.vCruiseCluster * (1.0 if ui_state.is_metric else CV.KPH_TO_MPH))
        centered(tr("Set {}").format(number), box.x + 8, box.width - 16, box.y + 7, 44, theme.ON_CYAN)
      return
    zone = zones.speed_limit
    box = rl.Rectangle(zone.x, zone.y + TOP, zone.width, HEIGHT)
    plate(box, theme.CYAN)
    center = rl.Vector2(box.x + 18 + BADGE, box.y + box.height / 2)
    rl.draw_circle_v(center, BADGE, theme.ON_CYAN)
    rl.draw_rectangle_rec(rl.Rectangle(center.x - 13, center.y - 3, 26, 6), theme.CYAN)
    if offer > car.vCruiseCluster:
      rl.draw_rectangle_rec(rl.Rectangle(center.x - 3, center.y - 13, 6, 26), theme.CYAN)
    number = round(offer * (1.0 if ui_state.is_metric else CV.KPH_TO_MPH))
    left = center.x + BADGE + 8
    centered(str(number), left, box.x + box.width - 12 - left, box.y - 1, 58, theme.ON_CYAN)
