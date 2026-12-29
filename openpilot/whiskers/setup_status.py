"""What is still missing before WhiskersPilot is set up: the first thing on the home screen until it is done.

Only what WhiskersPilot itself knows is used, and what it doesn't know yet is reported as unknown, never as fine:

* car: the harness from pandaStates, and the car from the parameters card saved the last time it was on
* calibration: calibrationd's saved state of the camera
* route model: whether it was built, and what modeld said about it on the last drive
* map: whether mapsd has a source for map tiles

The car and the calibration are needed to drive at all. The other two are for route following, so they can be put off.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.tile_sources import candidates, local_archive
from openpilot.whiskers.model_guard import MAX_CRASHES, PARAM as MODEL_GUARD_PARAM
from openpilot.whiskers.models import STOCK, normalize_mode

LATER_PARAM = "WhiskersSetupLater"

HarnessStatus = log.PandaState.HarnessStatus
CalibrationStatus = log.ExtrinsicsCalibration.Status


class State(Enum):
  DONE = "done"
  OFF = "off"  # not wanted, by a setting
  READY = "ready"  # nothing left to do; the first drive shows whether it works
  ACTIVE = "active"  # under way
  TODO = "todo"
  PROBLEM = "problem"


RESOLVED = (State.DONE, State.OFF, State.READY)


@dataclass(frozen=True)
class Step:
  key: str
  state: State
  reason: str  # what the screen says about it, see setup_card.DETAILS
  data: dict = field(default_factory=dict)

  @property
  def resolved(self) -> bool:
    return self.state in RESOLVED


@dataclass(frozen=True)
class SetupStatus:
  car: Step
  calibration: Step
  route_model: Step
  map: Step
  later: bool = False  # the operator put the optional part off

  @property
  def steps(self) -> tuple[Step, ...]:
    return self.car, self.calibration, self.route_model, self.map

  @property
  def can_drive(self) -> bool:
    return self.car.resolved and self.calibration.resolved

  @property
  def complete(self) -> bool:
    return all(step.resolved for step in self.steps)

  @property
  def shown(self) -> bool:
    """Whether setup still comes before navigation on the home screen."""
    return not self.complete and not (self.can_drive and self.later)


def car_name(fingerprint: str) -> str:
  return " ".join(word if any(c.isdigit() for c in word) else word.capitalize() for word in fingerprint.split("_"))


def harness_seen(panda_states) -> bool:
  return any(p.harnessStatus in (HarnessStatus.normal, HarnessStatus.flipped) for p in panda_states)


def car_step(params: Params, panda_states=None) -> Step:
  """panda_states: pandaStates, or None while nothing is heard from the panda."""
  pandas = [p for p in panda_states or () if p.pandaType != log.PandaState.PandaType.unknown]
  connected = harness_seen(pandas)
  CP = saved_car(params)
  if CP is not None and CP.brand != "mock":
    return Step("car", State.DONE, "recognized" if connected else "recognized_unplugged", {"car": car_name(CP.carFingerprint)})
  if not pandas:
    return Step("car", State.PROBLEM, "no_panda")
  if not connected:
    return Step("car", State.TODO, "no_harness")
  if CP is not None:
    return Step("car", State.PROBLEM, "not_recognized")
  return Step("car", State.ACTIVE, "harness_only")


def saved_car(params: Params):
  from opendbc.car.structs import car
  data = params.get("CarParamsPersistent")
  if not data:
    return None
  try:
    CP = messaging.log_from_bytes(data, car.CarParams)
  except Exception:
    cloudlog.exception("invalid CarParamsPersistent")
    return None
  return CP if CP.carFingerprint else None


def calibration_step(params: Params) -> Step:
  data = params.get("CalibrationParams")
  if not data:
    return Step("calibration", State.TODO, "not_started")
  try:
    calibration = messaging.log_from_bytes(data, log.Event).extrinsicsCalibration
  except Exception:
    cloudlog.exception("invalid CalibrationParams")
    return Step("calibration", State.TODO, "not_started")
  percent = {"percent": int(calibration.calPerc)}
  if calibration.calStatus == CalibrationStatus.calibrated:
    return Step("calibration", State.DONE, "calibrated")
  if calibration.calStatus == CalibrationStatus.invalid:
    return Step("calibration", State.PROBLEM, "bad_mount")
  if calibration.calStatus == CalibrationStatus.recalibrating:
    return Step("calibration", State.ACTIVE, "recalibrating", percent)
  if percent["percent"] == 0:
    return Step("calibration", State.TODO, "not_started")
  return Step("calibration", State.ACTIVE, "calibrating", percent)


def model_built() -> bool:
  from openpilot.selfdrive.modeld.helpers import knav_path
  try:
    return knav_path().stat().st_size >= 1024  # smaller: the build's note about why it couldn't
  except OSError:
    return False


def route_model_step(params: Params) -> Step:
  if normalize_mode(params.get("WhiskersDrivingModel")) == STOCK:
    return Step("route_model", State.OFF, "stock_only")
  if not model_built():
    return Step("route_model", State.PROBLEM, "not_built")
  guard = params.get(MODEL_GUARD_PARAM)
  if isinstance(guard, dict) and guard.get("crashes", 0) >= MAX_CRASHES:
    return Step("route_model", State.PROBLEM, "crashed")
  status = params.get("WhiskersModelStatus")  # cleared at every start of the device
  if not isinstance(status, dict):
    return Step("route_model", State.READY, "not_tried")
  if status.get("knav_available"):
    return Step("route_model", State.DONE, "works")
  if status.get("mode") == STOCK:
    return Step("route_model", State.READY, "not_tried")  # the setting was changed after the drive
  return Step("route_model", State.PROBLEM, "failed", {"error": str(status.get("knav_error") or "")})


def map_step(params: Params) -> Step:
  if not params.get_bool("NavigationEnabled"):
    return Step("map", State.OFF, "navigation_off")
  sources = candidates(params)
  if not sources:
    return Step("map", State.TODO, "no_map")
  archive = local_archive(params)
  if sources[0][0].startswith("local:") and archive is not None:
    return Step("map", State.DONE, "offline_map", {"name": archive.stem})
  if sources[0][0] == "mapbox":
    return Step("map", State.DONE, "mapbox_map")
  return Step("map", State.DONE, "map_server")


def setup_status(params: Params, panda_states=None) -> SetupStatus:
  return SetupStatus(car_step(params, panda_states), calibration_step(params), route_model_step(params), map_step(params),
                     later=params.get_bool(LATER_PARAM))
