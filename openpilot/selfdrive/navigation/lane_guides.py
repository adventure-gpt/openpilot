"""Which lanes stay on the route, and what kind of road the car is on (WhiskersPilot).

Mapbox and Valhalla both describe the lanes at the intersections along a step: left to right, only the lanes going the
car's way, each marked valid when it stays on the route. That covers the maneuver at the end of the step and also the exits
passed on the way to it, where the outer lane may leave the route.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from openpilot.selfdrive.navigation.route import along_path

HORIZON = 2500.0  # meters ahead worth publishing
MAX_GUIDES = 12


@dataclass
class StepLanes:
  length: float
  motorway_at: list[tuple[float, bool]] = field(default_factory=list)  # (meters along the step, on a motorway from there on)
  guides: list[tuple[float, list[bool]]] = field(default_factory=list)  # (meters along the step, lanes that stay on the route)


def _is_motorway(intersection: dict) -> bool:
  return 'motorway' in (intersection.get('classes') or [])


def step_lanes(step: dict, geometry: np.ndarray) -> StepLanes:
  out = StepLanes(float(step['distance']))
  for intersection in step.get('intersections') or []:
    location = intersection.get('location')
    if not location or len(location) != 2:
      continue
    at = along_path(geometry, location)[0] if len(geometry) >= 2 else 0.0
    out.motorway_at.append((at, _is_motorway(intersection)))
    valid = [bool(lane.get('valid')) for lane in intersection.get('lanes') or []]
    if any(valid):
      out.guides.append((at, valid))
  return out


class RouteLanes:
  """Lane guides for a whole route."""

  def __init__(self, steps: list[dict], geometry: list[np.ndarray]):
    self.steps = [step_lanes(s, g) for s, g in zip(steps, geometry, strict=True)]

  def motorway(self, step: int, along: float) -> bool:
    """Whether the car is on a motorway: every lane goes its way, and nothing crosses."""
    passed = [m for at, m in self.steps[step].motorway_at if at <= along + 1.0]
    return bool(passed and passed[-1])

  def ahead(self, step: int, along: float) -> list[tuple[float, list[bool]]]:
    """(meters ahead, lanes) of the guides in front of the car, nearest first. A step's first intersection is the maneuver
    that ends the step before it, so its lanes are the ones to be in for that maneuver."""
    out, offset = [], -along
    for s in self.steps[step:]:
      out += [(offset + at, valid) for at, valid in s.guides if 0.0 < offset + at <= HORIZON]
      offset += s.length
      if offset > HORIZON:
        break
    return out[:MAX_GUIDES]
