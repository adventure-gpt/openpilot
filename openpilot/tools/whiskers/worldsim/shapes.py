"""Things to put into a picture: cars, people, signs, lights, cones, drawn as shaded shapes with the camera's own perspective.

Everything here is made up. A drawn car is good enough if the driving model sees a car at the right distance, which every run measures (judge.py, "seen").
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from functools import lru_cache

import numpy as np

from openpilot.tools.whiskers.worldsim.space import YUV, YUV_ZERO, Planes, View

try:
  import cv2
except ImportError:  # only pictures need it
  cv2 = None

SUN = np.array([-0.35, -0.45, 0.82]) / np.linalg.norm([-0.35, -0.45, 0.82])  # (along, right, up): behind and to the left
NEAR = 0.35  # m in front of the camera


@dataclass(frozen=True)
class Face:
  """A flat polygon in an object's own frame: (along, right, up), along pointing where it is heading."""
  points: np.ndarray
  color: tuple[float, float, float]
  glow: bool = False                # a lamp: as bright in the dark
  alpha: float = 1.0
  layer: int = 1                    # 0: painted on the ground, drawn first
  texture: np.ndarray | None = None  # RGBA; the points are its corners: top left, top right, bottom right, bottom left
  reflects: bool = False            # throws headlights back to where they come from: signs, plates, painted lines
  night: tuple[float, float, float] | None = None  # a lamp that shines at night, in this color
  only_night: bool = False          # not there by day

  @property
  def normal(self) -> np.ndarray:
    n = np.cross(self.points[1] - self.points[0], self.points[2] - self.points[1])
    return n / max(float(np.linalg.norm(n)), 1e-9)


@dataclass(frozen=True)
class Body:
  """What an object looks like, and the room it takes: a box from its rear end."""
  faces: tuple[Face, ...]
  length: float
  width: float
  height: float
  solid: bool = True


@dataclass
class Light:
  """How bright the scene is, so that what is added fits in."""
  gain: float = 1.0
  haze: tuple[float, float, float] = (200.0, 208.0, 218.0)
  haze_length: float = 900.0
  headlights: bool = False  # the night, but for what our low beams reach


def low_beams(forward, right, up):
  """How bright our own low beams make a thing in the picture, of 1: farther away, to the side and above the beams' edge it gets dark.

  Not measured: what is lit falls with the square of the distance, a camera's picture shows its 2.2th root and stretches the dark a little. The edge is
  that of US low beams, 0.65 m high and falling 1 cm per meter; some light goes over it, or nobody would see a sign."""
  forward = np.maximum(forward, 1.0)
  reach = 1.0 / (1.0 + (forward / 24.0) ** 2) ** 0.45
  aside = np.exp(-(np.arctan2(np.abs(right), forward) / 0.62) ** 2)
  over = np.clip((up - (0.65 - 0.01 * forward)) / (0.3 + 0.01 * forward), 0.0, 1.0)
  return np.minimum(reach * (0.25 + 0.75 * aside) * (1.0 - 0.6 * over), 1.0)


REFLECTED = 2.4  # times as bright in the picture as the same thing in plain paint


@dataclass
class Placed:
  """A body somewhere: the middle of its rear end, in the camera's (forward, right, down) frame, turned clockwise by yaw."""
  body: Body
  forward: float
  right: float
  down: float
  yaw: float = 0.0
  slope: float = 0.0  # how much the ground falls per meter ahead of the camera


def quad(a, b, c, d, color, **more) -> Face:
  return Face(np.array([a, b, c, d], dtype=np.float64), color, **more)


def box(x0, x1, half, low, high, color, roof=None) -> list[Face]:
  """An upright box, without its underside. Faces turn their front outwards."""
  roof = roof or color
  return [quad((x0, -half, high), (x0, half, high), (x0, half, low), (x0, -half, low), color),
          quad((x1, half, high), (x1, -half, high), (x1, -half, low), (x1, half, low), color),
          quad((x1, -half, high), (x0, -half, high), (x0, -half, low), (x1, -half, low), color),
          quad((x0, half, high), (x1, half, high), (x1, half, low), (x0, half, low), color),
          quad((x1, -half, high), (x1, half, high), (x0, half, high), (x0, -half, high), roof)]


