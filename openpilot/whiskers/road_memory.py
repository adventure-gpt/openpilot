"""What the car remembers of the roads it has driven: a digital twin of each, that gets better with every drive (WhiskersPilot).

It learns roads, not trips and not people. A road is a line driven in one direction, in steps of 10 m, and everything seen there on any drive counts for
it: how fast, how the road bends, where the car sits between the lines, where it stops, what is rough, where WhiskersPilot was slow or cut a corner.
So a route that comes back is known as a whole, a new route is known where it uses roads of old ones, and no destination is ever needed.

  Pass      one drive along some road, thinned to 10 m. What was seen, never changed afterwards
  Road      the line that the passes over it have in common
  Memory    all of both. Made by adding passes; leaving a drive out again means adding the others anew
  Evidence  what the passes over one road have in common. Counts, not verdicts: how many drove there, and in how many it was so
  Follower  while driving: which remembered road the car is on, and what lies ahead as long as it is clear where the way goes

What the map says is kept beside it, as Facts, and never mixed in: a stop sign on the map is not a stop that was seen, and the other way around.

Numbers only: no names, no drivers, no time of day. It does hold where the car goes, so its file stays in a folder that nothing uploads, see folder().
Needs numpy and nothing else, so that the PC, the server and the 3X run the same code. docs/whiskerspilot/ROAD-MEMORY.md is the guide.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from itertools import pairwise
from pathlib import Path

import numpy as np

FORMAT = 1
STEP = 10.0  # m between the points of a road
DT = 0.1  # s between samples
GPS_LAG = 0.7  # s that a position is old when it arrives: 0.64 to 0.77 in half of 52 stretches of the first drives
MPH = 2.23694
HALF_WIDTH = 0.93  # m, the Sonata without its mirrors

# a pass
MIN_PASS = 200.0  # m
MAX_HOLE = 300.0  # m without a position, in which the road could have gone anywhere
JUMP = 15.0  # m that a position may be off from what the wheels say
LOST = 5  # positions in a row that don't fit: it is the earlier ones that were wrong

# the same road
REACH = 22.0  # m to the side
TURNED = math.radians(40)
CLEARLY_CLOSER = 6.0  # m
SHARED = 8  # steps that have to be the same, or it is only a crossing
NEW = 5  # steps that aren't on any road make a new one
APART = 3.0  # m from where the car drove before: here an exit begins
KEEP = 12  # passes over a place that are kept, the newest
CELL, ROW = 0.0005, 1_000_000  # degrees, about 50 m, and more of them than there are around the earth
MOST = 500_000  # points of passes in all, 5000 km: the oldest drives go first

LONG, LAT, LEAD, BRAKE, STEER, GAS, SIGNAL, LANE_LEFT, LANE_RIGHT = (1 << i for i in range(9))
COLUMNS: dict[str, tuple[str, float]] = {  # type in the file, and what one is worth. The highest number is "not known", for bend the lowest
  "v": ("u1", 0.25),  # m/s, the slowest in these 10 m
  "bend": ("i2", 1e-5),  # 1/m, to the right positive
  "left": ("u1", 0.02),  # m from the car's middle to the line
  "right": ("u1", 0.02),
  "shake": ("u1", 0.2),  # m/s^2, the hardest
  "wish": ("u1", 0.25),  # m/s, the speed that was set, while WhiskersPilot had the gas and brake
}

# a stop, as a drive has it: where (m along the pass), the slowest speed, s of standing, m before it where the braking began, and flags
STOP_COLUMNS = ("at", "slowest", "stood", "braked_from", "flags")
QUEUED, BY_HAND, PARKED = 1, 2, 4
PARKING = 240.0  # s of standing that no light takes
STOP_SPEED, STOP_FROM, STANDING = 2.5, 6.0, 0.3  # m/s: slow enough to be one, how fast before it, and standing
QUEUE_GAP = 12.0  # m to a car ahead that is why the car stands where it does

# evidence
SAME_STOP = 35.0  # m
QUEUE_LENGTH = 150.0  # m before the line
WENT, KEPT_ON = 6.0, 0.85  # m/s, driven past without slowing down for it, and this much of the speed before: not even braking a little
CURVE, CURVE_EDGE = 1 / 400, 1 / 1000  # 1/m
CURVE_TURN = 15.0  # degrees
CORNER = 25.0  # m of radius: a turn at a junction, not a curve
SIDEWAYS = (1.5, 2.0, 2.6)  # m/s^2: at least, usual, and at most what a curve is driven with
CUT = 0.10  # m between the car's side and the line on the inside
ROUGH, ROUGH_OVER = 4.0, 2.5  # m/s^2, and times what the rest of that drive had
UNDER = 1.8  # m/s below the set speed, with nothing in the way
SURE = 5  # times without a single drive that went on
LEARNED, LEARNED_DAYS, MOSTLY = 3, 2, 0.8  # passes, days and the share of them that make something learned, as with common drives

# the map's word, in the order of WhiskersMapInfo.Kind
KINDS = ("stopSign", "signal", "yield", "railroad")

M_LAT, M_LON = 110_950.0, 111_320.0  # m in a degree


def folder() -> Path:
  """On the 3X: beside the recordings, and like the usual routes' folder read by no upload, backup or record."""
  from openpilot.common.hardware.hw import Paths

  root = Path(Paths.log_root())
  return root.with_name(root.name + "_roads")


def forget() -> None:
  """Everything on this 3X. roadmemd notices, if it is running."""
  shutil.rmtree(folder(), ignore_errors=True)


def forget_last_drive() -> None:
  """A drive is learned when the next one begins (roadmemd.py), so until then this is all of it."""
  for path in folder().glob("*.drive"):
    path.unlink(missing_ok=True)


def key_of(drive: str) -> str:
  """What a drive is called in here. The PC and the 3X get the same from a recording's name, so a drive that both know counts once."""
  return hashlib.sha256(drive.encode()).hexdigest()[:12]


def runs(mask: np.ndarray, join: int = 0) -> list[tuple[int, int]]:
  """[start, end) of each stretch where mask holds, with holes of up to `join` closed."""
  edges = np.flatnonzero(np.diff(np.concatenate(([0], mask.astype(np.int8), [0]))))
  found: list[list[int]] = []
  for a, b in edges.reshape(-1, 2):
    if found and a - found[-1][1] <= join:
      found[-1][1] = int(b)
    else:
      found.append([int(a), int(b)])
  return [(a, b) for a, b in found]


def pack(name: str, values: np.ndarray) -> np.ndarray:
  kind, unit = COLUMNS[name]
  info = np.iinfo(kind)
  unknown = info.min if info.min < 0 else info.max
  low, high = (info.min + 1, info.max) if info.min < 0 else (0, info.max - 1)
  known = np.isfinite(values)
  return np.where(known, np.clip(np.round(np.where(known, values, 0) / unit), low, high), unknown).astype(kind)


def unpack(name: str, stored: np.ndarray) -> np.ndarray:
  kind, unit = COLUMNS[name]
  info = np.iinfo(kind)
  return np.where(stored == (info.min if info.min < 0 else info.max), np.nan, stored * unit)


