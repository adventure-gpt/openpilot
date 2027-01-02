"""What this fork draws over the camera's picture while driving, one module for each thing (WhiskersPilot).

Everything stays hidden until it has something to say. Overlays are drawn above openpilot's path and speed and below its alerts. Each has its place in
Zones, so that none covers another, also in the narrow picture beside the map. One that fails is left out until the next start.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.onroad.alert_renderer import get_alert
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers import large_text
from openpilot.whiskers import features

SETTINGS_EVERY = 20  # frames between two looks at the settings, a second


@dataclass(frozen=True)
class Zones:
  """Where things go in the camera's picture. The set speed is at the top left (172 x 204), the speed in the middle of the top 300 pixels."""
  picture: rl.Rectangle
  side_views: list[rl.Rectangle] = field(default_factory=list)  # where one is shown in this frame. The car ahead's label stays beside it

  @property
  def speed_limit(self) -> rl.Rectangle:
    """Below the set speed, and as wide as it is with larger text or metric. In metric without larger text that box starts further left."""
    if large_text.on():
      return rl.Rectangle(self.picture.x + 60, self.picture.y + 276, 200, 216)
    return rl.Rectangle(self.picture.x + 60, self.picture.y + 273, 172, 204)

  @property
  def angle_steering(self) -> rl.Rectangle:
    """Below the speed limit and the offered set speed, left of the side window."""
    return rl.Rectangle(self.picture.x + 46, self.picture.y + 516, 200, 104)

  @property
  def car_info(self) -> rl.Rectangle:
    """The top right corner: temperature, tires. Right-aligned, from the top down."""
    return rl.Rectangle(self.picture.x + self.picture.width - 60 - 300, self.picture.y + 45, 300, 200)

  @property
  def stop_ahead(self) -> rl.Rectangle:
    """Below the car info: the next stop or traffic light."""
    return rl.Rectangle(self.picture.x + self.picture.width - 60 - 200, self.picture.y + 273, 200, 200)

  @property
  def known_road(self) -> rl.Rectangle:
    """Below the next stop: how often this road was driven, and what comes."""
    return rl.Rectangle(self.picture.x + self.picture.width - 60 - 320, self.picture.y + 489, 320, 128)

  @property
  def blind_spots(self) -> tuple[rl.Rectangle, rl.Rectangle]:
    """The left and the right edge, between the corners' curves."""
    width, top = 50, self.picture.y + 120
    height = self.picture.height - 240
    return (rl.Rectangle(self.picture.x, top, width, height), rl.Rectangle(self.picture.x + self.picture.width - width, top, width, height))


  @property
  def stopped_timer(self) -> rl.Rectangle:
    """Below the speed, in the middle. The car stands then, so little else is there. While it moves, why it slows down is here."""
    return rl.Rectangle(self.picture.x + self.picture.width / 2 - 200, self.picture.y + 320, 400, 130)

  @property
  def side_view(self) -> rl.Rectangle:
    """A square on the left, or mirrored on the right, inside the signs' column and above a small alert: "Steer Left to Start Lane Change" is on
    the screen while the signal is."""
    size = min(480, self.picture.width * 0.3)
    return rl.Rectangle(self.picture.x + 260, self.picture.y + self.picture.height - size - 260, size, size)

  @property
  def speed_test(self) -> rl.Rectangle:
    """The question before the speed test, shown while the car stands: below both columns and above a small alert."""
    width = min(640, self.picture.width - 320)
    return rl.Rectangle(self.picture.x + (self.picture.width - width) / 2, self.picture.y + 650, width, 160)

  @property
  def signal_pause(self) -> rl.Rectangle:
    """Below the stopped timer, in the middle, above where the small and middle alerts are."""
    width = min(760, self.picture.width * 0.56)
    return rl.Rectangle(self.picture.x + (self.picture.width - width) / 2, self.picture.y + 452, width, 150)

  @property
  def steering_bar(self) -> rl.Rectangle:
    """The bottom edge, in the middle."""
    width = min(900, self.picture.width * 0.6)
    return rl.Rectangle(self.picture.x + (self.picture.width - width) / 2, self.picture.y + self.picture.height - 90, width, 70)

  @property
  def voice(self) -> rl.Rectangle:
    """Above the steering bar and below the side windows: the answer to a voice command, for a few seconds."""
    width = min(1100, self.picture.width - 160)
    return rl.Rectangle(self.picture.x + (self.picture.width - width) / 2, self.picture.y + self.picture.height - 220, width, 116)


