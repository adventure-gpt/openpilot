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
STOPS_FOR = 2  # looks, half a second, that a red light to stop for counts after the last one that said so
BEYOND = 60.0  # m that it may be told behind the place where the car will stand: it was 33 m at 0000004a 8:40
SILENT = 1.0   # s without a look, and nothing is known


def near(places, distance: float) -> bool:
  return any(abs(place - distance) < NEAR for place in places)


class SeenLights:
  def __init__(self):
    self.green: list[tuple[float, int]] = []  # m ahead, looks since. Places whose last clear color was green
    self.red: list[tuple[float, int]] = []
    self.signs: list[float] = []              # m to stop signs that the camera sees and that are for us
    self.reds: list[tuple[float, int]] = []   # like red, with those that signsd isn't sure of or thinks are another road's
    self.sure: list[tuple[float, int]] = []   # like red, but gone as soon as it is green or isn't told for a moment: STOPS_FOR
    self.silent = 0.0                         # s since the last look

  def update(self, sm, v_ego: float, dt: float) -> None:
    """Every frame"""
    self.drive(max(v_ego, 0.0) * dt)
    self.silent += dt
    if getattr(sm, 'updated', {}).get(SERVICE) and sm.valid[SERVICE]:
      self.read(sm[SERVICE])

  def drive(self, meters: float) -> None:
    self.green, self.red, self.reds = ([(place - meters, looks) for place, looks in lights if place - meters > PASSED]
                                       for lights in (self.green, self.red, self.reds))
    self.sure = [(place - meters, looks) for place, looks in self.sure if place - meters > PASSED]
    self.signs = [place - meters for place in self.signs]

  def read(self, message) -> None:
    """A new whiskersRoadSigns. When none come any more, what was seen counts until the car has passed it"""
    if not message.looking:
      return
    self.silent = 0.0
    seen = [s for s in message.stops if s.camera and math.isfinite(s.distance)]
    self.signs = [s.distance for s in seen if s.kind == 'stopSign' and s.action == 'stop']
    lights = [s for s in seen if s.kind == 'signal' and s.distance > PASSED]
    red = [s.distance for s in lights if s.action == 'stop']
    green = [s.distance for s in lights if s.lamp == 'green' and s.strong and s.why != RED_AND_GREEN and not near(red, s.distance)]
    self.reds = [(s.distance, 0) for s in lights if s.lamp == 'red' or s.why == RED_AND_GREEN] + [
      (place, looks + 1) for place, looks in self.reds if looks < KEPT]
    self.red = [(place, 0) for place in red] + [(place, looks + 1) for place, looks in self.red if looks < KEPT]
    self.sure = [(place, 0) for place in red] + [
      (place, looks + 1) for place, looks in self.sure if looks + 1 < STOPS_FOR and not near(green, place)]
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

  def stops(self, distance: float) -> bool:
    """Is there a red light to stop for, now, where the car means to stand this many m ahead?"""
    return self.silent < SILENT and any(-NEAR < place - distance < BEYOND for place, _ in self.sure)

  def clear(self, distance: float) -> bool:
    """The same for a light on the map, with no red one anywhere up to there. On 0x20 a green one farther on was told where the car came to a red one"""
    return self.go(distance) and not any(place < distance + NEAR for place, _ in self.reds)