def headings(points: np.ndarray) -> np.ndarray:
  """Radians clockwise from north at each (latitude, longitude) point of a line."""
  if len(points) < 2:
    return np.zeros(len(points))
  north, east = np.gradient(points[:, 0]) * M_LAT, np.gradient(points[:, 1]) * M_LON * np.cos(np.radians(points[:, 0]))
  return np.arctan2(east, north)


def apart(a, b) -> float:
  return math.hypot((a[0] - b[0]) * M_LAT, (a[1] - b[1]) * M_LON * math.cos(math.radians(a[0])))


# *** what a drive saw ***


@dataclass
class Pass:
  key: str  # the drive it is from, as a hash: the same drive learned on the PC and on the 3X is one drive
  day: int  # days since 1970, 0 if the clock wasn't set
  points: np.ndarray  # (latitude, longitude) every STEP
  columns: dict[str, np.ndarray]  # packed, see COLUMNS
  flags: np.ndarray
  stops: np.ndarray  # (n, len(STOP_COLUMNS))
  road: np.ndarray = field(default_factory=lambda: np.empty(0, np.int32))  # which road each point is on, -1 for none
  at: np.ndarray = field(default_factory=lambda: np.empty(0, np.int32))  # and where on it
  legs: list[tuple[int, int, int]] | None = None

  def __len__(self) -> int:
    return len(self.points)

  def get(self, name: str) -> np.ndarray:
    return unpack(name, self.columns[name])

  def has(self, flag: int) -> np.ndarray:
    return (self.flags & flag) > 0

  def part(self, a: int, b: int) -> Pass:
    stops = self.stops[(self.stops[:, 0] >= a * STEP) & (self.stops[:, 0] < b * STEP)].copy()
    stops[:, 0] -= a * STEP
    return Pass(self.key, self.day, self.points[a:b], {k: x[a:b] for k, x in self.columns.items()}, self.flags[a:b], stops)

  def stretches(self) -> list[tuple[int, int, int]]:
    """(road, first point, end) of each road in the order of driving, without the holes."""
    if self.legs is None:
      edges = np.r_[0, np.flatnonzero(np.diff(self.road) != 0) + 1, len(self.road)]
      self.legs = [(int(self.road[a]), int(a), int(b)) for a, b in pairwise(edges) if self.road[a] >= 0]
    return self.legs


class Samples:
  """Signals ten times a second under the names of tools/whiskers/pipeline/signals.py, with NaN for what isn't there."""

  def __init__(self, arrays: dict[str, np.ndarray]):
    self.arrays, self.n = arrays, len(arrays["v"])

  def __getattr__(self, name: str) -> np.ndarray:
    if name.startswith("__"):
      raise AttributeError(name)
    return self.arrays.get(name, np.full(self.n, np.nan))

  def on(self, name: str) -> np.ndarray:
    return np.nan_to_num(getattr(self, name)) > 0.5


def _track(s: Samples, way: np.ndarray) -> list[np.ndarray]:
  """Rows of (m driven, latitude, longitude) of the positions that can be believed, in stretches without a hole."""
  lat, lon = np.asarray(s.gps_lat, dtype=np.float64), np.asarray(s.gps_lon, dtype=np.float64)
  known = np.flatnonzero(np.isfinite(lat) & np.isfinite(lon))
  if len(known) < 3:
    return []
  new = known[np.r_[True, (np.diff(lat[known]) != 0) | (np.diff(lon[known]) != 0)]]
  driven = np.interp(new - GPS_LAG / DT, np.arange(s.n), way)
  stretches: list[list] = [[]]
  refused = 0
  for d, a, o in zip(driven, lat[new], lon[new], strict=True):
    row = [float(d), float(a), float(o), 1]
    now = stretches[-1]
    if not now:
      now.append(row)
      continue
    last = now[-1]
    moved = row[0] - last[0]
    if moved < 1.0:  # standing: the average is better than any one of them
      if apart(row[1:3], last[1:3]) < JUMP:
        last[3] += 1
        last[1] += (row[1] - last[1]) / last[3]
        last[2] += (row[2] - last[2]) / last[3]
      continue
    if apart(row[1:3], last[1:3]) > 1.3 * moved + JUMP:
      refused += 1
      if refused < LOST:
        continue
      stretches.append([row])
    elif moved > MAX_HOLE:
      stretches.append([row])
    else:
      now.append(row)
    refused = 0
  return [np.array(x)[:, :3] for x in stretches if len(x) >= 3 and x[-1][0] - x[0][0] >= MIN_PASS]


def _stops(s: Samples, v: np.ndarray, way: np.ndarray) -> np.ndarray:
  """Every place where the car came down from driving to a crawl or a stop. In rows of STOP_COLUMNS, "at" still in m driven."""
  known = np.isfinite(s.v)
  accel = np.asarray(s.a) if np.isfinite(s.a).any() else np.gradient(v, DT)
  found, last = [], 0
  for a, b in runs(known & (v < STOP_SPEED), 15):
    before = v[max(a - 400, last) : a]
    last = b
    if len(before) < 5 or before.max() < STOP_FROM:
      continue
    start = a - int(np.argmax(before[::-1] > 0.9 * before.max())) - 1
    slowest = float(v[a:b].min())
    still = np.flatnonzero(v[a:b] < max(slowest + 0.2, STANDING)) + a
    place = int(still[-1])  # after creeping up to the line
    braking = np.flatnonzero(np.nan_to_num(accel[start : place + 1]) < -0.6)
    near = s.on("lead")[still] & (np.nan_to_num(s.lead_d[still], nan=99.0) < QUEUE_GAP)
    flags = (QUEUED if near.mean() > 0.5 else 0) | (BY_HAND if (s.on("brake") | ~s.on("long_on"))[start : a + 1].mean() > 0.3 else 0)
    stood = float((v[a:b] < STANDING).sum() * DT)
    if stood > PARKING or not (v[b:] > STOP_SPEED).any():
      flags |= PARKED
    found.append((way[place], slowest, stood, way[place] - way[start + braking[0]] if len(braking) else np.nan, flags))
  return np.array(found, dtype=np.float64).reshape(-1, len(STOP_COLUMNS))


def _bins(index: np.ndarray, values: np.ndarray, n: int, extreme=np.fmin) -> np.ndarray:
  out = np.full(n, np.nan)
  inside = (index >= 0) & (index < n) & np.isfinite(values)
  extreme.at(out, index[inside], values[inside])
  return out


