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
TO_LINE = 1.0             # m farther at the most, up to a line that is seen. With 1.5 it came over a crosswalk's edge at 00000007 2:17 in 9 of 100 tries
# At a red light the model stands 4 to 6 m before the line, camera to paint: 5.6 and 5.1 m where openpilot stopped (00000040 2:43, 0000004a 8:54), the driver
# at 2.0, 4.0 and 4.4. The line there is known from 11 to 16 m on. There the car goes on to it only with the paint in sight, never because there is none
LIGHT_BEFORE = 3.0        # m from the camera to the line: about 1 m before the bumper
LIGHT_MOST = 2.5          # m farther than the model's place, at most
BELONGS = 8.0             # m after the model's place, up to where a line can be this stop's. Before it, too: at 0000000e 4:24 the model's place moved past one
BEFORE = 5.0              # m, the same for what may be a line
SHOW = (1.5, 2.0, 2.5, 3.0, 3.5, 4.0)  # m after the model's place, that the pictures have to show: where the bumper is, and what lies before it a meter on
LOOKS = 3                 # pictures of a part of it, from close enough (stop_line.SHOWN_TO), and each part on one of them at least


class SeenLine:
  def __init__(self):
    self.odometer = 0.0
    self.line: float | None = None
    self.bands: deque[float] = deque(maxlen=20)
    self.looks: deque[tuple[float, float]] = deque(maxlen=20)

  def update(self, sm, v: float, dt: float) -> None:
    self.odometer += max(v, 0.0) * dt
    if SERVICE not in getattr(sm, 'data', {}) or not sm.updated[SERVICE] or not sm.valid[SERVICE]:
      return
    signs = sm[SERVICE]
    if signs.line > 0.0:
      self.line = self.odometer + signs.line
    elif self.line is not None and self.line > self.odometer:
      self.line = None  # it was another one's, or none
    if signs.band > 0.0:
      self.bands.append(self.odometer + signs.band)
    if signs.roadTo > signs.roadFrom:
      self.looks.append((self.odometer + signs.roadFrom, self.odometer + signs.roadTo))

  def farther(self, stop: float) -> float:
    """m. stop: m to the model's place for the camera"""
    place = self.odometer + stop
    if not math.isfinite(place):
      return 0.0
    near = [band for band in self.bands if -BEFORE < band - place < BELONGS]
    if self.line is not None and self.line - place < BELONGS:
      # the nearest of all looks at it: from farther away it seems to be up to 2 m farther on (00000007 2:17)
      return min(max(min([self.line, *near]) - BUMPER - place, 0.0), TO_LINE)
    if near:
      return 0.0
    shown = [[near <= place + part <= far for part in SHOW] for near, far in self.looks]
    return NO_LINE if sum(map(any, shown)) >= LOOKS and all(map(any, zip(*shown, strict=True))) else 0.0

  def to_light(self, stop: float) -> float | None:
    """m from here to where the car may stand at a red light: before the painted line that is surely seen. None without one"""
    place = self.odometer + stop
    if not math.isfinite(place) or self.line is None or self.line - place >= BELONGS:
      return None
    near = [band for band in self.bands if -BEFORE < band - place < BELONGS]
    return float(stop + min(max(min([self.line, *near]) - LIGHT_BEFORE - place, 0.0), LIGHT_MOST))
