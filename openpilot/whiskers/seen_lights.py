"""Traffic lights that the road camera sees, for the places where only habit says that there is a stop (WhiskersPilot).

The car learns where it always stops (road_memory.py, navigation/known_stops.py). At a light that no map has, it has learned a red light, and would
brake at a green one. signsd sees the light (whiskersRoadSigns). Without its messages nothing here ever says anything, and all goes on as before.

Only two things count as a light: a green lamp, and a red one that signsd is sure enough of to stop for. On the recorded drives neither was ever near one
of the nine real stop signs. Lights of any color were, at four of them: brake lights, beacons, and lights farther on.

A place is called off by green, never by red: brakes that are let go in front of a red light would be worse than a stop at a green one. So green doesn't
count beside a red one, now or within the last seconds: that is another lane's. After green the place stays called off, also at yellow, until red.
Signs that the map has are never asked about.

By place, not by signsd's numbers: the lights of one junction may be told in two or three entries with the same number, a red and a green one among them.
"""
from __future__ import annotations

import math

SERVICE = 'whiskersRoadSigns'
RED_AND_GREEN = "red and green"  # signsd's reason for lights in one group that don't agree: green for some lane, and nobody knows which
NEAR = 40.0    # m between the light's line and the place. From afar the camera is off by this much, and wide junctions have their lights far behind the line
KEPT = 8       # looks, 2 s, that red counts after it was last seen, and a green light after the camera last saw one there of any color
PASSED = -6.0  # m
BEHIND = 30.0  # m behind a green light that we drove through that still belong to it: the junction


def near(places, distance: float) -> bool:
  return any(abs(place - distance) < NEAR for place in places)


class SeenLights:
  def __init__(self):
    self.green: list[tuple[float, int]] = []  # m ahead, looks since. Places whose last clear color was green
    self.red: list[tuple[float, int]] = []
    self.signs: list[float] = []              # m to stop signs that the camera sees and that are for us
    self.through = math.inf                   # m since the last green light that we drove through

  def update(self, sm, v_ego: float, dt: float) -> None:
    """Every frame"""
    self.drive(max(v_ego, 0.0) * dt)
    if getattr(sm, 'updated', {}).get(SERVICE) and sm.valid[SERVICE]:
      self.read(sm[SERVICE])

  def drive(self, meters: float) -> None:
    passed = any(0.0 < place <= meters and self.go(place) for place, _ in self.green)
    self.through = 0.0 if passed else self.through + meters
    self.green, self.red = ([(place - meters, looks) for place, looks in lights if place - meters > PASSED] for lights in (self.green, self.red))
    self.signs = [place - meters for place in self.signs]

  def read(self, message) -> None:
    """A new whiskersRoadSigns. When none come any more, what was seen counts until the car has passed it"""
    if not message.looking:
      return
    seen = [s for s in message.stops if s.camera and math.isfinite(s.distance)]
    self.signs = [s.distance for s in seen if s.kind == 'stopSign' and s.action == 'stop']
    lights = [s for s in seen if s.kind == 'signal' and s.distance > PASSED]
    red = [s.distance for s in lights if s.action == 'stop']
    green = [s.distance for s in lights if s.lamp == 'green' and s.strong and s.why != RED_AND_GREEN and not near(red, s.distance)]
    self.red = [(place, 0) for place in red] + [(place, looks + 1) for place, looks in self.red if looks < KEPT]
    self.green = [(place, 0) for place in green] + [
      (place, 0 if near([s.distance for s in lights], place) else looks + 1) for place, looks in self.green
      if looks < KEPT and not near(red, place) and not near(green, place)]

  def light(self, distance: float) -> bool:
    """Is there certainly a light at a place this many m ahead, and no stop sign?"""
    return near([place for place, _ in (*self.green, *self.red)], distance) and not near(self.signs, distance)

  def go(self, distance: float) -> bool:
    """Is it a green one? Then a stop that was only learned is called off"""
    return (near([place for place, _ in self.green], distance) and not near([place for place, _ in self.red], distance)
            and not near(self.signs, distance))

  def clear(self, distance: float) -> bool:
    """Is it at a green light, or in the junction behind one? Then nothing is added to what the model brakes there"""
    behind = distance < BEHIND - self.through and not near([place for place, _ in self.red], distance) and not near(self.signs, distance)
    return self.go(distance) or behind