def outwards(face: Face, middle) -> Face:
  """The face with its front to the outside of a body around `middle`."""
  if float(face.normal @ (face.points.mean(axis=0) - np.array(middle))) >= 0:
    return face
  return replace(face, points=face.points[::-1])


GLASS, TIRE, DARK, LAMP, BRAKE, PLATE = (38, 46, 56), (22, 22, 24), (34, 35, 38), (120, 18, 20), (255, 52, 40), (205, 206, 200)
TAIL, HEADLAMP, BLOOM = (214, 34, 30), (255, 250, 236), 0.28  # lit at night; how much of a lamp's light spreads around it


@lru_cache(maxsize=64)
def car(kind: str = "sedan", color: tuple[int, int, int] = (150, 154, 160), braking: bool = False) -> Body:
  """kind: sedan, suv, truck. The outline from the side, extruded; the cabin is narrower at the top."""
  if kind == "truck":
    length, half, high = 8.2, 1.22, 3.35
    faces = box(0.0, 6.1, half, 1.05, high, (222, 224, 226), (232, 232, 232)) + box(6.3, length, half * 0.92, 0.55, 2.45, color)
    faces += box(0.0, 6.2, 0.45, 0.62, 1.05, DARK)
    lamp_y, lamp_z = (0.72, 1.12), (0.78, 0.98)
    window: list[Face] = []
  else:
    length, half, high = (4.75, 0.93, 1.46) if kind == "sedan" else (4.65, 0.95, 1.72)
    deck = 0.98 if kind == "sedan" else 1.08
    roof = 0.68 * half
    # (along, up) of the cabin: rear edge at the deck, rear edge of the roof, front edge of the roof, foot of the windshield
    cabin = ((0.62, deck), (1.45, high), (2.75, high), (3.65, deck - 0.04))
    if kind == "suv":
      cabin = ((0.05, deck), (0.42, high), (2.85, high), (3.6, deck - 0.06))
    lid, belt = tuple(int(c * 0.93) for c in color), 0.55
    faces = [quad((0, -half, deck), (0, half, deck), (0.04, half, belt), (0.04, -half, belt), lid),
             quad((0.04, -half, belt), (0.04, half, belt), (0.02, half, 0.3), (0.02, -half, 0.3), color),
             quad((0.03, -half, 0.42), (0.03, half, 0.42), (0.1, half, 0.24), (0.1, -half, 0.24), DARK),
             quad((cabin[0][0], -half, deck), (cabin[0][0], half, deck), (0, half, deck), (0, -half, deck), color),
             quad((length, half, 0.74), (length, -half, 0.74), (length, -half, 0.28), (length, half, 0.28), color),
             quad((length, -half, 0.74), (length, half, 0.74), (cabin[3][0], half, deck - 0.04), (cabin[3][0], -half, deck - 0.04), color)]
    for side in (-1, 1):
      outline = [(0.0, 0.3), (0.0, deck), (cabin[3][0], deck - 0.04), (length, 0.74), (length, 0.28)]
      points = np.array([(x, side * half, z) for x, z in (outline if side > 0 else outline[::-1])], dtype=np.float64)
      faces.append(Face(points, color))
      pane = [(cabin[0], half), (cabin[1], roof), (cabin[2], roof), (cabin[3], half)]
      points = np.array([(p[0], side * w, p[1]) for p, w in (pane if side > 0 else pane[::-1])], dtype=np.float64)
      faces.append(Face(points, GLASS))
      for at in (0.95, length - 0.95):
        ring = [(at + 0.33 * math.cos(a), side * (half + 0.01), 0.33 + 0.33 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 10)[:-1] * -side]
        faces.append(Face(np.array(ring), TIRE))
    faces += [quad((cabin[1][0], -roof, high), (cabin[1][0], roof, high), (cabin[0][0], half * 0.9, deck), (cabin[0][0], -half * 0.9, deck), GLASS),
              quad((cabin[2][0], -roof, high), (cabin[2][0], roof, high), (cabin[1][0], roof, high), (cabin[1][0], -roof, high), color),
              quad((cabin[3][0], half * 0.9, deck), (cabin[3][0], -half * 0.9, deck), (cabin[2][0], -roof, high), (cabin[2][0], roof, high), GLASS)]
    lamp_y, lamp_z = (half * 0.58, half * 0.97), ((0.7, 0.88) if kind == "sedan" else (0.78, 1.02))
    window = [quad((-0.02, -0.26, 0.66), (-0.02, 0.26, 0.66), (-0.02, 0.26, 0.53), (-0.02, -0.26, 0.53), PLATE, reflects=True)]
  lit = BRAKE if braking else LAMP
  detail = list(window)
  for side in (-1, 1):
    y0, y1 = sorted((side * lamp_y[0], side * lamp_y[1]))
    detail.append(quad((-0.02, y0, lamp_z[1]), (-0.02, y1, lamp_z[1]), (-0.02, y1, lamp_z[0]), (-0.02, y0, lamp_z[0]), lit, glow=braking,
                       night=lit if braking else TAIL))
    w0, w1 = sorted((side * half * 0.97, side * half * 0.72))
    detail.append(quad((0.12, w0, 0.4), (0.12, w1, 0.4), (0.12, w1, 0.0), (0.12, w0, 0.0), TIRE))
  if braking and kind != "truck":
    detail.append(quad((-0.03, -0.2, deck + 0.03), (-0.03, 0.2, deck + 0.03), (-0.03, 0.2, deck - 0.02), (-0.03, -0.2, deck - 0.02), lit, glow=True))
  front = 0.62 if kind != "truck" else 0.8
  for side in (-1, 1):  # a car that comes toward us shows its headlights, and they dazzle
    for size, alpha in ((0.3, BLOOM), (0.1, 1.0)):
      ring = [(length + 0.03, side * half * 0.74 + size * math.cos(a), front + size * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 11)[:-1]]
      detail.append(Face(np.array(ring), HEADLAMP, alpha=alpha, night=HEADLAMP, only_night=True))
  solid = [outwards(f, (length / 2, 0.0, 0.55 * high)) for f in faces]
  shadow = [quad((-0.25, -half - 0.12, 0.0), (length + 0.1, -half - 0.12, 0.0), (length + 0.1, half + 0.3, 0.0), (-0.25, half + 0.3, 0.0), (18, 18, 20),
                 alpha=0.62, layer=0)]
  return Body((*shadow, *solid, *detail), length, 2 * half, high)


