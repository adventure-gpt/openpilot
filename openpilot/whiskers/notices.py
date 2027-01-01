"""Messages for the driver that nothing about the driving depends on (WhiskersPilot).

Each source looks at the messages and may return an alert for the screen and the speaker. They aren't events: they can't disengage, keep from engaging
or slow the car. Only the first source that has something to say is heard, and every alert of openpilot's own goes before it (Priority.LOWER).
A source that fails is left out for the rest of the drive, so a mistake in one can't stop selfdrived.
"""
from __future__ import annotations

from typing import Protocol

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.selfdrived.events import Alert
from openpilot.whiskers import features
from openpilot.whiskers.angle_off import AngleOff
from openpilot.whiskers.bookmark_notes import ListeningNotice
from openpilot.whiskers.cars_cruise import CarsCruise
from openpilot.whiskers.departures import GreenLight, LeadDeparture, WaitingForGas
from openpilot.whiskers.late_status import LateStatus
from openpilot.whiskers.lights_off import LightsOff
from openpilot.whiskers.no_gps import NoGps
from openpilot.whiskers.lines_hidden import LinesHidden
from openpilot.whiskers.rain_ice import RainIce
from openpilot.whiskers.road_notices import RoadNotices
from openpilot.whiskers.sign_camera_off import SignCameraOff
from openpilot.whiskers.speed_chime import SpeedChime
from openpilot.whiskers.stop_ahead import StopAhead
from openpilot.whiskers.straightening import Straightening
from openpilot.whiskers.tight_turn import TightTurnWarning, YourTurn
from openpilot.whiskers.too_tight import TooTight
from openpilot.whiskers.trip_goes_on import TripGoesOn
from openpilot.whiskers.turn_taken import TurnTaken
from openpilot.whiskers.video_stopped import VideoStopped
from openpilot.whiskers.wifi_sign_in import WifiSignIn

SERVICES = ['whiskersNavState', 'whiskersMapInfo', 'whiskersCarState', 'whiskersRoadConditions', 'whiskersSpeedPlan',
            'whiskersRoadSigns', 'navInstruction']  # what selfdrived has to receive for them


class Source(Protocol):
  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    """The alert to show now, if any. engaged: WhiskersPilot is steering. shown: the type of the alert that is on the screen."""


# the most urgent first. Without a setting here, the source has its own
SOURCES: tuple[tuple[str, type[Source]], ...] = (
  ("WhiskersStopAhead", StopAhead),
  ("WhiskersSpasStraighten", Straightening),  # only in Park, and while the wheel moves
  ("WhiskersTooTight", TooTight),  # a second or two before the turn
  ("WhiskersSpasSteering", AngleOff),  # before the next tight turn
  ("WhiskersFinishTurn", TurnTaken),  # two seconds, and it says who steers
  ("WhiskersFullStop", CarsCruise),  # who has it on expects the stops
  ("WhiskersLinesHidden", LinesHidden),
  ("WhiskersTurnSpeed", YourTurn),
  ("WhiskersLightsOff", LightsOff),
  ("WhiskersSignCamera", SignCameraOff),
  ("WhiskersMapInfo", NoGps),
  ("", LateStatus),
  ("", VideoStopped),
  ("", TightTurnWarning),
  ("WhiskersRainIce", RainIce),
  ("WhiskersRoadConditions", RoadNotices),
  ("WhiskersSpeedChime", SpeedChime),
  ("WhiskersLeadDeparture", LeadDeparture),
  ("WhiskersGreenLight", GreenLight),
  ("WhiskersFullStop", WaitingForGas),
  ("WhiskersBookmarkNotes", ListeningNotice),
  ("WhiskersContinueTrip", TripGoesOn),
  ("WhiskersWifiCheck", WifiSignIn),
)


class Notices:
  def __init__(self, params: Params):
    self.sources = [(param, source()) for param, source in SOURCES]
    self.on: dict[str, bool] = {}
    self.read_settings(params)

  def read_settings(self, params: Params) -> None:
    """Not in selfdrived's own loop: it reads files."""
    self.on = {param: not param or features.on(params, param) for param, _ in self.sources}
    for _, source in self.sources:
      if hasattr(source, "read_settings"):  # for a setting that is more than on and off
        source.read_settings(params)

  def update(self, sm, CS, engaged: bool, shown: str, metric: bool) -> Alert | None:
    first = None
    for param, source in list(self.sources):
      if not self.on.get(param):
        continue
      try:
        alert = source.update(sm, CS, engaged, shown, metric)
      except Exception:
        cloudlog.exception(f"{type(source).__name__} failed, and is off for this drive")
        self.sources.remove((param, source))
        continue
      first = first or alert
    return first
