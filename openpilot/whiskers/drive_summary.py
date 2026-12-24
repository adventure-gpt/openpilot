"""How a drive went, in numbers (WhiskersPilot).

researchd feeds it while driving and puts the result in WhiskersLastDrive for the home screen and into the drive's record. tools/whiskers/report.py
and takeovers.py feed it the same messages from the logs, so the screen, the report and the test cases count alike.

It only counts. Everything is judged by the messages' own time, so it works on the thinned-out qlog too.
"""
from __future__ import annotations

from collections import deque

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

PARAM = "WhiskersLastDrive"
ENGAGED_HOLD = 0.7     # s: the brake ends openpilot at once, so "it was on a moment ago" counts
SAME_TAKEOVER = 3.0    # s: one take-over, not three
STEER_HOLD = 0.3       # s of the driver's hand on the wheel before it counts
HARD_BRAKING = -3.5    # m/s^2: as far as openpilot goes by itself
HARD_SECONDS = 0.2
STOPPED, MOVING = 0.3, 3.0  # m/s
MAX_STEP = 0.5         # s between two carState messages; longer is a gap
MIN_SECONDS, MIN_METERS = 60.0, 500.0  # shorter drives don't replace the last one
MAX_KINDS = 20
ASKING = ("userPrompt", "critical")


class Summary:
  def __init__(self):
    self.seconds = self.meters = self.engaged_seconds = self.engaged_meters = 0.0
    self.takeovers = {"brake": 0, "steering": 0, "gas": 0, "alert": 0}
    self.hard_braking = {"openpilot": 0, "driver": 0}
    self.warnings: dict[str, int] = {}
    self.stops = 0
    self.min_time_gap: float | None = None
    self.min_ttc: float | None = None
    self.hardest = 0.0
    self.events: list[tuple[int, str]] = []  # (logMonoTime, "brake", "steering", "gas" or "alert"): every take-over
    self._t: int | None = None
    self._v = 0.0
    self._enabled = False
    self._engaged_at = -1e9
    self._alert = ""
    self._pressed = {"brake": False, "gas": False}
    self._steer_since: float | None = None
    self._steer_counted = False
    self._taken_at = -1e9
    self._hard_since: float | None = None
    self._hard_counted = False
    self._moved = False
    self._gaps: deque[float] = deque(maxlen=10)  # a second at 10 Hz: one cut-in isn't how the car followed

  @property
  def long_enough(self) -> bool:
    return self.seconds >= MIN_SECONDS and self.meters >= MIN_METERS

  def message(self, msg) -> None:
    kind = msg.which()
    if kind == "carState":
      self.car_state(msg.logMonoTime, msg.carState)
    elif kind == "selfdriveState":
      self.selfdrive_state(msg.logMonoTime, msg.selfdriveState)
    elif kind == "radarState":
      self.radar_state(msg.radarState)

  def selfdrive_state(self, mono: int, state) -> None:
    now = mono / 1e9
    self._enabled = state.enabled
    if state.enabled:
      self._engaged_at = now
    alert = state.alertType.split("/")[0] if str(state.alertStatus) in ASKING else ""
    if alert and alert != self._alert and not alert.startswith("startup"):
      if alert in self.warnings or len(self.warnings) < MAX_KINDS:
        self.warnings[alert] = self.warnings.get(alert, 0) + 1
      if str(state.alertStatus) == "critical" and now - self._engaged_at < ENGAGED_HOLD:
        self._take(mono, "alert")
    self._alert = alert

  def car_state(self, mono: int, CS) -> None:
    now = mono / 1e9
    dt = 0.0 if self._t is None else min(max((mono - self._t) / 1e9, 0.0), MAX_STEP)
    self._t, self._v = mono, max(CS.vEgo, 0.0)
    engaged = self._enabled or now - self._engaged_at < ENGAGED_HOLD
    self.seconds += dt
    self.meters += self._v * dt
    if self._enabled:
      self.engaged_seconds += dt
      self.engaged_meters += self._v * dt

    for kind, pressed in (("brake", CS.brakePressed), ("gas", CS.gasPressed)):
      if pressed and not self._pressed[kind] and engaged:
        self._take(mono, kind)
      self._pressed[kind] = pressed
    if CS.steeringPressed and self._enabled:
      self._steer_since = now if self._steer_since is None else self._steer_since
      if not self._steer_counted and now - self._steer_since >= STEER_HOLD:
        self._steer_counted = True
        self._take(mono, "steering")
    else:
      self._steer_since, self._steer_counted = None, False

    self.hardest = max(self.hardest, -CS.aEgo if self._v > 1.0 else 0.0)
    if CS.aEgo < HARD_BRAKING and self._v > 1.0:
      self._hard_since = now if self._hard_since is None else self._hard_since
      if not self._hard_counted and now - self._hard_since >= HARD_SECONDS:
        self._hard_counted = True
        self.hard_braking["openpilot" if engaged and not CS.brakePressed else "driver"] += 1
    else:
      self._hard_since, self._hard_counted = None, False

    if self._v > MOVING:
      self._moved = True
    elif self._v < STOPPED and self._moved:
      self._moved = False
      self.stops += 1

  def _take(self, mono: int, kind: str) -> None:
    if mono / 1e9 - self._taken_at >= SAME_TAKEOVER:
      self._taken_at = mono / 1e9
      self.takeovers[kind] += 1
      self.events.append((mono, kind))

  def radar_state(self, radar) -> None:
    """The closest it got to the car ahead, in seconds at its own speed and in seconds until they would have met."""
    lead = radar.leadOne
    if not lead.present or lead.dRel <= 0 or self._v < 5.0:
      self._gaps.clear()
      return
    self._gaps.append(lead.dRel / self._v)
    if len(self._gaps) == self._gaps.maxlen:
      held = max(self._gaps)
      self.min_time_gap = held if self.min_time_gap is None else min(self.min_time_gap, held)
    if lead.vRel < -1.0:
      ttc = lead.dRel / -lead.vRel
      self.min_ttc = ttc if self.min_ttc is None else min(self.min_ttc, ttc)

  def as_dict(self) -> dict:
    def rounded(value):
      return None if value is None else round(value, 1)
    return {"format": 1, "seconds": round(self.seconds), "meters": round(self.meters), "engagedSeconds": round(self.engaged_seconds),
            "engagedMeters": round(self.engaged_meters), "takeovers": dict(self.takeovers), "hardBraking": dict(self.hard_braking),
            "warnings": dict(self.warnings), "stops": self.stops, "minTimeGap": rounded(self.min_time_gap), "minTimeToCollision": rounded(self.min_ttc),
            "hardestBraking": rounded(self.hardest)}


