#!/usr/bin/env python3
"""Writes down how each drive is driven, and what is worth coming back to (WhiskersPilot).

loggerd already records everything, in every mode: all CAN buses, all messages, all cameras. What it doesn't say in one place is which
combination of settings, software, wiring and calibration a drive was made with. This process puts that in the logs (whiskersDriveMode), next
to the drive (drive_records.py), and marks the moments that matter for testing: the car's own AEB, warnings, hard braking and bookmarks.

It only listens. Nothing that drives reads what it publishes, and selfdrived goes on without it.
"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable
from datetime import datetime, timedelta, UTC
from pathlib import Path

import openpilot.cereal.messaging as messaging
from openpilot.cereal import custom, log
from opendbc.car.hyundai.values import HyundaiFlags, has_camera_objects
from opendbc.car.structs import car
from openpilot.common.hardware import HARDWARE, PC
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper, set_core_affinity
from openpilot.common.swaglog import cloudlog
from openpilot.common.time_helpers import system_time_valid
from openpilot.selfdrive.navigation.tight_turns import angle_limit
from openpilot.selfdrive.pandad import can_capnp_to_list
from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
from openpilot.whiskers import drive_records, features
from openpilot.whiskers.drive_extras import Extras
from openpilot.whiskers.factory_aeb import FactoryAeb, understood
from openpilot.whiskers.gear_file import GearFile
from openpilot.whiskers.models import normalize_mode
from openpilot.whiskers.policy import COMMA_DRIVES, FORK_VERSION, comma_allowed, comma_uses_allowed, driver_monitoring_enabled, shadow_dm_enabled

RATE = 10  # Hz
SETTLING_SECONDS = 30  # how long to wait for the car to be recognized before calling the mode known
HOLD_SECONDS = 3.0  # one moment is one mark
MAX_MARKS, MAX_HISTORY = 500, 500
LOST_SECONDS = 2.0
HARD_BRAKING = -4.5  # m/s^2: more than WhiskersPilot's usual limit of 3.5, and than most stops in traffic
HARD_BRAKING_FRAMES = 5
SAVE_SECONDS = 60
CHECK_AFTER = 5.0  # seconds that loggerd and encoderd get to finish a minute's files

FILES = ("rlog.zst", "qlog.zst", "qcamera.ts", "fcamera.hevc", "ecamera.hevc")
WANDERS = {"calibrationPercent", "calibrationRpy"}  # not worth a line in the history
NOT_KNOWN_YET = (None, "", "unknown")
# the brake test turns itself off when it brakes, so that is a change of mode too
MANEUVERS = {"LongitudinalManeuverMode": "longitudinal", "LateralManeuverMode": "lateral", "JoystickDebugMode": "joystick", "WhiskersBrakeTest": "brakeTest"}
PERSONALITIES = {number: name for name, number in log.LongitudinalPersonality.schema.enumerants.items()}
MARK_KINDS = frozenset(custom.WhiskersMark.Kind.schema.enumerants)
EVENT_MARKS = {"fcw": "openpilotWarning", "stockAeb": "factoryBraking", "stockFcw": "factoryWarning"}


def keeps_radar(CP) -> bool:
  return CP.brand == "hyundai" and bool(CP.flags & (HyundaiFlags.KEEP_RADAR | HyundaiFlags.CAMERA_SCC))


def turns_radar_off(CP) -> bool:
  return bool(CP.openpilotLongitudinalControl) and not keeps_radar(CP)


def fill_mode(m, params: Params, CP) -> None:
  m.preset = params.get("WhiskersResearch") or ""
  m.openpilotLongitudinal = CP is not None and bool(CP.openpilotLongitudinalControl)
  m.openpilotLongitudinalWanted = params.get_bool("AlphaLongitudinalEnabled")
  m.driverMonitoring = driver_monitoring_enabled(params)
  m.shadowDriverMonitoring = shadow_dm_enabled(params)
  m.alwaysOnDriverMonitoring = params.get_bool("AlwaysOnDM")
  uses = comma_uses_allowed(params)
  m.commaServers = bool(uses)
  m.commaUses = " ".join(sorted(uses))
  m.commaServersWanted = params.get_bool("WhiskersCommaServers")
  m.drivingModel = normalize_mode(params.get("WhiskersDrivingModel"))
  m.strongBraking = params.get_bool("WhiskersStrongBraking")
  m.autoLaneChange = params.get_bool("WhiskersAutoLaneChange")
  m.routeLaneChange = params.get_bool("WhiskersRouteLaneChange")
  m.turnSignals = params.get_bool("WhiskersTurnSignals")
  m.navigation = params.get_bool("NavigationEnabled")
  m.personality = PERSONALITIES.get(params.get("LongitudinalPersonality", return_default=True), "unknown")
  m.openpilotEnabled = params.get_bool("OpenpilotEnabledToggle")
  m.radarOnCameraSide = params.get_bool("WhiskersRadarOnCameraSide")
  m.maneuver = next((name for key, name in MANEUVERS.items() if params.get_bool(key)), "")
  m.recordCabin = params.get_bool("RecordFront")
  m.recordAudio = params.get_bool("RecordAudio")
  m.tightTurnAngle = round(angle_limit(params))
  m.features = json.dumps(features.settings(params), sort_keys=True)


def fill_state(s, params: Params, CP, sm, factory_aeb: str) -> None:
  s.forkVersion = FORK_VERSION
  s.openpilotVersion = params.get("Version") or ""
  s.osVersion = HARDWARE.get_os_version() or ""
  s.commit = params.get("GitCommit") or ""
  s.branch = params.get("GitBranch") or ""
  s.dirty = os.environ.get("CLEAN") != "1"  # as manager found it
  if CP is not None:
    s.car = CP.carFingerprint
    s.radarKept = bool(CP.openpilotLongitudinalControl) and keeps_radar(CP)
  if sm.seen["pandaStates"] and len(sm["pandaStates"]):
    pandas = sm["pandaStates"]
    s.pandaType, s.harness, s.safetyModel = str(pandas[0].pandaType), str(pandas[0].harnessStatus), str(pandas[0].safetyModel)
    s.safetyParam, s.alternativeExperience = pandas[0].safetyParam, pandas[0].alternativeExperience
    s.pandaFaults = sorted({str(fault) for panda in pandas for fault in panda.faults})
  s.factoryAeb = factory_aeb
  if sm.seen["extrinsicsCalibration"]:
    calibration = sm["extrinsicsCalibration"]
    s.calibration, s.calibrationPercent = str(calibration.calStatus), calibration.calPerc
    s.calibrationRpy = [float(angle) for angle in calibration.rpyCalib]
  if sm.seen["whiskersModelState"]:
    s.activeModel, s.routeFollowed = sm["whiskersModelState"].activeModel, sm["whiskersModelState"].routeConditioned
  s.destinationSet = params.get("NavDestination") is not None
  s.clockSet = system_time_valid()


def one_by_one(mode: dict) -> dict:
  """With each feature as an entry of its own, so that the history says which one was changed."""
  return {key: value for key, value in mode.items() if key != "features"} | json.loads(mode.get("features") or "{}")


class Record:
  """The JSON next to the drive."""

  def __init__(self, now: float):
    self.began = now
    self.drive = ""
    self.mode: dict | None = None
    self.state: dict = {}
    self.mode_changes = 0
    self.history: list[list] = []  # seconds, what, from, to
    self.marks: list[dict] = []
    self.missing: dict[str, list[str]] = {}
    self.extra: dict = {}  # drive_extras.py: the summary, spoken notes, the blind comparison
    self.radar_points = 0  # the most that the radar reported at once, for the health page
    self.changed = True

  def update(self, mode: dict, state: dict, now: float, settled: bool) -> list[str]:
    """What changed in the mode. Until the car is recognized it isn't known yet, so that isn't a change."""
    changes = []
    if self.mode is not None:
      for kind, before, after in (("mode", one_by_one(self.mode), one_by_one(mode)), ("state", self.state, state)):
        for key in sorted(before.keys() | after.keys()):
          if before.get(key) != after.get(key) and key not in WANDERS and not (kind == "state" and before.get(key) in NOT_KNOWN_YET):
            self.changed = True
            if len(self.history) < MAX_HISTORY:
              self.history.append([round(now - self.began, 1), f"{kind}.{key}", before.get(key), after.get(key)])
            if kind == "mode":
              changes.append(f"{key}: {before.get(key)} to {after.get(key)}")
      self.mode_changes += len(changes)
    if settled:
      self.mode = mode
    self.state = state
    return changes

  def as_dict(self, now: float) -> dict:
    start = (datetime.now(UTC) - timedelta(seconds=now - self.began)).isoformat(timespec="seconds") if system_time_valid() else None
    return {"format": 1, "drive": self.drive, "started": start, "seconds": round(now - self.began), "modeChanges": self.mode_changes,
            "mode": self.mode or {}, "state": self.state, "history": self.history, "marks": self.marks, "missing": self.missing,
            "radarPoints": self.radar_points, **self.extra}


class Moments:
  """Turns something that goes on for a while, or comes from two sources, into one mark."""

  def __init__(self):
    self._until: dict[str, float] = {}

  def new(self, kind: str, now: float) -> bool:
    first = now > self._until.get(kind, 0.0)
    self._until[kind] = now + HOLD_SECONDS
    return first


class Minutes:
  """Follows the folders that loggerd makes, and looks into each when it is finished."""

  def __init__(self, record_cabin: bool):
    self.expected = (*FILES, "dcamera.hevc") if record_cabin else FILES
    self.current = 0
    self._since = 0.0

  def update(self, drive: str, now: float) -> tuple[int, list[str]] | None:
    """The minute that has just been finished, and which of its files are missing."""
    root = Path(Paths.log_root())
    if not (root / f"{drive}--{self.current + 1}").is_dir():
      self._since = now
      return None
    if now - self._since < CHECK_AFTER:
      return None
    minute, folder = self.current, root / f"{drive}--{self.current}"
    self.current += 1
    self._since = now
    if not folder.is_dir():  # the deleter was there first
      return None
    return minute, [name for name in self.expected if not (folder / name).is_file() or not (folder / name).stat().st_size]


class Researcher:
  """Everything but the sockets. Its messages wait in outbox."""

  def __init__(self, params: Params, now: float):
    self.params = params
    self.began = now
    self.CP = None
    self.aeb: FactoryAeb | None = None
    self.aeb_state = "unknown"
    self.aeb_was_on = False
    self.aeb_gone_since: float | None = None
    self.record = Record(now)
    self.moments = Moments()
    self.minutes = Minutes(params.get_bool("RecordFront"))
    self.comma = comma_allowed(COMMA_DRIVES, params)  # so far
    self.braking_frames = 0
    self.frame = 0
    self.saved = 0.0
    self.outbox: list[tuple[str, object]] = []
    self.troubles: list[str] = []
    set_offroad_alert("Offroad_WhiskersRecording", False)
    self.extras = Extras(params)

  # *** input ***

  def can(self, packets: Iterable, now: float) -> None:
    if self.aeb is None:
      return
    self.aeb.update(packets, now)
    if self.aeb.braking:
      self.mark("factoryBraking", now, value=self.aeb.deceleration)
    elif self.aeb.warning:
      self.mark("factoryWarning", now)
    self.aeb_state = self.aeb.state(now)
    self._watch_aeb(now)
    msg = messaging.new_message("whiskersFactoryAeb", valid=self.aeb.heard)
    self.aeb.fill(msg.whiskersFactoryAeb, now)
    self.outbox.append(("whiskersFactoryAeb", msg))

  def _watch_aeb(self, now: float) -> None:
    """Losing it is worth a mark, unless WhiskersPilot turned the radar off itself. Not when it only takes a moment, as when the car is parked."""
    if self.aeb_state == "on":
      self.aeb_was_on, self.aeb_gone_since = True, None
    elif self.aeb_was_on and not turns_radar_off(self.CP):
      if self.aeb_gone_since is None:
        self.aeb_gone_since = now
      if now - self.aeb_gone_since >= LOST_SECONDS:
        self.aeb_was_on = False
        self.mark("factoryAebLost", now, self.aeb_state)

  def car_states(self, states: Iterable, now: float) -> None:
    for state in states:
      self.braking_frames = self.braking_frames + 1 if state.aEgo < HARD_BRAKING and state.vEgo > 1.0 else 0
      if self.braking_frames >= HARD_BRAKING_FRAMES:
        self.mark("hardBraking", now, value=-state.aEgo)
      if state.stockAeb:
        self.mark("factoryBraking", now)
      elif state.stockFcw:
        self.mark("factoryWarning", now)

  def events(self, names: Iterable[str], now: float) -> None:
    for name in names:
      if name in EVENT_MARKS:
        self.mark(EVENT_MARKS[name], now)

  def bookmark(self, now: float) -> None:
    self.mark("bookmark", now)
    self.extras.bookmark(self.record.drive, now - self.began, now)

  def extra_messages(self, car_states: list, selfdrive_states: list, now: float) -> None:
    self.extras.messages(car_states, selfdrive_states, lambda kind: self.mark(kind, now))

  # *** output ***

  def mark(self, kind: str, now: float, detail: str = "", value: float = 0.0, minute: int | None = None) -> None:
    if not self.moments.new(kind if minute is None else f"{kind} {minute}", now):
      last = next((mark for mark in reversed(self.record.marks) if mark["kind"] == kind), None)
      if last is not None and round(value, 2) > last.get("value", 0.0):  # the strongest of the moment
        last["value"] = round(value, 2)
        self.record.changed = True
      return
    minute = self.minutes.current if minute is None else minute
    self.extras.marked(kind, self.record.drive, minute)
    cloudlog.event("whiskers_mark", kind=kind, minute=minute, detail=detail, value=value)
    if len(self.record.marks) < MAX_MARKS:
      self.record.marks.append({"kind": kind, "segment": minute, "seconds": round(now - self.began, 1),
                                **({"detail": detail} if detail else {}), **({"value": round(value, 2)} if value else {})})
      self.record.changed = True
    if kind not in MARK_KINDS:  # only in the record: the message has no word for it
      return
    msg = messaging.new_message("whiskersMark", valid=True)
    mark = msg.whiskersMark
    mark.kind, mark.segment, mark.detail, mark.value = kind, minute, detail, float(value)
    self.outbox.append(("whiskersMark", msg))

  def step(self, sm, now: float) -> None:
    """Ten times a second. Once a second it looks at everything that seldom changes."""
    self.frame += 1
    self.extras.step(now, lambda kind: self.mark(kind, now))
    if sm.seen.get("radarState") and sm.updated.get("radarState"):
      self.extras.radar(sm["radarState"])
    from_radar = self.CP is not None and not has_camera_objects(self.CP)
    if from_radar and sm.seen.get("radarTracks") and (points := len(sm["radarTracks"].points)) > self.record.radar_points:
      self.record.radar_points, self.record.changed = points, True
    if self.frame % RATE == 1:
      if self.CP is None:
        self._find_car(now)
      if not self.record.drive:
        self._find_drive()
      self._follow_mode(sm, now)
      if self.record.drive:
        self._follow_minutes(now)
        if self.record.changed or now - self.saved >= SAVE_SECONDS:
          self.save(now)

  def _find_car(self, now: float) -> None:
    if (CP_bytes := self.params.get("CarParams")) is not None:
      self.CP = messaging.log_from_bytes(CP_bytes, car.CarParams)
      if understood(self.CP):
        self.aeb = FactoryAeb(self.CP, now)

  def _find_drive(self) -> None:
    """comma may get a drive if that was allowed all the time. This is the start; if that ends on the way, manager withdraws it."""
    self.comma = self.comma and comma_allowed(COMMA_DRIVES, self.params)
    drive = self.params.get("CurrentRoute")
    if not drive:  # loggerd has just started
      return
    self.record.drive = drive
    self.record.changed = True
    if self.params.get("WhiskersResearch"):
      drive_records.keep(drive)
    if self.comma:
      drive_records.allow_comma(drive)

  def _follow_mode(self, sm, now: float) -> None:
    msg = messaging.new_message("whiskersDriveMode", valid=self.CP is not None)
    m = msg.whiskersDriveMode
    fill_mode(m.mode, self.params, self.CP)
    fill_state(m.state, self.params, self.CP, sm, self.aeb_state)
    changes = self.record.update(m.mode.to_dict(), m.state.to_dict(), now, self.CP is not None or now - self.began > SETTLING_SECONDS)
    m.drive, m.modeChanges = self.record.drive, self.record.mode_changes
    self.outbox.append(("whiskersDriveMode", msg))
    if changes:
      self.mark("modeChanged", now, "; ".join(changes))

  def _follow_minutes(self, now: float) -> None:
    finished = self.minutes.update(self.record.drive, now)
    if finished is None or not finished[1]:
      return
    minute, missing = finished
    self.record.missing[str(minute)] = missing
    self.mark("recordingIncomplete", now, ", ".join(missing), minute=minute)
    if not PC:
      set_offroad_alert("Offroad_WhiskersRecording", True, extra_text="; ".join(f"minute {m}: {', '.join(f)}" for m, f in self.record.missing.items()))

  def trouble(self, error: Exception) -> None:
    """Driving goes on without this process, so nobody would notice. It carries on with what works, and the home screen says so."""
    text = f"{type(error).__name__}: {error}"
    if text not in self.troubles:
      self.troubles.append(text)
      cloudlog.exception("recording the mode failed")
      set_offroad_alert("Offroad_WhiskersRecording", True, extra_text="; ".join(self.troubles[:3]))

  def save(self, now: float) -> None:
    if not self.record.drive:
      return
    try:
      self.record.extra = self.extras.record()
      self.extras.save(self.record.drive, self.record.as_dict(now)["started"])
      drive_records.write(self.record.drive, self.record.as_dict(now))
      self.record.changed = False
    except (OSError, ValueError):  # a full storage, for example. The logs have it too
      cloudlog.exception("couldn't save the drive's record")
    self.saved = now


def main() -> None:
  try:
    set_core_affinity([0, 1, 2, 3])  # not the ones that drive
  except Exception:
    cloudlog.exception("failed to set core affinity")

  sm = messaging.SubMaster(["pandaStates", "extrinsicsCalibration", "whiskersModelState", "radarState", "radarTracks"])
  pm = messaging.PubMaster(["whiskersDriveMode", "whiskersFactoryAeb", "whiskersMark"])
  # every message of these, not only the newest one
  car_state, events, bookmarks, selfdrive = (messaging.sub_sock(service) for service in ("carState", "onroadEvents", "userBookmark", "selfdriveState"))
  can = None
  gear = GearFile()  # for drive_guard.py

  researcher = Researcher(Params(), time.monotonic())
  rk = Ratekeeper(RATE, print_delay_threshold=None)
  try:
    while True:
      now = time.monotonic()
      sm.update(0)
      try:
        car_states = messaging.drain_sock(car_state)
        gear.update(car_states)
        researcher.extra_messages(car_states, messaging.drain_sock(selfdrive), now)
        researcher.car_states((msg.carState for msg in car_states), now)
        researcher.events((str(event.name) for msg in messaging.drain_sock(events) for event in msg.onroadEvents), now)
        if messaging.drain_sock(bookmarks):
          researcher.bookmark(now)
        if researcher.aeb is not None:
          if can is None:
            can = messaging.sub_sock("can")
          researcher.can(can_capnp_to_list(messaging.drain_sock_raw(can)), now)
        researcher.step(sm, now)
      except Exception as e:
        researcher.trouble(e)
      for service, msg in researcher.outbox:
        pm.send(service, msg)
      researcher.outbox.clear()
      rk.keep_time()
  finally:
    researcher.extras.close(time.monotonic())
    researcher.save(time.monotonic())


if __name__ == "__main__":
  main()
