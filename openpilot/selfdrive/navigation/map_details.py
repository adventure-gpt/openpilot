"""The road details that go with an offline map (WhiskersPilot): speed limits, stops, road names and addresses from OpenStreetMap.

The map picture and the route model read a .pmtiles file, which has none of these. They are in a second file beside it, `<name>.details.sqlite`,
made on the PC by openpilot/tools/whiskers/map_details.py. A device without one knows nothing about limits and stops; nothing else changes.

The roads are cut into edges at every intersection, so that "what is ahead" can be followed from edge to edge. Edges are found by place
through a grid of cells about 500 m on a side. Data © OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

FORMAT = 1
SUFFIX = ".details.sqlite"
CELL = 0.005                # degrees
COORDINATE = 1e-6           # degrees in one unit of a stored point, about 0.1 m
METERS_PER_DEGREE = 2 * math.pi * 6371008.8 / 360

# edge flags
ONE_WAY = 1                 # driven from node a to node b only
LINK = 2                    # a ramp or slip road
ROUNDABOUT = 4

# control kinds, in the order of WhiskersMapInfo.Kind
STOP, SIGNAL, YIELD, RAILROAD = range(4)
KINDS = ("stopSign", "signal", "yield", "railroad")

# how it is known that a control is there, in the order of WhiskersMapInfo.Basis
MAPPED, LISTED, GUESSED, LEARNED = range(4)
BASES = ("mapped", "published", "expected", "learned")

# which way a control faces: forward is from node a to node b
FORWARD, BACKWARD = 1, 2
FORWARD_SURE, BACKWARD_SURE = 4, 8
# where it is from, in the same number: neither is OpenStreetMap itself
PUBLISHED = 16              # a state's or a city's own list of its signs
EXPECTED = 32               # nobody has seen one: where roads meet like this there usually is one. Never sure
ENDS = 64                   # with EXPECTED: the road ends there, at another one, so that a car has to turn off and slow down in any case

# road classes: a higher one has the right of way
SERVICE, LIVING, LOCAL, TERTIARY, SECONDARY, PRIMARY, TRUNK, MOTORWAY = range(8)

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE name (id INTEGER PRIMARY KEY, name TEXT, ref TEXT);
CREATE TABLE edge (id INTEGER PRIMARY KEY, a INTEGER, b INTEGER, rank INTEGER, flags INTEGER, name INTEGER,
                   speed_forward INTEGER, speed_backward INTEGER, advisory_forward INTEGER, advisory_backward INTEGER,
                   lat INTEGER, lon INTEGER, deltas BLOB);
CREATE TABLE cell (cell INTEGER, edge INTEGER, PRIMARY KEY (cell, edge)) WITHOUT ROWID;
CREATE TABLE node (node INTEGER, edge INTEGER, PRIMARY KEY (node, edge)) WITHOUT ROWID;
CREATE TABLE control (edge INTEGER, position INTEGER, kind INTEGER, facing INTEGER, PRIMARY KEY (edge, position, kind)) WITHOUT ROWID;
CREATE TABLE street (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE word (word TEXT, street INTEGER, PRIMARY KEY (word, street)) WITHOUT ROWID;
CREATE TABLE place (id INTEGER PRIMARY KEY, city TEXT, state TEXT, postcode TEXT);
CREATE TABLE address (street INTEGER, number TEXT, place INTEGER, lat INTEGER, lon INTEGER, PRIMARY KEY (street, number, place)) WITHOUT ROWID;
"""


def cell_of(latitude: float, longitude: float) -> int:
  return (math.floor(latitude / CELL) + 20000) * 100000 + math.floor(longitude / CELL) + 40000


