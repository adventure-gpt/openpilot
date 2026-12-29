"""Reads openpilot logs, also on Windows without a build: from a tree's *.capnp files alone.

AUDIT_SCHEMA: a folder with openpilot/cereal/*.capnp and car/car.capnp of the build that drove. Without it, the built openpilot of this tree is used."""

import os
import struct

import zstandard

_log = None


def schema():
  global _log
  if _log is None:
    where = os.environ.get("AUDIT_SCHEMA")
    if where:
      import capnp

      capnp.remove_import_hook()
      cereal = os.path.join(where, "openpilot", "cereal")
      _log = capnp.load(os.path.join(cereal, "log.capnp"), imports=[cereal, os.path.join(cereal, "include"), os.path.join(where, "car")])
    else:
      from openpilot.cereal import log

      _log = log
  return _log


def unpacked(path):
  with open(path, "rb") as f:
    raw = f.read()
  # in large pieces: with the usual 128 KB it took 8 s instead of half a second for a minute of driving, all of it for putting the pieces together
  return zstandard.ZstdDecompressor().decompressobj(write_size=1 << 22).decompress(raw) if path.endswith(".zst") else raw


def read(path):
  """Every message in the order of its time. A log that ends in the middle of a message gives what is there."""
  raw = unpacked(path)
  out = []
  try:
    for m in schema().Event.read_multiple_bytes(raw):
      out.append((m.logMonoTime, m))
  except Exception as e:
    print("cut short:", os.path.basename(os.path.dirname(path)), str(e)[:80], flush=True)
  out.sort(key=lambda x: x[0])
  return out


def only(path, kinds):
  """[(time, message)] of these kinds alone, in the order of their time. Many times faster than read(): the others are skipped by the number of their kind,
  without looking into them"""
  raw = unpacked(path)
  event = schema().Event
  node = event.schema.node.struct
  wanted = {f.discriminantValue for f in node.fields if f.name in kinds}
  assert len(wanted) == len(set(kinds)), "no such message: " + ", ".join(set(kinds) - {f.name for f in node.fields})
  at, out, view = 0, [], memoryview(raw)
  while at + 8 <= len(raw):
    count = struct.unpack_from("<I", raw, at)[0] + 1
    if count > 512:
      break
    head = 4 + 4 * count
    head += head % 8
    if at + head > len(raw):
      break
    end = at + head + 8 * sum(struct.unpack_from(f"<{count}I", raw, at + 4))
    if end > len(raw):
      break
    root = struct.unpack_from("<Q", raw, at + head)[0]
    known = root & 3 == 0  # a plain pointer to the message's struct, in the same piece
    offset = (root & 0xFFFFFFFF) >> 2
    offset -= (offset & 0x20000000) << 1
    if not known or struct.unpack_from("<H", raw, at + head + 8 * (1 + offset) + 2 * node.discriminantOffset)[0] in wanted:
      with event.from_bytes(bytes(view[at:end]), traversal_limit_in_words=2**62) as m:
        if known or m.which() in kinds:
          out.append((m.logMonoTime, m))
    at = end
  out.sort(key=lambda x: x[0])
  return out
