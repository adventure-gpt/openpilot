"""Whether the car has been driven since it was switched on (WhiskersPilot). Until then the driving screen asks where to go, see onroad.py.

Once it has been driven, that holds until the car is switched off: a light, a stop sign, Park or reverse never bring the question back.
It runs in the UI's main loop, like wheel_button.py. The road isn't drawn while the keyboard covers it, and that may be when the car pulls away.
"""
from __future__ import annotations

import time

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.whiskers import features

PARAM = "WhiskersStartScreen"
DRIVEN = "WhiskersDriveStarted"  # so that the answer survives a restart of the UI at a light
SETTING_EVERY = 1.0  # s

FORWARD = frozenset(("drive", "sport", "low", "brake", "eco", "manumatic"))
PULL_AWAY_SPEED = 2.0  # m/s in a forward gear: faster than creeping up in the driveway
PULL_AWAY_TIME = 0.5  # s that it has to last
SURE_SPEED = 5.0  # m/s in any gear but reverse, and by GPS where the car has no speed to tell


class DriveLatch:
  """The decision alone, without messages."""

  def __init__(self):
    self.reset()

  def reset(self, driving: bool = False) -> None:
    self.driving = driving
    self._forward_since: float | None = None

  def update(self, now: float, speed: float | None, gear: str, engaged: bool, gps: float = 0.0) -> bool:
    """speed is None while the car doesn't tell it."""
    if self.driving:
      return True
    if speed is None:
      self._forward_since = None
      self.driving = engaged or gps >= SURE_SPEED
      return self.driving
    if gear not in FORWARD or speed < PULL_AWAY_SPEED:
      self._forward_since = None
    elif self._forward_since is None:
      self._forward_since = now
    pulled_away = self._forward_since is not None and now - self._forward_since >= PULL_AWAY_TIME
    self.driving = engaged or pulled_away or (speed >= SURE_SPEED and gear != "reverse")
    return self.driving


def car_tells_speed(sm) -> bool:
  """A car that openpilot doesn't know has no speed: its carState stays at 0."""
  return sm.alive["carState"] and sm.valid["carState"] and sm["carParams"].brand != "mock"


def gps_speed(sm) -> float:
  source = latest_gps_source(sm)
  return float(sm[source].speed) if source is not None else 0.0


class DriveStart:
  def __init__(self, params: Params | None = None):
    self._params = params or Params()
    self._latch = DriveLatch()
    self._ignition: bool | None = None  # not known until a panda says
    self._since = 0  # ui_state.sm's frame when the car was switched on: older messages are from the last drive
    self._on = False
    self._read_at: float | None = None
    self._failed = False

  @property
  def driving(self) -> bool:
    return self._latch.driving

  @property
  def before_driving(self) -> bool:
    """The car is on and hasn't been driven yet, whatever the setting says."""
    return bool(self._ignition) and not self.driving and not self._failed and ui_state.started

  @property
  def parked(self) -> bool:
    """The car is on and hasn't been driven yet, and the screen for that is wanted."""
    return self.before_driving and self._on and ui_state.navigation_enabled

  def fail(self) -> None:
    """For an except block. What asks where to go must never cost the road: without it, the screen is the camera alone, as while driving."""
    cloudlog.exception("the screen before driving failed, and is off until the next start")
    self._failed = True

  def update(self) -> None:
    """Every frame. It never raises: it runs in the screen's main loop."""
    if self._failed:
      return
    try:
      self._update(time.monotonic())
    except Exception:
      self.fail()

  def _update(self, now: float) -> None:
    if self._read_at is None or now - self._read_at >= SETTING_EVERY:
      self._read_at, self._on = now, features.on(self._params, PARAM)
    if self._ignition is None:
      if ui_state.panda_type == log.PandaState.PandaType.unknown:
        return
      self._ignition = ui_state.ignition  # it was on before this process started, so it may have been driven already
      self._latch.reset(self._ignition and self._params.get_bool(DRIVEN))
    elif ui_state.ignition != self._ignition:
      self._ignition, self._since = ui_state.ignition, ui_state.sm.frame
      self._latch.reset()
      self._params.remove(DRIVEN)  # manager clears it too, but maybe only after this
    if self._ignition and not self.driving and self._moved(now):
      self._params.put_bool(DRIVEN, True)

  def _moved(self, now: float) -> bool:
    sm = ui_state.sm

    def new(service: str) -> bool:
      return sm.alive[service] and sm.recv_frame[service] > self._since
    car = sm["carState"]
    speed = car.vEgo if new("carState") and car_tells_speed(sm) else None
    engaged = new("selfdriveState") and sm["selfdriveState"].enabled
    source = latest_gps_source(sm) if speed is None else None
    gps = float(sm[source].speed) if source is not None and sm.recv_frame[source] > self._since else 0.0
    return self._latch.update(now, speed, str(car.gearShifter), engaged, gps)
