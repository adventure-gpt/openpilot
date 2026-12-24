#!/usr/bin/env python3
"""What would driver monitoring have complained about? Replays its real policy over logged drives, with different timings.

  python -m openpilot.tools.whiskers.lab.dm_review $WHISKERS_LAB/drives
  python -m openpilot.tools.whiskers.lab.dm_review drives --timing mine:vision=7/11/17,wheel=20/35/50

It reads what the driver monitoring model saw (driverStateV2, or whiskersShadowDriverState from a drive with Shadow Driver Monitoring) from
rlogs, and runs selfdrive/monitoring/policy.py over it, the same code the car would run. It reports alerts and lockouts per hour, and which of
them were likely wrong: glasses, a look in a mirror, a light one-handed grip. "Likely" is a rule of thumb from the signals, not the truth.

Nothing is written to the device and no lockout is remembered. The report goes to dm_review.json next to the drives.
"""
from __future__ import annotations

import argparse
import sys
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from openpilot.cereal import log
from openpilot.common.realtime import DT_DMON
from openpilot.selfdrive.monitoring.policy import DRIVER_MONITOR_SETTINGS, DriverMonitoring, MonitoringPolicy
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lab import library
from openpilot.whiskers.dm import NoMemory

# seconds to the first, second and third alert: looking away (vision), and hands off when the camera can't see the face (wheel)
TIMINGS = {
  "upstream": {},
  "patient": {"vision": (7., 11., 17.), "wheel": (15., 30., 45.)},
  "very patient": {"vision": (10., 15., 22.), "wheel": (60., 90., 120.)},
}
STATES = ("driverStateV2", "whiskersShadowDriverState")
LIKELY_WRONG = ("glasses", "mirror or shoulder check", "one hand on the wheel")
MIRROR_SECONDS = 6.0  # a sideways look that ends within this long after the alert started
LIGHT_TORQUE = (30.0, 15.0)  # mean and spread of the driver's torque that say a hand is there, on a Hyundai
WINDOW = int(5 / DT_DMON)


def settings_for(timing: dict) -> DRIVER_MONITOR_SETTINGS:
  settings = DRIVER_MONITOR_SETTINGS()
  for kind, prefix in (("vision", "_VISION_POLICY"), ("wheel", "_WHEELTOUCH_POLICY")):
    if kind in timing:
      for n, seconds in enumerate(timing[kind], start=1):
        setattr(settings, f"{prefix}_ALERT_{n}_TIMEOUT", float(seconds))
  return settings


def parse_timing(text: str) -> tuple[str, dict]:
  """name:vision=5/8/13,wheel=5/15/25"""
  name, _, rest = text.partition(":")
  timing = {}
  for part in filter(None, rest.split(",")):
    kind, _, values = part.partition("=")
    seconds = tuple(float(v) for v in values.split("/"))
    if kind not in ("vision", "wheel") or len(seconds) != 3 or not 0 < seconds[0] < seconds[1] < seconds[2]:
      raise ValueError(f"{part}: want vision=first/second/third or wheel=first/second/third, in rising seconds")
    timing[kind] = seconds
  if not name or not timing:
    raise ValueError(f"{text}: want name:vision=5/8/13,wheel=5/15/25")
  return name, timing


@dataclass
class Frame:
  face: float
  sunglasses: float
  distracted: dict
  side: bool  # looking to the side rather than down
  torque: float
  blinker: bool
  wheel_policy: bool


@dataclass
class Alert:
  drive: str
  at: float  # seconds into the drive
  level: int = 1
  seconds: float = 0.0
  reason: str = ""
  likely_wrong: bool = False
  lockout: bool = False


