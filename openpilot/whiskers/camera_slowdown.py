"""A light early slowdown when the car's own camera sees the car ahead slowing down, and WhiskersPilot's camera doesn't yet (WhiskersPilot). Setting
WhiskersCameraSlowdown, off by default.

On 2026-12-29 WhiskersPilot's camera took a car 80 to 115 m ahead to be 10 mph and more too fast for 2 to 4 s, twice in 34 minutes, and the driver braked
first. The Sonata's own camera had it right. But taking the car ahead from there (WhiskersFactoryCameraLead) asks for needless braking four times as
often: that camera's speed jumps by 7 mph for moments, which looks like braking. So here radard's lead stays as it is, and the car's camera is a witness:

  - only for a car that WhiskersPilot's camera sees too, and only beyond FAR. Nearer than that WhiskersPilot's own is good enough;
  - only after AGREED seconds without a jump, and its braking counts only as far as both halves of that time show it;
  - at most GENTLE. For more, WhiskersPilot's camera has to see it as well.

Not to be confused with second_witness.py (WhiskersSecondWitness), which changes which car radard takes for the lead. With only that one and this one on,
radard gets nothing of the car's camera, so that one does nothing. With WhiskersFactoryCameraLead on as well both work: this one may still ask for its
light braking next to a lead from the same camera. With WhiskersRadarLead on this one does nothing.

What it takes is worked out by the rule for cars ahead in approach.py. Never tried in a car. Measured on recorded drives: docs/whiskerspilot/RADAR.md.
"""
from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable

import numpy as np

from opendbc.car.hyundai.values import has_camera_objects
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_T_FOLLOW
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA, match_vision_to_track
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers.approach import Approach, Settings, World

GENTLE = -1.2          # m/s^2
FAR = 50.0             # m
AGREED = 1.5           # s
JUMP = 8.0             # m between two frames: another car
SURE = 0.5             # WhiskersPilot's camera has to be this sure that there is a car, as for radard
SAME = 0.45, 2.0       # the car it was a frame ago stays it within this share of the distance, and this many m to the side
SLOWING = 0.5          # m/s^2
STALE = 0.3            # s, how old the camera's report may be next to the model's
T = np.array(ModelConstants.T_IDXS)


class Seen:
  """One of the camera's cars, in the shape of radard's tracks"""
  def __init__(self, point):
    self.identifier, self.dRel, self.yRel, self.vRel = point.trackId, point.dRel, point.yRel, point.vRel


class FarCar:
  """The rule"""

  def __init__(self, dt: float):
    self.dt = dt
    self.frames = 2 * round(AGREED / dt / 2)
    t = np.arange(self.frames // 2) * dt
    self.t = (t - t.mean()) / ((t - t.mean()) ** 2).sum()
    self.pause()

  def pause(self) -> None:
    self.rule = Approach(Settings(**{name: name == "lead" for name in Settings.PARAMS}), self.dt)
    self.prob = FirstOrderFilter(0.0, 0.2, self.dt)
    self.history: deque[tuple[float, float]] = deque(maxlen=self.frames)
    self.last: int | None = None
    self.distance = 0.0

  def _match(self, v_ego: float, lead, tracks: dict[int, Seen]) -> Seen | None:
    track = match_vision_to_track(v_ego, lead, tracks) if tracks else None
    if track is None and self.last in tracks:
      old, distance = tracks[self.last], lead.x[0] - RADAR_TO_CAMERA
      if abs(old.dRel - distance) < max(SAME[0] * distance, 5.0) and abs(old.yRel + lead.y[0]) < SAME[1]:
        return old
    return track

  def car(self, v_ego: float, model, points: Iterable) -> tuple[float, float, float] | None:
    """Distance, speed and acceleration of the car ahead, once there is enough agreement about it"""
    lead = model.leadsV3[0]
    if lead.prob > self.prob.x:
      self.prob.x = lead.prob
    else:
      self.prob.update(lead.prob)
    track = self._match(v_ego, lead, {p.trackId: Seen(p) for p in points}) if self.prob.x > SURE else None
    self.last = None if track is None else track.identifier
    if track is None or not math.isfinite(track.dRel + track.vRel) or (self.history and abs(track.dRel - self.history[-1][0]) >= JUMP):
      self.history.clear()
    if track is None or not math.isfinite(track.dRel + track.vRel):
      return None
    self.history.append((track.dRel, v_ego + track.vRel))
    if len(self.history) < self.frames or track.dRel <= FAR:
      return None
    speeds = np.array([speed for _, speed in self.history])
    slowing = min(max(float(self.t @ speeds[:len(self.t)]), float(self.t @ speeds[-len(self.t):])), 0.0)
    # a car that keeps its speed is as fast as the fastest it was in the last second
    speed = float(np.median(speeds[-6:])) if slowing < -SLOWING else float(speeds[-round(1.0 / self.dt):].max())
    return track.dRel, speed, slowing

  def update(self, v_ego: float, a_ego: float, follow: float, model, points: Iterable) -> float | None:
    """The acceleration to ask for, from 0 to GENTLE, or None"""
    car = self.car(v_ego, model, points)
    self.distance = 0.0 if car is None else car[0]
    world = World(v=v_ego, a_model=0.0, v_set=math.inf, x=v_ego * T, speeds=np.full(len(T), v_ego), yaw_rates=np.zeros(len(T)), a=a_ego, follow=follow,
                  leads=() if car is None else (car[:2],), lead_accels=() if car is None else (car[2],))
    accel = self.rule.cap(world, 0.0)
    return max(accel, GENTLE) if accel < 0.0 else None


class CameraSlowdown:
  """FarCar as one of plannerd's slowdowns, see slowdowns.py"""
  hold = False

  def __init__(self, CP, dt: float):
    self.logic = FarCar(dt)
    self.applies = has_camera_objects(CP)
    self.accel: float | None = None

  def reset(self) -> None:
    self.logic.pause()
    self.accel = None

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    model = sm['modelV2']
    age = (sm.logMonoTime['modelV2'] - sm.logMonoTime['radarTracks']) * 1e-9
    fresh = sm.seen['radarTracks'] and sm.valid['radarTracks'] and age < STALE and not any(sm['radarTracks'].errors.to_dict().values())
    if not self.applies or not fresh or not len(model.leadsV3) or not len(model.leadsV3[0].x):
      self.reset()
      return None
    self.accel = self.logic.update(v_ego, a_ego, get_T_FOLLOW(sm['selfdriveState'].personality), model, sm['radarTracks'].points)
    return self.accel

  def fill(self, wish) -> None:
    wish.active, wish.accel, wish.distance = self.accel is not None, self.accel or 0.0, self.logic.distance
    wish.why = "the car's own camera" if self.accel is not None else ""