class Overlay:
  PARAMS: tuple[str, ...] = ()  # on while any of these settings is
  UNDER_ALERTS = False  # its place is where the alerts are, which let a little of what is below them through: it waits for them to go

  def __init__(self, view):
    self.view = view  # the WhiskersRoadView: its model_renderer knows where on the screen something on the road is
    self.on: dict[str, bool] = {}

  def render(self, zones: Zones) -> None:
    raise NotImplementedError


class Overlays:
  def __init__(self, view):
    from openpilot.selfdrive.ui.whiskers.overlays.angle_steering import AngleSteeringOff
    from openpilot.selfdrive.ui.whiskers.overlays.blind_spot import BlindSpotMarks
    from openpilot.selfdrive.ui.whiskers.overlays.car_info import CarInfo
    from openpilot.selfdrive.ui.whiskers.overlays.known_road import KnownRoad
    from openpilot.selfdrive.ui.whiskers.overlays.lead_marker import LeadMarker
    from openpilot.selfdrive.ui.whiskers.overlays.set_speed_offer import SetSpeedOffer
    from openpilot.selfdrive.ui.whiskers.overlays.side_view import SideView
    from openpilot.selfdrive.ui.whiskers.overlays.signal_pause import SignalPauseBadge
    from openpilot.selfdrive.ui.whiskers.overlays.slowing import SlowingReason
    from openpilot.selfdrive.ui.whiskers.overlays.speed_limit import SpeedLimitSign
    from openpilot.selfdrive.ui.whiskers.overlays.speed_test import SpeedTestAsk
    from openpilot.selfdrive.ui.whiskers.overlays.steering_bar import SteeringBar
    from openpilot.selfdrive.ui.whiskers.overlays.stop_ahead import StopAheadSign
    from openpilot.selfdrive.ui.whiskers.overlays.stopped_timer import StoppedTimer
    from openpilot.selfdrive.ui.whiskers.overlays.voice import VoiceAnswer
    self._params = Params()
    self._frame = 0
    self.overlays: list[Overlay] = [kind(view) for kind in (VoiceAnswer,
                                                             SideView, SteeringBar, BlindSpotMarks, LeadMarker, SpeedLimitSign, SetSpeedOffer, CarInfo,
                                                             AngleSteeringOff,
                                                             StopAheadSign, KnownRoad, StoppedTimer, SlowingReason)]
    self.failed: list[str] = []
    self.signal_pause = SignalPauseBadge(view)
    self.overlays.append(self.signal_pause)
    self.speed_test = SpeedTestAsk(view)
    self.overlays.append(self.speed_test)

  def tap(self, x: float, y: float) -> bool:
    """Whether the tap was for one of them, and not for the screen behind"""
    return self.speed_test.tap(x, y)

  def render(self, picture: rl.Rectangle) -> None:
    self.speed_test.shown = None  # a tap counts only on what this frame shows
    if self._frame % SETTINGS_EVERY == 0:
      for overlay in self.overlays:
        overlay.on = {param: features.on(self._params, param) for param in overlay.PARAMS}
    self._frame += 1
    if not ui_state.started:
      return
    zones, alert = Zones(picture), get_alert(ui_state.sm) is not None
    for overlay in list(self.overlays):
      if any(overlay.on.values()) and not (alert and overlay.UNDER_ALERTS):
        try:
          overlay.render(zones)
        except Exception:
          cloudlog.exception(f"{type(overlay).__name__} failed, and is off until the next start")
          self.overlays.remove(overlay)
          self.failed.append(type(overlay).__name__)