@lru_cache(maxsize=8)
def person(color: tuple[int, int, int] = (60, 70, 120), step: int = 0) -> Body:
  swing = (0.22, -0.02, -0.22, 0.02)[step % 4]
  faces = [quad((-0.2, -0.3, 0), (0.2, -0.3, 0), (0.2, 0.3, 0), (-0.2, 0.3, 0), (20, 20, 22), alpha=0.5, layer=0)]
  faces += box(-0.12 + swing, 0.06 + swing, 0.09, 0.0, 0.82, (40, 42, 52)) + box(-0.06 - swing, 0.12 - swing, 0.09, 0.0, 0.82, (46, 48, 58))
  faces += box(-0.13, 0.13, 0.23, 0.8, 1.45, color) + box(-0.1, 0.1, 0.1, 1.48, 1.74, (196, 154, 128), (70, 50, 40))
  return Body(tuple(faces), 0.4, 0.55, 1.75)


@lru_cache(maxsize=8)
def cyclist(color: tuple[int, int, int] = (150, 30, 34), step: int = 0) -> Body:
  """Seen from behind mostly the back of the rider, over a narrow wheel."""
  up = (0.12, 0.0, -0.12, 0.0)[step % 4]
  faces = [quad((-0.05, -0.3, 0), (1.8, -0.3, 0), (1.8, 0.35, 0), (-0.05, 0.35, 0), (20, 20, 22), alpha=0.5, layer=0)]
  for middle in (0.34, 1.41):
    for side in (-1, 1):
      ring = [(middle + 0.34 * math.cos(a), side * 0.025, 0.34 + 0.34 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 13)[:-1] * -side]
      faces.append(Face(np.array(ring), TIRE))
  faces += box(0.0, 0.05, 0.025, 0.05, 0.62, TIRE) + box(0.3, 1.4, 0.03, 0.5, 0.58, DARK) + box(1.3, 1.4, 0.27, 0.98, 1.04, DARK)
  for side in (-1, 1):
    y = side * 0.12
    faces += [Face(f.points + np.array([0.0, y, side * up]), f.color) for f in box(0.62, 0.78, 0.07, 0.3, 0.95, (34, 36, 44))]
  faces += box(0.5, 0.78, 0.17, 0.9, 1.08, (34, 36, 44)) + box(0.62, 1.02, 0.22, 1.05, 1.5, color) + box(0.92, 1.14, 0.09, 1.5, 1.68, (196, 154, 128))
  faces += box(0.9, 1.18, 0.11, 1.62, 1.77, (210, 212, 214)) + box(0.34, 0.38, 0.04, 0.72, 0.8, BRAKE)
  return Body(tuple(faces), 1.75, 0.6, 1.77)


