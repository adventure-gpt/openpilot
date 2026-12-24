"""The path turns amber while slowing down and striped red for a stop (WhiskersPilot).

The colors and stripes are ported from comma's branch clarify-path-stop-colors (commit 61cbb321a, MIT, Copyright (c) comma.ai). Added here: the
setting, the longitudinal plan beside the model (braking for a car the radar follows shows too), and stripes placed by where each point of the
path really is on the screen. Amber is solid and red is striped, so that the two differ without the colors as well.
"""
from __future__ import annotations

import colorsys

import numpy as np
import raylib_nb as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.system.ui.lib.polygon import Gradient
from openpilot.whiskers import features

PARAM = "WhiskersStopColors"
SETTING_EVERY = 20  # model messages, a second

AMBER_HUE = 30
HARD_BRAKE = (-3.0, -2.0)  # m/s^2: fully red at the first, not at all at the second
STRIPE_LENGTH = 4.0  # m
STEPS = 200  # of the gradient while it has stripes


def stopping_amount(speeds) -> float:
  """0 to 1: how much these speeds, from now on, are a stop. The plan stops when it gets under 0.5 m/s, fading out by 2 m/s, and not while
  already standing or creeping."""
  speeds = np.asarray(speeds, dtype=np.float32)
  if len(speeds) < 2 or not np.all(np.isfinite(speeds)):
    return 0.0
  v_min = speeds[1:].min()
  slowing = np.interp(speeds[0] - v_min, [0.5, 2.0], [0.0, 1.0])
  return float(np.interp(v_min, [0.5, 2.0], [1.0, 0.0]) * slowing)


def path_colors(lin: np.ndarray, accel: np.ndarray, dist: np.ndarray, stopping: float, odometer: float):
  """The stops, 0 (bottom of the screen) to 1, with their hue, saturation, lightness and alpha. lin is how high on the screen each point of the
  path is, ascending, and may go below the screen."""
  red = np.maximum(stopping, np.interp(accel, HARD_BRAKE, [1.0, 0.0]))
  hue = np.clip(60 + accel * 35, AMBER_HUE, 120) * (1 - red)
  saturation = np.maximum(np.minimum(np.abs(accel * 1.5), 1), red)
  lightness = np.interp(saturation, [0.0, 1.0], [0.95, 0.62]) * (1 - 0.15 * red)
  alpha = np.minimum(np.interp(lin, [0.75 / 2.0, 0.75], [0.4, 0.0]) * (1 + 0.8 * red), 1.0)

  # while stopping, bands fixed to the road flow toward the car
  stripes = float(red.max())
  if stripes > 0.05:
    t = np.linspace(np.clip(lin[0], 0.0, 1.0), np.clip(lin[-1], 0.0, 1.0), STEPS)
    hue, saturation, lightness, alpha = (np.interp(t, lin, x) for x in (hue, saturation, lightness, alpha))
    gap = (np.interp(t, lin, dist) + odometer) % STRIPE_LENGTH > STRIPE_LENGTH / 2
    alpha = np.where(gap, alpha * (1 - 0.65 * stripes), alpha)
    lin = t
  return np.clip(lin, 0.0, 1.0), hue, saturation, lightness, alpha


class StopColors:
  """For ModelRenderer: update() for each model message, then gradient(). With the setting off, gradient() is None and the path is upstream's."""

  def __init__(self, params: Params | None = None):
    self._params = params or Params()
    self.on = False
    self.failed = False
    self._messages = 0
    self._stopping = FirstOrderFilter(0.0, 0.25, DT_MDL)
    self._odometer = 0.0
    self._plan_accel: np.ndarray | None = None

  def update(self, sm) -> None:
    if self.failed:
      return
    try:
      if self._messages % SETTING_EVERY == 0:
        self.on = features.on(self._params, PARAM)
      self._messages += 1
      if not self.on:
        self._stopping.x = 0.0
        return
      self._follow(sm)
    except Exception:
      self._fail()

  def _follow(self, sm) -> None:
    velocity = np.array(sm['modelV2'].velocity.x, dtype=np.float32)
    stopping = stopping_amount(velocity)

    # what the car is really going to do, which can be more than the model says
    self._plan_accel = None
    if sm.alive['longitudinalPlan'] and sm.valid['longitudinalPlan']:
      plan = sm['longitudinalPlan']
      stopping = max(stopping, stopping_amount(plan.speeds))
      if len(plan.accels) > 1:
        accels = np.array(plan.accels, dtype=np.float32)
        times = np.array(ModelConstants.T_IDXS[:len(accels)], dtype=np.float32)
        model_times = np.array(ModelConstants.T_IDXS, dtype=np.float32)
        self._plan_accel = np.where(model_times <= times[-1], np.interp(model_times, times, accels), np.inf)

    self._stopping.update(stopping)
    if len(velocity) and np.isfinite(velocity[0]):
      self._odometer = (self._odometer + max(float(velocity[0]), 0.0) * DT_MDL) % STRIPE_LENGTH

  def gradient(self, path: np.ndarray, accel: np.ndarray, transform: np.ndarray, z_offset: float, y_offset: float,
               rect: rl.Rectangle) -> Gradient | None:
    """path: the model's points in the car's frame. y_offset: how far the renderer moves what it draws, in pixels."""
    if not self.on or self.failed:
      return None
    try:
      n = min(len(path), len(accel))
      if n < 2:
        return None
      points = path[:n] + np.array([0.0, 0.0, z_offset])
      screen = transform @ points.T
      seen = (path[:n, 0] >= 0) & (np.abs(screen[2]) >= 1e-6)
      y = np.where(seen, screen[1] / np.where(seen, screen[2], 1.0), np.nan) + y_offset
      lin = 1 - (y - rect.y) / rect.height
      order = np.flatnonzero(np.isfinite(lin))
      order = order[np.argsort(lin[order], kind='stable')]
      lin = lin[order]
      if len(lin) < 2 or min(lin[-1], 1.0) - max(lin[0], 0.0) < 1e-3:
        return None
      accel = accel[:n]
      if self._plan_accel is not None:
        accel = np.minimum(accel, self._plan_accel[:n])
      stops, hue, saturation, lightness, alpha = path_colors(lin, accel[order], path[order, 0], self._stopping.x, self._odometer)
      colors = []
      for h, s, lum, a in zip(hue, saturation, lightness, alpha, strict=True):
        r, g, b = colorsys.hls_to_rgb(h / 360.0, lum, s)
        colors.append(rl.Color(int(r * 255), int(g * 255), int(b * 255), int(a * 255)))
      return Gradient(start=(0.0, 1.0), end=(0.0, 0.0), colors=colors, stops=stops.tolist())
    except Exception:
      self._fail()
      return None

  def _fail(self) -> None:
    cloudlog.exception("the path's stop colors failed, and are off until the next start")
    self.failed = True
