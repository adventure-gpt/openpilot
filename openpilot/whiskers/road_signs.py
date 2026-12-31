"""Stop signs and traffic lights that the road camera sees, joined with what the map says (WhiskersPilot). docs/whiskerspilot/ROAD-SIGNS.md

signsd gives this the output of a small network a few times a second. Three steps, all here, so that the lab judges exactly what the 3X runs:

* read() and Eye: the network's output becomes things with a place: how far, how far to the side, how high above the road.
* Track: one thing over many pictures. A real sign grows and moves in the picture as the car comes closer and turns in the way that something of a stop
  sign's size, standing still at one place, must. That gives its real size and place, and leaves out red octagons that are something else, such as
  the small one on a yellow "stop ahead" sign or one on a truck.
* Stops.update(): camera and map together, one entry for each place where the car may have to stand, with what to do about it.

What to do, and why it is safe to be wrong:
                                   camera sees it         not yet              had a clear view of nothing
  stop sign the map is sure of     stop                   stop                 slow down (the map may be wrong, so may the camera)
  stop sign the map expects        stop                   nothing              nothing
  nothing on the map               stop, marked "alone"
  a light, on the map or not       stop at red, and at a yellow that was green before, marked "alone" without the map; green, both colors at once and
                                   unclear do nothing
Nothing here brakes: seen_stops.py does, and only as far as its setting allows. "Nothing" always means that the driving model decides, as before.
"""
from __future__ import annotations

import itertools
import math
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace

import numpy as np

from openpilot.whiskers.seen_lights import RED_AND_GREEN

# the network's picture and output, lab/signs/net.py
# Six planes of this size, made of a picture twice as wide and high. The camera's lowest rows are left out, they show the road close by: of 13,000 labeled
# signs and lights only 22 had their middle there, nearly all from cars with the camera at another angle
INPUT_W, INPUT_H = 960, 352
PICTURE_W, PICTURE_H = 2 * INPUT_W, 2 * INPUT_H
PARTS = 4                        # the network is run in as many pieces, see signsd.py
CELL = 8                         # pixels of that picture for each cell of the output
KINDS = ("stopSign", "signal")
LAMPS = ("red", "yellow", "green", "other")

LOW = 0.25                       # less than this isn't looked at...
SURE = 0.45                      # ...and a new track needs this
REAL_HEIGHT = {"stopSign": 0.79, "signal": 1.25}  # m, the median of 21 signs and 10 lit lights that the car drove up to: 30 and 36 inches, and three
HEIGHT_SPREAD = {"stopSign": 0.16, "signal": 0.22}  # 12 inch lamps in a backplate. Of its logarithm: other sizes
HEIGHTS = np.exp(np.linspace(math.log(0.2), math.log(3.2), 57))
OTHER_SIZE = 0.5                 # how likely it is something of any size instead, before it was seen from two places
PIXEL_ERROR = (1.5, 0.05)        # of a box's height: pixels, and a share of it

GONE = 1.2                       # s without being seen where it should be, after which a track ends
CONFIRMED, STRONG = 4.0, 7.5     # evidence, see Track.look
STRONG_MAP = 5.0                 # the same as STRONG for a light that the map has as well: a far one scores 0.5, and took 4 s to get there
LOOKS_CONFIRMED, LOOKS_STRONG = 3, 5
HIT_MOST, MISS = 2.2, 0.9
EVIDENCE_MOST = 12.0
REACH = 200.0                    # m, nothing farther than this is acted on. On recorded drives heights were right within 5% (median) up to 170 m
SIGN_HEIGHTS = (0.5, 1.35)       # m, the real size that a stop sign can have: 30, 36 and 48 inches, measured with some error
# Of a sign that the map doesn't have, more is asked: a side road that joins at a flat angle has one that faces us nearly as well, and a yellow
# "stop ahead" sign shows one. On the recorded drives true ones had a score of 0.8 or more, a width of 0.9 of their height, and were within 5 m.
SIGN_SCORE = 0.7                 # of the network, usually. The sign on a yellow one had up to 0.68 from afar, and less the nearer it came
SIGN_FACES = 0.84                # width to height, less is turned away by more than some 33 degrees: it is for another road
SIGN_FACES_MAP = 0.6             # with the map saying that there is one
OVAL = (1.15, 0.85)              # wider than high by this, and higher than this: a shop's sign. In a bend a real one is drawn out as wide, but isn't as large
SIGN_SIDE = (-4.8, 6.0)          # m to the right of the car's path. One that faces us this close on the left is on a median: where there is none,
                                 # that is the oncoming lane. Farther left only with another one on the right
SIGN_SIDE_ALONE = 4.8            # m to the right for one that isn't on the map, until the car was told to stop for it: at a fork the side street's faces us
SIGN_SIDE_MAP = 11.0             # and to the right with the map: across a turning lane, or beside a wide junction
SIDE_ERROR = 0.025               # and this much more for each meter ahead, but on the left only where the map has a stop sign as well: from far away
                                 # one across the road would pass for one on a median
PROVEN_SIGN, PROVEN_LIGHT = 0.9, 0.9  # how sure its real size has to be, from how it grew while the car moved...
MAP_HANGS = (-30.0, 50.0)        # m behind the map's point of a light that its lamps may hang. Where one of a usual size would hang there, one that...
MAP_NO_GIANT = 40.0              # ...is too large for a light, 100 m farther on, is so many times less likely. Boxes 5 pixels too high from afar look like that
PROVEN_MAP = 0.5                 # ...and where the map has one, or for one that was believed before
BELIEVED_SIDE = 3.0              # m more to either side for a sign that the car was told to stop for, and...
BELIEVED_NEAR = 30.0             # m ...from here on it isn't asked: where the car turns at the junction, its way leads away from the sign
LIGHT_HEIGHTS = (0.5, 2.0)       # m
SIGN_UP = (0.8, 5.0)             # m of its middle above the road, and
UP_GRADE = 0.04                  # this much more either way for each meter ahead, for hills
LIGHT_UP = 2.2                   # m: brake lights are lower
LIGHT_SHAPE = (0.2, 0.62)        # width to height: a light is a tall box
LIGHT_BLUR = 2.0                 # pixels that a light on the map may be wider than that: from 200 m away it is 18 pixels high, and its box 0.63 to 0.75
LIGHT_FACES_US = 0.33            # and one turned to another road looks narrower
GREEN_SURE = 0.9                 # how sure the network is of a green lamp that overrules a red one
LIGHT_SCORE, LIGHT_SCORE_MAP = 0.55, 0.45  # of the network, usually, before a red one counts
LIGHT_SIDE = 9.0                 # m to either side of the car's path
LIGHT_SIDE_ALONE = 5.0           # and for one that isn't on the map: the red hand of a crossing hangs at its side, and looks like a red light to the network
ALONE_ERROR = 0.01               # this much more for each meter ahead, for both
ON_CAR = (1.5, 1.3)              # m to either side of our way, and above the road, where the car ahead is: what shows there in most looks is its tail light.
                                 # The middle of the looks at a real light over it was never lower
