"""Generated roads, drawn from nothing: any curve, any number of lanes, by day, at dusk or in fog. No recording, model or graphics card needed.

They are drawings. The driving model learned from real video, so they show what the rest of the software makes of a situation, and roughly what the model
does. For how it sees a real road use a recorded one (recorded.py).
"""
from __future__ import annotations

import math
from functools import cached_property

import numpy as np

from openpilot.tools.whiskers.worldsim.roads import Ramp, Track
from openpilot.tools.whiskers.worldsim.shapes import Light
from openpilot.tools.whiskers.worldsim.space import CAMERA_HEIGHT, Planes, Pose, View, to_yuv

try:
  import cv2
except ImportError:  # only pictures need it
  cv2 = None

FAR = 320.0
SKY = {"day": ((112, 152, 205), (206, 216, 226)), "dusk": ((44, 50, 78), (168, 122, 96)), "fog": ((176, 180, 184), (186, 190, 192))}
CROSSING = (2.5, 10.5)  # m past the stop line where the crossing road begins and ends
WHITE, YELLOW = (226, 226, 222), (222, 182, 56)


def _noise(size: int, seed: int, coarse: int) -> np.ndarray:
  """A tile of roughness between -1 and 1 that repeats without seams."""
  rng = np.random.default_rng(seed)
  out = np.zeros((size, size), dtype=np.float32)
  for cells, weight in ((size, 0.5), (size // 4, 0.3), (size // coarse, 0.5)):
    small = rng.uniform(-1, 1, (cells, cells)).astype(np.float32)
    padded = np.pad(small, 1, mode="wrap")
    big = cv2.resize(padded, None, fx=size / cells, fy=size / cells, interpolation=cv2.INTER_LINEAR)
    edge = size // cells
    out += weight * big[edge:edge + size, edge:edge + size]
  return out


class MadeWorld:
  kind = "generated"

  def __init__(self, track: Track, look: str = "day", seed: int = 1, shoulder: float = 1.6, ramp: Ramp | None = None):
    if look not in SKY:
      raise ValueError(f"look is one of {', '.join(SKY)}")
    self.track, self.look_of, self.shoulder = track, look, shoulder
    self.height = CAMERA_HEIGHT
    gain = {"day": 1.0, "dusk": 0.42, "fog": 0.8}[look]
    self.light = Light(gain, SKY[look][1], {"day": 900.0, "dusk": 500.0, "fog": 65.0}[look])
    self.crossings: list[float] = []  # m along of the stop lines before them
    self.rays: dict[str, tuple[np.ndarray, ...]] = {}
    self.seed = seed
    rng = np.random.default_rng(seed)
    n = int(track.length / 7)
    outer = self.edges()
    side = rng.choice([-1, 1], n)
    self.trees = np.stack((rng.uniform(0, track.length + FAR, n), np.where(side < 0, outer[0], outer[1]) + side * rng.uniform(3.5, 40, n),
                           rng.uniform(1.0, 9.0, n), rng.uniform(1.2, 4.5, n), rng.uniform(0.6, 1.15, n)), axis=1)
    self.trees = self.trees[np.argsort(self.trees[:, 0])]
    self.ramp = ramp
    if ramp is not None:
      s, d = self.trees[:, 0], self.trees[:, 1]
      self.trees = self.trees[~(ramp.there(s) & (d > 0) & (d < self.line() + ramp.outer(s) + 6.0))]
    self.hills = np.interp(np.arange(3600), np.linspace(0, 3600, 73), np.r_[(h := rng.uniform(0.004, 0.035, 72)), h[0]])

  @cached_property
  def ground_noise(self) -> np.ndarray:  # only once a picture is drawn: perfect sight needs none
    return _noise(256, self.seed, 32)

  @cached_property
  def road_noise(self) -> np.ndarray:
    return _noise(256, self.seed + 1, 16)

  def line(self) -> float:
    """d of the outermost line on the right."""
    return float(self.track.right[0]) + float(self.track.left[0] + self.track.right[0]) * self.track.lanes_right

  def edges(self) -> tuple[float, float]:
    """d of the asphalt's left and right edge."""
    lane = float(self.track.left[0] + self.track.right[0])
    left = -lane * (0.5 + self.track.lanes_left + self.track.oncoming) - self.shoulder
    return left, lane * (0.5 + self.track.lanes_right) + self.shoulder

  def cross(self, at: list[float]) -> None:
    """Roads that cross ours just past these places, as wide as ours."""
    self.crossings = sorted(at)
    for s in self.crossings:
      self.trees = self.trees[(self.trees[:, 0] < s - 4) | (self.trees[:, 0] > s + CROSSING[1] + 4)]

  def _crossings_near(self, near: float) -> list[float]:
    return [s for s in self.crossings if near - 30 < s < near + FAR]

  # what the runner asks of a world

  def advance(self, pose: Pose, v: float) -> None:
    pass

  def off(self, pose: Pose) -> tuple[float, float, float]:
    return 0.0, 0.0, 0.0  # drawn from anywhere

  def ended(self) -> bool:
    return False

  def close(self) -> None:
    pass

  def ground_at(self, forward: float) -> tuple[float, float]:
    return self.height, 0.0

  def traffic(self) -> float:
    return math.inf

  def look(self, view: View, pose: Pose, near: float) -> Planes:
    k, w, h = view.k, view.width, view.height
    top, bottom = SKY[self.look_of]
    horizon = view.horizon
    image = np.empty((h, w, 3), dtype=np.uint8)
    rise = np.linspace(0, 1, max(horizon, 1))[:, None, None] ** 0.8
    image[:horizon] = np.array(top) * (1 - rise[:horizon]) + np.array(bottom) * rise[:horizon]
    # hills on the horizon turn with the car
    angles = np.degrees(pose.yaw + np.arctan((np.arange(w) - k[0, 2]) / k[0, 0])) % 360
    rows = horizon - self.hills[(angles * 10).astype(int) % 3600] * k[1, 1]
    outline = np.stack((np.arange(w), rows), axis=1)
    hill = tuple(0.45 * np.array((78, 92, 84)) * self.light.gain + 0.55 * np.array(bottom))
    if self.look_of != "fog":
      self._fill(image, np.vstack((outline, [(w, horizon), (0, horizon)])), hill)
    # the ground, by where each pixel meets it
    forward, right, fade, far_fade, haze = self._rays(view)
    c, s = np.float32(math.cos(pose.yaw)), np.float32(math.sin(pose.yaw))
    gx, gy = np.float32(pose.x % 25600) + c * forward - s * right, np.float32(pose.y % 25600) + s * forward + c * right

    def noise(tile, per_meter):
      return tile[(gx * per_meter).astype(np.int32) & 255, (gy * per_meter).astype(np.int32) & 255]
    wide = noise(self.ground_noise, np.float32(0.7)) * far_fade
    gain = np.float32(self.light.gain)
    grass = (1 + np.float32(0.22) * noise(self.ground_noise, np.float32(6)) * fade + np.float32(0.18) * wide) * gain
    asphalt = (1 + np.float32(0.10) * noise(self.road_noise, np.float32(11)) * fade + np.float32(0.05) * wide) * gain
    mask = np.zeros((h, w), dtype=np.uint8)
    ahead = near + np.r_[np.linspace(-6, 40, 47), np.geomspace(42, FAR, 60)]
    left, outer = self.edges()
    self._strip(mask, view, pose, ahead, left, outer, 255)
    if len(beside := self._ramp(near)):
      self._strip(mask, view, pose, beside, self.line() + self.ramp.inner(beside) - 0.6, self.line() + self.ramp.outer(beside) + self.ramp.SHOULDER, 255)
    for at in self._crossings_near(near):
      self._crossing(mask, view, pose, at)
    road = mask[horizon:] > 127
    bright = np.where(road, asphalt, grass) * (1 - haze)
    for i, (gray, green) in enumerate(zip((101, 101, 104), (92, 104, 66), strict=True)):
      color = np.where(road, np.float32(gray), np.float32(green))
      image[horizon:, :, i] = np.minimum(bright * color + np.float32(self.light.haze[i]) * haze, 255)
    self._lines(image, view, pose, near, ahead)
    self._trees(image, view, pose, near)
    return to_yuv(image)

  # drawing

  def _ramp(self, near: float) -> np.ndarray:
    """The meters along the road where there is a ramp beside it, for a drawing of what lies ahead"""
    if self.ramp is None:
      return np.empty(0)
    first, last = max(near - 6, self.ramp.start - self.ramp.APPROACH), min(near + FAR, self.ramp.end + self.ramp.TAPER)
    return np.arange(first, last, 2.0) if last - first > 4 else np.empty(0)

  def _rays(self, view: View):
    """What stays the same for every picture of a view: where each pixel meets the ground, in the car's frame."""
    if view.name not in self.rays:
      k, h, w = view.k, view.height, view.width
      v, u = np.mgrid[view.horizon:h, 0:w].astype(np.float32)
      forward = np.minimum(self.height * k[1, 1] / np.maximum(v + 0.5 - k[1, 2], 0.25), 2000.0)
      parts = forward, (u - k[0, 2]) / k[0, 0] * forward, np.exp(-forward / 26.0), np.exp(-forward / 160.0), 1 - np.exp(-forward / self.light.haze_length)
      self.rays[view.name] = tuple(p.astype(np.float32) for p in parts)
    return self.rays[view.name]

  @staticmethod
  def _fill(image: np.ndarray, pixels: np.ndarray, color) -> None:
    value = float(color) if np.isscalar(color) else tuple(float(v) for v in color)
    cv2.fillPoly(image, [np.round(np.clip(pixels, -30000, 30000) * 16).astype(np.int32)], value, cv2.LINE_AA, 4)

  def _strip(self, image, view: View, pose: Pose, s: np.ndarray, a, b, color) -> None:
    """Between a and b to the right of the lane's middle: a number each, or one for each s."""
    one, two = pose.to_local(self.track.at(s, a)), pose.to_local(self.track.at(s, b))
    good = (one[:, 0] > 0.6) & (two[:, 0] > 0.6)
    if good.sum() < 2:
      return
    edge = [view.project(np.column_stack((p[good], np.full(good.sum(), self.height)))) for p in (one, two)]
    self._fill(image, np.vstack((edge[0], edge[1][::-1])), color)

  def _crossing(self, mask: np.ndarray, view: View, pose: Pose, at: float) -> None:
    d = np.linspace(-90, 90, 91)
    sides = [pose.to_local(self.track.at(np.full(len(d), at + edge), d)) for edge in CROSSING]
    good = (sides[0][:, 0] > 0.6) & (sides[1][:, 0] > 0.6)
    if good.sum() > 1:
      edge = [view.project(np.column_stack((p[good], np.full(good.sum(), self.height)))) for p in sides]
      self._fill(mask, np.vstack((edge[0], edge[1][::-1])), 255)

  def _line(self, image, view: View, pose: Pose, near: float, s: np.ndarray, a: float, b: float, color) -> None:
    """A line along the road, which ends at a crossing and goes on behind it."""
    start = s[0]
    for at in self._crossings_near(near):
      before = np.r_[s[(s >= start) & (s < at)], at] if at > start else s[:0]
      if len(before) > 1:
        self._strip(image, view, pose, before, a, b, color)
      start = max(start, at + CROSSING[1] + 0.5)
    after = s[s >= start]
    if len(after) > 1:
      self._strip(image, view, pose, np.r_[start, after] if start < after[0] else after, a, b, color)

  def _shaded(self, color, distance: float):
    haze = 1 - math.exp(-max(distance, 0.0) / self.light.haze_length)
    return np.array(color) * self.light.gain * (1 - haze) + np.array(self.light.haze) * haze

  def _lines(self, image, view: View, pose: Pose, near: float, ahead: np.ndarray) -> None:
    t, half = self.track, float(self.track.left[0])
    lane = float(t.left[0] + t.right[0])
    color = self._shaded(WHITE, 15.0)
    outer = self.line()
    if self.ramp is None:
      self._line(image, view, pose, near, ahead, outer - 0.07, outer + 0.07, color)
    else:
      self._ramp_lines(image, view, pose, near, ahead, color)
    inner = -half - lane * t.lanes_left
    if t.oncoming:
      for off in (-0.16, 0.06):
        self._line(image, view, pose, near, ahead, inner + off, inner + off + 0.10, self._shaded(YELLOW, 15.0))
      self._line(image, view, pose, near, ahead, inner - lane - 0.07, inner - lane + 0.07, color)
    else:
      self._line(image, view, pose, near, ahead, inner - 0.07, inner + 0.07, self._shaded(YELLOW, 15.0))
    dashed = [-half - lane * i for i in range(t.lanes_left)] + [half + lane * i for i in range(t.lanes_right)]
    for start in np.arange(math.floor((near - 6) / 12.2) * 12.2, near + 170, 12.2) if dashed else ():
      if any(at - 3.05 < start < at + CROSSING[1] for at in self._crossings_near(near)):
        continue
      for at in dashed:
        self._strip(image, view, pose, np.linspace(start, start + 3.05, 5), at - 0.07, at + 0.07, self._shaded(WHITE, start - near))

  def _ramp_lines(self, image, view: View, pose: Pose, near: float, ahead: np.ndarray, color) -> None:
    """Our outer line is solid up to the ramp and after it, and dotted beside its lane"""
    ramp, outer = self.ramp, self.line()
    for part in (np.r_[ahead[ahead < ramp.start], ramp.start], np.r_[ramp.end + ramp.TAPER, ahead[ahead > ramp.end + ramp.TAPER]]):
      if len(part) > 1:
        self._strip(image, view, pose, part, outer - 0.07, outer + 0.07, color)
    for start in np.arange(max(ramp.start, near - 6), min(ramp.end, near + 170), 3.66):
      self._strip(image, view, pose, np.array([start, start + 0.92]), outer - 0.07, outer + 0.07, self._shaded(WHITE, start - near))
    beside = self._ramp(near)
    if len(beside):
      self._strip(image, view, pose, beside, outer + ramp.outer(beside) - 0.07, outer + ramp.outer(beside) + 0.07, color)
      before = beside[beside < ramp.start]
      if len(before) > 1:
        self._strip(image, view, pose, before, outer + ramp.inner(before) - 0.07, outer + ramp.inner(before) + 0.07, self._shaded(YELLOW, 15.0))

  def _trees(self, image, view: View, pose: Pose, near: float) -> None:
    a, b = np.searchsorted(self.trees[:, 0], (near - 5, near + 200))
    some = self.trees[a:b][::-1]
    if not len(some):
      return
    local = pose.to_local(self.track.at(some[:, 0], some[:, 1]))
    inside = (local[:, 0] > 2.0) & (np.abs(local[:, 1]) < (view.width / view.k[0, 0]) * local[:, 0] + 8)
    inside &= some[:, 2] * view.k[1, 1] / np.maximum(local[:, 0], 1) > 1.5  # pixels
    local, some = local[inside], some[inside]
    for (forward, right), (_, _, tall, wide, shade) in zip(local, some, strict=True):
      crown = self._shaded(np.array((58, 74, 46)) * shade, forward)
      angles = np.linspace(0, 2 * math.pi, 11)[:-1]
      radius = 1 + 0.18 * np.sin(angles * 3 + tall)
      up = tall * (0.58 + 0.42 * radius / 1.18 * np.sin(angles))
      points = np.stack((np.full(10, forward), right + wide / 2 * radius * np.cos(angles), self.height - up), axis=1)
      if tall > 2.5:
        stem = np.array([(forward, right - 0.14, self.height), (forward, right + 0.14, self.height), (forward, right + 0.1, self.height - tall * 0.4),
                         (forward, right - 0.1, self.height - tall * 0.4)])
        self._fill(image, view.project(stem), self._shaded((70, 58, 46), forward))
      self._fill(image, view.project(points), crown)
