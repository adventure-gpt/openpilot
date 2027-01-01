"""Angle steering is paused, or off for this drive: tight turns need the driver (WhiskersPilot). Nothing while it can be counted on."""
from __future__ import annotations

from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.car_data import centered, current, plate
from openpilot.system.ui.lib.multilang import tr
from openpilot.whiskers import theme


class AngleSteeringOff(Overlay):
  PARAMS = ("WhiskersSpasSteering",)

  def render(self, zones: Zones) -> None:
    car = current('whiskersCarState')
    state = str(car.angleSteering) if car is not None else "unknown"
    off = state.startswith("off")
    if not off and state != "waits":
      return
    box = zones.angle_steering
    plate(box)
    centered(tr("Angle steering"), box.x + 8, box.width - 16, box.y + 8, 30, theme.SOFT)
    centered(tr("off") if off else tr("paused"), box.x + 8, box.width - 16, box.y + 42, 46, theme.AMBER if off else theme.TEXT)