LIGHT_TOGETHER = 14.0            # m, lights this close together are for one junction
OTHER_LANE = 3.0                 # m to the side: a red light may be for a turning lane, if a green one is nearer to our path and not more than
SAME_JUNCTION = 60.0             # this much farther on. From afar the places of one junction's lights differ by that much
ROW_SIZE, ROW_UP = 1.4, 1.2      # lit lamps in one picture hang on one arm if one is at most so many times as high as the other, and at most so many of its
                                 # heights above or below. Each one's own distance is too uncertain to tell: a red arrow and the green ones next to it
                                 # seemed up to 45 m apart

MATCH = 16.0                     # m between the map's place and the camera's, and
MATCH_SHARE = 0.25               # this much more for each meter ahead
MATCH_FAR = (150.0, 0.8)         # m to the map's light, and this much for each meter beyond, for a light that seems nearer. Closer than that it may be
                                 # the light of another junction that the map lacks: its stop was told up to 30 m too far
ONE_SIGN = 40.0                  # m behind a sign that the car has passed, the map's point is still that sign's
SIGN_TO_LINE = 2.0               # m that the stop line lies before the sign, without better knowledge
LIGHT_TO_LINE = 20.0             # m before the light's lamps. At nine lights they seemed 3 m behind the line from afar and 14 m from near, give or
                                 # take 10: rather a little early than in the junction
NEARER_COUNTS = 30.0             # m before a light: from here on the nearer one of the map's and the camera's places is the one
MAP_LIGHT_TO_LINE = 10.0         # m before the map's point of a light: it was up to 26 m behind the line, 7 in the median, and never well before it
BUMPER = 2.5                     # m from the camera to the bumper and a little: how far before a painted line the camera should stand
PAINT_NEARER = {"stopSign": 8.0, "signal": 14.0}  # m, a line this much nearer than the planned place is the one that belongs to it...
PAINT_FARTHER = {"stopSign": 0.0, "signal": 10.0}  # ...or this much farther, which is still well before the lamps
BAR_HEIGHT = 18.0                # pixels of a sign's height from where on its writing can be told from the bar of a DO NOT ENTER sign, see white_bar
BAR = 0.5                        # of 293 looks at 13 of those signs 98 % had more, and of 585 looks at 29 stop signs none had more than 0.24
BAR_LOOKS = 6                    # the last ones count, and two of them have to have it. A sign that isn't on the map counts once two could be read
CLEAR = (18.0, 45.0)             # m, a sign at this distance is large enough and still in the picture
CLEAR_LOOKS = 7                  # that many looks at the place without a sign contradict the map
CLEAR_SPEED = 1.5                # m/s
RED_SECONDS = 0.6                # of red before it counts
YELLOW_SECONDS = 0.0             # of yellow after green, once two looks said so. It lasts 3 to 5 s: at 40 mph 0.3 s more would take 0.5 m/s^2 more
WAS_GREEN = 6.0                  # s: a yellow that was green this long ago or less is about to be red. One that never was may flash all night
BLIND = 1.5                      # s without a look, after which nobody knows a light's color any more. signsd pauses when the driving model needs the time
STILL_RED = 2.0                  # s that a red light stays one while its color can't be made out: a wiper, spray, a car in front
CAMERA_ERROR, MAP_ERROR = (2.0, 0.08), 15.0  # m, and for the camera a share of the distance: how much either counts for a sign's place
KEEP_BEHIND = 6.0                # m that a passed stop is still told, for the log


@dataclass(frozen=True)
class Seen:
  """One thing in one picture. The box is left, top, right, bottom in the picture of PICTURE_W x PICTURE_H."""
  kind: str
  score: float
  box: tuple[float, float, float, float]
  lamps: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
  bar: float | None = None         # from white_bar, None if nobody looked or it is too small

  @property
  def height(self) -> float:
    return max(self.box[3] - self.box[1], 1.0)

  @property
  def width(self) -> float:
    return max(self.box[2] - self.box[0], 1.0)

  @property
  def middle(self) -> tuple[float, float]:
    return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2

  @property
  def cut(self) -> bool:
    """The edge of the picture cuts it off, so its size says nothing."""
    return self.box[0] < 2 or self.box[1] < 2 or self.box[2] > PICTURE_W - 2 or self.box[3] > PICTURE_H - 2


def read(output: np.ndarray, low: float = LOW) -> list[Seen]:
  """What the network found, surest first. output: 10 x 136 x 240, see lab/signs/net.py"""
  kinds, ys, xs = np.nonzero(output[:len(KINDS)] > low)
  found = []
  for k, y, x in zip(kinds.tolist(), ys.tolist(), xs.tolist(), strict=True):
    values = [float(v) for v in output[:, y, x]]
    if not all(map(math.isfinite, values)):
      continue
    u, v = (x + 0.5) * CELL, (y + 0.5) * CELL
    left, top, right, bottom = values[6:10]
    box = (max(u - left, 0.0), max(v - top, 0.0), min(u + right, PICTURE_W), min(v + bottom, PICTURE_H))
    lamps = (values[2], values[3], values[4], values[5]) if KINDS[k] == "signal" else (0.0, 0.0, 0.0, 1.0)
    found.append(Seen(KINDS[k], values[k], box, lamps))
  found.sort(key=lambda s: -s.score)
  kept: list[Seen] = []
  for seen in found:
    if all(other.kind != seen.kind or overlap(seen.box, other.box) < 0.4 for other in kept):
      kept.append(seen)
  return kept


GRID = 48                        # a sign's picture is brought to so many rows and columns
BARS = [(middle, half) for middle in np.arange(0.43, 0.58, 0.021) for half in (0.052, 0.073)]  # where the bar may be, and half its height


def _rows(chosen: list[np.ndarray]) -> np.ndarray:
  return np.array([row / row.sum() for row in chosen], np.float32)


