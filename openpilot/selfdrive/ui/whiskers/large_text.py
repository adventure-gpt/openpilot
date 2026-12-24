"""Larger text while driving (WhiskersPilot, idea 29): the setting WhiskersLargeText.

The driving screen asks for each size with size(), and asks what fits where with fit().
"""
from __future__ import annotations

import time

from openpilot.common.params import Params
from openpilot.whiskers import features

PARAM = "WhiskersLargeText"
FACTOR = 1.25
SETTINGS_EVERY = 1.0  # seconds

_params: Params | None = None
_read_at: float | None = None
_on = False


def on() -> bool:
  global _params, _read_at, _on
  now = time.monotonic()
  if _read_at is None or now - _read_at >= SETTINGS_EVERY:
    _read_at = now
    try:
      _params = _params or Params()
      _on = features.on(_params, PARAM)
    except Exception:
      _on = False
  return _on


def refresh() -> None:
  """Read the setting at the next call: for tests and screenshots."""
  global _read_at, _params
  _read_at, _params = None, None


def size(normal: int) -> int:
  return round(normal * FACTOR) if on() else normal


def fit(wanted: int, width: float, max_width: float) -> int:
  """The font size at which a text that is `width` wide at `wanted` fits into max_width."""
  return wanted if width <= max_width else int(wanted * max_width / width)
