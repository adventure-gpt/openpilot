"""No swing of the wheel after the driver's own turn (setting WhiskersSoftStart).

On drive 54 the driver finished a right turn by hand and let go at 12 mph, half a meter right of the middle of a straight road. The driving model asked for a
curve of 35 m radius to the left, five times of what its own path needed. Torque takes a second to build up, so the wheel was still going left when the
model had long changed its mind: 43 degrees left, then 22 right, by itself. Of 120 starts on about straight road it is the only one like that. In the
others the model asks for about what its path needs. See docs/whiskerspilot/SOFT-START.md.

So for a few seconds after a turn that the driver steered, the model may ask for what its path needs, or for ROOM, but not for a multiple.
* Only the model's request gets smaller, never larger, and it never changes sides. What the lane guard adds comes after this, and so do openpilot's limits.
* The path counts as the model draws it, now. In a bend, or around something, the path needs the curve, and then it isn't held back.
* Any other time, and above SPEED, it does nothing.
"""
from __future__ import annotations

import math

import numpy as np

from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features

PARAM = "WhiskersSoftStart"
CAR = "HYUNDAI_SONATA"   # the swing was measured and simulated with this car's steering

TURN = 0.03              # 1/m: the driver steers a turn
RECENT = 3.0             # seconds after it that steering may begin for this to count
HOLD, FADE = 3.0, 1.0    # seconds from then on in full, and until it is gone
SPEED = 10.0             # m/s
TIMES = (1.0, 1.5, 2.0, 2.5, 3.0)  # seconds ahead on the model's path
SHARE = 1.0              # of what the path needs, or...
ROOM = 0.4               # ...this many m/s^2, whichever is more
BEND = (0.015, 0.025)    # 1/m: where the path needs this much it is a bend or a turn, and nothing is held back: from in full to not at all


def needed(model, side: float) -> float:
  """The sharpest curve to that side (1: right, -1: left) that leads from here to a place on the model's path, 1/m. inf if the path isn't known."""
  x, y, t = model.position.x, model.position.y, model.position.t
  if not len(x) or len(x) != len(y) or len(x) != len(t):
    return math.inf
  xs, ys = np.interp(TIMES, t, x), np.interp(TIMES, t, y) * side
  if not (np.isfinite(xs).all() and np.isfinite(ys).all()) or xs[0] < 1.0:
    return math.inf
  return max(float(np.max(2 * ys / (xs ** 2 + ys ** 2))), 0.0)


class SoftStart:
  def __init__(self):
    self.since_turn = math.inf   # seconds since the driver steered a turn
    self.left = 0.0              # seconds that this still counts
    self.steering = False
    self.most = math.inf         # 1/m

  def update(self, model, v_ego: float, curvature: float, steers: bool, wanted: float) -> float:
    """With every step of controlsd. curvature: what the car drives now. steers: openpilot steers, without a hand. Returns what may be asked for."""
    self.most = math.inf
    if not steers:
      self.since_turn = 0.0 if abs(curvature) > TURN else self.since_turn + DT_CTRL
    elif not self.steering and self.since_turn < RECENT and v_ego < SPEED:
      self.left = HOLD + FADE
    self.steering = steers
    self.left = max(self.left - DT_CTRL, 0.0)
    if steers:
      self.since_turn = math.inf
    if not self.left or not steers or not math.isfinite(wanted):
      return wanted
    need = needed(model, math.copysign(1.0, wanted))
    share = min(self.left / FADE, 1.0) * float(np.interp(need, BEND, (1.0, 0.0)))
    most = max(SHARE * need, ROOM / max(v_ego, 1.0) ** 2)
    if not share or abs(wanted) <= most:
      return wanted
    self.most = most
    return wanted + (math.copysign(most, wanted) - wanted) * share


class SoftStartControl:
  """This in controlsd: only for the car it was made for, and gone for the rest of the drive if it fails."""

  def __init__(self, CP, params: Params):
    self.soft: SoftStart | None = None
    try:
      if CP.carFingerprint == CAR and features.on(params, PARAM):
        self.soft = SoftStart()
    except Exception:
      cloudlog.exception("soft start after a turn has no setting, and is off for this drive")

  def update(self, sm, lat_active: bool, curvature: float, wanted: float) -> float:
    """With every step of controlsd, engaged or not. wanted: the model's curvature. Returns what to ask for instead."""
    if self.soft is None:
      return wanted
    try:
      CS, before = sm['carState'], self.soft.left
      asked = self.soft.update(sm['modelV2'], CS.vEgo, curvature, bool(lat_active and not CS.steeringPressed), wanted)
      if self.soft.left > before:
        cloudlog.event("soft start after the driver's turn", v_ego=CS.vEgo, wanted=wanted, asked=asked)
      return asked if math.isfinite(asked) else wanted
    except Exception:
      cloudlog.exception("soft start after a turn failed, and is off for this drive")
      self.soft = None
      return wanted
