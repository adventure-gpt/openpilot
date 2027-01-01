"""Reasons to drive slower than openpilot's own plan (WhiskersPilot).

Each source may ask for less acceleration than the plan has, never for more, and never for more braking than openpilot's usual limit. Stronger
Emergency Braking is separate and comes after this, see hard_brake.py. With every setting off there are no sources, and the plan stays as it is.
A source that fails is left out for the rest of the drive.
"""
from __future__ import annotations

from typing import Protocol

from opendbc.car.interfaces import ACCEL_MIN
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import features, route_turn
from openpilot.whiskers.bend_speed import BendSpeed
from openpilot.whiskers.early_slowdown import EarlySlowdownSource
from openpilot.whiskers.lane_ends import LaneEnds
from openpilot.whiskers.learned_road import LearnedCurves, LearnedStops
from openpilot.whiskers.map_curves import MapCurves
from openpilot.whiskers.merge_room import MergeRoom
from openpilot.whiskers.seen_stops import SeenStops
from openpilot.whiskers.signal_turn import SignalExit, SignalTurn
from openpilot.whiskers.camera_slowdown import CameraSlowdown
from openpilot.whiskers.unanswered_stop import UnansweredStop

# what plannerd has to receive for them, and may go without
SERVICES = ['whiskersMapInfo', 'whiskersAttention', 'radarTracks', 'whiskersRoadMemory', 'whiskersRoadSigns', *route_turn.SERVICES]


class Source(Protocol):
  hold: bool  # keep the car standing

  def __init__(self, CP, dt: float): ...

  def reset(self) -> None:
    """The driver has the speed."""

  def update(self, sm, v_ego: float, a_ego: float, planned: float) -> float | None:
    """The acceleration to ask for, or None. planned: openpilot's own."""

  def fill(self, wish) -> None:
    """What it wants, for the log: a WhiskersSpeedPlan.Wish."""


SOURCES: tuple[tuple[str, str, type[Source]], ...] = (  # the setting, the field in WhiskersSpeedPlan, the source
  ("WhiskersMapCurves", "mapCurve", MapCurves),
  ("WhiskersEarlySlowdown", "earlySlowdown", EarlySlowdownSource),
  ("WhiskersUnansweredStop", "unansweredStop", UnansweredStop),
  ("WhiskersLearnedCurves", "learnedCurve", LearnedCurves),
  ("WhiskersLearnedStops", "learnedStop", LearnedStops),
  ("WhiskersSeenStops", "seenStop", SeenStops),
  ("WhiskersCameraSlowdown", "cameraSlowdown", CameraSlowdown),
  (route_turn.SPEED_PARAM, "routeTurn", route_turn.TurnSpeed),
  ("WhiskersBendSpeed", "tightBend", BendSpeed),
  ("WhiskersLaneEnds", "laneEnds", LaneEnds),
  ("WhiskersMergeRoom", "mergeRoom", MergeRoom),
  ("WhiskersSignalTurn", "signalTurn", SignalTurn),
  ("WhiskersSignalTurn", "signalExit", SignalExit),
)


class Slowdowns:
  def __init__(self, CP, dt: float, params: Params | None = None):
    params = params if params is not None else Params()
    self.sources = {field: source(CP, dt) for param, field, source in SOURCES if CP.openpilotLongitudinalControl and features.on(params, param)}
    self.slowed_by = "nothing"
    self.planned = self.accel = 0.0
    self.hold = False

  def reset(self, sm=None, v_ego: float = 0.0) -> None:
    """With every plan while the driver has the speed. A source with watch() sees what happens meanwhile."""
    self.slowed_by, self.hold = "nothing", False
    for field, source in list(self.sources.items()):
      try:
        if sm is not None and hasattr(source, "watch"):
          source.watch(sm, v_ego)
        source.reset()
      except Exception:
        cloudlog.exception(f"{field} failed, and is off for this drive")
        del self.sources[field]

  def update(self, sm, v_ego: float, a_ego: float, planned: float, stops: tuple[float, ...] = (), stands: float | None = None,
             expects: float | None = None) -> float:
    """stops: m to where approach.py means to stand, stands: with the room that the camera shows there,
    expects: to a stop sign that the map only expects and that approach.py slows down for.
    A source with planned_stops leaves those to it for as long as that is enough"""
    self.slowed_by, self.hold, self.planned, accel = "nothing", False, float(planned), planned
    for field, source in list(self.sources.items()):
      try:
        if hasattr(source, "planned_stops"):
          source.planned_stops, source.stands, source.expected = stops, stands, expects
        wanted = source.update(sm, v_ego, a_ego, float(planned))
        if wanted is not None and wanted < accel:
          accel, self.slowed_by = max(float(wanted), min(ACCEL_MIN, float(planned))), field
        self.hold = self.hold or source.hold
      except Exception:
        cloudlog.exception(f"{field} failed, and is off for this drive")
        del self.sources[field]
    self.accel = float(accel)
    return accel

  def fill(self, message) -> None:
    message.slowedBy, message.planned, message.accel = self.slowed_by, self.planned, self.accel
    for field, source in self.sources.items():
      source.fill(getattr(message, field))
