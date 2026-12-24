"""Keeps a route model that crashes modeld from doing it twice (WhiskersPilot).

An exception while loading or running the k-model is caught by modeld, but a crash in the GPU driver takes the whole
process with it. manager then restarts modeld, which would load the same model and crash again, leaving no driving
model at all. So the risky moments are bracketed by a persistent marker: a marker still set when modeld starts means the
last run died there. That start goes straight to the stock model, and after MAX_CRASHES the k-model stays off until the
software changes.

Each route model has its own count, so a newer one that crashes doesn't take the standard one with it. The standard one's
is at the top of the param, the others' are under "others".
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.whiskers.models import KNAV

PARAM = "WhiskersRouteModelGuard"
MAX_CRASHES = 2
SETTLED_FRAMES = 200  # 10 s of running counts as working


class ModelGuard:
  def __init__(self, params: Params, commit: str, model: str = KNAV):
    self.params = params
    self.model = model
    state = self._read(params)
    if state.get("commit") != commit:
      state = {"commit": commit}
    mine = state if model == KNAV else state.get("others", {}).get(model, {})
    self.crashed_last_time = bool(mine.get("armed"))
    self.state = {"commit": commit, "crashes": int(mine.get("crashes", 0)) + self.crashed_last_time, "armed": False}
    self.frames = 0
    self.settled = False
    if self.crashed_last_time:
      self._write()

  @staticmethod
  def _read(params: Params) -> dict:
    state = params.get(PARAM)
    return state if isinstance(state, dict) else {}

  def _write(self, block: bool = True) -> None:
    stored = self._read(self.params)
    if stored.get("commit") != self.state["commit"]:
      stored = {"commit": self.state["commit"], "crashes": 0, "armed": False}
    if self.model == KNAV:
      stored |= self.state
    else:
      stored.setdefault("others", {})[self.model] = {"crashes": self.state["crashes"], "armed": self.state["armed"]}
    self.params.put(PARAM, stored, block=block)

  @property
  def blocked(self) -> str:
    """Why this route model must not be loaded now, or an empty string."""
    if self.state["crashes"] >= MAX_CRASHES:
      return "crashed on this device, off until the next update"
    if self.crashed_last_time:
      return "crashed, using the stock model for now" if self.model == KNAV else "crashed last time"
    return ""

  @staticmethod
  def gave_up(params: Params, model: str) -> bool:
    """For the settings: this model crashed too often to be offered."""
    state = ModelGuard._read(params)
    mine = state if model == KNAV else state.get("others", {}).get(model, {})
    return mine.get("crashes", 0) >= MAX_CRASHES

  def arm(self) -> None:
    """Call right before loading the route model, and before it first runs."""
    if not self.state["armed"] and not self.settled:
      self.frames = 0
      self.state["armed"] = True
      self._write()

  def disarm(self, block: bool = True) -> None:
    if self.state["armed"]:
      self.state["armed"] = False
      self._write(block)

  @staticmethod
  def release(params: Params) -> None:
    """Clear the markers on an orderly exit."""
    state = params.get(PARAM)
    if isinstance(state, dict):
      entries = [state, *state.get("others", {}).values()]
      if any(e.get("armed") for e in entries):
        for entry in entries:
          entry["armed"] = False
        params.put(PARAM, state, block=True)

  def ran(self) -> None:
    """Call after every frame the route model completes."""
    if not self.settled:
      self.frames += 1
      if self.frames >= SETTLED_FRAMES:
        self.settled = True
        self.state["crashes"] = 0  # it works here; old crashes don't add up over months
        self.state["armed"] = False
        self._write(block=False)  # possibly while engaged: never wait for the disk here
