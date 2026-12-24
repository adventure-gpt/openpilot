"""What researchd does besides writing down the mode: the drive's summary, spoken notes and keeping hard moments (WhiskersPilot).

Each part is off with its setting, and one that fails is left out for the rest of the drive. None of them can stop the record.
"""
from __future__ import annotations

from collections.abc import Callable

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import blind_test, drive_records, drive_summary, features
from openpilot.whiskers.bookmark_notes import Recorder

# marks after which the minutes around are worth holding on to, besides what retention.py always holds
KEEP_KINDS = {"jolt", "strongTakeover", "takeControl", "hardBraking", "factoryBraking", "factoryWarning", "openpilotWarning"}
STRONG_STEERING = 350.0   # steeringTorque units; the car calls it pressed from 150
STRONG_STEERING_SECONDS = 0.2
JOLT = 6.0                # m/s^2 sideways or along, on top of gravity: more than tires can do with a pothole's help
JOLT_SAMPLES = 3
GRAVITY_FILTER = 0.01     # share of a new sample in the estimate of where down is


class Extras:
  def __init__(self, params: Params):
    self.params = params
    self.summary: drive_summary.Summary | None = None
    self.blind = blind_test.active(params)
    if features.on(params, "WhiskersDriveSummary") or self.blind:
      self.summary = drive_summary.Summary()
    self.notes = Recorder() if features.on(params, "WhiskersBookmarkNotes") else None
    self.keep = features.on(params, "WhiskersAutoClip")
    self.kept_minutes: set[int] = set()
    self.accel_sock = messaging.sub_sock("accelerometer") if self.keep else None
    self.gravity: list[float] | None = None
    self.jolted = 0
    self.strong_since: float | None = None
    self.enabled = False
    self.failed: set[str] = set()

  def _safely(self, what: str, run: Callable[[], None]) -> None:
    if what in self.failed:
      return
    try:
      run()
    except Exception:
      self.failed.add(what)
      cloudlog.exception(f"{what} failed, and is off for this drive")

  # *** input ***

  def messages(self, car_states: list, selfdrive_states: list, mark: Callable[[str], None]) -> None:
    """Both as they came from their sockets. mark(kind) notes a moment in the drive's record."""
    def summarize() -> None:
      if self.summary is not None:
        for msg in sorted([*car_states, *selfdrive_states], key=lambda m: m.logMonoTime):
          self.summary.message(msg)

    def steering() -> None:
      if not self.keep:
        return
      enabled = self.enabled or any(msg.selfdriveState.enabled for msg in selfdrive_states)
      if selfdrive_states:
        self.enabled = selfdrive_states[-1].selfdriveState.enabled
      for msg in car_states:
        CS, now = msg.carState, msg.logMonoTime / 1e9
        if enabled and CS.steeringPressed and abs(CS.steeringTorque) >= STRONG_STEERING:
          self.strong_since = now if self.strong_since is None else self.strong_since
          if now - self.strong_since >= STRONG_STEERING_SECONDS:
            mark("strongTakeover")
        else:
          self.strong_since = None
      if any(str(m.selfdriveState.alertStatus) == "critical" and m.selfdriveState.enabled for m in selfdrive_states):
        mark("takeControl")

    def personality() -> None:
      if self.blind and self.blind["kind"] == "gap" and any(str(m.selfdriveState.personality) != "relaxed" for m in selfdrive_states):
        blind_test.spoil(self.params)
        self.blind = None  # and the summary asks for no mark

    self._safely("the blind comparison", personality)
    self._safely("the drive's summary", summarize)
    self._safely("keeping take-overs", steering)

  def radar(self, radar) -> None:
    def lead() -> None:
      if self.summary is not None:
        self.summary.radar_state(radar)
    self._safely("the drive's summary", lead)

  def accelerometer(self, samples, mark: Callable[[str], None]) -> None:
    """samples: (x, y, z) in m/s^2. Where down is comes from a slow average, so it doesn't matter how the device is mounted."""
    for v in samples:
      if self.gravity is None:
        self.gravity = list(v)
        continue
      self.gravity = [g + GRAVITY_FILTER * (a - g) for g, a in zip(self.gravity, v, strict=True)]
      down = sum(g * g for g in self.gravity) ** 0.5
      if down < 1.0:
        continue
      extra = [a - g for a, g in zip(v, self.gravity, strict=True)]
      along = sum(e * g for e, g in zip(extra, self.gravity, strict=True)) / down
      sideways = max(sum(e * e for e in extra) - along * along, 0.0) ** 0.5
      self.jolted = self.jolted + 1 if sideways > JOLT else 0
      if self.jolted >= JOLT_SAMPLES:
        mark("jolt")

  def bookmark(self, drive: str, seconds: float, now: float) -> None:
    def note() -> None:
      if self.notes is not None:
        self.notes.start(drive, seconds, now)
    self._safely("spoken notes", note)

  def step(self, now: float, mark: Callable[[str], None]) -> None:
    def listen() -> None:
      if self.notes is not None:
        self.notes.step(now)

    def shake() -> None:
      if self.accel_sock is not None:
        self.accelerometer([tuple(m.accelerometer.acceleration.v) for m in messaging.drain_sock(self.accel_sock)
                            if m.accelerometer.which() == "acceleration" and len(m.accelerometer.acceleration.v) == 3], mark)
    self._safely("spoken notes", listen)
    self._safely("the jolt sensor", shake)

  def marked(self, kind: str, drive: str, minute: int) -> None:
    def hold() -> None:
      if self.keep and kind in KEEP_KINDS and drive and minute not in self.kept_minutes:
        drive_records.auto_keep(drive, minute)
        self.kept_minutes.add(minute)
    self._safely("keeping moments", hold)

  # *** output ***

  def record(self) -> dict:
    """What goes into the drive's record besides what researchd knows."""
    found: dict = {}
    if self.summary is not None:
      found["summary"] = self._summary()
    if self.notes is not None and self.notes.notes:
      found["notes"] = list(self.notes.notes)
    if self.blind:
      found["blindTest"] = self.blind["kind"]  # which of the two is not written down here: the report reads it
    return found

  def _summary(self) -> dict:
    assert self.summary is not None
    summary = self.summary.as_dict()
    summary["notes"] = len(self.notes.notes) if self.notes is not None else 0
    summary["momentsKept"] = len(self.kept_minutes)
    if self.blind:
      summary["blind"], summary["blindId"] = self.blind["kind"], self.blind["id"]
    return summary

  def save(self, drive: str, started: str | None) -> None:
    def write() -> None:
      if self.summary is not None and self.summary.long_enough:
        self.params.put(drive_summary.PARAM, self._summary() | {"drive": drive, "started": started}, block=True)
    self._safely("saving the drive's summary", write)

  def close(self, now: float) -> None:
    def finish() -> None:
      if self.notes is not None:
        self.notes.step(now)
        self.notes.finish()
    self._safely("spoken notes", finish)
