"""The speed limit, from the car's own navigation or else from the map (WhiskersPilot). Shown only: nothing drives by it."""
from __future__ import annotations

import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers import large_text
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.car_data import Held, centered, current, plate
from openpilot.selfdrive.ui.whiskers.overlays.set_speed_offer import by_itself, offered
from openpilot.system.ui.lib.application import FontWeight
from openpilot.whiskers import theme

HOLD_SECONDS = 3.0  # a limit that drops out for a moment stays up
NEXT_NEAR = 350.0  # m before the next limit, when it shows
SIGN_WIDTH, SIGN_HEIGHT = 136, 150
BLACK = rl.Color(12, 12, 12, 255)
SIGN_WHITE = rl.Color(250, 250, 250, 255)
SIGN_RED = rl.Color(200, 20, 40, 255)


class SpeedLimitSign(Overlay):
  PARAMS = ("WhiskersSpeedLimitSign",)

  def __init__(self, view):
    super().__init__(view)
    self.limit = Held(HOLD_SECONDS)
    self.following = Held(HOLD_SECONDS)

  def render(self, zones: Zones) -> None:
    car, road = current('whiskersCarState'), current('whiskersMapInfo')
    dash = car.dashSpeedLimit if car is not None and car.dashSpeedLimit > 0 else None
    mapped = road.speedLimit if road is not None and road.speedLimit > 0 else None
    limit = self.limit(dash or mapped)

    ahead = None
    if road is not None and road.nextSpeedLimit > 0 and road.nextSpeedLimitDistance <= NEXT_NEAR:
      ahead = (road.nextSpeedLimit, road.nextSpeedLimitDistance)
    ahead = self.following(ahead)
    if limit is None:
      return

    zone = zones.speed_limit
    number = str(self._number(limit))
    if ui_state.is_metric:
      self._draw_round(zone, number)
    else:
      self._draw_us(zone, number)
    if ahead is not None and self._number(ahead[0]) != self._number(limit) and not (offered() or by_itself()):
      self._draw_next(zone, self._number(ahead[0]), ahead[1])

  @staticmethod
  def _number(speed: float) -> int:
    return round(speed * (CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH))

  @staticmethod
  def _draw_us(zone: rl.Rectangle, number: str) -> None:
    sign = rl.Rectangle(zone.x + (zone.width - SIGN_WIDTH) / 2, zone.y, SIGN_WIDTH, SIGN_HEIGHT)
    rl.draw_rectangle_rounded(sign, 0.2, 10, SIGN_WHITE)
    inner = rl.Rectangle(sign.x + 8, sign.y + 8, sign.width - 16, sign.height - 16)
    rl.draw_rectangle_rounded_lines_ex(inner, 0.15, 10, 5, BLACK)
    centered("SPEED", inner.x + 8, inner.width - 16, inner.y + 9, 29, BLACK)
    centered("LIMIT", inner.x + 8, inner.width - 16, inner.y + 37, 29, BLACK)
    centered(number, inner.x + 8, inner.width - 16, inner.y + 58, 68, BLACK)

  @staticmethod
  def _draw_round(zone: rl.Rectangle, number: str) -> None:
    center = rl.Vector2(zone.x + zone.width / 2, zone.y + SIGN_HEIGHT / 2)
    radius = SIGN_HEIGHT / 2
    rl.draw_circle_v(center, radius, SIGN_WHITE)
    rl.draw_ring(center, radius - 20, radius - 5, 0, 360, 72, SIGN_RED)
    size = 76 if len(number) < 3 else 60
    centered(number, center.x - 50, 100, center.y - size / 2, size, BLACK)

  @staticmethod
  def _draw_next(zone: rl.Rectangle, number: int, distance: float) -> None:
    if ui_state.is_metric:
      away = f"{max(1, round(distance / 10)) * 10} m"
    else:
      away = f"{max(1, round(distance * 3.28084 / 100)) * 100} ft"
    box = rl.Rectangle(zone.x, zone.y + SIGN_HEIGHT + 8, zone.width, zone.height - SIGN_HEIGHT - 8)
    plate(box)
    size = large_text.size(32)
    centered(f"{number} in {away}", box.x + 8, box.width - 16, box.y + (box.height - size) / 2 + 1, size, theme.TEXT, FontWeight.SEMI_BOLD)
