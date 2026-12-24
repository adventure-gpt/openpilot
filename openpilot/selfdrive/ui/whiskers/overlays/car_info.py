"""The outside temperature, and a picture of the tires while the car warns that one is low (WhiskersPilot)."""
from __future__ import annotations

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.car_data import LIGHT_RED, Held, centered, current, plate, text, text_size
from openpilot.system.ui.lib.application import FontWeight
from openpilot.whiskers import theme
from openpilot.whiskers.rain_ice import FREEZING

TEMPERATURE_HOLD = 3.0
TIRE_HOLD = 2.0
VERY_LOW_KPA = 170.0  # about 25 psi: red, not amber
KPA_PER_PSI = 6.894757
ICE = rl.Color(125, 195, 255, 255)
TIRE_OK = rl.Color(150, 160, 180, 255)


class CarInfo(Overlay):
  PARAMS = ("WhiskersOutsideTemp", "WhiskersTirePressure")

  def __init__(self, view):
    super().__init__(view)
    self.temperature = Held(TEMPERATURE_HOLD)
    self.tires = Held(TIRE_HOLD)

  def render(self, zones: Zones) -> None:
    state = current('whiskersCarState')
    temperature = self.temperature(state.outsideTemp if state is not None and state.outsideTempValid else None)
    tires = None
    if state is not None and any(state.tireLow):
      tires = (list(state.tireLow), list(state.tirePressures))
    tires = self.tires(tires)

    zone = zones.car_info
    y = zone.y
    if temperature is not None and self.on.get("WhiskersOutsideTemp"):
      self._draw_temperature(zone, y, temperature)
      y += 60
    if tires is not None and self.on.get("WhiskersTirePressure"):
      self._draw_tires(zone, y, *tires)

  @staticmethod
  def _draw_temperature(zone: rl.Rectangle, y: float, celsius: float) -> None:
    value = f"{round(celsius)}°C" if ui_state.is_metric else f"{round(celsius * 9 / 5 + 32)}°F"
    wide = text_size(value, 48).x
    box = rl.Rectangle(zone.x + zone.width - wide - 36, y, wide + 36, 54)
    plate(box)
    text(value, box.x + 18, y - 3, 48, ICE if celsius <= FREEZING else theme.TEXT)

  def _draw_tires(self, zone: rl.Rectangle, y: float, low: list[bool], pressures: list[float]) -> None:
    """The car seen from above, each wheel with its pressure, the low ones in color. pressures may be empty."""
    unit = "kPa" if ui_state.is_metric else "psi"
    box = rl.Rectangle(zone.x + 20, y, zone.width - 20, 138)
    plate(box)
    colors = []
    for wheel in range(4):
      kpa = pressures[wheel] if pressures else 0.0
      colors.append(TIRE_OK if not low[wheel] else LIGHT_RED if 0 < kpa < VERY_LOW_KPA else theme.AMBER)
    title = "Low tire" if sum(low) == 1 else "Low tires"
    centered(f"{title} ({unit})" if pressures else title, box.x + 8, box.width - 16, y + 6, 32, theme.AMBER)

    middle = box.x + box.width / 2
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(middle - 24, y + 48, 48, 80), 0.7, 10, 3, TIRE_OK)
    for wheel, color in enumerate(colors):
      left, front = wheel % 2 == 0, wheel < 2
      top = y + (50 if front else 92)
      rl.draw_rectangle_rounded(rl.Rectangle(middle - 40 if left else middle + 26, top + 2, 14, 30), 0.6, 8, color)
      kpa = pressures[wheel] if pressures else 0.0
      if kpa > 0:
        value = str(round(kpa if ui_state.is_metric else kpa / KPA_PER_PSI))
      else:
        value = "low" if low[wheel] else "--"
      weight = FontWeight.BOLD if low[wheel] else FontWeight.MEDIUM
      centered(value, box.x + 8 if left else middle + 48, box.width / 2 - 56, top, 38,
               color if low[wheel] else theme.SOFT, weight)
