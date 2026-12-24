"""Accepts places shared from a phone's map app (WhiskersPilot). navweb.py serves these paths."""
from __future__ import annotations

from collections.abc import Callable

GET: dict[str, Callable] = {}   # path: function(handler, query as a dict of lists)
POST: dict[str, Callable] = {}  # path: function(handler, body as a dict)
