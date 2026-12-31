"""The camera that looks for stop signs and traffic lights, in versions that have one (whiskerspilot-visionstops: signsd.py and road_signs.py).

The driving model takes no notice of a drawn sign or light. This network does, so with it a stop that only the camera knows can be tried. Everything that
decides is that version's own code, and gets the road camera's picture in its real size, from where the simulated car is. As on the device it looks
four times a second and knows the answer three pictures later; how long the device needs for it isn't simulated.
"""
from __future__ import annotations

import functools
import importlib.util
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from openpilot.common.params import Params
from openpilot.tools.whiskers.worldsim.shapes import Placed
from openpilot.tools.whiskers.worldsim.space import model_input, view

FOCAL = 2648.0
EYE = view("signs", np.array([[FOCAL, 0, 960], [0, FOCAL, 604], [0, 0, 1]]), 1920, 704, "narrow")      # what the network gets
WHOLE = view("signs, whole", np.array([[FOCAL, 0, 964], [0, FOCAL, 604], [0, 0, 1]]), 1928, 1208, "narrow")  # and the search for a painted line
TO_CAMERA = np.array([[1, 0, 4], [0, 1, 0], [0, 0, 1]], np.float32)  # from the one to the other
EVERY, LATER = 5, 3          # pictures: how often it looks, and until the network is done
SEND = 0.24                  # s, at least this often
NEAR = 30.0                  # m between where a sign is and where it is told to be, for a sign that counts as seen


def there_is_one() -> bool:
  """Whether this version has such a camera, and its setting is on."""
  if importlib.util.find_spec("openpilot.whiskers.signsd") is None:
    return False
  from openpilot.whiskers import features
  return features.on(Params(), "WhiskersSignCamera")


PERFECT = "perfect"
SIZES = {"stop-sign": (0.381, 2.1, 2.862), "light": (0.19, 5.1, 6.17)}  # m: half the width, the lower and the upper end, as shapes.py draws them


@dataclass(frozen=True)
class Drawn:
  """A drawn sign or light, for a camera that recognizes everything: its box in EYE, and what a light shows"""
  kind: str
  box: tuple[float, float, float, float]
  shows: str = ""


def where(kind: str, shows: str, thing: Placed) -> Drawn | None:
  """Its box in the picture, or nothing where it isn't in it."""
  half, low, high = SIZES[kind]
  c, s = math.cos(thing.yaw), math.sin(thing.yaw)
  points = np.array([(thing.forward - s * y, thing.right + c * y, thing.down - z) for y in (-half, half) for z in (low, high)])
  if points[:, 0].min() < 1.0:
    return None
  flat = EYE.project(points)
  (left, top), (right, bottom) = flat.min(axis=0), flat.max(axis=0)
  if right < 0 or bottom < 0 or left > EYE.width or top > EYE.height:
    return None
  return Drawn(kind, (max(float(left), 0.0), max(float(top), 0.0), min(float(right), EYE.width), min(float(bottom), EYE.height)), shows)


def perfect(camera) -> list:
  """What a network without any mistake would find in a picture with drawn signs."""
  from openpilot.whiskers.road_signs import LAMPS, Seen
  return [Seen("stopSign", 0.95, d.box) if d.kind == "stop-sign" else Seen("signal", 0.95, d.box, tuple(float(name == d.shows) for name in LAMPS))
          for d in camera.signs() if d.box[3] - d.box[1] > 6.0]


@functools.cache
def network(file: Path | None = None, threads: int = 1) -> Callable[[Any], list]:
  """file: another one than the version's own, for a recorded drive that its own was trained with."""
  from openpilot.selfdrive.modeld.helpers import MODELS_DIR
  from openpilot.tools.whiskers.lab.signs.watch import runner
  from openpilot.whiskers.road_signs import read
  net = runner(file or Path(MODELS_DIR) / "road_signs_1.onnx", threads)
  return lambda camera: read(net(model_input(camera(EYE))[None].astype(np.float32)))


class SignCamera:
  def __init__(self, of: Path | str | None = None):
    """of: the file of another network than the version's own, or PERFECT"""
    from openpilot.whiskers import signsd
    self.code, self.find = signsd, perfect if of == PERFECT else network(Path(of) if of else None)
    self.signs = signsd.RoadSigns()
    self.coming: tuple[int, float, list] | None = None  # picture, its time and what is found in it
    self.seen: list = []
    self.frame, self.sent = 0, -math.inf
    self.letter = None
    self.stops: list = []

  def deliver(self, mail) -> None:
    """What it said last comes with the next picture."""
    if self.letter is not None:
      mail.put(self.letter, bool(self.letter.valid))
      self.letter = None

  def update(self, mail, camera) -> None:
    """Once for each picture, after the driving model. camera: runner.py's Eyes, from where the car was when the picture was taken"""
    now, looked = mail.now * 1e-9, False
    self.signs.drive(mail, now)
    if self.coming is not None and mail.frame >= self.coming[0] + LATER:
      self.frame, when, self.seen = self.coming
      self.coming, looked = None, True
      self.signs.look(mail, self.seen, when)
    if self.coming is None and mail.frame % EVERY == 0:
      self.coming = mail.frame, now, self.find(camera)
      if self.signs.wants_line(mail):
        half = WHOLE.height // 2
        self.signs.look_for_line(mail, camera(WHOLE)[0][half:], half, TO_CAMERA, now)
    if looked or now - self.sent > SEND:
      self.sent = now
      self.stops = self.signs.decide(mail, now)
      self.letter = self.code.message(self.signs, self.stops, self.seen, self.frame, True, [0.01], "")

  def sees(self, kind: str, distance: float) -> bool:
    """Whether the camera has the stop sign or light whose line is this far from the camera now."""
    word = "stopSign" if kind == "stop-sign" else "signal"
    return any(s.camera and s.kind == word and abs(s.place - self.signs.odometer - distance) < NEAR for s in self.stops)

  def nearest(self) -> tuple[float, str]:
    """(m to the line, what to do there) of the next stop that it tells"""
    ahead = [s for s in self.stops if s.place > self.signs.odometer - 4.0]
    if not ahead:
      return math.inf, ""
    stop = min(ahead, key=lambda s: s.place)
    lamp = f"{stop.lamp} " if stop.kind == "signal" else ""
    why = f" ({stop.why})" if stop.why and stop.action == "nothing" else ""
    o, k = self.signs.odometer, self.signs.stops
    tracks = " ".join(f"T{t.id}:{t.lamp[0]} at{t.place - o:.0f} real{t.real:.2f} pr{t.proven:.2f} ev{t.evidence:.0f} n{len(t.looks)} up{t.up:.1f} " +
                      f"be{t.beside:.1f} sc{t.score:.2f} f{t.faces:.2f} tl{int(t.tail_light)} " +
                      "box" + "/".join(f"{x:.0f}" for x in t.last.seen.box) for t in k.tracks if t.kind == "signal")
    lines = " ".join(f"L{n.place - o:.0f}" for n in k.lines)
    return stop.place - o, f"{stop.kind} {lamp}{stop.action}{why} | {lines} | {tracks}"
