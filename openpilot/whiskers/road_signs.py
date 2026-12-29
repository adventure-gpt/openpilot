"""Stop signs and traffic lights that the road camera sees, joined with what the map says (WhiskersPilot). docs/whiskerspilot/ROAD-SIGNS.md

signsd gives this the output of a small network a few times a second. Three steps, all here, so that the lab judges exactly what the 3X runs:

* read() and Eye: the network's output becomes things with a place: how far, how far to the side, how high above the road.
* Track: one thing over many pictures. A real sign grows as the car comes closer in the way that something of a stop sign's size, standing still at
  one place, must. That gives its real size and place, and leaves out red octagons that are something else, such as the small one on a yellow
  "stop ahead" sign or one on a truck.
* Stops.update(): camera and map together, one entry for each place where the car may have to stand, with what to do about it.

What to do, and why it is safe to be wrong:
                                   camera sees it         not yet              had a clear view of nothing
  stop sign the map is sure of     stop                   stop                 slow down (the map may be wrong, so may the camera)
  stop sign the map expects        stop                   nothing              nothing
  nothing on the map               stop, marked "alone"
  a light, on the map or not       stop at red only, marked "alone" without the map; green, both colors at once and unclear do nothing
Nothing here brakes: seen_stops.py does, and only as far as its setting allows. "Nothing" always means that the driving model decides, as before.
"""
from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np

# the network's picture and output, lab/signs/net.py
INPUT_W, INPUT_H = 960, 544      # six planes of this size, made of a picture twice as wide and high
PICTURE_W, PICTURE_H = 2 * INPUT_W, 2 * INPUT_H
CELL = 8                         # pixels of that picture for each cell of the output
KINDS = ("stopSign", "signal")
LAMPS = ("red", "yellow", "green", "other")

LOW = 0.25                       # less than this isn't looked at...
SURE = 0.45                      # ...and a new track needs this
REAL_HEIGHT = {"stopSign": 0.75, "signal": 1.05}  # m: 30 inch, and three 12 inch lamps
HEIGHT_SPREAD = {"stopSign": 0.16, "signal": 0.22}  # of its logarithm: 36 inch signs, 8 inch lamps, backplates
HEIGHTS = np.exp(np.linspace(math.log(0.2), math.log(3.2), 57))
OTHER_SIZE = 0.5                 # how likely it is something of any size instead, before it was seen from two places
PIXEL_ERROR = (1.5, 0.05)        # of a box's height: pixels, and a share of it

GONE = 1.2                       # s without being seen where it should be, after which a track ends
CONFIRMED, STRONG = 4.0, 7.5     # evidence, see Track.look
LOOKS_CONFIRMED, LOOKS_STRONG = 3, 5
HIT_MOST, MISS = 2.2, 0.9
EVIDENCE_MOST = 12.0
REACH = 130.0                    # m, nothing farther than this is acted on
SIGN_HEIGHTS = (0.5, 1.15)       # m, the real size that a stop sign can have
SIGN_FACES = 0.78                # width to height, less is turned away by more than some 40 degrees: it is for another road
SIGN_FACES_MAP = 0.6             # with the map saying that there is one
SIGN_SIDE = (-4.8, 11.0)         # m to the right of the car's path. One that faces us this close on the left is on a median: where there is none,
                                 # that is the oncoming lane. Farther left only with another one on the right
SIDE_ERROR = 0.025               # and this much more for each meter ahead, but on the left only where the map has a stop sign as well: from far away
                                 # one across the road would pass for one on a median
PROVEN, PROVEN_MAP = 0.9, 0.5    # how sure its real size has to be, from how it grew while the car moved
LIGHT_HEIGHTS = (0.5, 2.0)       # m
SIGN_UP = (0.8, 5.0)             # m of its middle above the road, and
UP_GRADE = 0.06                  # this much more either way for each meter ahead, for hills
LIGHT_UP = 2.2                   # m: brake lights are lower
LIGHT_SIDE = 9.0                 # m to either side of the car's path
LIGHT_TOGETHER = 14.0            # m, lights this close together are for one junction

MATCH = 16.0                     # m between the map's place and the camera's, and
MATCH_SHARE = 0.25               # this much more for each meter ahead
SIGN_TO_LINE = 2.0               # m that the stop line lies before the sign, without better knowledge
LIGHT_TO_LINE = 16.0             # m before the light
BUMPER = 2.5                     # m from the camera to the bumper and a little: how far before a painted line the camera should stand
PAINT_NEARER = {"stopSign": 8.0, "signal": 14.0}  # m, a line this much nearer than the planned place is the one that belongs to it
CLEAR = (18.0, 45.0)             # m, a sign at this distance is large enough and still in the picture
CLEAR_LOOKS = 7                  # that many looks at the place without a sign contradict the map
CLEAR_SPEED = 1.5                # m/s
RED_SECONDS = 0.6                # of red before it counts
KEEP_BEHIND = 6.0                # m that a passed stop is still told, for the log