def why(before: list[Frame], during: list[Frame], seconds: float) -> str:
  """The most likely reason for an alert, from the five seconds that led to it and the alert itself."""
  frames = before + during[:int(2 / DT_DMON)]
  glasses = np.mean([f.sunglasses for f in frames]) > 0.5
  if during[0].wheel_policy:
    if glasses:
      return "glasses"
    torque = np.array([f.torque for f in frames])
    if np.mean(np.abs(torque)) > LIGHT_TORQUE[0] or np.std(torque) > LIGHT_TORQUE[1]:
      return "one hand on the wheel"
    return "face not seen, hands not felt"
  counts = {kind: sum(f.distracted.get(kind, False) for f in frames) for kind in ("phone", "sleep", "eye", "pose")}
  if glasses and counts["phone"] < counts["pose"] + counts["eye"] + 1:
    return "glasses"
  if counts["phone"] > len(frames) // 5:
    return "phone"
  if max(counts["sleep"], counts["eye"]) > max(len(frames) // 5, counts["pose"]):
    return "eyes closed"
  if counts["pose"]:
    side = sum(f.side for f in frames if f.distracted.get("pose")) > counts["pose"] / 2
    if not side:
      return "looking down"
    return "mirror or shoulder check" if seconds <= MIRROR_SECONDS or any(f.blinker for f in frames) else "looking away"
  return "face not seen"


class Replay:
  """One drive through one set of timings."""

  def __init__(self, drive: str, timing: dict, rhd: bool = False, always_on: bool = False, engaged: str = "logged"):
    self.policy = DriverMonitoring(rhd_saved=rhd, settings=settings_for(timing), always_on=always_on, params=NoMemory())
    self.drive, self.engaged = drive, engaged
    self.alerts: list[Alert] = []
    self.lockouts = 0
    self.watched = 0.0  # seconds with driver monitoring running over an engaged car
    self.sm = {s: log.Event.new_message().init(s) for s in ("carState", "selfdriveState", "modelV2", "extrinsicsCalibration")}
    self.sm["modelV2"].meta.disengagePredictions.brakeDisengageProbs = [0.0]
    self.sm["extrinsicsCalibration"].rpyCalib = [0.0, 0.0, 0.0]
    self.sm["selfdriveState"].enabled = engaged == "always"
    self.start: float | None = None
    self.before: deque[Frame] = deque(maxlen=WINDOW)
    self.during: list[Frame] = []
    self.lead_up: list[Frame] = []
    self.alert: Alert | None = None

  def update(self, msg) -> None:
    kind = msg.which()
    if self.start is None:
      self.start = msg.logMonoTime * 1e-9
    if kind == "selfdriveState":
      if self.engaged == "logged":
        self.sm[kind] = msg.selfdriveState
    elif kind == "carState":
      self.sm[kind] = msg.carState
    elif kind == "modelV2" and len(msg.modelV2.meta.disengagePredictions.brakeDisengageProbs):
      self.sm[kind] = msg.modelV2
    elif kind == "extrinsicsCalibration" and len(msg.extrinsicsCalibration.rpyCalib) == 3:
      self.sm[kind] = msg.extrinsicsCalibration
    elif kind in STATES and msg.valid:
      self.step(getattr(msg, kind), msg.logMonoTime * 1e-9 - self.start)

  def step(self, state, t: float) -> None:
    car, policy = self.sm["carState"], self.policy
    was_locked = policy.lockout_active
    policy.run_step({**self.sm, "driverStateV2": state})
    if self.sm["selfdriveState"].enabled:
      self.watched += DT_DMON
    data = state.rightDriverData if policy.wheel_on_right else state.leftDriverData
    settings = policy.settings
    yaw = abs(policy.pose.yaw - settings._YAW_NATURAL_OFFSET) / settings._POSE_YAW_THRESHOLD
    pitch = max(settings._PITCH_NATURAL_OFFSET - policy.pose.pitch, 0.) / settings._POSE_PITCH_THRESHOLD
    frame = Frame(data.faceProb, data.sunglassesProb, dict(policy.distracted_types), bool(yaw > pitch), float(car.steeringTorque),
                  bool(car.leftBlinker or car.rightBlinker), policy.active_policy == MonitoringPolicy.wheeltouch)
    level = int(policy.alert_level.raw if hasattr(policy.alert_level, "raw") else policy.alert_level)
    if level and self.alert is None:
      self.alert, self.during, self.lead_up = Alert(self.drive, round(t, 1), level), [], list(self.before)
    if self.alert is not None:
      self.alert.level = max(self.alert.level, level)
      self.during.append(frame)
      if not level:
        self.close()
    if policy.lockout_active and not was_locked:
      self.lockouts += 1
      if self.alert is not None:
        self.alert.lockout = True
      elif self.alerts:
        self.alerts[-1].lockout = True
    self.before.append(frame)

  def close(self) -> None:
    if self.alert is None:
      return
    self.alert.seconds = round(len(self.during) * DT_DMON, 1)
    self.alert.reason = why(self.lead_up, self.during, self.alert.seconds)
    self.alert.likely_wrong = self.alert.reason in LIKELY_WRONG
    self.alerts.append(self.alert)
    self.alert = None


@dataclass
class Result:
  hours: float = 0.0
  alerts: list[Alert] = field(default_factory=list)
  lockouts: int = 0

  def summary(self) -> dict:
    per_hour = (lambda n: round(n / self.hours, 2)) if self.hours > 0 else (lambda n: 0.0)
    wrong = [a for a in self.alerts if a.likely_wrong]
    reasons: dict[str, int] = {}
    for alert in self.alerts:
      reasons[alert.reason] = reasons.get(alert.reason, 0) + 1
    return {"hours": round(self.hours, 3), "alerts": len(self.alerts), "alerts_per_hour": per_hour(len(self.alerts)),
            "by_level": {str(n): sum(a.level == n for a in self.alerts) for n in (1, 2, 3)}, "lockouts": self.lockouts,
            "likely_wrong_per_hour": per_hour(len(wrong)),
            "likely_wrong_per_hour_by_reason": {r: per_hour(sum(a.reason == r for a in wrong)) for r in LIKELY_WRONG},
            "reasons": reasons}


def logged_engaged(messages: list) -> bool:
  return any(m.which() == "selfdriveState" and m.selfdriveState.enabled for m in messages)


def review(root: Path, timings: dict[str, dict], engaged: str = "auto", always_on: bool = False, say=print) -> dict:
  results = {name: Result() for name in timings}
  found, without = library.drives(root), []
  for drive, parts in found.items():
    logs = [m.log for m in parts if m.log is not None]
    replays: dict[str, Replay] = {}
    mode, seen = engaged, False
    for path in logs:
      messages = list(LogReader(str(path), sort_by_time=True))
      if not replays:
        if mode == "auto":
          mode = "logged" if logged_engaged(messages) else "always"
        rhd = next((m.driverMonitoringState.isRHD for m in messages if m.which() == "driverMonitoringState"), False)
        replays = {name: Replay(drive, timing, rhd, always_on, mode) for name, timing in timings.items()}
      for replay in replays.values():
        if replay.start is None:
          replay.start = library.start_time(messages) * 1e-9
      for msg in messages:
        seen = seen or msg.which() in STATES
        for replay in replays.values():
          replay.update(msg)
    if not seen:
      without.append(drive)
      continue
    for name, replay in replays.items():
      replay.close()
      results[name].hours += replay.watched / 3600
      results[name].alerts += replay.alerts
      results[name].lockouts += replay.lockouts
    say(f"{drive}: {len(logs)} minutes, " + ("WhiskersPilot as logged" if mode == "logged" else "as if WhiskersPilot had steered the whole way"))
  if without:
    say(f"{len(without)} drives have nothing of the driver (turn on Shadow Driver Monitoring): {', '.join(without[:5])}")
  return {"drives": len(found) - len(without), "without_driver_data": without, "timings": {n: {k: list(v) for k, v in t.items()} for n, t in timings.items()},
          "results": {name: r.summary() | {"list": [asdict(a) for a in r.alerts]} for name, r in results.items()}}


def table(report: dict) -> str:
  lines = [f"{'timing':14s} {'hours':>6s} {'alerts/h':>9s} {'level 1/2/3':>12s} {'lockouts':>9s} {'likely wrong/h':>15s}  wrong by reason, per hour"]
  for name, r in report["results"].items():
    levels = "/".join(str(r["by_level"][n]) for n in ("1", "2", "3"))
    reasons = ", ".join(f"{k} {v}" for k, v in r["likely_wrong_per_hour_by_reason"].items() if v) or "none"
    lines.append(f"{name:14s} {r['hours']:6.2f} {r['alerts_per_hour']:9.2f} {levels:>12s} {r['lockouts']:9d} {r['likely_wrong_per_hour']:15.2f}  {reasons}")
  return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("drives", type=Path, nargs="?", default=library.LAB / "drives")
  p.add_argument("--timing", action="append", default=[], metavar="NAME:vision=a/b/c,wheel=a/b/c", help="another set of timings to try")
  p.add_argument("--engaged", choices=("auto", "logged", "always"), default="auto",
                 help="when WhiskersPilot counts as on: as logged, or always. auto: always for a drive where it never was")
  p.add_argument("--always-on", action="store_true", help="with the Always-On Driver Monitoring setting")
  p.add_argument("--out", type=Path, help="default: dm_review.json next to the drives")
  args = p.parse_args(argv)
  try:
    timings = TIMINGS | dict(parse_timing(t) for t in args.timing)
  except ValueError as e:
    p.error(str(e))
  report = review(args.drives, timings, args.engaged, args.always_on)
  if not report["drives"]:
    print(f"no drive with driver data in {args.drives}")
    return 1
  out = args.out or args.drives / "dm_review.json"
  library.write_json(out, report)
  print(table(report))
  print(f"\n{out}")
  if report["results"]["upstream"]["hours"] < 1:
    print("Less than an hour of driving: the rates per hour say little yet.")
  return 0


if __name__ == "__main__":
  sys.exit(main())
