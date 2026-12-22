"""Keeps a route model that crashes modeld from doing it twice (WhiskersPilot).

An exception while loading or running the k-model is caught by modeld, but a crash in the GPU driver takes the whole
process with it. manager then restarts modeld, which would load the same model and crash again, leaving no driving
model at all. So the risky moments are bracketed by a persistent marker: a marker still set when modeld starts means the
last run died there. That start goes straight to the stock model, and after MAX_CRASHES the k-model stays off until the
software changes.
"""
from __future__ import annotations

from openpilot.common.params import Params

PARAM = "WhiskersRouteModelGuard"
MAX_CRASHES = 2
SETTLED_FRAMES = 200  # 10 s of running counts as working


class ModelGuard:
  def __init__(self, params: Params, commit: str):
    self.params = params
    state = params.get(PARAM)
    if not isinstance(state, dict) or state.get("commit") != commit:
      state = {"commit": commit, "crashes": 0, "armed": False}
    self.crashed_last_time = bool(state["armed"])
    self.state = {"commit": commit, "crashes": int(state["crashes"]) + self.crashed_last_time, "armed": False}
    self.frames = 0
    self.settled = False
    if self.crashed_last_time:
      self._write()

  def _write(self, block: bool = True) -> None:
    self.params.put(PARAM, self.state, block=block)

  @property
  def blocked(self) -> str:
    """Why the k-model must not be loaded now, or an empty string."""
    if self.state["crashes"] >= MAX_CRASHES:
      return "crashed on this device, off until the next update"
    if self.crashed_last_time:
      return "crashed, using the stock model for now"
    return ""

  def arm(self) -> None:
    """Call right before loading the k-model, and before it first runs."""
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
    """Clear the marker on an orderly exit."""
    state = params.get(PARAM)
    if isinstance(state, dict) and state.get("armed"):
      params.put(PARAM, state | {"armed": False}, block=True)

  def ran(self) -> None:
    """Call after every frame the k-model completes."""
    if not self.settled:
      self.frames += 1
      if self.frames >= SETTLED_FRAMES:
        self.settled = True
        self.state["crashes"] = 0  # it works here; old crashes don't add up over months
        self.state["armed"] = False
        self._write(block=False)  # possibly while engaged: never wait for the disk here
