"""Goes on with the trip after a stop on the way (WhiskersPilot).

The destination is forgotten whenever the car is switched off, as in openpilot. After five minutes at a gas station the route was gone, and had to be looked
up again. So navd notes where it is going, and after a short stop puts the destination back. Not when the driver ended the route or had arrived.
"""
from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

from openpilot.common.params import Params
from openpilot.selfdrive.navigation.route import local_meters

PARAM = "NavUnfinishedTrip"
GOES_ON = "NavTripGoesOn"  # there while the destination is the one from before the stop, once the car's position is known. The driver is told
SETTING = "WhiskersContinueTrip"
STOP = 90 * 60.0     # s. After a longer one it was a destination of its own, and the next drive may well be the way back
THERE = 500.0        # m as the crow flies: near enough to have arrived, parking lots are large
NOTE_EVERY = 30      # updates (seconds)
ENDED_AFTER = 10     # updates without a destination. When the car is switched off navd lives on for a moment, and that ends no trip


def forget(params: Params) -> None:
  if params.get(PARAM) is not None:
    params.remove(PARAM)


class UnfinishedTrip:
  def __init__(self, params: Params, clock: Callable[[], float] = time.time):  # noqa: TID251 - goes on across a restart of the 3X
    self.params, self.clock = params, clock
    self.noted: dict | None = None  # the destination in the note
    self.updates = self.without = 0
    self.back: dict | None = None  # the destination that was put back, until there is a position
    self.going_on: dict | None = None  # and from then on, while it is the destination

  def go_on(self, wanted: bool) -> bool:
    """Once, when navd starts: puts the destination of the trip back."""
    trip = self.params.get(PARAM)
    if not isinstance(trip, dict) or self.params.get("NavDestination") is not None:
      return False
    try:
      place, away = dict(trip["place"]), self.clock() - float(trip["time"])
      if wanted and 0 <= away <= STOP and np.isfinite([float(place["latitude"]), float(place["longitude"])]).all():
        self.params.put("NavDestination", place, block=True)
        self.back = place
        return True
    except (KeyError, TypeError, ValueError):
      pass
    forget(self.params)
    return False

  def update(self, position: tuple[float, float] | None, arrived: bool) -> None:
    """Every second. position and the route are (longitude, latitude)."""
    destination = self.params.get("NavDestination")
    if destination is None:
      self._say(None)
      self.noted = None
      self.without += 1
      if self.without == ENDED_AFTER:
        forget(self.params)
      return
    self.without = 0
    self.updates += 1
    if self.back is not None and position is not None:
      put_back, self.back = self.back, None
      # it was reached without a position, and the route would lead back to where the car stood. Not one that was chosen since
      if destination == put_back:
        if self.near(position, destination):
          self.params.remove("NavDestination")
          forget(self.params)
          return
        self._say(destination)
    # a way that was chosen goes through places that may lie behind the car by now
    place = {k: v for k, v in destination.items() if k != "via"}
    if place != self.going_on:
      self._say(None)
    if place == self.noted and self.updates % NOTE_EVERY:
      return
    self.noted = place
    if arrived or (position is not None and self.near(position, place)):
      forget(self.params)
    else:
      self.params.put(PARAM, {"place": place, "time": self.clock()})

  def _say(self, place: dict | None) -> None:
    if place != self.going_on:
      self.going_on = place
      if place is not None:
        self.params.put_bool(GOES_ON, True)
      else:
        self.params.remove(GOES_ON)

  @staticmethod
  def near(position: tuple[float, float], place: dict) -> bool:
    return bool(np.linalg.norm(local_meters(position, (place["longitude"], place["latitude"]))) < THERE)
