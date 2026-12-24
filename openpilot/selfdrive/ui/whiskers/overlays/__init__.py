"""What this fork draws over the camera's picture while driving, one module for each thing (WhiskersPilot).

Everything stays hidden until it has something to say. Overlays are drawn above openpilot's path and speed and below its alerts. Each has its place in
Zones, so that none covers another, also in the narrow picture beside the map. One that fails is left out until the next start.
"""
from __future__ import annotations

from dataclasses import dataclass

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.whiskers import features

SETTINGS_EVERY = 20  # frames between two looks at the settings, a second


@dataclass(frozen=True)
class Zones:
  """Where things go in the camera's picture. The set speed is at the top left (172 x 204), the speed in the middle of the top 300 pixels."""
  picture: rl.Rectangle

  @property
  def speed_limit(self) -> rl.Rectangle:
    """Below the set speed, and as wide."""
    return rl.Rectangle(self.picture.x + 60, self.picture.y + 273, 172, 204)

  @property
  def car_info(self) -> rl.Rectangle:
    """The top right corner: temperature, tires. Right-aligned, from the top down."""
    return rl.Rectangle(self.picture.x + self.picture.width - 60 - 300, self.picture.y + 45, 300, 200)

  @property
  def stop_ahead(self) -> rl.Rectangle:
    """Below the car info: the next stop or traffic light."""
    return rl.Rectangle(self.picture.x + self.picture.width - 60 - 200, self.picture.y + 273, 200, 200)

  @property
  def blind_spots(self) -> tuple[rl.Rectangle, rl.Rectangle]:
    """The left and the right edge, between the corners' curves."""
    width, top = 50, self.picture.y + 120
    height = self.picture.height - 240
    return (rl.Rectangle(self.picture.x, top, width, height), rl.Rectangle(self.picture.x + self.picture.width - width, top, width, height))


class Overlay:
  PARAMS: tuple[str, ...] = ()  # on while any of these settings is

  def __init__(self, view):
    self.view = view  # the WhiskersRoadView: its model_renderer knows where on the screen something on the road is
    self.on: dict[str, bool] = {}

  def render(self, zones: Zones) -> None:
    raise NotImplementedError


class Overlays:
  def __init__(self, view):
    from openpilot.selfdrive.ui.whiskers.overlays.blind_spot import BlindSpotMarks
    from openpilot.selfdrive.ui.whiskers.overlays.car_info import CarInfo
    from openpilot.selfdrive.ui.whiskers.overlays.lead_marker import LeadMarker
    from openpilot.selfdrive.ui.whiskers.overlays.speed_limit import SpeedLimitSign
    from openpilot.selfdrive.ui.whiskers.overlays.stop_ahead import StopAheadSign
    self._params = Params()
    self._frame = 0
    self.overlays: list[Overlay] = [kind(view) for kind in (BlindSpotMarks, LeadMarker, SpeedLimitSign, CarInfo, StopAheadSign)]

  def render(self, picture: rl.Rectangle) -> None:
    if self._frame % SETTINGS_EVERY == 0:
      for overlay in self.overlays:
        overlay.on = {param: features.on(self._params, param) for param in overlay.PARAMS}
    self._frame += 1
    if not ui_state.started:
      return
    zones = Zones(picture)
    for overlay in list(self.overlays):
      if any(overlay.on.values()):
        try:
          overlay.render(zones)
        except Exception:
          cloudlog.exception(f"{type(overlay).__name__} failed, and is off until the next start")
          self.overlays.remove(overlay)