@dataclass(frozen=True)
class Seen:
  """One thing in one picture. The box is left, top, right, bottom in the picture of PICTURE_W x PICTURE_H."""
  kind: str
  score: float
  box: tuple[float, float, float, float]
  lamps: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)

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
    return self.box[0] < 2 or self.box[1] < 2 or self.box[2] > PICTURE_W - 2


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
    if width == PICTURE_W + 8:  # the usual sensor: one pixel for one pixel, without the lowest rows, which show the road close by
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
    self.road_from_view = turn @ np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])

  def beside(self, seen: Seen, distance: float) -> tuple[float, float]:
    """m to the right of straight ahead, and above the road, for something this far away"""
    u, v = seen.middle
    x, y, z = self.road_from_view @ np.array([(u - self.cx) / self.focal, (v - self.cy) / self.focal, 1.0])
    return float(distance * y / x), float(self.height - distance * z / x)


@dataclass
class Look:
  at: float                       # the odometer, m
  time: float
  seen: Seen


class Track:
  """One thing, over the pictures in which it was seen."""
  ids = itertools.count(1)

  def __init__(self, look: Look, eye: Eye):
    self.id = next(self.ids)
    self.kind = look.seen.kind
    self.looks = [look]
    self.last = look
    self.evidence = 0.0
    self.lamps = np.array(look.seen.lamps)
    self.red_since: float | None = None
    self.place = self.real = self.side = self.up = 0.0
    self.proven = 0.0             # how likely its real size is one that a stop sign or traffic light can have
    self.look(look, eye, first=True)

  def look(self, look: Look, eye: Eye, first: bool = False) -> None:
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
    self._locate(eye)

  def missed(self) -> None:
    self.evidence -= MISS

  @property
  def lamp(self) -> str:
    best = int(np.argmax(self.lamps))
    return LAMPS[best] if self.lamps[best] > 0.5 else "other"

  def _locate(self, eye: Eye) -> None:
    """The real size and the place on the road that explain the heights of the boxes best"""
    whole = [k for k in self.looks if not k.seen.cut]
    if whole:
      at = np.array([k.at for k in whole])
      height = np.array([k.seen.height for k in whole])
      error = PIXEL_ERROR[0] + PIXEL_ERROR[1] * height
      weight = (height / error) ** 2 / np.maximum(1.0 / height, 1e-3)  # the nearer, the better known in meters
      places = (at[None] + eye.focal * HEIGHTS[:, None] / height[None]) @ (weight / weight.sum())
      expected = eye.focal * HEIGHTS[:, None] / np.maximum(places[:, None] - at[None], 1.0)
      misfit = np.minimum(((expected - height[None]) / error[None]) ** 2, 9.0).sum(1) / max(len(whole) / 8.0, 1.0)
      usual = np.exp(-0.5 * (np.log(HEIGHTS / REAL_HEIGHT[self.kind]) / HEIGHT_SPREAD[self.kind]) ** 2)
      chance = np.exp(-0.5 * (misfit - misfit.min())) * ((1 - OTHER_SIZE) * usual / usual.sum() + OTHER_SIZE / len(HEIGHTS))
      chance /= chance.sum()
      low, high = SIGN_HEIGHTS if self.kind == "stopSign" else LIGHT_HEIGHTS
      self.proven = float(chance[(low <= HEIGHTS) & (high >= HEIGHTS)].sum())
      best = int(np.argmax(chance))
      near = slice(max(best - 3, 0), best + 4)
      share = chance[near] / chance[near].sum()
      self.real, self.place = float(share @ HEIGHTS[near]), float(share @ places[near])
    self.side, self.up = eye.beside(self.last.seen, max(self.place - self.last.at, 1.0))

  def expects(self, at: float, eye: Eye) -> tuple[float, float, float] | None:
    """Middle and height of the box from here, None once it is out of the picture"""
    before, ahead = max(self.place - self.last.at, 1.0), self.place - at
    if ahead < 3.0:
      return None
    grow = before / ahead
    u, v = self.last.seen.middle
    horizon = eye.cy  # good enough over the few meters between two looks
    u, v, h = eye.cx + (u - eye.cx) * grow, horizon + (v - horizon) * grow, self.last.seen.height * grow
    if not (0 <= u <= PICTURE_W and h / 2 <= v <= PICTURE_H):
      return None
    return u, v, h

  @property
  def confirmed(self) -> bool:
    return self.evidence >= CONFIRMED and len(self.looks) >= LOOKS_CONFIRMED

  @property
  def strong(self) -> bool:
    return self.evidence >= STRONG and len(self.looks) >= LOOKS_STRONG

  @property
  def faces(self) -> float:
    recent = [k.seen.width / k.seen.height for k in self.looks[-12:] if not k.seen.cut]
    return float(np.median(recent)) if recent else 1.0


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
    far = float(self.x[-1])
    before = float(np.interp(max(far - 10.0, 0.0), self.x, self.y))
    slope = (float(self.y[-1]) - before) / max(min(far, 10.0), 1.0) if far > 5.0 else 0.0
    return float(self.y[-1]) + float(np.clip(slope, -0.3, 0.3)) * (distance - far)


