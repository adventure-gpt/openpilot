"""The calm night screen (WhiskersPilot, idea 28): in the dark the camera picture fades away and the path, the car ahead, the speed, navigation and
alerts stay. The picture comes back for every alert, turn signal, turn on the route and tap on the screen.

No raylib here, so the decisions are testable on their own. onroad.py feeds it and darkens the camera by `level`.
"""
from __future__ import annotations

import functools

import numpy as np

from openpilot.common.params import Params
from openpilot.whiskers import features

PARAM = "WhiskersNightScreen"
SETTINGS_EVERY = 1.0  # seconds between two looks at the setting

# The camera's exposure as the backlight code reads it (ui_state.light_sensor): 0 is as dark as the camera can tell, 100 is bright day
DARK_LIGHT = 8.0       # darker than this is night
BRIGHT_LIGHT = 25.0    # brighter than this is not; in between nothing changes
# With the headlights on it is night in lit streets too, but not by day in the rain. Far apart: at dawn the brightness goes up and down by a third with
# every tree and overpass, and one limit for both made the picture come and go 3 to 9 times
LIGHTS_ON_DARK = 40.0
LIGHTS_ON_BRIGHT = 70.0
ENTER_AFTER = 8.0      # seconds it has to be dark: an underpass or a shadow is over before that
LEAVE_AFTER = 4.0      # and light: a lit junction or an oncoming car is over before that
TAP_HOLD = 15.0        # the picture stays this long after a tap
SIGNAL_HOLD = 4.0      # after the turn signal, so that it doesn't fade between two blinks or in the middle of a turn
ALERT_HOLD = 4.0       # after an alert
TURN_NEAR = 250.0      # meters before a turn on the route
FADE_DOWN = 2.0        # seconds to fade the picture away
FADE_UP = 0.3          # and to bring it back. An alert brings it back at once
MAX_GAP = 2.0          # seconds without a frame (another screen was shown) after which waiting starts again

CAMERA_LEFT = 0.12     # of the picture's brightness in the calm screen: headlights ahead can still be made out


class Darkness:
  """Whether it is dark, with hysteresis in both the light and the time."""

  def __init__(self):
    self.dark = False
    self._since: float | None = None  # since when the evidence has said the opposite of self.dark
    self._last: float | None = None

  @staticmethod
  def evidence(lights: str, light: float) -> bool | None:
    """True for dark, False for not, None for no opinion. Headlights that are on say it, else the camera's exposure does. "off" says nothing: this
    Sonata said it for a whole drive in the dark (2026-12-29), and the calm screen never came"""
    if lights == 'on':
      return True if light < LIGHTS_ON_DARK else False if light > LIGHTS_ON_BRIGHT else None  # dark also when the exposure is unknown (-1)
    if light < 0:
      return None
    return True if light < DARK_LIGHT else False if light > BRIGHT_LIGHT else None

  def update(self, lights: str, light: float, now: float) -> bool:
    if self._last is None or now - self._last > MAX_GAP:
      self._since = None
    self._last = now
    evidence = self.evidence(lights, light)
    if evidence is None and light < 0:
      self.dark, self._since = False, None  # nothing to go by: show the picture
    elif evidence is None or evidence == self.dark:
      self._since = None
    else:
      if self._since is None:
        self._since = now
      if now - self._since >= (ENTER_AFTER if evidence else LEAVE_AFTER):
        self.dark, self._since = evidence, None
    return self.dark


class NightScreen:
  """How far the camera picture is faded away: 0 is the usual screen, 1 the calm one."""

  def __init__(self, params: Params | None = None):
    self._params = params or Params()
    self._read_at: float | None = None
    self.enabled = False
    self.level = 0.0
    self.reset()

  def reset(self) -> None:
    """A new drive starts with the picture."""
    self.darkness = Darkness()
    self.level = 0.0
    self._hold_until = 0.0
    self._last: float | None = None

  def tap(self, now: float) -> bool:
    """A touch on the camera's picture. True if it only brought the picture back, so it shouldn't do anything else."""
    calm = self.level > 0.5
    self._hold_until = max(self._hold_until, now + TAP_HOLD)
    return calm

  def update(self, lights: str, light: float, alert: bool, signal: bool, turn_near: bool, now: float) -> float:
    if self._read_at is None or now - self._read_at >= SETTINGS_EVERY:
      self.enabled, self._read_at = features.on(self._params, PARAM), now
    step = min(max(now - self._last, 0.0), 0.5) if self._last is not None else 0.0
    self._last = now
    if not self.enabled:
      self.darkness, self.level = Darkness(), 0.0
      return self.level
    if alert:
      self._hold_until = max(self._hold_until, now + ALERT_HOLD)
    if signal:
      self._hold_until = max(self._hold_until, now + SIGNAL_HOLD)
    if turn_near:
      self._hold_until = max(self._hold_until, now + 1.0)
    calm = self.darkness.update(lights, light, now) and now >= self._hold_until
    if alert:
      self.level = 0.0  # in this very frame
    elif calm:
      self.level = min(1.0, self.level + step / FADE_DOWN)
    else:
      self.level = max(0.0, self.level - step / FADE_UP)
    return self.level


def read_inputs(sm) -> tuple[str, bool, bool]:
  """(headlights, turn signal on, turn on the route ahead) from the messages, leaving out what is stale."""
  def fresh(service: str) -> bool:
    return sm.alive[service] and sm.valid[service]
  lights = str(sm['whiskersCarState'].headlights) if fresh('whiskersCarState') else 'unknown'
  signal = fresh('carState') and bool(sm['carState'].leftBlinker or sm['carState'].rightBlinker)
  turn_near = fresh('navInstruction') and 0 < sm['navInstruction'].maneuverDistance < TURN_NEAR and sm['navInstruction'].maneuverType != 'depart'
  return lights, signal, turn_near


@functools.lru_cache(maxsize=64)
def _darkened(curve: bytes, step: int) -> np.ndarray:
  scale = 1 - (1 - CAMERA_LEFT) * step / 32
  return np.round(np.frombuffer(curve, dtype=np.uint8) * scale).astype(np.uint8)


def camera_color(curve: np.ndarray, saturation: float, level: float) -> tuple[np.ndarray, float]:
  """The camera's color curve and saturation at this level. It costs nothing to draw: the picture goes through a curve anyway."""
  step = round(32 * min(max(level, 0.0), 1.0))
  if step == 0:
    return curve, saturation
  return _darkened(curve.tobytes(), step), saturation * (1 - 0.6 * step / 32)


def calm_color(color, level: float, amount: float = 0.22):
  """A bright color of the driving screen, a little dimmer in the calm screen. Not for alerts."""
  scale = 1 - amount * level
  return type(color)(int(color.r * scale), int(color.g * scale), int(color.b * scale), color.a)
