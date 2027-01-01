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

TOP, HEIGHT = 158, 78  # from the top of the sign's zone. The angle steering's plate begins just below
BUTTONS = {True: "RES +", False: "SET -"}  # as on the steering wheel


def offered() -> float:
  """km/h, 0 if nothing is"""
  car = current('whiskersCarState')
  return car.setSpeedOffer if car is not None else 0.0


def by_itself() -> bool:
  car = current('whiskersCarState')
  return car is not None and car.setSpeedByLimit


def words(offer: float, now: float, metric: bool) -> tuple[str, str]:
  """The button to press, and what for. km/h. Only a + or - beside the number read as a change by one: on 2027-01-01 the driver pressed SET - for 35
  with 30 set, which gave 29 and took the offer away"""
  return BUTTONS[offer > now], tr("for {}").format(round(offer * (1.0 if metric else CV.KPH_TO_MPH)))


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
        centered(tr("Set {}").format(number), box.x + 8, box.width - 16, box.y + 11, 44, theme.ON_CYAN)
      return
    zone = zones.speed_limit
    box = rl.Rectangle(zone.x, zone.y + TOP, zone.width, HEIGHT)
    plate(box, theme.CYAN)
    button, number = words(offer, car.vCruiseCluster, ui_state.is_metric)
    centered(button, box.x + 8, box.width - 16, box.y + 1, 40, theme.ON_CYAN)
    centered(number, box.x + 8, box.width - 16, box.y + 36, 40, theme.ON_CYAN)
