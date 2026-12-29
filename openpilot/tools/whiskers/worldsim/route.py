"""What the driving model gets while a route is on: a map from above with the route on it, and the next turn.

With navigation on, WhiskersPilot steers by another driving model, the route model, so a drive with a route can only be repeated with that one. In the car
mapsd draws the roads from map tiles. Here the same code draws the scene's own road and the route along it, so nothing is downloaded and nobody learns where
a drive was. The side streets are missing. On a recorded drive the next turn is the one that the model was told of then.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from openpilot.selfdrive.navigation.odin import NAV_VECTOR_LEN, encode_nav_instruction
from openpilot.selfdrive.navigation.renderer import BACKGROUND, EGO, MEDIUM, ROAD_INTENSITY, ROUTE_INTENSITY, ROUTE_WIDTH, SIZE, draw_segments, draw_vehicle, \
                                                    stroke_widths
from openpilot.selfdrive.navigation.route import HEADING_HALF_WINDOW
from openpilot.tools.whiskers.synthetic_map import STYLE_ZOOM

if TYPE_CHECKING:
  from openpilot.tools.whiskers.worldsim.recorded import Recording
  from openpilot.tools.whiskers.worldsim.roads import Track

VIEW = 260.0       # m of road behind and ahead, more than the picture shows
STEP = 10.0        # m between the points of a road, as on a map
NEXT_TURN = 3000.0  # m, on a generated road


class RouteMap:
  def __init__(self, track: Track, metadata: dict, start: float, recording: Recording | None = None):
    """start: where the run begins on the track. metadata: the model's own, which says how it wants its route."""
    self.track, self.start, self.recording = track, start, recording
    self.window = float(metadata.get("nav_heading_half_window", HEADING_HALF_WINDOW))
    self.mode = str(metadata.get("nav_distance_mode", "linear"))
    self.destination = str(metadata.get("nav_include_destination", "0")) == "1"
    self.width = float(stroke_widths(STYLE_ZOOM, np.array([MEDIUM]), np.array([0]))[0])

  def picture(self, s: float) -> np.ndarray:
    """One meter per pixel, the car three quarters down on the route's line, whose direction is up."""
    behind, here, ahead = self.track.at(np.array([s - self.window, s, s + self.window]))
    up = math.atan2(ahead[1] - behind[1], ahead[0] - behind[0])
    first = math.floor((s - VIEW) / STEP) * STEP  # the same points in every picture
    away = self.track.at(np.arange(first, s + VIEW + STEP, STEP)) - here
    forward, right = math.cos(up) * away[:, 0] + math.sin(up) * away[:, 1], -math.sin(up) * away[:, 0] + math.cos(up) * away[:, 1]
    points = np.stack((EGO[0] + right, EGO[1] - forward), axis=1)
    image = np.full((SIZE, SIZE), BACKGROUND, dtype=np.uint8)
    draw_segments(image, points[:-1], points[1:], self.width / 2, ROAD_INTENSITY)
    draw_segments(image, points[:-1], points[1:], ROUTE_WIDTH / 2, ROUTE_INTENSITY, overlay=True)
    draw_vehicle(image)
    return image

  def at(self, s: float, row: int = 0, further: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """(nav_map, navigation) for the model, both zero where the car had no valid route. row, further: where the recording is, and how far the car is past it."""
    if self.recording is None:
      vector = encode_nav_instruction("turn", "right", NEXT_TURN - (s - self.start), distance_mode=self.mode, include_destination=self.destination)
      return self.picture(s).astype(np.float32), vector
    told = self.recording.route_at(row, further)
    vector = np.zeros((1, NAV_VECTOR_LEN), dtype=np.float32)
    if told is None:
      return np.zeros((SIZE, SIZE), dtype=np.float32), vector
    kind, distance = told
    if kind >= 0:
      vector[0, kind] = 1.0
      vector[0, -1] = math.log1p(distance / 100.0) if self.mode == "log1p" else distance / 100.0
    return self.picture(s).astype(np.float32), vector
