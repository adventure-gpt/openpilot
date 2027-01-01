"""How much farther than the driving model's place the car may stand at a stop sign, by what the camera shows of the road there (WhiskersPilot).
docs/whiskerspilot/APPROACH.md

The model stops 2 to 3 m short where there is no stop line, and right at one that there is: "about a meter too far back from the line", 2026-12-31. The
map can't tell the two apart, its places are off by meters. So with a painted line in sight the car stands before that, and where several pictures showed
the road and nothing like a line, 1 m farther. If it isn't clear, the model's place stays, as at 0000003d 1:21 with its sunny seam in the asphalt.
"""
from __future__ import annotations

import math
from collections import deque

from openpilot.whiskers.road_signs import BUMPER

SERVICE = 'whiskersRoadSigns'
NO_LINE = 1.0             # m farther where there is none. Bryan drove on by 1.3 and 3.1 m
# ...and up to this where the camera has the sign as well, but not past the place for it, 2 m before the sign. At 0000004f 1:28 that was 2.3 m after the
# model's place, and Bryan drove on to 3.4 m after it
NO_LINE_SIGN = 2.0
# A single look at something like a line ends that, unless the car has stopped there before and that place is farther on as well: at 00000051 4:18 one look
# of nine had a band 1.3 m after the model's place, the camera's place for the sign was 1.7 m after it, the learned one 3, and Bryan drove on by 1.5.
SAME_BAND = 1.0           # m between two looks at the same thing. What was seen twice may be a line, and the car stays before it
TO_LINE = 1.0             # m farther at the most, up to a line that is seen. With 1.5 it came over a crosswalk's edge at 00000007 2:17 in 9 of 100 tries
# At a red light the model stands 4 to 6 m before the line, camera to paint: 5.6 and 5.1 m where openpilot stopped (00000040 2:43, 0000004a 8:54), the driver
# at 2.0, 4.0 and 4.4. The line there is known from 11 to 16 m on. There the car goes on to it only with the paint in sight, never because there is none
LIGHT_BEFORE = 3.0        # m from the camera to the line: about 1 m before the bumper
LIGHT_MOST = 2.5          # m farther than the model's place, at most
BELONGS = 8.0             # m after the model's place, up to where a line can be this stop's. Before it, too: at 0000000e 4:24 the model's place moved past one
BEFORE = 5.0              # m, the same for what may be a line
SHOW = (1.5, 2.0, 2.5, 3.0, 3.5, 4.0)  # m after the model's place, that the pictures have to show: where the bumper is, and what lies before it a meter on
SHOW_SIGN = (*SHOW, 4.5, 5.0)  # the same where it goes on by NO_LINE_SIGN
LOOKS = 3                 # pictures of a part of it, from close enough (stop_line.SHOWN_TO), and each part on one of them at least


class SeenLine:
  def __init__(self):
    self.odometer = 0.0
    self.line: float | None = None
    self.bands: deque[float] = deque(maxlen=20)
    self.looks: deque[tuple[float, float]] = deque(maxlen=20)
    self.signs: list[float] = []  # where to stand for the stop signs that the camera has

  def update(self, sm, v: float, dt: float) -> None:
    self.odometer += max(v, 0.0) * dt
    if SERVICE not in getattr(sm, 'data', {}) or not sm.updated[SERVICE] or not sm.valid[SERVICE]:
      return
    signs = sm[SERVICE]
    self.signs = [self.odometer + s.distance for s in signs.stops if s.kind == 'stopSign' and s.camera and s.action == 'stop' and math.isfinite(s.distance)]
    if signs.line > 0.0:
      self.line = self.odometer + signs.line
    elif self.line is not None and self.line > self.odometer:
      self.line = None  # it was another one's, or none
    if signs.band > 0.0:
      self.bands.append(self.odometer + signs.band)
    if signs.roadTo > signs.roadFrom:
      self.looks.append((self.odometer + signs.roadFrom, self.odometer + signs.roadTo))

  def farther(self, stop: float, learned: float = 0.0) -> float:
    """m. stop: m to the model's place for the camera. learned: m to the place where the car has stopped before, if that is sure"""
    place = self.odometer + stop
    if not math.isfinite(place):
      return 0.0
    near = [band for band in self.bands if -BEFORE < band - place < BELONGS]
    if self.line is not None and self.line - place < BELONGS:
      # the nearest of all looks at it: from farther away it seems to be up to 2 m farther on (00000007 2:17)
      return min(max(min([self.line, *near]) - BUMPER - place, 0.0), TO_LINE)
    sign = min((sign - place for sign in self.signs if sign > place), default=0.0)
    if near:
      agreed = min(sign, learned - stop, NO_LINE_SIGN)
      if agreed <= NO_LINE or max(sign, learned - stop) >= BELONGS or not self._shows(place, SHOW_SIGN):
        return 0.0
      twice = [band for i, band in enumerate(near) if any(abs(band - other) < SAME_BAND for j, other in enumerate(near) if i != j)]
      return max(min([agreed, *(band - BUMPER - place for band in twice)]), 0.0)
    if NO_LINE < sign < BELONGS and self._shows(place, SHOW_SIGN):
      return min(sign, NO_LINE_SIGN)
    return NO_LINE if self._shows(place, SHOW) else 0.0

  def _shows(self, place: float, parts: tuple[float, ...]) -> bool:
    """Whether the pictures showed all of these parts of the road after that place"""
    shown = [[near <= place + part <= far for part in parts] for near, far in self.looks]
    return sum(map(any, shown)) >= LOOKS and all(map(any, zip(*shown, strict=True)))

  def to_light(self, stop: float) -> float | None:
    """m from here to where the car may stand at a red light: before the painted line that is surely seen. None without one"""
    place = self.odometer + stop
    if not math.isfinite(place) or self.line is None or self.line - place >= BELONGS:
      return None
    near = [band for band in self.bands if -BEFORE < band - place < BELONGS]
    return float(stop + min(max(min([self.line, *near]) - LIGHT_BEFORE - place, 0.0), LIGHT_MOST))
