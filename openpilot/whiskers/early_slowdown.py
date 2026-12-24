"""A slight early slowdown when radar and camera both hint at a standing car (WhiskersPilot). Setting WhiskersEarlySlowdown, off by default.

radard ignores a radar object until the camera is more than 50% sure of a car. Here, a standing radar object that has been in the path for a
second may start a mild slowdown while the camera is still between 25 and 50%, if both mean the same thing: the camera's distance fits the
radar's, and the camera also takes it for something slow.

The radar alone never brakes. On ordinary public drives it reports about 70 standing objects an hour in the car's path that are driven past.
What a false one can do is bounded: at most GENTLE, for at most PATIENCE, once per object, and after one that nobody confirmed nothing for
COOLDOWN. After that the camera has to be sure, and the usual planner takes over.

EarlySlowdown is the rule; EarlySlowdownSource connects it to plannerd (slowdowns.py). Needs a radar that reports objects, which most Sonatas of
this model don't. Never tried in a car. Why, and what has to be known first: docs/whiskerspilot/RADAR.md.
"""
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


class Track(NamedTuple):
  """One radar object, in the shape of radard's"""
  identifier: int
  dRel: float
  yRel: float
  vLead: float


class EarlySlowdownSource:
  """EarlySlowdown as one of plannerd's slowdowns, see slowdowns.py."""
  hold = False

  def __init__(self, CP, dt: float):
    self.logic = EarlySlowdown(dt)
    self.distance = 0.0
    self.why = ""

  def reset(self) -> None:
    self.logic.pause()
    self.distance, self.why = 0.0, ""

  def _fresh(self, sm) -> bool:
    age = (sm.logMonoTime['modelV2'] - sm.logMonoTime['radarTracks']) * 1e-9
    return sm.seen['radarTracks'] and sm.valid['radarTracks'] and age < STALE

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    model = sm['modelV2']
    if not self._fresh(sm) or not len(model.leadsV3) or not len(model.leadsV3[0].x):
      self.reset()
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
    active = self.logic.track is not None
    wish.active, wish.accel, wish.distance, wish.why = active, self.logic.accel, self.distance, self.why