@lru_cache(maxsize=2)
def cone() -> Body:
  faces = [quad((-0.2, -0.2, 0.02), (0.2, -0.2, 0.02), (0.2, 0.2, 0.02), (-0.2, 0.2, 0.02), (40, 40, 42), layer=0)]
  for low, high, a, b, color in ((0.03, 0.3, 0.17, 0.12, (235, 96, 30)), (0.3, 0.48, 0.12, 0.085, (240, 240, 240)), (0.48, 0.75, 0.085, 0.03, (235, 96, 30))):
    faces.append(quad((0, -b, high), (0, b, high), (0, a, low), (0, -a, low), color, reflects=color[2] == 240))
  return Body(tuple(faces), 0.3, 0.36, 0.75)


@lru_cache(maxsize=2)
def barrier() -> Body:
  return Body(tuple(box(0.0, 0.5, 1.2, 0.0, 1.0, (225, 120, 40)) +
                    [replace(f, reflects=True) for f in box(-0.02, 0.5, 1.2, 0.35, 0.6, (240, 240, 238))]), 0.5, 2.4, 1.0)


@lru_cache(maxsize=2)
def _stop_plate() -> np.ndarray:
  size = 256
  plate = np.zeros((size, size, 4), dtype=np.uint8)
  corners = [(size / 2 + size * 0.5 / math.cos(math.pi / 8) * math.cos(a), size / 2 + size * 0.5 / math.cos(math.pi / 8) * math.sin(a))
             for a in np.arange(8) * math.pi / 4 + math.pi / 8]
  whole = np.array(corners)
  cv2.fillPoly(plate, [np.round(whole).astype(np.int32)], (238, 238, 236, 255))
  cv2.fillPoly(plate, [np.round((whole - size / 2) * 0.93 + size / 2).astype(np.int32)], (186, 22, 34, 255))
  (w, h), _ = cv2.getTextSize("STOP", cv2.FONT_HERSHEY_SIMPLEX, 2.6, 15)
  cv2.putText(plate, "STOP", ((size - w) // 2, (size + h) // 2), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (240, 240, 238, 255), 15, cv2.LINE_AA)
  return plate


@lru_cache(maxsize=2)
def stop_sign() -> Body:
  """The usual US one: 75 cm, 2.1 m above the ground."""
  half, low = 0.381, 2.1
  plate = np.array([(-0.03, -half, low + 2 * half), (-0.03, half, low + 2 * half), (-0.03, half, low), (-0.03, -half, low)])
  post = quad((0, -0.035, low + 0.6), (0, 0.035, low + 0.6), (0, 0.035, 0), (0, -0.035, 0), (112, 116, 112))
  return Body((post, Face(plate, (255, 255, 255), texture=_stop_plate(), reflects=True)), 0.1, 0.8, low + 2 * half, solid=False)


@lru_cache(maxsize=8)
def stop_line(width: float = 3.4) -> Body:
  half = width / 2
  paint = quad((0.0, -half, 0), (0.5, -half, 0), (0.5, half, 0), (0.0, half, 0), (228, 228, 224), layer=0, alpha=0.92, reflects=True)
  return Body((paint,), 0.5, width, 0.0, solid=False)


@lru_cache(maxsize=8)
def traffic_light(state: str = "red", post_right: float = 5.4) -> Body:
  """Hangs over the lane from an arm, as at most US junctions. A housing of the usual size, 107 x 38 cm, without a plate behind it."""
  low, half = 5.1, 0.19

  def plate(along, left, right, top, bottom, color):
    return quad((along, left, top), (along, right, top), (along, right, bottom), (along, left, bottom), color)

  faces = [plate(0.1, -0.4, post_right, low + 0.62, low + 0.5, (120, 122, 120)),
           plate(0.12, post_right - 0.1, post_right + 0.1, low + 0.8, 0.0, (118, 120, 118)),
           plate(0.0, -half, half, low + 1.07, low, (24, 24, 26)),
           plate(-0.02, -half + 0.02, half - 0.02, low + 1.05, low + 0.02, (44, 44, 40))]
  lamps = (("red", 0.89, (255, 46, 38), (60, 20, 20)), ("yellow", 0.535, (255, 196, 44), (60, 48, 18)), ("green", 0.18, (60, 255, 170), (18, 52, 40)))
  for name, up, on, off in lamps:
    ring = np.array([(-0.04, 0.15 * math.cos(a), low + up + 0.15 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 13)[:-1][::-1]])
    faces.append(Face(ring, on if name == state else off, glow=name == state))
  return Body(tuple(faces), 0.2, 0.7, low + 1.1, solid=False)


def _clip(points: np.ndarray) -> np.ndarray:
  """The part of a polygon that is in front of the camera."""
  out = []
  for a, b in zip(points, np.roll(points, -1, axis=0), strict=True):
    if a[0] >= NEAR:
      out.append(a)
    if (a[0] >= NEAR) != (b[0] >= NEAR):
      out.append(a + (b - a) * (NEAR - a[0]) / (b[0] - a[0]))
  return np.array(out)


def _in_camera(thing: Placed, points: np.ndarray) -> np.ndarray:
  c, s = math.cos(thing.yaw), math.sin(thing.yaw)
  along, right, up = points.T
  forward = thing.forward + c * along - s * right
  return np.stack((forward, thing.right + s * along + c * right, thing.down + thing.slope * (forward - thing.forward) - up), axis=-1)


def _fill(image: np.ndarray, pixels: np.ndarray, value) -> None:
  cv2.fillPoly(image, [np.round(np.clip(pixels, -30000, 30000) * 16).astype(np.int32)], value, cv2.LINE_8, 4)


def draw(planes: Planes, view: View, things: list[Placed], light: Light, oversample: int = 3) -> tuple[Planes, float]:
  """The picture with the things in it, the far ones first, and the share of the picture they cover."""
  jobs: list[tuple[int, float, int, np.ndarray, Face, float]] = []
  for n, thing in enumerate(sorted(things, key=lambda p: -p.forward)):
    sun = np.array([math.cos(thing.yaw) * SUN[0] + math.sin(thing.yaw) * SUN[1], -math.sin(thing.yaw) * SUN[0] + math.cos(thing.yaw) * SUN[1], SUN[2]])
    seen = []
    for face in thing.body.faces:
      if light.headlights and face.night:
        face = replace(face, color=face.night, glow=True)
      elif face.only_night or (light.headlights and face.alpha < 1 and not face.reflects):  # no shadow without a sun
        continue
      points = _in_camera(thing, face.points)
      shown = _clip(points)
      if len(shown) < 3:
        continue
      if face.layer and len(shown) == len(points):  # turned away from the camera
        area = view.project(shown)
        if np.sum(area[:, 0] * np.roll(area[:, 1], -1) - np.roll(area[:, 0], -1) * area[:, 1]) <= 0 and face.texture is None:
          continue
      shade = 1.0 if face.glow else (0.62 + 0.38 * max(float(face.normal @ sun), 0.0) + 0.12 * max(float(face.normal[2]), 0.0)) if face.layer else 1.0
      if light.headlights and not face.glow:
        facing = -(math.cos(thing.yaw) * float(face.normal[0]) - math.sin(thing.yaw) * float(face.normal[1])) if face.layer else 1.0
        middle = points.mean(axis=0)
        up = thing.down + thing.slope * (float(middle[0]) - thing.forward) - float(middle[2])
        shade = (0.35 + 0.65 * max(facing, 0.0)) * float(low_beams(middle[0], middle[1], up))
        shade = min(shade * REFLECTED, 1.0) if face.reflects else max(shade, 0.03)
      seen.append((face.layer, -float(points[:, 0].mean()), n, view.project(shown), face, shade))
    jobs += sorted(seen, key=lambda j: j[1])
  if not jobs:
    return planes, 0.0
  jobs.sort(key=lambda j: j[0])  # what is painted on the ground under everything else; otherwise the order stays

  every = np.vstack([j[3] for j in jobs])
  x0, y0 = np.floor(np.clip(every.min(axis=0) - 1, 0, (view.width, view.height)) / 2).astype(int) * 2
  x1, y1 = np.ceil(np.clip(every.max(axis=0) + 1, 0, (view.width, view.height)) / 2).astype(int) * 2
  if x1 - x0 < 2 or y1 - y0 < 2:
    return planes, 0.0
  w, h = x1 - x0, y1 - y0
  scale = oversample if w * h < 120000 else 1 if w * h > 400000 else 2
  color, alpha = np.zeros((h * scale, w * scale, 3), dtype=np.uint8), np.zeros((h * scale, w * scale), dtype=np.uint8)
  far = sorted(things, key=lambda p: -p.forward)
  for _, _, n, pixels, face, shade in jobs:
    haze = 1.0 - math.exp(-max(far[n].forward, 0.0) / light.haze_length)
    level = shade * (max(light.gain, 0.9) if face.glow else light.gain)
    at = (pixels - (x0, y0)) * scale
    if face.texture is not None:
      if len(at) != 4:
        continue
      th, tw = face.texture.shape[:2]
      m = cv2.getPerspectiveTransform(np.array([(0, 0), (tw, 0), (tw, th), (0, th)], dtype=np.float32), at.astype(np.float32))
      small = face.texture
      size = float(np.abs(at[1] - at[0]).max())
      if size < tw / 2:  # far away: shrink first, or the letters turn to noise
        side = int(max(size, 6))
        small = cv2.resize(face.texture, (side, side), interpolation=cv2.INTER_AREA)
        m = cv2.getPerspectiveTransform(np.array([(0, 0), (side, 0), (side, side), (0, side)], dtype=np.float32), at.astype(np.float32))
      patch = cv2.warpPerspective(small, m, (w * scale, h * scale), flags=cv2.INTER_LINEAR)
      mask = patch[..., 3] > 127
      lit = np.clip(patch[..., :3].astype(np.float32) * level * (1 - haze) + np.array(light.haze, np.float32) * haze, 0, 255)
      color[mask], alpha[mask] = lit[mask].astype(np.uint8), 255
      continue
    rgb = np.clip(np.array(face.color) * level * (1 - haze) + np.array(light.haze) * haze, 0, 255)
    _fill(color, at, tuple(float(c) for c in rgb))
    _fill(alpha, at, float(round(255 * face.alpha)))

  cover = alpha.astype(np.float32) / 255.0
  tinted = color.astype(np.float32) * cover[..., None]
  if scale > 1:
    tinted, cover = cv2.resize(tinted, (w, h), interpolation=cv2.INTER_AREA), cv2.resize(cover, (w, h), interpolation=cv2.INTER_AREA)
  out = [p.copy() for p in planes]
  for i in range(3):
    c, a, where = tinted, cover, (slice(y0, y1), slice(x0, x1))
    if i:
      c, a = cv2.resize(tinted, (w // 2, h // 2), interpolation=cv2.INTER_AREA), cv2.resize(cover, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
      where = (slice(y0 // 2, y1 // 2), slice(x0 // 2, x1 // 2))
    out[i][where] = np.clip(out[i][where] * (1 - a) + YUV_ZERO[i] * a + c @ YUV[i], 0, 255).astype(np.uint8)
  return (out[0], out[1], out[2]), float(cover.sum()) / (view.width * view.height)


BODIES = {"car": car, "person": person, "cyclist": cyclist, "cone": cone, "barrier": barrier,
          "stop_sign": stop_sign, "stop_line": stop_line, "traffic_light": traffic_light}
