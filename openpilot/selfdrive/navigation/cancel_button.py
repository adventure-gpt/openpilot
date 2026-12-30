"""Ends the route when the driver holds the cruise control's cancel button (WhiskersPilot).

A short press only cancels cruise, as always. navd looks once a second, and a button's press and release are in one message each, so it reads every
carState since the last look instead of only the newest.
"""
from collections.abc import Iterable

from opendbc.car.structs import car

HOLD = 5.0  # s
GAP = 0.5   # s without a message: nobody knows whether the button was let go in between

ButtonType = car.CarState.ButtonEvent.Type


class CancelButton:
  def __init__(self):
    self.pressed_at: float | None = None
    self.last = 0.0

  def held(self, states: Iterable[tuple[float, car.CarState]]) -> bool:
    """states: (time in s, carState), all since the last call, in order. True once for each time that the button is held long enough"""
    done = False
    for now, CS in states:
      if not 0.0 <= now - self.last < GAP:
        self.pressed_at = None
      self.last = now
      for event in CS.buttonEvents:
        if event.type == ButtonType.cancel:
          self.pressed_at = now if event.pressed else None
        elif event.pressed:  # another button at the same time: that is something else
          self.pressed_at = None
      if self.pressed_at is not None and now - self.pressed_at >= HOLD:
        self.pressed_at, done = None, True
    return done