_AT = (np.arange(GRID) + 0.5) / GRID
_BAR = _rows([np.abs(_AT - m) <= h for m, h in BARS])
_ABOVE = _rows([(np.abs(_AT - m) > h + 0.025) & (np.abs(_AT - m) <= h + 0.088) & (_AT < m) for m, h in BARS])
_BELOW = _rows([(np.abs(_AT - m) > h + 0.025) & (np.abs(_AT - m) <= h + 0.088) & (_AT > m) for m, h in BARS])


def white_bar(picture: np.ndarray, box: Sequence[float]) -> float:
  """How much a sign looks like DO NOT ENTER: 1 is a white bar across its middle, 0 none. To the network that is a stop sign too, with a score of up to 0.92,
  and they stand at every ramp of a highway. But their bar has a dark gap above and below, exactly where a stop sign has its letters, also when it is blurred.

  picture: brightness, rows and columns. box: left, top, right, bottom in it"""
  height, width = picture.shape
  x = np.clip(box[0] + _AT * (box[2] - box[0]) - 0.5, 0, width - 1.001)
  y = np.clip(box[1] + _AT * (box[3] - box[1]) - 0.5, 0, height - 1.001)
  column, row = x.astype(int), y.astype(int)
  part = picture[row[0]:row[-1] + 2, column[0]:column[-1] + 2].astype(np.float32)
  across, down, column, row = (x - column).astype(np.float32), (y - row).astype(np.float32)[:, None], column - column[0], row - row[0]
  lines = part[row] * (1 - down) + part[row + 1] * down
  sign = lines[:, column] * (1 - across) + lines[:, column + 1] * across

  middle = sign[:, 11:37].mean(1)                                   # the brightness of each row
  dark = float(np.percentile(middle[7:41], 15))                     # the red of the sign
  bar, gaps = _BAR @ middle, np.maximum(_ABOVE @ middle, _BELOW @ middle)
  even = np.percentile(_BAR @ sign[:, 8:40], 15, axis=1)            # a bar is white all the way
  contrast = bar - dark
  bars = np.where(contrast > 6.0, np.minimum(bar, even) - gaps, 0.0) / np.maximum(contrast, 6.0)
  return float(max(bars.max(), 0.0))


def look_for_bars(seen: list[Seen], picture: np.ndarray, matrix: np.ndarray) -> list[Seen]:
  """Tells DO NOT ENTER from stop signs. picture: the brightness of the camera's whole picture, matrix: from Eye.of_camera"""
  scale, left, top = float(matrix[0, 0]), float(matrix[0, 2]), float(matrix[1, 2])
  return [replace(s, bar=white_bar(picture, [scale * v + (left, top)[i % 2] for i, v in enumerate(s.box)]))
          if s.kind == "stopSign" and s.height >= BAR_HEIGHT and not s.cut else s for s in seen]


def overlap(a: Sequence[float], b: Sequence[float]) -> float:
  """Shared area, as a part of the smaller one"""
  w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
  if w <= 0 or h <= 0:
    return 0.0
  return w * h / max(min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])), 1.0)


class Eye:
  """Where something in the picture is on the road."""
  def __init__(self, focal: float = 2648.0, cx: float = 960.0, cy: float = 604.0, height: float = 1.22):
    self.focal, self.cx, self.cy, self.height = focal, cx, cy, height
    self.road_from_view = np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])

  @classmethod
  def of_camera(cls, width: int, height: int, focal: float) -> tuple[Eye, np.ndarray]:
    """For the size of a camera's pictures. Also the matrix from the network's picture to the camera's, for the warp."""
    if width == PICTURE_W + 8:  # the usual sensor: one pixel for one pixel, without the lowest rows
      return cls(focal, width / 2 - 4, height / 2), np.array([[1, 0, 4], [0, 1, 0], [0, 0, 1]], np.float32)
    scale = width / PICTURE_W
    return cls(focal / scale, PICTURE_W / 2, height / 2 / scale), np.array([[scale, 0, 0], [0, scale, 0], [0, 0, 1]], np.float32)

  def on_camera(self, matrix: np.ndarray) -> Eye:
    """The same for the camera's whole picture. matrix: from of_camera"""
    scale = float(matrix[0, 0])
    eye = Eye(self.focal * scale, self.cx * scale + float(matrix[0, 2]), self.cy * scale + float(matrix[1, 2]), self.height)
    eye.road_from_view = self.road_from_view
    return eye

  def aim(self, rpy: Sequence[float]) -> None:
    """The calibration: how the camera is turned against the road, in radians, as in extrinsicsCalibration.rpyCalib"""
    if len(rpy) != 3 or not all(map(math.isfinite, rpy)) or max(map(abs, rpy)) > 0.35:
      return
    (cr, cp, cy), (sr, sp, sy) = np.cos(rpy), np.sin(rpy)
    turn = np.array([[cp * cy, sr * sp * cy - cr * sy, sr * sy + cr * sp * cy],
                     [cp * sy, sr * sp * sy + cr * cy, cr * sp * sy - sr * cy],
                     [-sp, sr * cp, cr * cp]])
    self.road_from_view = turn.T @ np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])  # turn is the device's from the road's

  def beside(self, seen: Seen, distance: float) -> tuple[float, float]:
    """m to the right of straight ahead, and above the road, for something this far away"""
    u, v = seen.middle
    x, y, z = self.road_from_view @ np.array([(u - self.cx) / self.focal, (v - self.cy) / self.focal, 1.0])
    return float(distance * y / x), float(self.height - distance * z / x)

  def picture(self, ahead: float, side: float, up: float) -> tuple[float, float]:
    """The other way round: where in the picture something is"""
    x, y, z = self.road_from_view.T @ np.array([ahead, side, self.height - up])
    return float(self.cx + self.focal * x / z), float(self.cy + self.focal * y / z)


@dataclass(frozen=True)
class Pose:
  """Where the car is and where it points, from its own speed and turning: m on a flat map, radians to the right. In a bend a sign moves across the
  picture much faster than it comes closer, so without this it would be a new one in every picture."""
  x: float = 0.0
  y: float = 0.0
  heading: float = 0.0

  def moved(self, meters: float, turned: float) -> Pose:
    middle = self.heading + turned / 2
    return Pose(self.x + meters * math.cos(middle), self.y + meters * math.sin(middle), self.heading + turned)

  def point(self, ahead, side):
    """The place on the map of something ahead and to the right"""
    c, s = math.cos(self.heading), math.sin(self.heading)
    return self.x + ahead * c - side * s, self.y + ahead * s + side * c

  def view(self, x: float, y: float) -> tuple[float, float]:
    """m ahead and to the right"""
    c, s = math.cos(self.heading), math.sin(self.heading)
    return (x - self.x) * c + (y - self.y) * s, (y - self.y) * c - (x - self.x) * s


