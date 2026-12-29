"""Reads openpilot logs, also on Windows without a build: from a tree's *.capnp files alone.

AUDIT_SCHEMA: a folder with openpilot/cereal/*.capnp and car/car.capnp of the build that drove. Without it, the built openpilot of this tree is used."""

import os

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


def read(path):
  """Every message in the order of its time. A log that ends in the middle of a message gives what is there."""
  with open(path, "rb") as f:
    raw = f.read()
  if path.endswith(".zst"):
    raw = zstandard.ZstdDecompressor().decompressobj().decompress(raw)
  out = []
  try:
    for m in schema().Event.read_multiple_bytes(raw):
      out.append((m.logMonoTime, m))
  except Exception as e:
    print("cut short:", os.path.basename(os.path.dirname(path)), str(e)[:80], flush=True)
  out.sort(key=lambda x: x[0])
  return out
