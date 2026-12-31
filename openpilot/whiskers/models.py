"""Driving model selection for WhiskersPilot.

Two on-device models can be compiled:

* stock: upstream's small model (Scarab line, driving_supercombo.onnx -> driving_tinygrad.safetensors)
* knav:  comma's experimental route-conditioned k-model (driving_knav.onnx -> driving_knav_tinygrad.safetensors), which
         takes the mapsd route map (nav_map) and a Valhalla-Odin maneuver vector (navigation) as inputs

WhiskersDrivingModel selects the policy:

* "stock": never use the k-model
* "knav":  always use the k-model when it is available
* "auto":  use the k-model while a route is active, the stock model otherwise (default)
* "knav_memory", "knav_steer": as "auto", with one of comma's two newer route models (ROUTE_MODELS) instead.
  Too slow for the 3X, which therefore doesn't build or offer them

Only one route model is loaded, so everything outside modeld's loading still calls whichever it is "knav". One that isn't
built or that crashed gives way to the standard one.

Switching between models drops the recurrent temporal context, so a switch only ever happens while WhiskersPilot is
not engaged; until then the wanted model is reported as pending. A route has to be active (or inactive) for a
while before "auto" acts on it, so GPS dropouts and reroutes do not cause churn. A route that was ended isn't a dropout and
counts at once: on 2026-12-31 the driver held Cancel, which ended the route with WhiskersPilot off, and switched it on again
6 s later. The route model drove on for three minutes.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

STOCK = "stock"
KNAV = "knav"
KNAV_MEMORY = "knav_memory"  # k-model b49e100, "stage6b_sprintB_final": as the standard one, with a longer memory
KNAV_STEER = "knav_steer"    # k-model 456c968, "stage9_step5_steer_only_ribbon": the route bends only the steering


@dataclass(frozen=True)
class RouteModel:
  file: str  # in selfdrive/modeld/models, without .onnx
  heading_window: float = 50.0  # meters of route behind and ahead that give the map's heading, from the model's metadata


ROUTE_MODELS = {KNAV: RouteModel("driving_knav"), KNAV_MEMORY: RouteModel("driving_knav_memory"),
                KNAV_STEER: RouteModel("driving_knav_steer", heading_window=20.0)}
MODES = ("auto", STOCK, KNAV, KNAV_MEMORY, KNAV_STEER)

ROUTE_ON_SECONDS = 2.0    # a route must be active this long before auto wants the k-model
ROUTE_OFF_SECONDS = 15.0  # and inactive this long before auto wants the stock model back

# The k-model is about 1.4x the compute of the stock model. If a device cannot run it inside a 20 Hz frame, dropped
# frames would degrade the whole drive, so it is given up for the drive after this many slow frames in a row.
SLOW_FRAME_SECONDS = 0.048
SLOW_FRAMES = 60


def route_model_for(mode: str) -> str:
  """Which route model a mode wants loaded."""
  return mode if mode in ROUTE_MODELS else KNAV


def normalize_mode(mode: str | bytes | None) -> str:
  if isinstance(mode, bytes):
    mode = mode.decode(errors="ignore")
  mode = (mode or "auto").strip().lower()
  return mode if mode in MODES else "auto"


@dataclass
class Selection:
  active: str
  pending: str  # "" when nothing is waiting
  switched: bool


class RouteModelFailure:
  """Spots, from whiskersModelState, that the k-model was dropped because it failed (WhiskersPilot).

  modeld then carries on with the stock model, which has no memory of the last seconds. If WhiskersPilot was driving, the
  driver has to be told and take over. An intended switch raises switchCount; a failure doesn't.
  """

  def __init__(self):
    self._last: tuple[str, int] | None = None
    self.failed = False

  def update(self, active_model: str, switch_count: int, enabled: bool) -> bool:
    """Call with every message; True from the failure until WhiskersPilot is disengaged."""
    now = (active_model, switch_count)
    if self._last is not None and self._last[0] == KNAV and active_model != KNAV and switch_count == self._last[1] and enabled:
      self.failed = True
    self._last = now
    return self.failed

  def disengaged(self) -> None:
    self.failed = False


def drives_the_car(CC, CS, has_speed_control: bool) -> bool:
  """Whether anything that the driving model says reaches the car (CC: carControl, CS: carState). If not, the model may be changed.

  Off is one such moment. Another is standing with only the steering on (Keep Steering After Braking): no steering while the car stands, and gas and brake
  are the driver's. Without it a new or an ended route would wait until Cancel, because the brake no longer switches WhiskersPilot off. Standing with the
  speed control on isn't one: the model may be what holds the car at a light."""
  only_steering = has_speed_control and CC.enabled and not CC.longActive
  return CC.enabled and not (only_steering and not CC.latActive and CS.standstill and not CS.gasPressed)


class ModelSelector:
  def __init__(self, mode: str, knav_available: bool, initial_route_active: bool = False):
    self.mode = normalize_mode(mode)
    self.knav_available = knav_available
    self._route_since: float | None = None
    self._no_route_since: float | None = None
    self.active = self._policy(initial_route_active)  # at startup nothing is engaged, so start on the right model
    self.switch_count = 0
    self.slow_frames = 0

  def _policy(self, route_on: bool) -> str:
    if not self.knav_available or self.mode == STOCK:
      return STOCK
    if self.mode == KNAV:
      return KNAV
    return KNAV if route_on else STOCK

  def _route_on(self, route_active: bool, now: float) -> bool:
    """Debounced route state: on after ROUTE_ON_SECONDS of route, off after ROUTE_OFF_SECONDS without one."""
    if route_active:
      self._no_route_since = None
      self._route_since = now if self._route_since is None else self._route_since
    else:
      self._route_since = None
      self._no_route_since = now if self._no_route_since is None else self._no_route_since
    if self.active == KNAV:
      return self._no_route_since is None or now - self._no_route_since < ROUTE_OFF_SECONDS
    return self._route_since is not None and now - self._route_since >= ROUTE_ON_SECONDS

  def wanted(self, route_active: bool, now: float) -> str:
    return self._policy(self._route_on(route_active, now))

  def update(self, route_active: bool, engaged: bool, now: float, ended: Callable[[], bool] = lambda: False) -> Selection:
    """ended: whether there is no destination any more. Only asked while the answer can change the model."""
    want = self.wanted(route_active, now)
    without = self._policy(False)
    if want == self.active != without and not route_active and not engaged and ended():
      want = without
    if want != self.active and not engaged:
      self.active = want
      self.switch_count += 1
      return Selection(self.active, "", True)
    return Selection(self.active, want if want != self.active else "", False)

  def note_execution_time(self, seconds: float) -> bool:
    """Track the active model's frame time; True when the k-model has just been given up as too slow."""
    if self.active != KNAV or not self.knav_available:
      self.slow_frames = 0
      return False
    self.slow_frames = self.slow_frames + 1 if seconds > SLOW_FRAME_SECONDS else 0
    if self.slow_frames < SLOW_FRAMES:
      return False
    self.mark_knav_failed()  # the switch itself still waits for a disengaged moment
    return True

  def mark_knav_failed(self) -> None:
    """The k-model failed at runtime: never select it again this drive."""
    self.knav_available = False
