"""What went to comma, written down on the device (WhiskersPilot).

Only while comma's servers are on. One line of JSON for every file that was sent or offered, with its SHA-256, so that it can be compared with
the drive on the device and with comma's own copy (tools/whiskers/research.py payload and compare), and one for everything their servers asked
this device to do. It changes nothing about what is sent.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, UTC
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import drive_records

NAME = "comma.jsonl"
SENT = (200, 201)  # the answers after which the server has it. 412: it doesn't want it. 401 and 403: it isn't allowed, or has it
SECRET = {"url", "headers", "sdp", "remote_ws_uri"}  # signed links and the like


def path() -> Path:
  return drive_records.folder() / NAME


def _write(**entry) -> None:
  """A problem with the ledger is never one for what it is about."""
  try:
    path().parent.mkdir(parents=True, exist_ok=True)
    with open(path(), "a") as f:
      f.write(json.dumps({"time": datetime.now(UTC).isoformat(timespec="seconds"), **entry}) + "\n")
  except (OSError, TypeError, ValueError):
    cloudlog.exception("couldn't write down what went to comma")


def digest(file: str | os.PathLike) -> str:
  with open(file, "rb") as f:
    return hashlib.file_digest(f, "sha256").hexdigest()


def sent(file: str, status: int | None, how: str) -> None:
  """After every attempt. status is the server's answer, None without one. how: "automatic", or "requested" by their servers."""
  try:
    size, sha256 = os.path.getsize(file), digest(file)
  except OSError:
    size, sha256 = -1, ""
  _write(event="file", file=os.path.relpath(file, Paths.log_root()), size=size, sha256=sha256, status=status, how=how)


def asked(method: str, params) -> None:
  def shown(value):
    if isinstance(value, dict):
      return {k: "..." if k in SECRET else shown(v) for k, v in value.items()}
    return [shown(v) for v in value] if isinstance(value, list) else value
  _write(event="request", method=method, params=shown(params))


def entries(file: Path | None = None) -> list[dict]:
  found = []
  try:
    with open(file or path(), errors="replace") as f:  # a power cut can leave anything
      for line in f:
        try:
          entry = json.loads(line)
        except ValueError:  # cut off by a power cut
          continue
        if isinstance(entry, dict):
          found.append(entry)
  except OSError:
    pass
  return found