@dataclass
class Path:
  """Where the driving model wants to go: m ahead and m to the right"""
  x: np.ndarray = field(default_factory=lambda: np.array([0.0, 200.0]))
  y: np.ndarray = field(default_factory=lambda: np.zeros(2))

  def side(self, distance: float) -> float:
    if len(self.x) < 2:
      return 0.0
    if distance <= self.x[-1]:
      return float(np.interp(distance, self.x, self.y))
    # the plan ends where the car wants to stand: from there on straight, in the direction of its last meters
    return float(self.y[-1]) + self._slope() * (distance - float(self.x[-1]))

  def _slope(self) -> float:
    far = float(self.x[-1])
    before = float(np.interp(max(far - 10.0, 0.0), self.x, self.y))
    return float(np.clip((float(self.y[-1]) - before) / max(min(far, 10.0), 1.0), -0.3, 0.3)) if far > 5.0 else 0.0

  def nearest(self, ahead: float, side: float) -> tuple[float, float]:
    """For something beside the road: m to drive until it is abreast, and m that it is to the right of the path there"""
    if len(self.x) < 2:
      return ahead, side
    x, y = np.asarray(self.x, float), np.asarray(self.y, float)
    beyond = max(ahead + abs(side), float(x[-1])) + 20.0
    x, y = np.r_[x, beyond], np.r_[y, y[-1] + self._slope() * (beyond - x[-1])]
    dx, dy = np.diff(x), np.diff(y)
    length = np.maximum(np.hypot(dx, dy), 1e-6)
    share = np.clip(((ahead - x[:-1]) * dx + (side - y[:-1]) * dy) / length ** 2, 0.0, 1.0)
    off = np.hypot(ahead - x[:-1] - share * dx, side - y[:-1] - share * dy)
    i = int(np.argmin(off))
    right = dx[i] * (side - y[i]) - dy[i] * (ahead - x[i]) >= 0.0
    return float(length[:i].sum() + share[i] * length[i]), float(off[i] if right else -off[i])


@dataclass
class Look:
  at: float                       # the odometer, m
  time: float
  seen: Seen
  pose: Pose
  path: Path
  car: float = math.inf           # m to the car ahead


class Track:
  """One thing, over the pictures in which it was seen."""
  ids = itertools.count(1)

  def __init__(self, look: Look, eye: Eye, mapped: Sequence[float] = ()):
    self.id = next(self.ids)
    self.kind = look.seen.kind
    self.looks = [look]
    self.last = look
    self.evidence = 0.0
    self.lamps = np.array(look.seen.lamps)
    self.red_since: float | None = None
    self.yellow_since: float | None = None
    self.green_at = -math.inf     # when it was last green
    self.place = self.real = self.up = 0.0
    self.ahead = self.side = 0.0  # m from the car at the last look
    self.beside = 0.0             # m to the right of the way that the car takes
    self.on_car: list[bool] = []  # for each look past a car ahead: did it show in that car's body?
    self.proven = 0.0             # how likely its real size is one that a stop sign or traffic light can have
    self.believed = False         # the car was told to stop for it
    self.look(look, eye, mapped, first=True)

  def look(self, look: Look, eye: Eye, mapped: Sequence[float] = (), first: bool = False) -> None:
    """mapped: the places of the map's lights, on the odometer"""
    p = min(max(look.seen.score, 0.02), 0.98)
    self.evidence = min(self.evidence + min(max(math.log(p / (1 - p)) + 0.6, 0.0), HIT_MOST), EVIDENCE_MOST)
    if not first:
      self.looks = [*self.looks[-39:], look]
      self.last = look
      self.lamps = 0.5 * self.lamps + 0.5 * np.array(look.seen.lamps)
    if self.lamp == "red":
      self.red_since = look.time if self.red_since is None else self.red_since
    elif look.seen.lamps[0] < 0.3:
      self.red_since = None
    if self.lamp == "yellow":
      self.yellow_since = look.time if self.yellow_since is None else self.yellow_since
    elif look.seen.lamps[1] < 0.3:
      self.yellow_since = None
    if self.lamp == "green":
      self.green_at = look.time
    if self.kind == "signal" and math.isfinite(look.car):
      side, up = eye.beside(look.seen, max(look.car, 1.0))
      self.on_car = [*self.on_car[-11:], abs(side - look.path.side(look.car)) < ON_CAR[0] and up < ON_CAR[1]]
    self._locate(eye, mapped if self.kind == "signal" else ())

  def missed(self) -> None:
    self.evidence -= MISS

  @property
  def lamp(self) -> str:
    best = int(np.argmax(self.lamps))
    return LAMPS[best] if self.lamps[best] > 0.5 else "other"

  def _locate(self, eye: Eye, mapped: Sequence[float]) -> None:
    """The real size and the place on the road that explain the heights of the boxes best"""
    whole = [k for k in self.looks if not k.seen.cut]
    if whole:
      height = np.array([k.seen.height for k in whole])
      turn = np.array([k.pose.heading for k in whole])
      x, y = np.array([k.pose.x for k in whole]), np.array([k.pose.y for k in whole])
      slope = np.array([eye.beside(k.seen, 1.0)[0] for k in whole])
      cos, sin = np.cos(turn), np.sin(turn)
      error = PIXEL_ERROR[0] + PIXEL_ERROR[1] * height
      weight = (height / error) ** 2 / np.maximum(1.0 / height, 1e-3)  # the nearer, the better known in meters
      weight /= weight.sum()
      far = eye.focal * HEIGHTS[:, None] / height[None]  # for each size that it may have, and each look
      xs, ys = (x + far * (cos - slope * sin)) @ weight, (y + far * (sin + slope * cos)) @ weight
      expected = eye.focal * HEIGHTS[:, None] / np.maximum((xs[:, None] - x) * cos + (ys[:, None] - y) * sin, 1.0)
      misfit = np.minimum(((expected - height[None]) / error[None]) ** 2, 9.0).sum(1) / max(len(whole) / 8.0, 1.0)
      usual = np.exp(-0.5 * (np.log(HEIGHTS / REAL_HEIGHT[self.kind]) / HEIGHT_SPREAD[self.kind]) ** 2)
      chance = np.exp(-0.5 * (misfit - misfit.min())) * ((1 - OTHER_SIZE) * usual / usual.sum() + OTHER_SIZE / len(HEIGHTS))
      if len(mapped):  # nothing else is said about the size: the next junction's light must not be taken for this one
        ahead = (xs - x[-1]) * cos[-1] + (ys - y[-1]) * sin[-1]
        behind = whole[-1].at + ahead[:, None] - np.array(mapped)[None]
        there = ((behind >= MAP_HANGS[0]) & (behind <= MAP_HANGS[1])).any(1) & (HEIGHTS >= LIGHT_HEIGHTS[0]) & (HEIGHTS <= LIGHT_HEIGHTS[1])
        if there.any():
          chance[HEIGHTS > LIGHT_HEIGHTS[1]] /= MAP_NO_GIANT
      chance /= chance.sum()
      low, high = SIGN_HEIGHTS if self.kind == "stopSign" else LIGHT_HEIGHTS
      self.proven = float(chance[(low <= HEIGHTS) & (high >= HEIGHTS)].sum())
      best = int(np.argmax(chance))
      near = slice(max(best - 3, 0), best + 4)
      share = chance[near] / chance[near].sum()
      self.real = float(share @ HEIGHTS[near])
      self.ahead = self.last.pose.view(float(share @ xs[near]), float(share @ ys[near]))[0]
    self.ahead = max(self.ahead, 1.0)
    self.side, self.up = eye.beside(self.last.seen, self.ahead)
    along, self.beside = self.last.path.nearest(self.ahead, self.side)
    self.place = self.last.at + along

  def expects(self, pose: Pose, eye: Eye) -> tuple[float, float, float] | None:
    """Middle and height of the box from here, None once it is out of the picture"""
    ahead, side = pose.view(*self.last.pose.point(self.ahead, self.side))
    if ahead < 3.0:
      return None
    (u, v), h = eye.picture(ahead, side, self.up), self.last.seen.height * self.ahead / ahead
    if not (0 <= u <= PICTURE_W and h / 2 <= v <= PICTURE_H - h / 2):
      return None
    return u, v, h

  @property
  def confirmed(self) -> bool:
    return self.evidence >= CONFIRMED and len(self.looks) >= LOOKS_CONFIRMED

  @property
  def strong(self) -> bool:
    return self.evidence >= STRONG and len(self.looks) >= LOOKS_STRONG

  @property
  def score(self) -> float:
    """What the network usually gives it lately"""
    return float(np.median([k.seen.score for k in self.looks[-8:]]))

  @property
  def faces(self) -> float:
    recent = [k.seen.width / k.seen.height for k in self.looks[-12:] if not k.seen.cut]
    return float(np.median(recent)) if recent else 1.0

  @property
  def readable(self) -> bool:
    """It has been large enough to tell what is written on it, see white_bar"""
    return sum(k.seen.height >= BAR_HEIGHT and not k.seen.cut for k in self.looks) >= 2

  @property
  def no_entry(self) -> bool:
    """A DO NOT ENTER sign"""
    bars = [k.seen.bar > BAR for k in self.looks if k.seen.bar is not None][-BAR_LOOKS:]
    return sum(bars) >= 2 and sum(bars) > len(bars) / 2

  @property
  def tail_light(self) -> bool:
    """It is part of the car ahead. By its size it seemed to hang 100 m away, high above the road"""
    return sum(self.on_car) > len(self.on_car) / 2

  @property
  def turned_yellow(self) -> float:
    """When it did, inf if it isn't yellow or wasn't green before"""
    return self.yellow_since if self.yellow_since is not None and self.yellow_since - self.green_at < WAS_GREEN else math.inf