class Stops:
  def __init__(self, eye: Eye | None = None):
    self.eye = eye if eye is not None else Eye()
    self.tracks: list[Track] = []
    self.lines: list[_Line] = []
    self.stops: list[Stop] = []
    self.paint: float | None = None  # a painted line's place on the odometer, from stop_line.py
    self.ids = itertools.count(1)
    self.known: dict[int, int] = {}  # a track's or line's stop, so that one place keeps its number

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

  def look(self, seen: Sequence[Seen], at: float, time: float, speed: float, blocked: float = math.inf) -> None:
    """One picture. blocked: m to a car ahead that may hide what is behind it"""
    left = list(seen)
    for track in sorted(self.tracks, key=lambda t: -t.evidence):
      expected = track.expects(at, self.eye)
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
        track.look(Look(at, time, best), self.eye)
      elif track.place - at < blocked + 5.0:
        track.missed()
    for one in left:
      if one.score >= SURE and not one.cut:
        self.tracks.append(Track(Look(at, time, one), self.eye))
    self.tracks = [t for t in self.tracks if self._keep(t, at, time)]
    self._clear_views(at, speed, blocked)

  def _keep(self, track: Track, at: float, time: float) -> bool:
    if track.place < at - KEEP_BEHIND:
      return False
    if track.expects(at, self.eye) is None:  # out of the picture: it hasn't gone, unless it was never sure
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

  def update(self, at: float, time: float, path: Path | None = None) -> list[Stop]:
    """Every place where the car may have to stand, nearest first"""
    path = path if path is not None else Path()
    used: set[int] = set()
    stops = [self._map_sign(line, at, path, used) for line in self.lines if line.kind == "stopSign"]
    for track in self.tracks:
      if track.kind == "stopSign" and track.id not in used and track.confirmed:
        stops.append(self._camera_sign(track, at, path))
    stops += self._lights(at, time, path)
    self._to_paint(stops, at)
    stops = [s for s in stops if s.place > at - KEEP_BEHIND]
    self.stops = sorted(stops, key=lambda s: s.place)
    return self.stops

  def _to_paint(self, stops: list[Stop], at: float) -> None:
    """A painted line says better where to stand, but only ever nearer than planned: one that is wrong can't make the car roll into the junction"""
    if self.paint is None or self.paint < at:
      return
    for stop in stops:
      if stop.action == "stop" and 0.0 < stop.place - (self.paint - BUMPER) < PAINT_NEARER[stop.kind]:
        stop.place, stop.why = self.paint - BUMPER, stop.why + ", painted line"

  def _number(self, *keys: int) -> int:
    """The same number for the same place, whether the map or the camera had it first"""
    number = next((self.known[k] for k in keys if k in self.known), None)
    if number is None:
      number = next(self.ids)
    if len(self.known) > 500:
      self.known = {}
    for key in keys:
      self.known[key] = number
    return number

  def _plausible_sign(self, track: Track, at: float, path: Path, on_map: bool) -> str:
    """Empty if it can be a stop sign for this car, else why not"""
    ahead = max(track.place - track.last.at, 1.0)
    side = track.side - path.side(max(track.place - at, 0.0))
    if track.faces < (SIGN_FACES_MAP if on_map else SIGN_FACES):
      return "turned away"
    if track.proven < (PROVEN_MAP if on_map else PROVEN):
      return "wrong size" if track.proven < 0.1 else "size not clear yet"
    if not SIGN_UP[0] - UP_GRADE * ahead <= track.up <= SIGN_UP[1] + UP_GRADE * ahead:
      return "wrong height"
    if not SIGN_SIDE[0] - (SIDE_ERROR * ahead if on_map else 0.0) <= side <= SIGN_SIDE[1] + 2 * SIDE_ERROR * ahead:
      right = any(o is not track and o.kind == "stopSign" and o.confirmed and abs(o.place - track.place) < 12.0 and
                  o.side - path.side(max(o.place - at, 0.0)) > 0.0 for o in self.tracks)
      if not (right and side > -14.0):
        return "beside another road"
    return ""

  def _map_sign(self, line: _Line, at: float, path: Path, used: set[int]) -> Stop:
    ahead = line.place - at
    near = [t for t in self.tracks if t.kind == "stopSign" and t.id not in used and
            abs(t.place - SIGN_TO_LINE - line.place) < MATCH + MATCH_SHARE * max(ahead, 0.0)]
    here = [t for t in near if t.confirmed and not self._plausible_sign(t, at, path, on_map=True)]
    track = max(here, key=lambda t: t.evidence, default=None)
    stop = Stop(self._number(-line.id, *(() if track is None else (track.id,))), "stopSign", line.place, on_map=True, sure=line.sure,
                clear_looks=line.clear_looks)
    if track is not None:
      used.update(t.id for t in near)
      line.seen, line.clear_looks = True, 0
      stop.camera, stop.strong, stop.side, stop.real = True, track.strong, track.side, track.real
      # the map's points are off by many meters, the camera's place gets better with every look
      share = float(np.interp(track.place - track.last.at, [15.0, 60.0], [0.85, 0.3]))
      stop.place = share * (track.place - SIGN_TO_LINE) + (1 - share) * line.place
      stop.action, stop.why = "stop", "map and camera"
    elif line.sure and line.clear_looks >= CLEAR_LOOKS and not line.seen:
      stop.action, stop.why = "slow", "on the map, but the camera sees no sign"
    elif line.sure:
      stop.action, stop.why = "stop", "map"
    else:
      stop.why = "the map isn't sure"
    return stop

  def _camera_sign(self, track: Track, at: float, path: Path) -> Stop:
    stop = Stop(self._number(track.id), "stopSign", track.place - SIGN_TO_LINE, camera=True, strong=track.strong, side=track.side, real=track.real)
    why = self._plausible_sign(track, at, path, on_map=False)
    if why:
      stop.why = why
    elif not track.strong:
      stop.why = "not sure yet"
    elif stop.place - at > REACH:
      stop.why = "far away"
    else:
      stop.action, stop.why = "stop", "camera"
    return stop

  def _lights(self, at: float, time: float, path: Path) -> list[Stop]:
    """One entry for each junction with lights that the camera sees or the map has"""
    lights = [t for t in self.tracks if t.kind == "signal" and t.confirmed and
              t.up >= LIGHT_UP - UP_GRADE * max(t.place - t.last.at, 0.0) and
              abs(t.side - path.side(max(t.place - at, 0.0))) < LIGHT_SIDE + 0.06 * max(t.place - at, 0.0)]
    groups: list[list[Track]] = []
    for track in sorted(lights, key=lambda t: t.place):
      if groups and track.place - np.mean([t.place for t in groups[-1]]) < LIGHT_TOGETHER + 0.15 * max(track.place - at, 0.0):
        groups[-1].append(track)
      else:
        groups.append([track])
    out, lines = [], [n for n in self.lines if n.kind == "signal"]
    for group in groups:
      place = float(np.average([t.place for t in group], weights=[t.evidence for t in group])) - LIGHT_TO_LINE
      line = min((n for n in lines if -20.0 < place + LIGHT_TO_LINE - n.place < 45.0 + MATCH_SHARE * max(place - at, 0.0)),
                 key=lambda n: abs(n.place - place), default=None)
      if line is not None:
        lines.remove(line)
      stop = Stop(self._number(*(() if line is None else (-line.id,)), *(t.id for t in group)), "signal", place, camera=True,
                  strong=any(t.strong for t in group), on_map=line is not None, sure=line is not None and line.sure,
                  side=min((t.side for t in group), key=abs), real=float(np.median([t.real for t in group])))
      if line is not None:  # the map's point is the line or the middle of the junction: whichever comes first
        stop.place = min(place, line.place) if abs(place - line.place) < 25.0 else place
      self._judge_light(stop, group, at, time)
      out.append(stop)
    for line in lines:
      out.append(Stop(self._number(-line.id), "signal", line.place, on_map=True, sure=line.sure, why="no light seen"))
    return out

  @staticmethod
  def _judge_light(stop: Stop, group: list[Track], at: float, time: float) -> None:
    lamps = {t.lamp for t in group}
    red = [t for t in group if t.lamp == "red" and t.red_since is not None]
    if "green" in lamps:
      stop.lamp, stop.why = "green", "red and green" if red else "green"
    elif red:
      stop.lamp = "red"
      seconds = time - min(t.red_since for t in red if t.red_since is not None)
      if seconds < RED_SECONDS or not any(t.strong and t.proven >= (PROVEN_MAP if stop.on_map else PROVEN) for t in red):
        stop.why = "not sure yet"
      elif stop.place - at > REACH:
        stop.why = "far away"
      else:
        stop.action, stop.why = "stop", "red, map and camera" if stop.on_map else "red, camera"
    elif "yellow" in lamps:
      stop.lamp, stop.why = "yellow", "yellow"
    else:
      stop.why = "color not clear"
