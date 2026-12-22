"""Write a small PMTiles map from a list of roads, for simulation and tests (WhiskersPilot)."""
import gzip
import struct
from pathlib import Path

import numpy as np

from openpilot.selfdrive.navigation.pmtiles import tile_id
from openpilot.selfdrive.navigation.renderer import mercator

EXTENT = 4096


def varint(value: int) -> bytes:
  out = bytearray()
  while value > 127:
    out.append((value & 127) | 128)
    value >>= 7
  out.append(value)
  return bytes(out)


def field(number: int, value: bytes | int) -> bytes:
  if isinstance(value, bytes):
    return varint(number << 3 | 2) + varint(len(value)) + value
  return varint(number << 3) + varint(value)


def zigzag(value: int) -> int:
  return value * 2 if value >= 0 else -value * 2 - 1


def tile(roads: list[tuple[np.ndarray, dict[str, str]]]) -> bytes:
  """A vector tile. Roads: (points as fractions of the tile, properties)."""
  keys: list[str] = []
  values: list[str] = []
  features = b''
  for points, properties in roads:
    tags = b''
    for key, value in properties.items():
      for item, known in ((key, keys), (value, values)):
        if item not in known:
          known.append(item)
        tags += varint(known.index(item))
    grid = np.round(points * EXTENT).astype(int)
    steps = [zigzag(int(v)) for v in np.diff(grid, axis=0, prepend=np.zeros((1, 2), dtype=int)).ravel()]
    commands = [9, *steps[:2], (len(points) - 1) << 3 | 2, *steps[2:]]
    features += field(2, field(2, tags) + field(3, 2) + field(4, b''.join(varint(c) for c in commands)))
  layer = field(15, 2) + field(1, b'roads') + features + b''.join(field(3, k.encode()) for k in keys)
  return field(3, layer + b''.join(field(4, field(1, v.encode())) for v in values) + field(5, EXTENT))


def write_map(path: Path, roads: list[tuple[np.ndarray, dict[str, str]]], zoom: int = 15, border: int = 1) -> None:
  """Roads: ((longitude, latitude) points, properties such as kind, kind_detail and oneway). `border` tiles around them exist too."""
  placed = [(mercator(np.asarray(points, dtype=np.float64)) * (1 << zoom), properties) for points, properties in roads]
  corners = np.concatenate([p for p, _ in placed])
  low, high = np.floor(corners.min(axis=0)).astype(int) - border, np.floor(corners.max(axis=0)).astype(int) + border
  tiles = {}
  for x in range(low[0], high[0] + 1):
    for y in range(low[1], high[1] + 1):
      # a whole road in every tile near it: longer than real tiles hold, and drawn the same
      tiles[tile_id(zoom, x, y)] = gzip.compress(tile([(p - [x, y], properties) for p, properties in placed]), mtime=0)
  ids = sorted(tiles)
  offsets = np.cumsum([0] + [len(tiles[i]) for i in ids])
  directory = varint(len(ids)) + b''.join(varint(i - previous) for i, previous in zip(ids, [0, *ids[:-1]], strict=True)) + varint(1) * len(ids)
  directory += b''.join(varint(len(tiles[i])) for i in ids) + b''.join(varint(int(o) + 1) for o in offsets[:-1])
  root, metadata, data = gzip.compress(directory, mtime=0), gzip.compress(b'{"vector_layers":[{"id":"roads"}]}', mtime=0), b''.join(tiles[i] for i in ids)
  header = bytearray(127)
  header[:8] = b'PMTiles\x03'
  sections = [127, len(root), 127 + len(root), len(metadata), 127 + len(root) + len(metadata), 0, 127 + len(root) + len(metadata), len(data)]
  struct.pack_into('<11Q', header, 8, *sections, len(ids), len(ids), len(ids))
  header[96:102] = bytes([1, 2, 2, 1, zoom, zoom])
  path.write_bytes(bytes(header) + root + metadata + data)
