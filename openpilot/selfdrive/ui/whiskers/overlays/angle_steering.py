"""Why the car isn't steered by angle right now, in a few words, or that it is off for this drive (WhiskersPilot). Nothing while it steers by angle.

Above FAST there is nothing either: nobody expects it there. A reason has to last for a moment, so that an ordinary start doesn't flash up.
"""
from __future__ import annotations

from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.whiskers.overlays import Overlay, Zones
from openpilot.selfdrive.ui.whiskers.overlays.car_data import centered, current, plate
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.whiskers import theme

OFF = {
  "offFault": tr_noop("off: fault"),
  "offDropouts": tr_noop("off: let go too often"),
  "offRefused": tr_noop("off: refused"),
  "offError": tr_noop("off: error"),
}
FAST = 45 * CV.MPH_TO_MS
HOLDS_MPH = 36    # HOLDS_BELOW in spas_steering.py
LASTS = 0.5       # s
COUNTS_FROM = 2   # s: a shorter wait is no news


def reason(why: str, again_in: int, metric: bool) -> str:
  if why == "retries":
    return tr("again in {} s").format(again_in) if again_in >= COUNTS_FROM else tr("trying again")
  if why == "speed":
    return tr("over {} km/h").format(round(HOLDS_MPH * CV.MPH_TO_KPH)) if metric else tr("over {} mph").format(HOLDS_MPH)
  return {"bend": tr("after this bend"), "hand": tr("hand on wheel")}.get(why, "")


class AngleSteeringOff(Overlay):
  PARAMS = ("WhiskersSpasSteering",)

  def __init__(self, view):
    super().__init__(view)
    self.frames = 0                    # for which there has been a reason

  def render(self, zones: Zones) -> None:
    car = current('whiskersCarState')
    if car is None:
      self.frames = 0
      return
    state, why = str(car.angleSteering), str(car.angleSteeringWhy)
    off = state in OFF
    speed = current('carState')
    if not off and (why == "none" or (why == "speed" and (speed is None or speed.vEgo > FAST))):
      self.frames = 0
      return
    self.frames += 1
    if not off and self.frames < LASTS * gui_app.target_fps:
      return
    box = zones.angle_steering
    plate(box)
    centered(tr("Angle steering"), box.x + 8, box.width - 16, box.y + 12, 30, theme.SOFT)
    words = tr(OFF[state]) if off else reason(why, car.angleSteeringAgainIn, ui_state.is_metric)
    centered(words, box.x + 8, box.width - 16, box.y + 52, 34, theme.AMBER if off else theme.TEXT)
