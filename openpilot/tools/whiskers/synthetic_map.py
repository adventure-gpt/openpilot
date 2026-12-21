"""Synthetic nav_map frames in the training style, for probing and testing route-conditioned models.

Uses the production renderer's primitives (1 m per pixel, ego three quarters down, white roads, grey route, white
ego arrow) so the frames match what mapsd feeds the model, without needing map tiles.
"""
import numpy as np

from openpilot.selfdrive.navigation.renderer import (BACKGROUND, EGO, ROAD_INTENSITY, ROUTE_INTENSITY, ROUTE_WIDTH, SIZE, STREET,
                                                     draw_segments, draw_vehicle, stroke_widths)

STYLE_ZOOM = 16.5  # the style zoom at 1 m per pixel around 40-45 degrees of latitude


def _line(image, pts, radius, intensity, overlay=False):
  pts = np.asarray(pts, dtype=np.float64)
  draw_segments(image, pts[:-1], pts[1:], radius, intensity, overlay=overlay)


def intersection_frame(turn: str, distance_m: float, road_style: int = STREET) -> np.ndarray:
  """A straight road through the ego with a cross street `distance_m` ahead; the route goes `turn`
  ('left', 'right' or 'straight') there."""
  image = np.full((SIZE, SIZE), BACKGROUND, dtype=np.uint8)
  width = float(stroke_widths(STYLE_ZOOM, np.array([road_style]), np.array([0]))[0])
  ex, ey = EGO
  cy = ey - distance_m
  _line(image, [(ex, SIZE + 20), (ex, -20)], width / 2, ROAD_INTENSITY)          # the road we're on
  _line(image, [(-20, cy), (SIZE + 20, cy)], width / 2, ROAD_INTENSITY)          # the cross street
  if turn == 'right':
    route = [(ex, SIZE + 20), (ex, cy), (SIZE + 20, cy)]
  elif turn == 'left':
    route = [(ex, SIZE + 20), (ex, cy), (-20, cy)]
  else:
    route = [(ex, SIZE + 20), (ex, -20)]
  _line(image, route, ROUTE_WIDTH / 2, ROUTE_INTENSITY, overlay=True)
  draw_vehicle(image)
  return image


def straight_frame() -> np.ndarray:
  return intersection_frame('straight', 1e6)
