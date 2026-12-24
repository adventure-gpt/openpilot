"""A mark at the edge of the screen while a car is in the blind spot (WhiskersPilot).

Amber, and red and wider while the turn signal is on toward it. carState only has a warning on a car with the sensors. They say nothing below about
20 mph or when switched off (whiskersCarState.blindSpotsWatched), so no mark never means that the lane is empty.
"""
from __future__ import annotations

import raylib_nb as rl

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.car_data import Held, current
from openpilot.whiskers import theme

HOLD_SECONDS = 0.7  # the warning stays this long, so one that comes and goes doesn't blink


class BlindSpotMarks(Overlay):
  PARAMS = ("WhiskersBlindSpotMarks",)

  def __init__(self, view):
    super().__init__(view)
    self.sides = (Held(HOLD_SECONDS), Held(HOLD_SECONDS))

  def render(self, zones: Zones) -> None:
    car = current('carState')
    warnings = (False, False) if car is None else (car.leftBlindspot, car.rightBlindspot)
    blinkers = (False, False) if car is None else (car.leftBlinker, car.rightBlinker)
    for side, (rect, warning, blinker) in enumerate(zip(zones.blind_spots, warnings, blinkers, strict=True)):
      if self.sides[side](True if warning else None):
        self._draw(rect, side == 0, blinker)

  @staticmethod
  def _draw(rect: rl.Rectangle, left: bool, signalling: bool) -> None:
    color = theme.RED if signalling else theme.AMBER
    solid = 30 if signalling else 16
    x = rect.x if left else rect.x + rect.width - solid
    glow_x = rect.x + solid if left else rect.x
    faded = rl.Color(color.r, color.g, color.b, 0)
    strong = rl.Color(color.r, color.g, color.b, 190 if signalling else 110)
    rl.draw_rectangle_gradient_h(int(glow_x), int(rect.y), int(rect.width - solid), int(rect.height),
                                 strong if left else faded, faded if left else strong)
    # a dark edge inside, so that amber also shows against a bright sky or snow
    rl.draw_rectangle(int(x if left else x - 4), int(rect.y), solid + 4, int(rect.height), rl.Color(0, 0, 0, 120))
    rl.draw_rectangle(int(x), int(rect.y), solid, int(rect.height), color)