@dataclass(frozen=True)
class MapStop:
  """One entry of whiskersMapInfo.stops"""
  distance: float
  kind: str
  sure: bool                      # it is there and for our direction, as far as the map can say


@dataclass
class Stop:
  """A place where the car may have to stand"""
  id: int
  kind: str                       # stopSign or signal
  place: float                    # on the odometer
  action: str = "nothing"         # nothing, slow or stop
  lamp: str = "other"
  camera: bool = False            # the camera sees it
  strong: bool = False            # and has for longer
  on_map: bool = False
  sure: bool = False              # the map is
  clear_looks: int = 0            # at the map's place, without seeing anything
  side: float = 0.0
  real: float = 0.0               # m, how large the thing is
  why: str = ""

  @property
  def alone(self) -> bool:
    """Only the camera says so"""
    return self.camera and not self.on_map


@dataclass
class _Line:
  """A stop of the map, remembered between its messages"""
  id: int
  kind: str
  place: float
  sure: bool
  listed: bool = True
  clear_looks: int = 0
  seen: bool = False
  sign: float | None = None  # where the camera had its sign


class Stops:
  def __init__(self, eye: Eye | None = None):
    self.eye = eye if eye is not None else Eye()
    self.tracks: list[Track] = []
    self.lines: list[_Line] = []
    self.stops: list[Stop] = []
    self.paint: float | None = None  # a painted line's place on the odometer, from stop_line.py
    self.ids = itertools.count(1)
    self.known: dict[int, int] = {}  # a track's or line's stop, so that one place keeps its number...
    self.taken: set[int] = set()     # ...and no two have the same one
    self.passed = -math.inf          # the last sign that the car has gone past
    self.looked = -math.inf          # s
    self.red: dict[int, tuple[float, Stop]] = {}  # by number, the lights that the car was told to stop for, and when last

  # *** what comes in ***

  def map(self, stops: Iterable[MapStop], at: float) -> None:
    """The map's list, each time it is new. at: the odometer when it was true"""
    for line in self.lines:
      line.listed = False
    for stop in stops:
      if stop.kind not in KINDS or not math.isfinite(stop.distance):
        continue
      place = at + stop.distance
      same = [n for n in self.lines if not n.listed and n.kind == stop.kind and abs(n.place - place) < 25.0]
      if same:
        line = min(same, key=lambda n: abs(n.place - place))
        if abs(line.place - place) > 8.0:
          line.clear_looks = 0
        line.place, line.sure, line.listed = place, stop.sure, True
      else:
        self.lines.append(_Line(next(self.ids), stop.kind, place, stop.sure))
    self.lines = [n for n in self.lines if n.listed or abs(n.place - at) < 15.0]  # the map drops it at the line itself

  def forget_map(self) -> None:
    self.lines = []

  def look(self, seen: Sequence[Seen], at: float, time: float, speed: float, blocked: float = math.inf, pose: Pose | None = None,
           path: Path | None = None) -> None:
    """One picture. blocked: m to a car ahead that may hide what is behind it. Without a pose the car has always gone straight"""
    self.looked = time
    mapped = [n.place for n in self.lines if n.kind == "signal" and n.place > at - KEEP_BEHIND]
    left, pose, path = list(seen), pose if pose is not None else Pose(at), path if path is not None else Path()
    for track in sorted(self.tracks, key=lambda t: -t.evidence):
      expected = track.expects(pose, self.eye)
      if expected is None:
        continue
      best, best_miss = None, 1.0
      for one in left:
        if one.kind != track.kind:
          continue
        u, v = one.middle
        room = 1.3 * max(expected[2], one.height) + 14.0
        miss = math.hypot(u - expected[0], v - expected[1]) / room + abs(math.log(one.height / expected[2])) / 1.6
        if miss < best_miss:
          best, best_miss = one, miss
      if best is not None:
        left.remove(best)
        track.look(Look(at, time, best, pose, path, blocked), self.eye, mapped)
      elif track.place - at < blocked + 5.0:
        track.missed()
    for one in left:
      if one.score >= SURE and not one.cut:
        self.tracks.append(Track(Look(at, time, one, pose, path, blocked), self.eye, mapped))
    self.tracks = [t for t in self.tracks if self._keep(t, at, time, pose)]
    self._clear_views(at, speed, blocked)

  def _keep(self, track: Track, at: float, time: float, pose: Pose) -> bool:
    if track.place < at - KEEP_BEHIND:
      return False
    if track.expects(pose, self.eye) is None:  # out of the picture: it hasn't gone, unless it was never sure
      return track.confirmed and time - track.last.time < 120.0
    return track.evidence > 0.0 and (time - track.last.time < GONE or (track.strong and time - track.last.time < 2 * GONE))

  def _clear_views(self, at: float, speed: float, blocked: float) -> None:
    for line in self.lines:
      ahead = line.place - at
      if line.kind != "stopSign" or not CLEAR[0] <= ahead <= CLEAR[1] or speed < CLEAR_SPEED or blocked < ahead + 5.0:
        continue
      if any(t.kind == "stopSign" and abs(t.place - line.place) < MATCH + MATCH_SHARE * ahead for t in self.tracks):
        line.clear_looks, line.seen = 0, True
      else:
        line.clear_looks += 1

  # *** what comes out ***

  def update(self, at: float, time: float) -> list[Stop]:
    """Every place where the car may have to stand, nearest first"""
    if time - self.looked > BLIND:  # a sign that was clearly seen stays where it is, but a red light would stay red forever
      self.tracks = [t for t in self.tracks if t.kind == "stopSign" and t.strong]
    used: set[int] = set()
    self.taken = set()
    signs = [n.sign for n in self.lines if n.sign is not None] + \
            [t.place for t in self.tracks if t.kind == "stopSign" and t.strong and not self._plausible_sign(t, on_map=True)]
    self.passed = max([self.passed, *(place for place in signs if place < at)])
    stops = [self._map_sign(line, at, used) for line in self.lines if line.kind == "stopSign"]
    for track in self.tracks:
      if track.kind == "stopSign" and track.id not in used and track.confirmed:
        stops.append(self._camera_sign(track, at))
    stops += self._lights(at, time)
    self._keep_numbers(stops, at)
    self._to_paint(stops, at)
    stops = [s for s in stops if s.place > at - KEEP_BEHIND]
    self.stops = sorted(stops, key=lambda s: s.place)
    return self.stops

  def _to_paint(self, stops: list[Stop], at: float) -> None:
    """A painted line says better where to stand, but hardly ever farther than planned: one that is wrong can't make the car roll into the junction"""
    if self.paint is None or self.paint < at:
      return
    for stop in stops:
      if stop.action == "stop" and -PAINT_FARTHER[stop.kind] < stop.place - (self.paint - BUMPER) < PAINT_NEARER[stop.kind]:
        stop.place, stop.why = self.paint - BUMPER, stop.why + ", painted line"

  def _keep_numbers(self, stops: list[Stop], at: float) -> None:
    """Lights join and part as the car comes closer, and a lost track starts again: the stop is still the one that the car may be braking for"""
    now, before = {s.id for s in stops}, {s.id: s for s in self.stops}
    for stop in stops:
      if stop.id in before:
        continue
      gone = [s for s in before.values() if s.kind == stop.kind and s.id not in now and abs(s.place - stop.place) < 10.0 + 0.15 * max(stop.place - at, 0.0)]
      if gone:
        old = min(gone, key=lambda s: abs(s.place - stop.place)).id
        self.known = {k: old if v == stop.id else v for k, v in self.known.items()}
        now.add(old)
        stop.id = old

  def _number(self, *keys: int) -> int:
    """The same number for the same place, whether the map or the camera had it first"""
    number = next((self.known[k] for k in keys if k in self.known and self.known[k] not in self.taken), None)
    if number is None:
      number = next(self.ids)
    self.taken.add(number)
    if len(self.known) > 500:
      self.known = {}
    for key in keys:
      self.known[key] = number
    return number

  def _plausible_sign(self, track: Track, on_map: bool) -> str:
    """Empty if it can be a stop sign for this car, else why not"""
    ahead = max(track.place - track.last.at, 1.0)
    if track.no_entry:
      return "do not enter"
    if track.faces < (SIGN_FACES_MAP if on_map else SIGN_FACES):
      return "turned away"
    if not on_map and track.faces > OVAL[0] and track.real > OVAL[1]:
      return "not a stop sign's shape"
    if not on_map and track.score < (SURE if track.believed else SIGN_SCORE):
      return "not clear enough"
    if track.proven < (PROVEN_MAP if on_map or track.believed else PROVEN_SIGN):
      return "wrong size" if track.proven < 0.1 else "size not clear yet"
    if not SIGN_UP[0] - UP_GRADE * ahead <= track.up <= SIGN_UP[1] + UP_GRADE * ahead:
      return "wrong height"
    if track.believed and ahead < BELIEVED_NEAR:
      return ""
    if not on_map and not track.believed and track.beside > SIGN_SIDE_ALONE + ALONE_ERROR * ahead:
      return "beside another road"
    more = BELIEVED_SIDE if track.believed else 0.0
    if not SIGN_SIDE[0] - (SIDE_ERROR * ahead if on_map else 0.0) - more <= track.beside <= \
           (SIGN_SIDE_MAP if on_map else SIGN_SIDE[1]) + SIDE_ERROR * ahead + more:
      right = any(o is not track and o.kind == "stopSign" and o.confirmed and abs(o.place - track.place) < 12.0 and
                  o.beside > 0.0 for o in self.tracks)
      if not (right and track.beside > -14.0):
        return "beside another road"
    return ""

  def _map_sign(self, line: _Line, at: float, used: set[int]) -> Stop:
    ahead = line.place - at
    near = [t for t in self.tracks if t.kind == "stopSign" and t.id not in used and
            (abs(t.place - SIGN_TO_LINE - line.place) < MATCH + MATCH_SHARE * max(ahead, 0.0) or
             (line.sign is not None and abs(t.place - line.sign) < MATCH))]  # it keeps the sign that it once had, however far off the map's point is
    here = [t for t in near if t.confirmed and not self._plausible_sign(t, on_map=True)]
    track = max(here, key=lambda t: t.evidence, default=None)
    stop = Stop(self._number(-line.id, *(() if track is None else (track.id,))), "stopSign", line.place, on_map=True, sure=line.sure,
                clear_looks=line.clear_looks)
    if track is not None:
      used.update(t.id for t in near)
      line.seen, line.clear_looks, line.sign = True, 0, track.place
      stop.camera, stop.strong, stop.side, stop.real = True, track.strong, track.beside, track.real
      # the map's points are off by many meters, the camera's place gets better with every look
      camera = CAMERA_ERROR[0] + CAMERA_ERROR[1] * max(track.place - track.last.at, 0.0)
      share = MAP_ERROR ** 2 / (MAP_ERROR ** 2 + camera ** 2)
      stop.place = share * (track.place - SIGN_TO_LINE) + (1 - share) * line.place
      stop.action, stop.why = "stop", "map and camera"
    elif (line.sign is not None and line.sign < at) or 0.0 < line.place - self.passed < ONE_SIGN:
      stop.why = "its sign is behind us"  # the map's point lies farther on than the sign
    elif line.sure and line.clear_looks >= CLEAR_LOOKS and not line.seen:
      stop.action, stop.why = "slow", "on the map, but the camera sees no sign"
    elif line.sure:
      stop.action, stop.why = "stop", "map"
    else:
      stop.why = "the map isn't sure"
    return stop

  def _camera_sign(self, track: Track, at: float) -> Stop:
    stop = Stop(self._number(track.id), "stopSign", track.place - SIGN_TO_LINE, camera=True, strong=track.strong, side=track.beside, real=track.real)
    why = self._plausible_sign(track, on_map=False)
    if why:
      stop.why = why
    elif not track.strong:
      stop.why = "not sure yet"
    elif not track.believed and (stop.place - at > REACH or not track.readable):  # 0.75 m are 18 pixels from 110 m away
      stop.why = "far away"
    else:
      stop.action, stop.why = "stop", "camera"
      track.believed = True
    return stop

  def _lights(self, at: float, time: float) -> list[Stop]:
    """One entry for each junction with lights that the camera sees or the map has"""
    lights = [t for t in self.tracks if t.kind == "signal" and t.confirmed and not t.tail_light and
              t.up >= LIGHT_UP - UP_GRADE * max(t.place - t.last.at, 0.0) and
              (t.believed or abs(t.beside) < LIGHT_SIDE + 0.06 * max(t.place - at, 0.0))]  # behind a bend they seem to hang beside the road
    groups: list[list[Track]] = []
    for track in sorted(lights, key=lambda t: t.place):
      mine = [g for i, g in enumerate(groups) if any(self._one_arm(track, t) for t in g) or (
              i == len(groups) - 1 and track.place - np.mean([t.place for t in g]) < LIGHT_TOGETHER + 0.15 * max(track.place - at, 0.0))]
      groups = [g for g in groups if g not in mine] + [[*itertools.chain(*mine), track]]
    out, lines = [], [n for n in self.lines if n.kind == "signal"]
    for group in sorted(groups, key=lambda g: all(t.lamp == "other" for t in g)):  # lit ones choose first: the unlit are often another road's
      lit = [t for t in group if t.lamp != "other"] or group  # the backs of the other direction's lights hang nearer
      place = self._before(lit)
      # from afar its boxes are too high, and it seems to be nearer than it is: up to 75 m at 240 m
      line = min((n for n in lines if -20.0 - MATCH_FAR[1] * max(n.place - at - MATCH_FAR[0], 0.0) < place + LIGHT_TO_LINE - n.place
                  < 45.0 + MATCH_SHARE * max(place - at, 0.0)),
                 key=lambda n: abs(n.place - place), default=None)
      if line is not None:
        lines.remove(line)
      stop = Stop(self._number(*(() if line is None else (-line.id,)), *(t.id for t in group)), "signal", place, camera=True,
                  strong=any(t.strong for t in group), on_map=line is not None, sure=line is not None and line.sure,
                  side=min((t.beside for t in group), key=abs), real=float(np.median([t.real for t in group])))
      if line is not None:  # the lights may hang far behind a wide junction, and the map's point may be its middle: whichever comes first
        stop.place = min(place, line.place - MAP_LIGHT_TO_LINE)
      self._judge_light(stop, group, line, at, time)
      if stop.action == "stop" and stop.lamp == "red":  # is it a turning lane's, with a green one over ours, or one that isn't red yet?
        side = min(abs(t.beside) for t in group if t.lamp == "red")
        if side > OTHER_LANE and any(t.lamp in ("green", "yellow") and t.turned_yellow == math.inf and abs(t.beside) < side and
                                     -20.0 < t.place - stop.place - LIGHT_TO_LINE < SAME_JUNCTION for t in lights):
          stop.action, stop.why = "nothing", "red for another lane"
        elif self._green_is_nearer(group, at):
          stop.action, stop.why = "nothing", "red for another road"
      out.append(stop)
    for line in lines:
      out.append(Stop(self._number(-line.id), "signal", line.place, on_map=True, sure=line.sure, why="no light seen"))
    self._still_red(out, at, time)
    return out

  def _green_is_nearer(self, group: list[Track], at: float) -> bool:
    """Is a clearly lit green one over our way at least as tall in the picture as every red one here? Then the red ones can't hang nearer, wherever their
    size seems to put them: they are the same junction's, for another lane or road. At night the dim ones across it seemed 70 m nearer than ours."""
    red = [t for t in group if t.lamp == "red" and t.strong]
    if not red:
      return False
    tall, near = max(t.last.seen.height for t in red), min(t.place for t in red)
    for t in self.tracks:
      if t.kind == "signal" and t.lamp == "green" and t.last.seen.lamps[2] > GREEN_SURE and t.strong and t.score >= LIGHT_SCORE and \
         LIGHT_FACES_US <= t.faces <= LIGHT_SHAPE[1] and t.place > near and t.last.seen.height >= tall and \
         all(abs(t.last.time - r.last.time) < 0.3 for r in red):
        ahead = max(near - at, 1.0)  # where it hangs if it is at the red ones' place
        if abs(t.beside) * ahead / max(t.place - at, 1.0) < LIGHT_SIDE + 0.06 * ahead:
          return True
    return False

  @staticmethod
  def _one_arm(a: Track, b: Track) -> bool:
    """Do these two lit lamps hang side by side?"""
    if "other" in (a.lamp, b.lamp) or abs(a.last.time - b.last.time) > 0.3:
      return False
    high, low = sorted((a.last.seen.height, b.last.seen.height), reverse=True)
    return high <= ROW_SIZE * low and abs(a.last.seen.middle[1] - b.last.seen.middle[1]) <= ROW_UP * low

  def _still_red(self, stops: list[Stop], at: float, time: float) -> None:
    """A light doesn't stop being red because one look can't tell: only another color ends it at once"""
    for stop in stops:
      if stop.action == "stop":
        self.red = {n: r for n, r in self.red.items() if n != stop.id and abs(r[1].place - stop.place) > MATCH + MATCH_SHARE * max(stop.place - at, 0.0)}
        self.red[stop.id] = time, stop
    for number, (since, red) in list(self.red.items()):
      if since == time:
        continue
      near = [s for s in stops if abs(s.place - red.place) < MATCH + MATCH_SHARE * max(red.place - at, 0.0)]
      over = any(s.lamp in ("green", "yellow") or s.why.startswith("red for another") for s in near)
      if over or time - since > STILL_RED or red.place < at - KEEP_BEHIND:
        del self.red[number]
        continue
      stop = next((s for s in near if s.id == number), min(near, key=lambda s: abs(s.place - red.place), default=None))
      if stop is None:
        stop = Stop(number, "signal", red.place, camera=True, strong=red.strong, on_map=red.on_map, sure=red.sure, side=red.side, real=red.real)
        stops.append(stop)
      for other in stops:
        if other is not stop and other.id == number:  # the lights that had it are now taken for another place
          other.id = next(self.ids)
          self.known = {k: other.id if v == number else v for k, v in self.known.items()}
      stop.id, stop.place, stop.action, stop.lamp, stop.why = number, red.place, "stop", red.lamp, "red a moment ago"

  @staticmethod
  def _clear_lights(stop: Stop, lit: list[Track]) -> list[Track]:
    """Those that certainly are traffic lights"""
    # a crossing's red hand can have been believed beside our own red light, which has turned green since: so that alone doesn't help it
    ours = [t for t in lit if stop.on_map or abs(t.beside) < LIGHT_SIDE_ALONE + ALONE_ERROR * max(t.place - t.last.at, 0.0) + BELIEVED_SIDE * t.believed]
    blur = LIGHT_BLUR if stop.on_map else 0.0
    return [t for t in ours if (t.strong or (stop.on_map and t.evidence >= STRONG_MAP and len(t.looks) >= LOOKS_STRONG)) and
            t.proven >= (PROVEN_MAP if stop.on_map or t.believed else PROVEN_LIGHT) and
            t.score >= (LIGHT_SCORE_MAP if stop.on_map or t.believed else LIGHT_SCORE) and
            LIGHT_SHAPE[0] <= t.faces <= LIGHT_SHAPE[1] + blur / t.last.seen.height]

  @staticmethod
  def _before(lights: list[Track]) -> float:
    """Where to stand for them"""
    return float(np.average([t.place for t in lights], weights=[t.evidence for t in lights])) - LIGHT_TO_LINE

  @staticmethod
  def _stop_for(stop: Stop, clear: list[Track], line: _Line | None) -> None:
    """The place comes from the lights that it stops for: others on the same arm may seem 100 m farther on while their size isn't clear. Of those it
    takes the middle one, so that one that is larger than usual, with five lamps, can't make it seem 60 m nearer than it is."""
    stop.action, stop.place = "stop", statistics.median_low([t.place for t in clear]) - LIGHT_TO_LINE
    if line is not None:  # neither knows it better than the other. From afar that is the middle of both, and there is time to correct it. In the end
      nearer, farther = sorted((stop.place, line.place - MAP_LIGHT_TO_LINE))  # the nearer one counts: a stop some meters early, not in the junction
      share = float(np.interp(nearer - clear[0].last.at, (NEARER_COUNTS, 2 * NEARER_COUNTS), (0.0, 0.5)))
      stop.place = nearer + share * (farther - nearer)
    for track in clear:
      track.believed = True

  @staticmethod
  def _judge_light(stop: Stop, group: list[Track], line: _Line | None, at: float, time: float) -> None:
    lamps = {t.lamp for t in group}
    red = [t for t in group if t.lamp == "red" and t.red_since is not None]
    if "green" in lamps:
      stop.lamp, stop.why = "green", RED_AND_GREEN if red else "green"
    elif red:
      stop.lamp = "red"
      seconds = time - min(t.red_since for t in red if t.red_since is not None)
      clear = Stops._clear_lights(stop, red)
      if seconds < RED_SECONDS or not clear:
        stop.why = "not sure yet"
      elif stop.place - at > REACH and not any(t.believed for t in clear):
        stop.why = "far away"
      else:
        Stops._stop_for(stop, clear, line)
        stop.why = "red, map and camera" if stop.on_map else "red, camera"
    elif "yellow" in lamps:
      stop.lamp, stop.why = "yellow", "yellow"
      # it will be red before the car is there. seen_stops.py doesn't begin a stop that would take hard braking: then the car is through in time
      clear = Stops._clear_lights(stop, [t for t in group if time - t.turned_yellow >= YELLOW_SECONDS])
      if clear and stop.place - at <= REACH:
        nearest = stop.place
        Stops._stop_for(stop, clear, line)
        if line is not None:  # whether the car can still stop is decided now, once: with the middle of both it stood in the junction
          stop.place = min(stop.place, nearest)
        stop.why = "turned yellow, map and camera" if stop.on_map else "turned yellow, camera"
    else:
      stop.why = "color not clear"
