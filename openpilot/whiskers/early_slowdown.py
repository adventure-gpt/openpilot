"""Slowing down earlier for a car that stands or almost stands far ahead (WhiskersPilot). Setting WhiskersEarlySlowdown, off by default. Two rules:

ByDistance, with the camera alone. Far away the driving model is sure of the car, but takes a standing one for one that drives at half our speed. Its
distance to that car is better: it shrinks nearly as fast as it should. So when the distance says that waiting any longer costs hard braking, and the
model's speed doesn't yet, this one brakes, at most HARDEST. On Bryan's drives, 21 minutes behind a car above 29 mph, it speaks 5 times, each time while
our car slowed down anyway.

EarlySlowdown, a slight one when radar and camera both hint at a standing car: radard ignores a radar object until the camera is more than 50% sure
of a car. Here, a standing radar object that has been in the path for a second may start a mild slowdown while the camera is still between 25 and 50%,
if both mean the same thing: the camera's distance fits the radar's, and the camera also takes it for something slow.

The radar alone never brakes. On ordinary public drives it reports about 70 standing objects an hour in the car's path that are driven past.
What a false one can do is bounded: at most GENTLE, for at most PATIENCE, once per object, and after one that nobody confirmed nothing for
COOLDOWN. After that the camera has to be sure, and the usual planner takes over.

It needs a radar that reports objects, which most Sonatas of this model don't. EarlySlowdownSource connects both to plannerd (slowdowns.py). Never
tried in a car. Why, and what has to be known first: docs/whiskerspilot/RADAR.md.
"""
from collections import deque
from collections.abc import Iterable
from typing import NamedTuple

import numpy as np

from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA

GENTLE = -1.0         # m/s^2, a lift off and a light touch of the brake
JERK = 2.5            # m/s^3
PATIENCE = 1.5        # s to wait for the camera
COOLDOWN = 20.0       # s without a new one after one that the camera never confirmed
TRACKED = 1.0         # s an object has to be standing in the path
STANDING = 1.5        # m/s
HALF_WIDTH = 1.0      # m from the middle of the path
HINT, SURE = 0.25, 0.5  # the camera's certainty. From SURE on radard believes it without help
HINT_FRAMES = 3
MIN_SPEED = 8.0       # m/s
MIN_NEED = 1.0        # m/s^2. A stop that needs less can wait for the camera
STOP_GAP = 6.0        # m
STALE = 0.3           # s, how old the radar's report may be next to the camera's


class EarlySlowdown:
  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.standing: dict[int, float] = {}  # track: how long it has stood in the path
    self.spent: set[int] = set()          # tracks that had their chance
    self.hints = 0
    self.track: int | None = None
    self.time = self.accel = self.cooldown = 0.0
    self.ended: str | None = None         # why the last slowdown ended, in the frame in which it did

  def pause(self) -> None:
    """Nobody is watching the radar for a while: what was standing has to prove itself again. The objects that had their chance stay spent."""
    self.standing, self.hints, self.track, self.time, self.accel = {}, 0, None, 0.0, 0.0

  def _end(self, why: str) -> None:
    if why != "sure":
      self.cooldown = COOLDOWN
    self.ended, self.track, self.time, self.accel = why, None, 0.0, 0.0

  def update(self, v_ego: float, tracks: Iterable, model) -> float | None:
    """tracks: radard's. Returns the acceleration to ask for, from 0 to GENTLE, or None."""
    self.ended = None
    self.cooldown = max(self.cooldown - self.dt, 0.0)
    lead, path = model.leadsV3[0], model.position
    tracks = {t.identifier: t for t in tracks}
    self.spent &= tracks.keys()

    def in_path(t) -> bool:
      middle = -float(np.interp(t.dRel + RADAR_TO_CAMERA, path.x, path.y)) if len(path.x) else 0.0
      return abs(t.vLead) < STANDING and abs(t.yRel - middle) < HALF_WIDTH
    self.standing = {i: self.standing.get(i, 0.0) + self.dt for i, t in tracks.items() if in_path(t)}

    def agrees(t) -> bool:
      far = abs(lead.x[0] - RADAR_TO_CAMERA - t.dRel) < max(0.2 * t.dRel, 5.0)
      return far and v_ego - lead.v[0] > 0.5 * v_ego
    self.hints = self.hints + 1 if lead.prob >= HINT else 0
    if self.track is not None:
      t = tracks.get(self.track)
      if lead.prob > SURE:
        self._end("sure")
      elif t is None or self.track not in self.standing or lead.prob < HINT or not agrees(t) or v_ego < MIN_SPEED:
        self._end("no longer agreed")
      elif self.time >= PATIENCE:
        self._end("gave up")
    elif self.hints >= HINT_FRAMES and lead.prob <= SURE and v_ego >= MIN_SPEED and self.cooldown == 0.0:
      for i in sorted(self.standing, key=lambda i: tracks[i].dRel):
        t = tracks[i]
        if self.standing[i] >= TRACKED and i not in self.spent and agrees(t) and v_ego ** 2 / (2 * max(t.dRel - STOP_GAP, 0.1)) >= MIN_NEED:
          self.track = i
          self.spent.add(i)
          break
    if self.track is None:
      return None
    self.time += self.dt
    self.accel = max(self.accel - JERK * self.dt, GENTLE)
    return self.accel


