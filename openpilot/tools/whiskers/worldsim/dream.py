"""Pictures dreamed by comma's world model instead of moved and drawn ones.

The world model (commaai/worldmodel-4B, MIT; sunnypilot/worldmodel-4B-4step is a faster copy of it) knows from millions of minutes of driving how the next
picture looks when the car moves. It takes the last two seconds of pictures, the car's motion, and pictures of where things are heading. Here those come
from the simulator's own scene, with the added cars in it. The dream makes real-looking pictures of them, follows a car that leaves the recorded path, and
reacts to it, all of which moving a flat picture can't.

It needs an NVIDIA card (6 GB free) and torch, and is several times slower than real time. A dream isn't measured truth either: distances are only as good as
the model's idea of them, so a run's verdict still comes from the scene's own geometry.
"""
from __future__ import annotations

import copy
import time
from pathlib import Path

import numpy as np

from openpilot.tools.whiskers.worldsim import shapes
from openpilot.tools.whiskers.worldsim.space import MODEL_VIEWS, Lens, Planes, Pose, View, to_rgb, to_yuv, view

EVERY = 4        # the world model works at 5 Hz, the driving model at 20
AHEAD = 6        # steps to the first picture of where it is heading
KEPT_AHEAD = 5   # steps for which that stays the same
HALF = tuple(view(f"{v.name} half", np.diag([0.5, 0.5, 1.0]) @ v.k, v.width // 2, v.height // 2, v.camera) for v in MODEL_VIEWS)


class Dreamer:
  def __init__(self, folder: Path, steps: int | None = None):
    self.folder, self.steps = Path(folder), steps
    self.model = None

  def start(self, scene) -> Dream:
    import torch
    if self.model is None:
      from openpilot.tools.whiskers.lab.worldmodel_check import WorldModel
      if not torch.cuda.is_available():
        raise SystemExit("the world model needs an NVIDIA card")
      self.model = WorldModel(self.folder)
      if self.steps is None:
        self.steps = 4 if "4step" in self.model.path.name or "4step" in str(self.folder) else 15
    torch.manual_seed(scene.scenario.seed)  # the same dream again next time
    return Dream(self.model, scene, self.steps)


class Dream:
  """One run's pictures. Up to the moment WhiskersPilot takes over they are the scene's own."""

  def __init__(self, model, scene, steps: int):
    self.model, self.scene, self.steps = model, scene, steps
    self.past: list = []                       # latents, newest last
    self.key: tuple[Pose, list[Planes]] | None = None
    self.future, self.future_at = None, 0
    self.speed, self.took = 0.0, []
    self.ahead = copy.copy(scene)              # the same scene for looking ahead, with a reader of its own for the video
    if scene.world.kind == "recorded":
      from openpilot.tools.whiskers.worldsim.recorded import RecordedWorld
      self.ahead.world = RecordedWorld(scene.recording, scene.world.j)
      for video in self.ahead.world.video.values():
        video.keep = 60

  @staticmethod
  def _scene(scene, views: tuple[View, ...], pose: Pose, near: float, t: float) -> list[Planes]:
    out = []
    for v in views:
      picture, things = scene.world.look(v, pose, near), scene.placed(pose, t)
      out.append(shapes.draw(picture, v, things, scene.world.light)[0] if things else picture)
    return out

  @staticmethod
  def _packed(pictures: list[Planes]) -> np.ndarray:
    return np.concatenate([to_rgb(p) for p in pictures], axis=-1)[None]

  def look(self, pose: Pose, near: float, t: float) -> list[Planes]:
    """What the driving model sees: the narrow and the wide picture."""
    n = round(t / 0.05)
    if n % EVERY == 0:
      if n <= 0:
        pictures = self._scene(self.scene, HALF, pose, near, t)
        self.past = [*self.past, self.model.encode(self._packed(pictures))][-self.model.history:]
      else:
        pictures = self._next(pose, near, t, n // EVERY)
      if self.key is not None:
        self.speed = pose.seen_from(self.key[0])[0] / (0.05 * EVERY)
      self.key = pose, pictures
    if self.key is None:
      return self._scene(self.scene, MODEL_VIEWS, pose, near, t)
    moved, height = pose.seen_from(self.key[0]), self.scene.world.height
    return [Lens.of(half, height).look(planes, full, *moved, smooth=True) for half, full, planes in zip(HALF, MODEL_VIEWS, self.key[1], strict=True)]

  def last(self) -> list[np.ndarray]:
    """The latest pictures, narrow and wide, for the film."""
    return [to_rgb(p) for p in self.key[1]] if self.key is not None else []

  def _next(self, pose: Pose, near: float, t: float, step: int) -> list[Planes]:
    import torch
    began = time.perf_counter()
    assert self.key is not None
    motion = pose.seen_from(self.key[0])
    if self.future is None or step - self.future_at >= KEPT_AHEAD:
      self.future, self.future_at = self.model.encode(self._heading(pose, near, t, motion)), step
    new = self.model.step(self.future, torch.cat(self.past), motion, AHEAD + 1 - (step - self.future_at), self.steps)
    self.past = [*self.past[1:], new]
    picture = self.model.decode(new)[0]
    self.took.append(time.perf_counter() - began)
    if len(self.took) in (2, 10) or len(self.took) % 25 == 0:
      print(f"  dreamed {len(self.took)} pictures, usually {np.median(self.took):.1f} s each", flush=True)
    return [to_yuv(np.ascontiguousarray(picture[..., 3 * i:3 * i + 3])) for i in range(2)]

  def _heading(self, pose: Pose, near: float, t: float, motion: tuple[float, float, float]) -> np.ndarray:
    """The scene as it will look if the car goes on slowing or gathering speed as it does, five pictures from AHEAD steps on."""
    step = 0.05 * EVERY
    v = motion[0] / step
    slowing = float(np.clip((v - self.speed) / step, -4.0, 2.0)) if self.speed else 0.0
    ahead, track = self.ahead, self.scene.track
    ahead.cast = copy.deepcopy(self.scene.cast)
    d = track.locate(pose.x, pose.y, near)[1]
    s, now, out = near, t, []
    for k in range(1, AHEAD + 5):
      for _ in range(EVERY):
        now += 0.05
        for c in ahead.cast:
          c.step(0.05, now, c.s - s, ahead.width(c.s))
        v = max(v + slowing * 0.05, 0.0)
        s += v * 0.05
      if k >= AHEAD:
        x, y = track.at(s, d)
        there = Pose(float(x), float(y), track.heading(s))
        ahead.world.advance(there, max(v, 0.6))
        out.append(self._packed(self._scene(ahead, HALF, there, s, now)))
    return np.concatenate(out)

  def close(self) -> None:
    if self.ahead.world is not self.scene.world:
      self.ahead.world.close()