def passes_of(arrays: dict[str, np.ndarray], key: str) -> list[Pass]:
  """What a drive saw along its way. Takes ten samples a second; what a drive doesn't have stays unknown."""
  if not len(arrays.get("v", ())):
    return []
  s = Samples(arrays)
  v = np.maximum(np.nan_to_num(s.v), 0.0)
  way = np.cumsum(v) * DT
  clock = s.gps_time[np.isfinite(s.gps_time)]
  day = int(np.median(clock) // 86400) if len(clock) else 0
  stops = _stops(s, v, way)

  both = np.nan_to_num(s.line_l_p) > 0.6, np.nan_to_num(s.line_r_p) > 0.6
  left, right = np.where(both[0], -s.line_l, np.nan), np.where(both[1], s.line_r, np.nan)
  reach = np.maximum(3.5 * v, 20.0)
  marks = {
    LONG: s.on("long_on"),
    LAT: s.on("lat_on"),
    LEAD: s.on("lead") & (np.nan_to_num(s.lead_d, nan=999.0) < reach),
    BRAKE: s.on("brake"),
    STEER: s.on("steer_pressed"),
    GAS: s.on("gas"),
    SIGNAL: s.on("blinker_l") | s.on("blinker_r") | (np.nan_to_num(s.lane_change) > 0),
    LANE_LEFT: np.nan_to_num(s.line_ll_p) > 0.5,
    LANE_RIGHT: np.nan_to_num(s.line_rr_p) > 0.5,
  }
  found = []
  for track in _track(s, way):
    grid = np.arange(track[0, 0], track[-1, 0], STEP)
    n = len(grid)
    points = np.stack([np.interp(grid, track[:, 0], track[:, i]) for i in (1, 2)], axis=1)
    for _ in range(2):  # a position is some meters off, and the next one too
      points[1:-1] = 0.25 * points[:-2] + 0.5 * points[1:-1] + 0.25 * points[2:]
    index = np.round((way - grid[0]) / STEP).astype(np.int64)
    index = np.where(np.isfinite(s.v), index, -1)
    bent = np.isfinite(s.curvature) & (v > 1.0)
    inside = (index >= 0) & (index < n)
    turned = np.bincount(index[inside & bent], (s.curvature * v)[inside & bent], n)
    moved = np.bincount(index[inside & bent], v[inside & bent], n)
    count = np.maximum(np.bincount(index[inside], minlength=n), 1)
    columns = {
      "v": _bins(index, s.v, n),
      "bend": np.where(moved > 0, turned / np.maximum(moved, 1e-9), np.nan),
      "left": _bins(index, left, n),
      "right": _bins(index, right, n),
      "shake": _bins(index, s.shake, n, np.fmax),
      "wish": _bins(index, np.where(s.on("long_on"), s.set_speed, np.nan), n, np.fmax),
    }
    flags = np.zeros(n, dtype=np.uint16)
    for flag, mask in marks.items():
      # what a person does counts however short it was, the rest if it held for half of the 10 m
      share = np.bincount(index[inside & mask], minlength=n) / count
      flags |= np.where(share > (0 if flag in (BRAKE, STEER, GAS) else 0.5), flag, 0).astype(np.uint16)
    here = stops[(stops[:, 0] >= grid[0]) & (stops[:, 0] <= grid[-1])].copy()
    here[:, 0] -= grid[0]
    whole = Pass(key, day, points, {k: pack(k, x) for k, x in columns.items()}, flags, here)
    found += _split_where_it_comes_back(whole)
  return found


def _split_where_it_comes_back(p: Pass) -> list[Pass]:
  """Around the block twice is two passes of the same road, not one road beside itself."""
  course = headings(p.points)
  scale = np.array([M_LAT, M_LON * math.cos(math.radians(p.points[0, 0]))])
  xy = p.points * scale
  cells: dict[tuple[int, int], list[int]] = {}
  parts, first, again = [], 0, 0
  for i in range(len(p)):
    x, y = int(xy[i, 0] // 30), int(xy[i, 1] // 30)
    near = [j for a in (-1, 0, 1) for b in (-1, 0, 1) for j in cells.get((x + a, y + b), ()) if first <= j < i - 25]
    same = any(math.hypot(*(xy[i] - xy[j])) < REACH / 2 and abs(math.remainder(course[i] - course[j], math.tau)) < TURNED for j in near)
    again = again + 1 if same else 0
    if again >= SHARED:
      parts.append((first, i - SHARED + 1))
      first, again = i - SHARED + 1, 0
    cells.setdefault((x, y), []).append(i)
  parts.append((first, len(p)))
  return [p.part(a, b) for a, b in parts if (b - a) * STEP >= MIN_PASS] if len(parts) > 1 else [p]


# *** the roads that passes have in common ***


@dataclass
class Facts:
  """What a map says about a road. Never evidence: nobody has seen it."""

  source: str = ""  # which file of that map
  signs: list[tuple[float, int, bool]] = field(default_factory=list)  # m along the road, index in KINDS, and whether it surely is for this direction
  limits: list[tuple[float, float, float]] = field(default_factory=list)  # from, to, m/s


@dataclass
class Road:
  points: np.ndarray
  weight: np.ndarray  # how many passes made each point
  facts: dict[str, Facts] = field(default_factory=dict)  # by map: "osm"
  course: np.ndarray = field(init=False)

  def __post_init__(self):
    self.course = headings(self.points)

  def __len__(self) -> int:
    return len(self.points)


@dataclass(frozen=True)
class Near:
  road: int
  at: float  # m along it
  side: float  # m to its right


class Memory:
  def __init__(self):
    self.roads: list[Road] = []
    self.passes: list[Pass] = []
    self.forgotten: set[str] = set()  # drives that are not to be learned, also not when they come again
    self._cells: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None  # sorted by cell: which, the road, where on it
    self._known: dict[int, Evidence] = {}
    self._exits: dict[int, dict[int, Counter]] | None = None

  # *** where is that ***

  def _index(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if self._cells is None:
      points = np.concatenate([np.empty((0, 2)), *(r.points for r in self.roads)])
      cell = (points // CELL).astype(np.int64)
      cell = cell[:, 0] * ROW + cell[:, 1]
      order = np.argsort(cell, kind="stable")
      road = np.repeat(np.arange(len(self.roads), dtype=np.int32), [len(r) for r in self.roads])
      at = np.concatenate([np.empty(0, np.int32), *(np.arange(len(r), dtype=np.int32) for r in self.roads)])
      self._cells = cell[order], road[order], at[order]
    return self._cells

  def near(self, lat: float, lon: float, course: float) -> dict[int, Near]:
    """The remembered roads at a place that go the car's way, each with the nearest point of it."""
    found: dict[int, Near] = {}
    if not (math.isfinite(lat) and math.isfinite(lon) and math.isfinite(course)):
      return found
    cells, roads, ats = self._index()
    row, column, east = int(lat // CELL), int(lon // CELL), M_LON * math.cos(math.radians(lat))
    for y in (row - 1, row, row + 1):
      a, b = np.searchsorted(cells, (y * ROW + column - 1, y * ROW + column + 2))
      for road, i in zip(roads[a:b].tolist(), ats[a:b].tolist(), strict=True):
        line = self.roads[road]
        north, right = (lat - line.points[i, 0]) * M_LAT, (lon - line.points[i, 1]) * east
        if abs(north) > 30 or abs(right) > 30:
          continue
        h = float(line.course[i])
        along = right * math.sin(h) + north * math.cos(h)
        side = right * math.cos(h) - north * math.sin(h)
        if abs(along) > 0.75 * STEP or abs(side) > REACH or abs(math.remainder(course - h, math.tau)) > TURNED:
          continue
        if road not in found or abs(side) < abs(found[road].side):
          found[road] = Near(road, i * STEP + along, side)
    return found

  # *** learning ***

  def drives(self) -> set[str]:
    return {p.key for p in self.passes}

  def add(self, passes: Iterable[Pass]) -> int:
    """Learns the passes of one or more drives. A drive that is known already is left as it is."""
    known, count = self.drives(), 0
    for p in passes:
      if p.key not in known and p.key not in self.forgotten and len(p) >= 2:
        self._place(p)
        self.passes.append(p)
        count += 1
    if count:
      self._forget_oldest()
      self.changed()
    return count

  def without(self, drives: set[str], forget: bool = False) -> Memory:
    """The same without some drives, as if they had never been: the roads' lines are made anew too, and what maps say has to be asked again.
    forget: and they are not learned again."""
    other = Memory()
    other.forgotten = self.forgotten | (drives if forget else set())
    other.add(replace(p, road=np.empty(0, np.int32), at=np.empty(0, np.int32), legs=None) for p in self.passes if p.key not in drives)
    return other

  def joined(self, other: Memory) -> Memory:
    """This one with the drives of another that it doesn't have. Neither has what one of them was told to forget."""
    drives = (self.drives() | other.drives()) & (self.forgotten | other.forgotten)
    base = self.without(drives) if self.drives() & drives else self
    base.forgotten = self.forgotten | other.forgotten
    base.add(replace(p, road=np.empty(0, np.int32), at=np.empty(0, np.int32), legs=None) for p in other.passes)
    return base

  def _place(self, p: Pass) -> None:
    n = len(p)
    course = headings(p.points)
    road, at, side = np.full(n, -1, np.int32), np.full(n, -1, np.int32), np.zeros(n)
    now: tuple[int, int, int] | None = None  # road, where on it, at which point of the pass
    for i in range(n):
      near = self.near(float(p.points[i, 0]), float(p.points[i, 1]), float(course[i]))
      if not near:
        continue
      best = min(near.values(), key=lambda x: abs(x.side))
      if now is not None and now[0] in near:
        same = near[now[0]]
        if abs(same.at / STEP - now[1] - (i - now[2])) <= 4 and abs(same.side) - abs(best.side) < CLEARLY_CLOSER:
          best = same
      road[i], at[i], side[i] = best.road, min(max(round(best.at / STEP), 0), len(self.roads[best.road]) - 1), best.side
      now = (best.road, int(at[i]), i)
    self._tidy(road, at)
    self._leave_early(road, at, side)
    self._leave_early(road[::-1], at[::-1], side[::-1])  # joining a road is leaving it, backwards
    for a, b in runs(road < 0):
      if b - a >= NEW:
        self.roads.append(Road(p.points[a:b].copy(), np.zeros(b - a, np.int32)))
        road[a:b], at[a:b], side[a:b] = len(self.roads) - 1, np.arange(b - a), 0.0
    p.road, p.at, p.legs = road, at, None
    # the road's line is the middle of all passes
    for r, a, b in p.stretches():
      line, where = self.roads[r], np.clip(at[a:b], 0, len(self.roads[r]) - 1)
      weight = np.minimum(line.weight[where], 8)
      shift = side[a:b] / (weight + 1)
      line.points[where, 0] -= shift * np.sin(line.course[where]) / M_LAT
      line.points[where, 1] += shift * np.cos(line.course[where]) / (M_LON * np.cos(np.radians(line.points[where, 0])))
      line.weight[where] += 1
      line.course = headings(line.points)
    self._cells = None

  def _tidy(self, road: np.ndarray, at: np.ndarray) -> None:
    """A crossing isn't a shared road, and a few points without one don't end it."""

    def pieces() -> list[list[int]]:
      breaks = np.flatnonzero((np.diff(road) != 0) | ((road[1:] >= 0) & (np.abs(np.diff(at) - 1) > 4))) + 1
      edges = [0, *breaks.tolist(), len(road)]
      return [[a, b] for a, b in pairwise(edges)]

    for a, b in pieces():
      if road[a] >= 0 and b - a < min(SHARED, max(len(self.roads[road[a]]) // 2, 1)):
        road[a:b] = at[a:b] = -1
    found = pieces()
    for (a, b), (c, d), (e, _) in zip(found, found[1:], found[2:], strict=False):
      if road[c] < 0 and road[a] == road[e] >= 0 and abs((at[e] - at[b - 1]) - (e - b + 1)) <= 4 and d - c < 3 * SHARED:
        road[c:d] = road[a]
        at[c:d] = np.round(np.linspace(at[b - 1], at[e], d - c + 2)[1:-1])

  @staticmethod
  def _leave_early(road: np.ndarray, at: np.ndarray, side: np.ndarray) -> None:
    """An exit begins where the car moves away from the road, not where it is out of its reach."""
    for a, b in runs(road < 0):
      if b - a < NEW or a < 4:
        continue
      own = road[a - 1]
      first = a
      while first > 0 and road[first - 1] == own and a - first < 40:
        first -= 1
      usual = float(np.median(side[first : max(a - 12, first + 1)]))
      off = side[a - 1] - usual
      i = a
      while i - 1 > first and (side[i - 1] - usual) * np.sign(off) > APART:
        i -= 1
      road[i:a] = at[i:a] = -1

  def _forget_oldest(self) -> None:
    """Of a road that is driven every day only the newest passes are kept. A drive goes when all of its road is covered by newer ones."""
    count = [np.zeros(len(r), np.int32) for r in self.roads]
    keep, points = [], 0
    for _, _, p in sorted(((p.day, i, p) for i, p in enumerate(self.passes)), key=lambda x: x[:2], reverse=True):
      points += len(p)
      if points > MOST and keep:
        break
      on = p.road >= 0
      if on.any() and all((count[r][p.at[a:b].clip(0, len(count[r]) - 1)] >= KEEP).all() for r, a, b in p.stretches()):
        continue
      for r, a, b in p.stretches():
        count[r][np.unique(p.at[a:b].clip(0, len(count[r]) - 1))] += 1
      keep.append(id(p))
    self.passes = [p for p in self.passes if id(p) in keep]

  # *** where the way goes on ***

  @property
  def exits(self) -> dict[int, dict[int, Counter]]:
    """For each road: at which point passes left it, and for where: {road: {point: {(next road, point on it): times}}}."""
    if self._exits is None:
      self._exits = {}
      for p in self.passes:
        legs = p.stretches()
        for (r, _, b), (r2, a2, _) in pairwise(legs):
          if a2 - b <= 3 * NEW and (r2 != r or abs(int(p.at[a2]) - int(p.at[b - 1])) > 3 * NEW):
            self._exits.setdefault(r, {}).setdefault(int(p.at[b - 1]), Counter())[r2, int(p.at[a2])] += 1
    return self._exits

  def through(self, road: int, at: int) -> int:
    """How many passes stayed on a road at a point where others left it."""
    count = 0
    for p in self.passes:
      for r, a, b in p.stretches():
        if r == road and p.at[a] <= at - 1 and p.at[b - 1] >= at + 2 * NEW:
          count += 1
          break
    return count

  def follow(self, road: int, at: float, horizon: float, route=None) -> tuple[list[tuple[int, float, float, float]], bool]:
    """The way ahead as far as it is clear: (road, from, to, how far ahead "from" is), all in m, and whether it ends at a fork.

    Where some passes went one way and some another nobody knows, so it ends there. route: gives the distance of a (latitude, longitude) from the
    active route, which settles it."""
    legs: list[tuple[int, float, float, float]] = []
    done, seen = 0.0, set()
    while done < horizon and road not in seen:
      seen.add(road)
      end, onward = (len(self.roads[road]) - 1) * STEP, None
      # two that leave within 50 m are at the same fork
      for e in sorted(x for x in self.exits.get(road, {}) if x * STEP > at):
        if e * STEP - at > horizon - done:
          break
        ways = Counter()
        for x, targets in self.exits[road].items():
          if 0 <= x - e <= NEW:
            ways.update(targets)
        choices: list[tuple[int, int] | None] = []
        for target in ways:  # the same road, a few points on, is the same way
          if not any(t is not None and t[0] == target[0] for t in choices):
            choices.append(target)
        if self.through(road, e):
          choices.append(None)
        if len(choices) > 1 and route is not None:
          off = [route(self._beyond(road, e, c)) for c in choices]
          if min(off) < REACH:
            choices = [c for c, d in zip(choices, off, strict=True) if d < min(off) + CLEARLY_CLOSER]
        if len(choices) > 1:
          legs.append((road, at, e * STEP, done))
          return legs, True
        if choices[0] is not None:
          end, onward = e * STEP, choices[0]
          break
      if end > at:
        end = min(end, at + horizon - done)
        legs.append((road, at, end, done))
        done += end - at
      if onward is None:
        break
      road, at = onward[0], onward[1] * STEP
    return legs, False

  def _beyond(self, road: int, at: int, way: tuple[int, int] | None) -> tuple[float, float]:
    """A place 120 m past a fork, where the ways are apart."""
    r, i = (road, at) if way is None else way
    line = self.roads[r].points
    lat, lon = line[min(i + 12, len(line) - 1)]
    return float(lat), float(lon)

  def changed(self) -> None:
    """Something was learned: what was worked out before doesn't hold."""
    self._known, self._exits = {}, None

  def evidence(self, road: int) -> Evidence:
    if road not in self._known:
      self._known[road] = Evidence(self, road)
    return self._known[road]

  def along(self, legs: list[tuple[int, float, float, float]]) -> Things:
    """Everything known on a way, with the distance from where it begins. legs: (road, from, to, how far ahead "from" is), all in m."""
    things = Things([], [], [], [])
    for road, a, b, start in legs:
      known, ahead = self.evidence(road), start - a
      things.stops += [(s.at + ahead, s) for s in known.stops if a - STEP <= s.at < b + STEP]
      things.curves += [(c.start + ahead, c) for c in known.curves if c.end > a and c.start < b]
      things.spots += [(s.start + ahead, s) for s in known.spots if s.end > a and s.start < b]
      things.disputed += [(x + ahead, kind, seen) for x, kind, seen in known.disputed() if a - STEP <= x < b]
    for part in (things.stops, things.curves, things.spots, things.disputed):
      part.sort(key=lambda x: x[0])
    return things

  # *** the file ***

  def save(self, path: Path) -> int:
    """One file, whole or not at all. Returns its size."""
    columns: dict[str, np.ndarray] = {}

    def lines(name: str, points: list[np.ndarray]) -> None:
      units = np.round(np.concatenate([np.empty((0, 2)), *points]) * 1e6).astype(np.int64)
      columns[name] = np.diff(units, axis=0, prepend=np.zeros((1, 2), np.int64)).astype(np.int32)  # small numbers, which pack well

    def steps(values: list[np.ndarray]) -> np.ndarray:
      return np.diff(np.concatenate([np.empty(0, np.int64), *values]).astype(np.int64), prepend=0).astype(np.int32)

    lines("road_points", [r.points for r in self.roads])
    columns["road_weight"] = np.concatenate([np.empty(0, np.int32), *(r.weight for r in self.roads)]).astype(np.uint16)
    lines("pass_points", [p.points for p in self.passes])
    columns["pass_road"], columns["pass_at"] = steps([p.road for p in self.passes]), steps([p.at for p in self.passes])
    columns["pass_flags"] = np.concatenate([np.empty(0, np.uint16), *(p.flags for p in self.passes)]).astype(np.uint16)
    for name, (kind, _) in COLUMNS.items():
      columns[f"pass_{name}"] = np.concatenate([np.empty(0, kind), *(p.columns[name] for p in self.passes)]).astype(kind)
    columns["pass_stops"] = np.concatenate([np.empty((0, len(STOP_COLUMNS))), *(p.stops for p in self.passes)]).astype(np.float32)
    about = {
      "format": FORMAT,
      "roads": [len(r) for r in self.roads],
      "passes": [[p.key, p.day, len(p), len(p.stops)] for p in self.passes],
      "facts": [{name: [f.source, f.signs, f.limits] for name, f in r.facts.items()} for r in self.roads],
      "forgotten": sorted(self.forgotten),
    }
    columns["about"] = np.frombuffer(json.dumps(about, separators=(",", ":")).encode(), dtype=np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    with open(partial, "wb") as f:
      np.savez_compressed(f, **columns)
      f.flush()
      os.fsync(f.fileno())
    os.replace(partial, path)
    return path.stat().st_size

  @classmethod
  def load(cls, path: Path) -> Memory:
    """Raises ValueError for a file that isn't one, or is from a newer version, and OSError for none."""
    memory = cls()
    try:
      with open(path, "rb") as raw, np.load(raw, allow_pickle=False) as file:
        data = {name: file[name] for name in file.files}
      about = json.loads(data["about"].tobytes())
      if about["format"] != FORMAT:
        raise ValueError(f"format {about['format']}")
      line = np.cumsum(data["road_points"].astype(np.int64), axis=0) / 1e6
      a = 0
      memory.forgotten = {str(x) for x in about["forgotten"]}
      for n, said in zip(about["roads"], about["facts"], strict=True):
        facts = {str(name): Facts(str(source), [(float(x), int(k), bool(sure)) for x, k, sure in signs],
                                  [(float(x), float(y), float(z)) for x, y, z in limits]) for name, (source, signs, limits) in said.items()}
        memory.roads.append(Road(line[a : a + n].copy(), data["road_weight"][a : a + n].astype(np.int32), facts))
        a += n
      points = np.cumsum(data["pass_points"].astype(np.int64), axis=0) / 1e6
      road, at = np.cumsum(data["pass_road"].astype(np.int64)).astype(np.int32), np.cumsum(data["pass_at"].astype(np.int64)).astype(np.int32)
      a = c = 0
      for key, day, n, k in about["passes"]:
        part = slice(a, a + n)
        columns = {name: data[f"pass_{name}"][part] for name in COLUMNS}
        stops = data["pass_stops"][c : c + k].astype(np.float64)
        p = Pass(str(key), int(day), points[part], columns, data["pass_flags"][part], stops, road[part], at[part])
        if len(p) != n or p.road.max(initial=-1) >= len(memory.roads):
          raise ValueError("cut short")
        for r, i, j in p.stretches():
          if p.at[i:j].min() < 0 or p.at[i:j].max() >= len(memory.roads[r]):
            np.clip(p.at[i:j], 0, len(memory.roads[r]) - 1, out=p.at[i:j])
        memory.passes.append(p)
        a, c = a + n, c + k
    except (ValueError, OSError):
      raise
    except Exception as e:  # what a broken zip, a missing column or a wrong type raise differs
      raise ValueError(f"not a road memory: {type(e).__name__}") from e
    return memory


# *** what the passes over a road have in common ***


@dataclass
class Things:
  """What there is on a way, nearest first, each with its distance in m."""

  stops: list[tuple[float, Stop]]
  curves: list[tuple[float, Curve]]
  spots: list[tuple[float, Spot]]
  disputed: list[tuple[float, str, Seen]]  # stop signs on a map that nobody with a foot on the pedals ever slowed down for


@dataclass(frozen=True)
class Seen:
  """How well something is known: of so many passes over the place, it was so in this many, on this many days."""

  passes: int
  times: int
  days: int

  @property
  def learned(self) -> bool:
    return self.times >= LEARNED and self.days >= LEARNED_DAYS and self.times >= MOSTLY * self.passes

  @property
  def words(self) -> str:
    return "learned" if self.learned else "seen again" if self.times > 1 else "seen once" if self.times else "never seen"


@dataclass(frozen=True)
class Stop:
  at: float  # m along the road, where the first in line stands
  spread: float  # m between the drives
  seen: Seen
  full: int  # of them came to a complete stop
  went: int  # drove past without slowing down
  went_by_hand: int  # of them with a person at the pedals
  stood: float  # s, the middle
  braked_from: float  # m before the line, the middle of the drives
  map: str  # what a map has here for this direction, one of KINDS or "". A light, if one of them says so
  hint: bool  # a map has a stop sign here that may be for another direction, or only expects one because of how the roads meet

  @property
  def always(self) -> bool:
    """Every drive slowed to a crawl here, whatever the traffic, and no map has a light: as at a stop sign or the end of a road. With a stop sign on the
    map only people can say otherwise: that WhiskersPilot rolled past one is its fault, not the sign's."""
    if self.map == "stopSign":
      return self.seen.times >= LEARNED and self.seen.days >= LEARNED_DAYS and self.went_by_hand == 0
    return self.seen.learned and self.seen.times == self.seen.passes and self.map != "signal"

  @property
  def sure(self) -> bool:
    """Enough to act on. Three red lights in a row happen, so without a stop sign on any map it takes more than being learned."""
    return self.always and (self.map == "stopSign" or self.hint or self.seen.times >= SURE)


@dataclass(frozen=True)
class Curve:
  start: float
  tight: float  # where it is half as tight as it gets
  end: float
  radius: float  # m, where it is tightest, as driven
  spread: float  # share by which the drives' bends differ
  heading: float  # degrees to the right
  seen: Seen
  speed: float  # m/s where it is tightest, the middle of all drives
  hand: float  # the same when a person had the gas and brake, NaN if none did
  by_hand: int
  inside: float  # m, the least room to the line on the inside while WhiskersPilot steered, NaN if it wasn't seen
  cut: int  # drives in which WhiskersPilot got closer to it than CUT, or over it
  steered: int  # drives in which WhiskersPilot steered here

  @property
  def corner(self) -> bool:
    return self.radius < CORNER

  @property
  def comfort(self) -> float:
    """m/s for this curve: as people took it with their own foot, if two did, and otherwise what is comfortable in such a bend."""
    slow, usual, fast = (math.sqrt(a * self.radius) for a in SIDEWAYS)
    return min(max(self.hand, slow), fast) if self.by_hand >= 2 and math.isfinite(self.hand) else usual

  @property
  def cuts(self) -> bool:
    """WhiskersPilot gets too close to the line on the inside here, and not only once."""
    return self.cut >= 2 and self.cut > 0.5 * self.steered


@dataclass(frozen=True)
class Spot:
  start: float
  end: float
  kind: str  # rough, slow (WhiskersPilot stays under the set speed for no visible reason), help (the driver steered or braked over it)
  seen: Seen
  size: float  # rough: m/s^2. slow: m/s under the set speed. help: 0


class Evidence:
  def __init__(self, memory: Memory, road: int):
    self.length = len(memory.roads[road])
    self.signs = [sign for facts in memory.roads[road].facts.values() for sign in facts.signs]
    self.limits = [limit for facts in memory.roads[road].facts.values() for limit in facts.limits]
    self.legs = [(p, a, b) for p in memory.passes for r, a, b in p.stretches() if r == road]
    self.days = np.array([p.day for p, _, _ in self.legs], dtype=np.int64)
    self.here = np.zeros((len(self.legs), self.length), dtype=bool)
    for row, (p, a, b) in zip(self.here, self.legs, strict=True):
      row[p.at[a] : p.at[b - 1] + 1] = True
    self.flags = np.zeros((len(self.legs), self.length), dtype=np.uint16)
    for row, (p, a, b) in zip(self.flags, self.legs, strict=True):
      row[p.at[a:b]] = p.flags[a:b]
    self.columns = {name: self._lay(name) for name in COLUMNS}
    self.bend = self._middle(self.columns["bend"])
    self.stops = self._stops()
    self.curves = self._curves()
    self.spots = sorted([*self._rough(), *self._slow(), *self._help()], key=lambda s: s.start)

  def _lay(self, name: str) -> np.ndarray:
    """One row for each pass, one column for each step of the road."""
    out = np.full((len(self.legs), self.length), np.nan, dtype=np.float32)
    for row, (p, a, b) in zip(out, self.legs, strict=True):
      where, values = p.at[a:b], p.get(name)[a:b]
      row[where] = values
      hole = np.isnan(row) & (np.arange(self.length) >= where[0]) & (np.arange(self.length) <= where[-1])
      known = np.isfinite(values)
      if hole.any() and known.any() and name in ("v", "bend"):  # two drives' steps don't fall on the same points
        order = np.argsort(where[known], kind="stable")
        row[hole] = np.interp(np.flatnonzero(hole), where[known][order], values[known][order])
    return out

  @staticmethod
  def _middle(rows: np.ndarray) -> np.ndarray:
    known = np.isfinite(rows)
    out = np.full(rows.shape[1], np.nan)
    some = known.any(axis=0)
    if some.any():
      out[some] = np.nanmedian(rows[:, some], axis=0)
    return out

  def _seen(self, over: np.ndarray, times: np.ndarray) -> Seen:
    return Seen(int(over.sum()), int(times.sum()), len(set(self.days[times].tolist())))

  def _mapped(self, at: float) -> str:
    near = [(KINDS[k] != "signal", abs(x - at), k) for x, k, sure in self.signs if sure and abs(x - at) <= SAME_STOP]
    return KINDS[min(near)[2]] if near else ""

  def _stops(self) -> list[Stop]:
    places: list[tuple[float, int, np.ndarray]] = []  # where, whose, the stop
    for i, (p, a, b) in enumerate(self.legs):
      for stop in p.stops:
        point = stop[0] / STEP
        if a <= point < b and not int(stop[4]) & PARKED:
          places.append(((p.at[int(point)] + point % 1) * STEP, i, stop))
    first = sorted((x for x in places if not int(x[2][4]) & QUEUED), key=lambda x: x[0])
    groups: list[list] = []
    for x in first:
      if groups and x[0] - groups[-1][-1][0] <= SAME_STOP:
        groups[-1].append(x)
      else:
        groups.append([x])
    found = []
    v = self.columns["v"]
    for group in groups:
      line = float(np.median([x[0] for x in group]))
      waited = [x for x in places if int(x[2][4]) & QUEUED and -SAME_STOP < line - x[0] < QUEUE_LENGTH]
      column = min(int(line / STEP), self.length - 1)
      over = self.here[:, column] & self.here[:, max(column - 3, 0)]
      stopped = np.zeros(len(self.legs), dtype=bool)
      stopped[[x[1] for x in (*group, *waited)]] = True
      near = v[:, max(column - 3, 0) : column + 4]
      slowest = np.array([np.nanmin(row) if np.isfinite(row).any() else np.nan for row in near])
      went = over & ~stopped & (np.nan_to_num(slowest) > WENT)
      hand = ~(self.flags[:, max(column - 10, 0) : column + 3] & LONG).any(axis=1)
      braked = [x[2][3] for x in group if np.isfinite(x[2][3])]
      found.append(
        Stop(
          at=line,
          spread=float(np.ptp([x[0] for x in group])),
          seen=self._seen(over | stopped, stopped),
          full=len({x[1] for x in (*group, *waited) if x[2][1] < STANDING}),
          went=int(went.sum()),
          went_by_hand=int((went & hand).sum()),
          stood=float(np.median([x[2][2] for x in group])),
          braked_from=float(np.median(braked)) if braked else math.nan,
          map=self._mapped(line),
          hint=any(KINDS[k] == "stopSign" and abs(x - line) <= SAME_STOP for x, k, _ in self.signs),
        )
      )
    return found

  def disputed(self) -> list[tuple[float, str, Seen]]:
    """Stop signs that a map has for this direction, and that people drove past without slowing down at all, all of them who had the pedals.
    To be looked at, and nothing more: the sign stays. What WhiskersPilot did there says nothing, because rolling past signs is what it got wrong."""
    out = []
    v = self.columns["v"]
    for at, kind, sure in self.signs:
      column = min(int(at / STEP), self.length - 1)
      if not sure or KINDS[kind] != "stopSign" or any(abs(s.at - at) <= SAME_STOP for s in self.stops):
        continue
      before, near = v[:, max(column - 20, 0) : max(column - 10, 1)], v[:, max(column - 6, 0) : column + 5]
      hand = self.here[:, column] & ~(self.flags[:, max(column - 20, 0) : column + 5] & LONG).any(axis=1)
      kept = np.array([np.isfinite(a).any() and np.isfinite(b).any() and np.nanmin(b) > max(KEPT_ON * np.nanmedian(a), WENT)
                       for a, b in zip(before, near, strict=True)], dtype=bool)
      if hand.any() and (kept | ~hand).all():
        out.append((at, KINDS[kind], self._seen(hand, hand & kept)))
    return out

  def _curves(self) -> list[Curve]:
    bend = np.nan_to_num(self.bend)
    smooth = np.convolve(np.pad(bend, 1, mode="edge"), [0.25, 0.5, 0.25], mode="valid") if len(bend) > 2 else bend
    found = []
    v, tall = self.columns["v"], self.columns["bend"]
    for sign in (1, -1):
      for a, b in runs(sign * smooth > CURVE, 2):
        while a > 0 and sign * smooth[a - 1] > CURVE_EDGE:
          a -= 1
        while b < self.length and sign * smooth[b] > CURVE_EDGE:
          b += 1
        turn = float(np.degrees(smooth[a:b].sum() * STEP))
        if abs(turn) < CURVE_TURN or (found and sign == np.sign(found[-1].heading) and a * STEP < found[-1].end):
          continue
        peak = a + int(np.argmax(sign * smooth[a:b]))
        core = slice(max(peak - 1, 0), peak + 2)
        over = self.here[:, peak]
        if not over.any():
          continue
        tightest = np.array([np.nanmean(row) if np.isfinite(row).any() else np.nan for row in sign * tall[over, core]])
        same = np.zeros(len(self.legs), dtype=bool)
        same[np.flatnonzero(over)] = np.nan_to_num(tightest) > 0.5 * sign * smooth[peak]
        speeds = np.array([np.nanmin(row) if np.isfinite(row).any() else np.nan for row in v[:, core]])
        flags = self.flags[:, core]
        speeds[speeds < STOP_SPEED] = np.nan  # that was for a stop, not for the curve
        hand = over & ~(flags & LONG).any(axis=1) & np.isfinite(speeds)
        free = over & ~(flags & LEAD).any(axis=1) & np.isfinite(speeds)
        steered = over & ((self.flags[:, a:b] & (LAT | STEER | SIGNAL)) == LAT).all(axis=1)
        line = self.columns["right" if sign > 0 else "left"][:, a:b] - HALF_WIDTH
        room = np.array([np.nanmin(row) if np.isfinite(row).any() else np.nan for row in line])
        inside = room[steered & np.isfinite(room)]
        found.append(
          Curve(
            start=a * STEP,
            tight=(a + int(np.argmax(sign * smooth[a:b] >= 0.5 * sign * smooth[peak]))) * STEP,
            end=b * STEP,
            radius=float(1 / abs(smooth[peak])),
            spread=float(np.nanstd(tightest) / max(abs(np.nanmean(tightest)), 1e-6)) if np.isfinite(tightest).any() else math.nan,
            heading=turn,
            seen=self._seen(over, same),
            speed=float(np.median(speeds[free])) if free.any() else float(np.nanmedian(speeds)) if np.isfinite(speeds).any() else math.nan,
            hand=float(np.median(speeds[hand & free])) if (hand & free).any() else math.nan,
            by_hand=int((hand & free).sum()),
            inside=float(inside.min()) if len(inside) else math.nan,
            cut=int((inside < CUT).sum()),
            steered=int(steered.sum()),
          )
        )
    return sorted(found, key=lambda c: c.start)

  def _places(self, hits: np.ndarray, kind: str, least: int, join: int, size: np.ndarray | None = None) -> list[Spot]:
    """Where one or more passes have something, `least` steps long. hits: rows of passes."""
    found = []
    for a, b in runs(hits.any(axis=0), join):
      times = hits[:, a:b].sum(axis=1) >= least
      if not times.any():
        continue
      over = self.here[:, a:b].mean(axis=1) > 0.5
      value = float(np.median([size[i, a:b][hits[i, a:b]].max() for i in np.flatnonzero(times)])) if size is not None else 0.0
      found.append(Spot(a * STEP, b * STEP, kind, self._seen(over | times, times), value))
    return found

  def _rough(self) -> list[Spot]:
    shake = np.nan_to_num(self.columns["shake"])
    usual = np.array([np.median(p.get("shake")[np.isfinite(p.get("shake"))]) if np.isfinite(p.get("shake")).any() else np.inf for p, _, _ in self.legs])
    return self._places((shake > ROUGH) & (shake > ROUGH_OVER * usual[:, None]), "rough", 1, 2, shake)

  def _slow(self) -> list[Spot]:
    """WhiskersPilot had the speed, and nothing that can be seen here explains why it stayed below what was set."""
    v, wish = self.columns["v"], self.columns["wish"]
    under = np.nan_to_num(wish - v)
    quiet = (np.nan_to_num(v) > 8.0) & (np.abs(np.nan_to_num(self.columns["bend"])) * np.nan_to_num(v) ** 2 < 0.8)
    quiet &= ((self.flags & LONG) > 0) & ((self.flags & (LEAD | GAS | BRAKE | SIGNAL)) == 0)
    for stop in self.stops:
      quiet[:, max(int((stop.at - 200) / STEP), 0) : int((stop.at + 150) / STEP)] = False
    for curve in self.curves:
      quiet[:, max(int((curve.start - 120) / STEP), 0) : int((curve.end + 100) / STEP)] = False
    return self._places(quiet & (under > UNDER), "slow", 10, 5, under)

  def _help(self) -> list[Spot]:
    """The driver steered against WhiskersPilot, or braked while it had the speed."""
    steer = (self.flags & (LAT | STEER | SIGNAL)) == LAT | STEER
    brake = np.zeros_like(steer)
    before = (self.flags[:, :-1] & LONG) > 0
    brake[:, 1:] = before & ((self.flags[:, 1:] & BRAKE) > 0) & ((self.flags[:, 1:] & LONG) == 0)
    return self._places(steer | brake, "help", 1, 3)

  # *** for one place ***

  def at(self, distance: float, window: int = 5) -> dict:
    """How the car was driven around here: usual speed without a car ahead, the set speed, and where between the lines."""
    i = min(max(int(distance / STEP), 0), self.length - 1)
    part = slice(max(i - window, 0), i + window + 1)
    over = self.here[:, i]
    flags = self.flags[:, part]

    def middle(rows: np.ndarray, which: np.ndarray) -> float:
      values = rows[which]
      return float(np.nanmedian(values)) if np.isfinite(values).any() else math.nan

    free = np.where((flags & LEAD) > 0, np.nan, self.columns["v"][:, part])
    offset = (self.columns["left"][:, part] - self.columns["right"][:, part]) / 2  # of the car from the lane's middle, to the right
    offset = np.where((flags & SIGNAL) > 0, np.nan, offset)
    hand = (flags & LAT) == 0
    return {
      "seen": self._seen(over, over),
      "speed": middle(free, over),
      "hand": middle(np.where((flags & LONG) > 0, np.nan, free), over),
      "wish": middle(self.columns["wish"][:, part], over),
      "offset_hand": middle(np.where(hand, offset, np.nan), over),
      "offset": middle(np.where(hand, np.nan, offset), over),
      "width": middle(self.columns["left"][:, part] + self.columns["right"][:, part], over),
      "limit": next((v for a, b, v in self.limits if a <= distance < b), math.nan),
    }


# *** the map's word ***


def ask_map(memory: Memory, details, source: str, seconds: float = math.inf) -> int:
  """Notes what the free map says along each road. details: a MapDetails, source: which file that is. Skips roads that were asked about with it.
  Returns how many roads were asked about, and stops after some seconds: the rest is for the next time."""
  from openpilot.selfdrive.navigation import map_details as md
  from openpilot.selfdrive.navigation import road_ahead

  count, until = 0, time.monotonic() + seconds
  for road in memory.roads:
    if len(road) < 2 or ("osm" in road.facts and road.facts["osm"].source == source) or time.monotonic() > until:
      continue
    if not (details.covers(*road.points[0]) and details.covers(*road.points[-1])):
      continue
    distance = np.arange(len(road)) * STEP
    signs: list[tuple[float, int, bool]] = []
    limits: list[tuple[float, float, float]] = []
    for piece in road_ahead.along_route(details, road.points[:, ::-1], distance, 0.0, float(distance[-1])):
      forward = piece.direction > 0
      facing, sure = (md.FORWARD, md.FORWARD_SURE) if forward else (md.BACKWARD, md.BACKWARD_SURE)
      low, high = sorted((piece.entry, piece.exit))
      for control in piece.edge.controls:
        if control.facing & facing and low - 0.5 <= control.position <= high + 0.5:
          sign = (round(float(piece.distance(control.position)), 1), int(control.kind), bool(control.facing & sure))
          if not any(k == sign[1] and abs(x - sign[0]) < 30.0 for x, k, _ in signs):  # the lights of one wide intersection
            signs.append(sign)
      limit = float(piece.edge.speed[0 if forward else 1])
      if limit and limits and limits[-1][2] == limit and piece.start - limits[-1][1] < 2 * STEP:
        limits[-1] = (limits[-1][0], round(float(piece.end), 1), limit)
      elif limit:
        limits.append((round(float(piece.start), 1), round(float(piece.end), 1), limit))
    road.facts["osm"] = Facts(source, signs, limits)
    count += 1
  if count:
    memory.changed()
  return count


# *** while driving ***


@dataclass
class Ahead:
  seen: Seen  # this place
  until: float  # m ahead for which it is clear where the way goes
  fork: bool  # it ends there because drives went different ways
  side: float  # m to the right of where the car usually is
  here: dict
  things: Things


class Follower:
  """Finds the car on the remembered roads. Give it every new position, and how far the car has moved between them."""

  AGREE = 2  # positions in a row on the same road before anything is said
  HORIZON = 800.0  # m

  def __init__(self, memory: Memory):
    self.memory = memory
    self.now: Near | None = None
    self.agreed = 0

  def fix(self, latitude: float, longitude: float, bearing: float, speed: float, age: float = 0.0) -> bool:
    """A new position, `age` seconds after it arrived. Returns whether the car is on a remembered road."""
    course = math.radians(bearing) if math.isfinite(bearing) else math.nan
    moved = max(speed, 0.0) * (GPS_LAG + max(age, 0.0)) if math.isfinite(speed) else 0.0
    near: dict[int, Near] = {}
    if math.isfinite(latitude) and abs(latitude) < 89 and math.isfinite(course):
      lat = latitude + moved * math.cos(course) / M_LAT
      lon = longitude + moved * math.sin(course) / (M_LON * math.cos(math.radians(latitude)))
      near = self.memory.near(lat, lon, course)
    if not near:
      self.now, self.agreed = None, 0
      return False
    best = min(near.values(), key=lambda x: abs(x.side))
    if self.now is not None:
      same = near.get(self.now.road)
      if same is not None and abs(same.at - self.now.at) < 60.0 and abs(same.side) - abs(best.side) < CLEARLY_CLOSER:
        best = same
      elif best.road != self.now.road and not self._leads_to(best):
        self.agreed = 0
    self.now, self.agreed = best, self.agreed + 1
    return self.agreed >= self.AGREE

  def _leads_to(self, best: Near) -> bool:
    assert self.now is not None
    return any(r == best.road for targets in self.memory.exits.get(self.now.road, {}).values() for r, _ in targets)

  def move(self, meters: float) -> None:
    if self.now is not None:
      self.now = Near(self.now.road, self.now.at + max(meters, 0.0), self.now.side)

  def look(self, horizon: float = HORIZON, route=None) -> Ahead | None:
    if self.now is None or self.agreed < self.AGREE or self.now.at > len(self.memory.roads[self.now.road]) * STEP:
      return None
    legs, fork = self.memory.follow(self.now.road, self.now.at, horizon, route)
    here = self.memory.evidence(self.now.road).at(self.now.at)
    until = legs[-1][3] + legs[-1][2] - legs[-1][1] if legs else 0.0
    return Ahead(here["seen"], min(until, horizon), fork, self.now.side, here, self.memory.along(legs))


# *** summary ***


def size(memory: Memory) -> dict:
  """Numbers without places."""
  count = [np.zeros(len(r), np.int32) for r in memory.roads]
  for p in memory.passes:
    for r, a, b in p.stretches():
      count[r][p.at[a] : p.at[b - 1] + 1] += 1
  once, again = sum(int((c == 1).sum()) for c in count), sum(int((c > 1).sum()) for c in count)
  return {"roads": len(memory.roads), "drives": len(memory.drives()), "km": round((once + again) * STEP / 1000, 1),
          "km_driven_again": round(again * STEP / 1000, 1)}
