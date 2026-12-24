"""The steering wheel's lane-keeping button saves a bookmark, like the flag on the screen (WhiskersPilot).

openpilot does nothing with this button. It runs in the UI, which already publishes userBookmark for the flag, because a service has one publisher.
ui_state only keeps the newest carState and would miss presses, so it reads every message itself.
"""
from __future__ import annotations

import time
from collections.abc import Callable

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.whiskers import features

PARAM = "WhiskersWheelBookmark"
STALE = 1.0  # s: an older press is one the UI didn't get to in time
SETTING_EVERY = 1.0  # s


class WheelButton:
  def __init__(self, on_press: Callable[[], None], params: Params | None = None):
    self._on_press = on_press
    self._params = params or Params()
    self._sock = messaging.sub_sock('carState', conflate=False)
    self._on = False
    self._read_at = 0.0
    self._failed = False

  def update(self) -> None:
    """Every frame. It never raises: it runs in the screen's main loop."""
    if self._failed:
      return
    try:
      now = time.monotonic()
      if now - self._read_at >= SETTING_EVERY:
        self._read_at, self._on = now, features.on(self._params, PARAM)
      for data in messaging.drain_sock_raw(self._sock):  # also while off, so that nothing old is left over
        if self._on and ui_state.started:
          self._message(messaging.log_from_bytes(data))
    except Exception:
      cloudlog.exception("the wheel's bookmark button failed, and is off until the next start")
      self._failed = True

  def _message(self, msg) -> None:
    if not msg.valid or (time.monotonic_ns() - msg.logMonoTime) / 1e9 > STALE:
      return
    for event in msg.carState.buttonEvents:
      if event.type == 'lkas' and not event.pressed:  # on the release, so that one press is one bookmark
        self._on_press()