def encode_points(points: np.ndarray) -> tuple[int, int, bytes]:
  """(latitude, longitude, steps) of (longitude, latitude) points. A step too long for 16 bits is taken in parts."""
  grid = np.round(np.asarray(points, dtype=np.float64) / COORDINATE).astype(np.int64)
  steps = np.diff(grid, axis=0)
  parts = np.maximum(1, -(-np.abs(steps).max(axis=1) // 32000))
  if (parts > 1).any():
    steps = np.concatenate([np.diff(np.round(np.linspace(0, step, n + 1)), axis=0) for step, n in zip(steps, parts, strict=True)])
  return int(grid[0, 1]), int(grid[0, 0]), steps.astype('<i2').tobytes()


def decode_points(latitude: int, longitude: int, deltas: bytes) -> np.ndarray:
  steps = np.frombuffer(deltas, dtype='<i2').reshape((-1, 2)).astype(np.int64)
  return np.concatenate((np.array([[longitude, latitude]], dtype=np.int64), steps)).cumsum(axis=0) * COORDINATE


def lengths_along(points: np.ndarray) -> np.ndarray:
  """Meters from the first of some (longitude, latitude) points to each."""
  steps = np.diff(points, axis=0) * METERS_PER_DEGREE
  steps[:, 0] *= np.cos(np.radians(points[:-1, 1]))
  return np.r_[0.0, np.cumsum(np.hypot(steps[:, 0], steps[:, 1]))]


@dataclass(frozen=True)
class Control:
  position: float   # meters from node a
  kind: int
  facing: int

  @property
  def basis(self) -> int:
    return LISTED if self.facing & PUBLISHED else GUESSED if self.facing & EXPECTED else MAPPED

  @property
  def road_ends(self) -> bool:
    return bool(self.facing & ENDS)


@dataclass(frozen=True, eq=False)
class Segments:
  """The straight pieces of many edges side by side, to find the road at a place without going through them one by one."""
  start: np.ndarray     # (n, 2), (longitude, latitude)
  end: np.ndarray
  edge: np.ndarray      # edge ids
  along: np.ndarray     # meters from the edge's node a to the start
  length: np.ndarray    # meters
  bearing: np.ndarray   # degrees clockwise from north, from start to end
  one_way: np.ndarray
  service: np.ndarray

  @staticmethod
  def of(edges: list) -> Segments:
    if not edges:
      empty = np.empty(0)
      return Segments(np.empty((0, 2)), np.empty((0, 2)), np.empty(0, int), empty, empty, empty, np.empty(0, bool), np.empty(0, bool))
    start = np.concatenate([e.points[:-1] for e in edges])
    end = np.concatenate([e.points[1:] for e in edges])
    count = [len(e.points) - 1 for e in edges]
    east = (end[:, 0] - start[:, 0]) * np.cos(np.radians(start[:, 1]))
    return Segments(start, end, np.repeat([e.id for e in edges], count), np.concatenate([e.along[:-1] for e in edges]),
                    np.concatenate([np.diff(e.along) for e in edges]), np.degrees(np.arctan2(east, end[:, 1] - start[:, 1])),
                    np.repeat([e.one_way for e in edges], count), np.repeat([e.rank == SERVICE for e in edges], count))

  @staticmethod
  def join(parts: list) -> Segments:
    if len(parts) == 1:
      return parts[0]
    return Segments(*(np.concatenate([getattr(p, name) for p in parts]) for name in Segments.__dataclass_fields__))


@dataclass(frozen=True, eq=False)
class Edge:
  id: int
  a: int
  b: int
  rank: int
  flags: int
  name: str
  ref: str
  speed: tuple[float, float]      # m/s, forward and backward, 0 if unknown
  advisory: tuple[float, float]
  points: np.ndarray              # (longitude, latitude)
  along: np.ndarray               # meters from node a to each point
  controls: tuple[Control, ...] = field(default=())

  @property
  def length(self) -> float:
    return float(self.along[-1])

  @property
  def one_way(self) -> bool:
    return bool(self.flags & ONE_WAY)


class MapDetails:
  """One details file, read only. Not for use from two threads."""

  def __init__(self, path: str | Path):
    self.path = Path(path)
    self.db = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
    try:
      meta = dict(self.db.execute("SELECT key, value FROM meta"))
      if int(meta.get("format", 0)) != FORMAT:
        raise ValueError(f"map details in format {meta.get('format')}, this build reads {FORMAT}")
      self.bounds = tuple(float(v) for v in meta["bounds"].split(","))  # west, south, east, north
      self.db.execute("PRAGMA mmap_size=0")
      self.db.execute("PRAGMA cache_size=-4096")  # KiB
    except Exception:
      self.db.close()
      raise
    self.edge = lru_cache(maxsize=4096)(self._edge)
    self.cell = lru_cache(maxsize=64)(self._cell)
    self.segments = lru_cache(maxsize=16)(self._segments)
    self.at = lru_cache(maxsize=2048)(self._at)
    self.onward: dict = {}  # where the road goes after an edge, kept by road_ahead.follow()

  def covers(self, latitude: float, longitude: float) -> bool:
    west, south, east, north = self.bounds
    return south <= latitude <= north and west <= longitude <= east

  def _cell(self, cell: int) -> tuple[int, ...]:
    return tuple(row[0] for row in self.db.execute("SELECT edge FROM cell WHERE cell = ?", (cell,)))

  def _segments(self, cell: int) -> Segments:
    return Segments.of([self.edge(i) for i in self.cell(cell)])

  def near(self, latitude: float, longitude: float, radius: float) -> Segments:
    """The segments of every cell within `radius` meters: more than those within it. An edge in several cells is there several times."""
    dlat = radius / METERS_PER_DEGREE
    dlon = dlat / max(math.cos(math.radians(latitude)), 0.05)
    cells = [(row + 20000) * 100000 + column + 40000
             for row in range(math.floor((latitude - dlat) / CELL), math.floor((latitude + dlat) / CELL) + 1)
             for column in range(math.floor((longitude - dlon) / CELL), math.floor((longitude + dlon) / CELL) + 1)]
    return Segments.join([self.segments(c) for c in cells])

  def _at(self, node: int) -> tuple[int, ...]:
    return tuple(row[0] for row in self.db.execute("SELECT edge FROM node WHERE node = ?", (node,)))

  def _edge(self, edge_id: int) -> Edge:
    row = self.db.execute("SELECT a, b, rank, flags, edge.name, speed_forward, speed_backward, advisory_forward, advisory_backward, lat, lon, deltas, " +
                          "name.name, ref FROM edge LEFT JOIN name ON name.id = edge.name WHERE edge.id = ?", (edge_id,)).fetchone()
    a, b, rank, flags, _, speed_f, speed_b, advisory_f, advisory_b, lat, lon, deltas, name, ref = row
    points = decode_points(lat, lon, deltas)
    controls = tuple(Control(position / 10.0, kind, facing) for position, kind, facing in
                     self.db.execute("SELECT position, kind, facing FROM control WHERE edge = ? ORDER BY position", (edge_id,)))
    return Edge(edge_id, a, b, rank, flags, name or "", ref or "", (speed_f / 100.0, speed_b / 100.0), (advisory_f / 100.0, advisory_b / 100.0),
                points, lengths_along(points), controls)

  def close(self) -> None:
    self.db.close()


def files_in(folder: Path) -> list[Path]:
  """The details files in a folder, newest first."""
  try:
    return sorted(folder.glob(f"*{SUFFIX}"), key=lambda p: p.stat().st_mtime, reverse=True)
  except OSError:
    return []