def read(params: Params) -> dict | None:
  """The last drive's summary, or None if there is none or it makes no sense."""
  try:
    summary = params.get(PARAM)
  except Exception:
    cloudlog.exception("couldn't read the last drive")
    return None
  if not isinstance(summary, dict) or not isinstance(summary.get("seconds"), (int, float)) or not isinstance(summary.get("meters"), (int, float)):
    return None
  return summary


def dismiss(params: Params) -> None:
  if (summary := read(params)) is not None:
    params.put(PARAM, summary | {"dismissed": True}, block=True)


# what a driver calls them
WARNINGS = {"fcw": "forward collision", "stockFcw": "forward collision (car's)", "stockAeb": "emergency braking (car's)",
            "steerSaturated": "turn too sharp to steer", "steerTempUnavailable": "steering unavailable", "brakeHold": "brake hold",
            "tightTurn": "tight turn ahead", "whiskersTightTurn": "tight turn ahead", "belowSteerSpeed": "too slow to steer",
            "laneChangeBlocked": "car in blind spot", "preLaneChangeLeft": "lane change", "preLaneChangeRight": "lane change",
            "preDriverDistracted": "attention", "promptDriverDistracted": "attention", "driverDistracted": "attention"}


def duration_text(seconds: float) -> str:
  minutes = max(round(seconds / 60), 1)
  return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def lines(summary: dict, metric: bool) -> list[str]:
  """A few plain lines for the home screen. Missing or odd values are left out."""
  found = []
  try:
    meters = summary["meters"]
    distance = f"{meters / 1000:.1f} km" if metric else f"{meters / 1609.344:.1f} mi"
    share = round(100 * summary.get("engagedMeters", 0) / meters) if meters > 0 else 0
    found.append(f"{duration_text(summary['seconds'])}, {distance}, WhiskersPilot drove {min(share, 100)}%")
    taken = {kind: count for kind, count in summary.get("takeovers", {}).items() if count}
    names = {"brake": "brake", "steering": "steering", "gas": "gas", "alert": "after a warning"}
    if taken:
      total = sum(taken.values())
      found.append(f"You took over {'once' if total == 1 else f'{total} times'}: " + ", ".join(f"{names.get(k, k)} {n}" for k, n in taken.items()))
    elif summary.get("engagedSeconds"):
      found.append("No take-overs")
    hard = summary.get("hardBraking", {})
    if hard.get("openpilot") or hard.get("driver"):
      found.append(f"Hard braking: {hard.get('openpilot', 0)} by WhiskersPilot, {hard.get('driver', 0)} by you")
    warnings = sorted(summary.get("warnings", {}).items(), key=lambda item: -item[1])
    if warnings:
      named: dict[str, int] = {}
      for kind, count in warnings:
        named[WARNINGS.get(kind, "other")] = named.get(WARNINGS.get(kind, "other"), 0) + count
      found.append("Warnings: " + ", ".join(f"{name} {count}" for name, count in list(named.items())[:3]))
    extra = [f"{summary['stops']} {'stop' if summary['stops'] == 1 else 'stops'}"] if summary.get("stops") else []
    if summary.get("minTimeGap") is not None:
      extra.append(f"closest following {summary['minTimeGap']:.1f} s")
    if extra:
      found.append(", ".join(extra).capitalize())
    kept = []
    for key, one, many in (("notes", "spoken note", "spoken notes"), ("momentsKept", "moment kept", "moments kept")):
      if count := summary.get(key):
        kept.append(f"{count} {one if count == 1 else many}")
    if kept:
      found.append(", ".join(kept))
  except (KeyError, TypeError, ValueError, AttributeError):
    cloudlog.exception("the last drive's summary makes no sense")
  return found