FRAMES = 12           # of the model's distance, 0.6 s
FAST = 13.0           # m/s, only from here on
CLOSES = 0.5          # by the distance we close in with at least this share of our speed
SLOWER = 0.8          # and the model, too, sees the car slower than this share of it
WAITED = 2.0          # m/s^2 that the stop behind it takes by now
LET_GO = 1.0          # and it goes on until it takes less than this
OFF = 3.0             # m/s that the model takes the car for faster than its own distance says. Otherwise the plan does it
GAP = 4.0             # m to keep behind it
DELAY = 0.5           # s until the brakes answer
RESERVE = 1.1
HARDEST = -3.0        # m/s^2
BRAKE_JERK = 4.0      # m/s^3


def takes(closing: float, distance: float) -> float:
  """The braking (positive, m/s^2) that takes the closing speed away before the car ahead"""
  return max(closing, 0.0) ** 2 / (2 * max(distance - GAP - closing * DELAY, 0.5))


class ByDistance:
  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.seen: deque[float] = deque(maxlen=FRAMES + 1)  # the model's distance, while it is the same car
    steps = np.arange(FRAMES + 1) - FRAMES / 2
    self.weights = steps / (steps @ steps) / dt
    self.active = False
    self.distance = self.accel = 0.0

  def pause(self) -> None:
    self.seen.clear()
    self.active, self.accel = False, 0.0

  def update(self, v_ego: float, model) -> float | None:
    lead = model.leadsV3[0]
    self.distance = distance = lead.x[0] - RADAR_TO_CAMERA
    if lead.prob < HINT or (self.seen and abs(distance - self.seen[-1]) > max(5.0, 0.25 * self.seen[-1])):
      self.seen.clear()
    self.seen.append(distance)
    need = 0.0
    if len(self.seen) > FRAMES and lead.prob > SURE:
      closing = min(-float(self.weights @ np.array(self.seen)), v_ego)
      speed = v_ego + lead.v[0] - (model.velocity.x[0] if len(model.velocity.x) else v_ego)  # what the model says
      need = takes(closing, distance)
      if not self.active:
        self.active = v_ego > FAST and closing > CLOSES * v_ego and speed < SLOWER * v_ego and need > WAITED and closing - (v_ego - speed) > OFF
    self.active = self.active and need > LET_GO
    if not self.active:
      self.accel = 0.0
      return None
    self.accel = max(self.accel - BRAKE_JERK * self.dt, -need * RESERVE, HARDEST)
    return self.accel


class Track(NamedTuple):
  """One radar object, in the shape of radard's"""
  identifier: int
  dRel: float
  yRel: float
  vLead: float


class EarlySlowdownSource:
  """Both as one of plannerd's slowdowns, see slowdowns.py."""
  hold = False

  def __init__(self, CP, dt: float):
    self.logic = EarlySlowdown(dt)
    self.by_distance = ByDistance(dt)
    self.distance = 0.0
    self.why = ""

  def reset(self) -> None:
    self.by_distance.pause()
    self._reset_radar()

  def _reset_radar(self) -> None:
    self.logic.pause()
    self.distance, self.why = 0.0, ""

  def _fresh(self, sm) -> bool:
    age = (sm.logMonoTime['modelV2'] - sm.logMonoTime['radarTracks']) * 1e-9
    return sm.seen['radarTracks'] and sm.valid['radarTracks'] and age < STALE

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    model = sm['modelV2']
    if not len(model.leadsV3) or not len(model.leadsV3[0].x):
      self.reset()
      return None
    by_distance, with_radar = self.by_distance.update(v_ego, model), self._with_radar(sm, model, v_ego)
    if by_distance is not None:
      self.distance, self.why = self.by_distance.distance, "distance"
    return min((accel for accel in (by_distance, with_radar) if accel is not None), default=None)

  def _with_radar(self, sm, model, v_ego: float) -> float | None:
    if not self._fresh(sm):
      self._reset_radar()
      return None
    tracks = [Track(p.trackId, p.dRel, p.yRel, p.vRel + v_ego) for p in sm['radarTracks'].points]
    accel = self.logic.update(v_ego, tracks, model)
    self.distance = next((t.dRel for t in tracks if t.identifier == self.logic.track), 0.0)
    if self.logic.ended:
      self.why = self.logic.ended
    elif accel is not None:
      self.why = "radar and camera"
    return accel

  def fill(self, wish) -> None:
    wish.active = self.logic.track is not None or self.by_distance.active
    wish.accel, wish.distance, wish.why = min(self.logic.accel, self.by_distance.accel), self.distance, self.why
