#!/usr/bin/env python3
"""One recorded minute in about 100 KB: what the car, the plan, the models and the device did, ten times a second, and everything that changed.

  python signals.py DRIVES OUT                 every minute under DRIVES that isn't in OUT yet, or whose log has become a better one
  python signals.py DRIVES OUT --drive 00000007--bb06439a2c --jobs 2

It works on any drive, whatever was switched on: it takes what is in the log and leaves the rest empty. rlog.zst is best; from the thinned-out
qlog.zst the same file comes out with fewer updates, and says so. A log that was cut off gives what could be read of it.

Runs wherever the logs are, because they are 100 times larger than the result: WhiskersCloud's server, the 3X while parked, or the PC. It needs only
Python 3.12, numpy, pycapnp and zstandard, and the message definitions beside it (--schema) or in the checkout it is part of.

  <OUT>/<drive>/<minute>.npz     one array for each signal; NaN where there was nothing. "slot" is the time: tenths of a second since the device started
  <OUT>/<drive>/<minute>.json    where it came from, what changed and when, the settings, counts

Positions are in signals named gps_*, and nowhere else but in road names (context "road"). Identifiers of the car, the device and its accounts are
never copied: see KEEP_SETTING.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np

VERSION = 1  # of what is in the files. Raise it when something is added, and everything whose log is still there is made anew
RATE = 10
SLOT = 1_000_000_000 // RATE
LOGS = ("rlog.zst", "rlog", "qlog.zst", "qlog")  # best first
MINUTE_FOLDER = re.compile(r"([\w-]+--[\w-]+)--(\d+)")
DASHCAM = re.compile(r".+ \(([\w-]+--[\w-]+)\)")
KEEP_SETTING = re.compile(r"-?\d{1,6}(\.\d{1,4})?|[a-z][a-z_-]{0,19}|")  # switches, small numbers and words. Tokens, places and names don't look like that
SECRET_NAME = re.compile(r"token|key|secret|dongle|imei|serial|ssh|github|email|pass|vin|phone|contact|iccid|route|address", re.I)
MAX_CONTEXT = 4000
MAX_TEXT = 160

# how long a value counts when nothing new comes, in seconds. The qlog has some of them only every few seconds
FRESH = {
  "car": 0.35,
  "state": 0.35,
  "control": 0.35,
  "output": 0.35,
  "steer": 0.35,
  "plan": 0.6,
  "radar": 0.6,
  "model": 0.6,
  "lines": 0.6,
  "motion": 0.6,
  "vehicle": 1.5,
  "gps": 1.6,
  "aeb": 1.2,
  "map": 2.5,
  "nav": 2.5,
  "navroad": 2.5,
  "device": 2.5,
  "power": 2.5,
  "slow": 0.6,
  "attention": 1.5,
  "sound": 1.2,
  "carextra": 1.2,
  "which": 1.5,
  "camera": 1.5,
  "torque": 2.5,
  "delay": 2.5,
  "calibration": 2.5,
}

COLUMNS = {
  "car": (
    "v",
    "a",
    "v_dash",
    "set_speed",
    "angle",
    "angle_rate",
    "torque_driver",
    "torque_eps",
    "yaw_rate",
    "gas",
    "brake",
    "steer_pressed",
    "standstill",
    "blinker_l",
    "blinker_r",
    "blind_l",
    "blind_r",
    "gear",
    "door",
    "unbelted",
    "esp",
    "stock_aeb",
    "stock_fcw",
    "steer_fault",
    "cruise_on",
    "cruise_ready",
    "hold",
    "can_bad",
    "lag",
  ),
  "state": ("enabled", "active", "op_state", "alert_level", "personality"),
  "control": ("lat_on", "long_on", "cmd_accel", "cmd_torque", "long_state"),
  "output": ("sent_torque", "sent_accel"),
  "steer": ("curvature", "curvature_wanted", "saturated", "lat_accel", "lat_accel_wanted"),
  "plan": ("plan_accel", "plan_stop", "plan_source", "plan_lead", "plan_fcw"),
  "radar": ("lead", "lead_d", "lead_y", "lead_vrel", "lead_v", "lead_a", "lead_prob", "lead_radar", "lead2", "lead2_d", "lead2_vrel"),
  "model": ("m_accel", "m_stop", "m_curvature", "m_drop", "m_ms", "lane_change", "lane_change_side", "line_l", "line_r", "line_l_p", "line_r_p"),
  "lines": (
    "line_ll",
    "line_rr",
    "line_ll_p",
    "line_rr_p",
    "line_l_std",
    "line_r_std",
    "edge_l",
    "edge_r",
    "edge_l_std",
    "edge_r_std",
    "line_l_20",
    "line_r_20",
    "path_20",
    "m_v2",
    "m_v5",
    "m_x5",
    "m_lead_p",
    "m_lead_d",
    "m_lead_v",
    "m_hard_brake",
    "m_confidence",
    "m_takeover_p",
  ),
  "motion": ("roll", "pitch", "yaw", "yaw_rate_dev", "accel_x", "accel_y"),
  "vehicle": ("steer_ratio", "stiffness", "angle_offset", "road_roll"),
  "gps": ("gps_lat", "gps_lon", "gps_alt", "gps_bearing", "gps_speed", "gps_acc", "gps_time"),
  "aeb": ("aeb_state", "aeb_warning", "aeb_braking", "aeb_decel", "brake_bar", "scc_lead", "scc_lead_d", "scc_lead_vrel", "scc_ttc"),
  "map": ("limit", "limit_next", "limit_next_d", "stop_d", "stop_kind", "stop_ours", "curve_d", "curve_radius", "curve_advisory", "map_on_route"),
  "nav": ("nav_d", "nav_left"),
  "navroad": ("off_route", "tight_d", "tight_angle"),
  "device": ("temp", "memory", "cpu", "free", "watts", "fan", "net", "net_strength", "metered", "thermal", "brightness"),
  "power": ("volts", "fan_rpm"),
  "slow": ("slowed_by",),
  "attention": ("since_input", "attention"),
  "sound": ("cabin_db",),
  "carextra": ("wipers", "headlights", "outside_temp", "tire_min"),
  "which": ("route_model", "route_followed"),
  "camera": ("exposure",),
  "torque": ("torque_factor", "torque_friction"),
  "delay": ("steer_delay",),
  "calibration": ("cal_percent", "cal_pitch", "cal_yaw", "cal_height"),
}
PEAKS = ("a_min", "a_max", "shake", "torque_peak")  # the extremes inside each tenth: a peak must not fall between two samples
NAN = float("nan")


SCHEMAS: dict[Path, Any] = {}


def from_cereal(messages: Path):
  """openpilot's own, if it is this one and can be imported. A process that loads the same definitions twice ends on the spot, without a word."""
  try:
    spec = importlib.util.find_spec("openpilot.cereal")
    if spec is not None and spec.origin and Path(spec.origin).resolve().parent == messages.resolve():
      from openpilot.cereal import log
      return log
  except ImportError:  # no openpilot here, or no opendbc
    pass
  return None


def load_schema(folder: Path | None = None):
  """log.capnp from --schema, from beside this file, or from the checkout this file is in."""
  import capnp

  capnp.remove_import_hook()
  here = Path(__file__).resolve().parent
  checkouts = [(up / "openpilot/cereal", up / "opendbc_repo/opendbc/car") for up in here.parents]
  places = [(folder, folder)] if folder else [(here / "schema", here / "schema"), *checkouts]
  for messages, car in places:
    if (messages / "log.capnp").is_file() and (car / "car.capnp").is_file():
      where = messages.resolve()
      if where not in SCHEMAS:
        SCHEMAS[where] = from_cereal(messages) or capnp.load(str(messages / "log.capnp"), imports=[str(messages), str(car)])
      return SCHEMAS[where]
  raise SystemExit(f"no message definitions in {places[0][0]}")


def decompress(path: Path) -> tuple[bytes, bool]:
  """The log, and whether it was whole. What a power cut left of it is still worth reading."""
  if path.suffix != ".zst":
    return path.read_bytes(), True
  import zstandard

  parts, whole = [], True
  with open(path, "rb") as f:
    reader = zstandard.ZstdDecompressor().stream_reader(f, read_across_frames=True)
    try:
      while chunk := reader.read(1 << 22):
        parts.append(chunk)
    except zstandard.ZstdError:
      whole = False
  return b"".join(parts), whole


def events(log, data: bytes):
  """Every message that can be read. Stops at the first that can't: after it, nothing lines up anymore."""
  reader = iter(log.Event.read_multiple_bytes(data))
  while True:
    try:
      event = next(reader)
    except StopIteration:
      return
    except Exception:  # capnp's own kinds
      yield None
      return
    yield event


class Extractor:
  def __init__(self):
    self.rows: dict[str, list[tuple]] = {group: [] for group in COLUMNS}
    self.counts: Counter[str] = Counter()
    self.can: Counter[tuple[int, int]] = Counter()
    self.context: list[list] = []  # slot, what, value
    self.said: dict[str, object] = {}
    self.shake: list[tuple[int, float]] = []
    self.info: dict = {}
    self.settings: dict[str, str] = {}
    self.modes: dict[str, object] = {}  # what was set when the minute began. What changes later is in the context
    self.logged: Counter[str] = Counter()
    self.dropped_context = 0
    self.frames: dict[str, list[int]] = {}  # camera: first and last frame, of the video files
    self.model_seen = 0
    self.pids: dict[str, int] = {}

  # *** what changes ***

  def say(self, mono: int, what: str, value, always: bool = False) -> None:
    """Written down when it is new. Texts are cut: they are for reading, not for keeping."""
    if isinstance(value, str) and len(value) > MAX_TEXT:
      value = value[:MAX_TEXT] + "..."
    if not always and self.said.get(what, NAN) == value:
      return
    self.said[what] = value
    if len(self.context) < MAX_CONTEXT:
      self.context.append([mono // SLOT, what, value])
    else:
      self.dropped_context += 1

  # *** messages, by name ***

  def carState(self, t, m):
    cruise = m.cruiseState
    self.rows["car"].append(
      (
        t,
        m.vEgo,
        m.aEgo,
        m.vEgoCluster,
        m.vCruiseCluster / 3.6 if 0 < m.vCruiseCluster < 250 else NAN,
        m.steeringAngleDeg,
        m.steeringRateDeg,
        m.steeringTorque,
        m.steeringTorqueEps,
        m.yawRate,
        m.gasPressed,
        m.brakePressed,
        m.steeringPressed,
        m.standstill,
        m.leftBlinker,
        m.rightBlinker,
        m.leftBlindspot,
        m.rightBlindspot,
        m.gearShifter.raw,
        m.doorOpen,
        m.seatbeltUnlatched,
        m.espActive,
        m.stockAeb,
        m.stockFcw,
        m.steerFaultTemporary or m.steerFaultPermanent,
        cruise.enabled,
        cruise.available,
        m.brakeHoldActive,
        not m.canValid or m.canTimeout,
        m.cumLagMs,
      )
    )
    for button in m.buttonEvents:
      if button.pressed:
        self.say(t, "button", str(button.type), always=True)

  def selfdriveState(self, t, m):
    level = m.alertStatus.raw
    self.rows["state"].append((t, m.enabled, m.active, m.state.raw, level, m.personality.raw))
    kind = m.alertType
    if self.said.get("alert", "") != kind:
      self.say(t, "alert", kind)
      if kind:
        self.say(t, "alert_text", " / ".join(x for x in (m.alertText1, m.alertText2) if x))

  def carControl(self, t, m):
    a = m.actuators
    self.rows["control"].append((t, m.latActive, m.longActive, a.accel, a.torque, a.longControlState.raw))

  def carOutput(self, t, m):
    self.rows["output"].append((t, m.actuatorsOutput.torque, m.actuatorsOutput.accel))

  def controlsState(self, t, m):
    side = m.lateralControlState
    kind = side.which()
    s = getattr(side, kind)
    lat = (s.actualLateralAccel, s.desiredLateralAccel) if kind == "torqueState" else (NAN, NAN)
    self.rows["steer"].append((t, m.curvature, m.desiredCurvature, s.saturated, *lat))

  def longitudinalPlan(self, t, m):
    self.rows["plan"].append((t, m.aTarget, m.shouldStop, m.longitudinalPlanSource.raw, m.hasLead, m.fcw))

  def radarState(self, t, m):
    one, two = m.leadOne, m.leadTwo
    first = (one.dRel, one.yRel, one.vRel, one.vLeadK, one.aLeadK, one.modelProb, one.radar) if one.present else (NAN,) * 7
    self.rows["radar"].append((t, one.present, *first, two.present, *((two.dRel, two.vRel) if two.present else (NAN, NAN))))

  def drivingModelData(self, t, m):
    line, action, meta = m.laneLineMeta, m.action, m.meta
    self.rows["model"].append(
      (
        t,
        action.desiredAcceleration,
        action.shouldStop,
        action.desiredCurvature,
        m.frameDropPerc,
        m.modelExecutionTime * 1000,
        meta.laneChangeState.raw,
        meta.laneChangeDirection.raw,
        line.leftY,
        line.rightY,
        line.leftProb,
        line.rightProb,
      )
    )

  def modelV2(self, t, m):
    self.model_seen += 1
    if self.model_seen % 2:  # 20 a second, and only 10 are kept
      return
    lines, probs, edges = m.laneLines, m.laneLineProbs, m.roadEdges
    if len(lines) != 4 or len(probs) != 4 or len(edges) != 2 or len(m.velocity.x) < 33:
      return
    x = lines[1].x
    ahead = next((i for i in range(len(x)) if x[i] >= 20.0), 0)  # the point 20 m ahead
    path_x = m.position.x
    on_path = next((i for i in range(len(path_x)) if path_x[i] >= 20.0), -1)
    lead = m.leadsV3[0] if len(m.leadsV3) else None
    stds, edge_stds, taken = m.laneLineStds, m.roadEdgeStds, m.meta.disengagePredictions
    likely = max((*taken.brakeDisengageProbs, *taken.steerOverrideProbs), default=NAN)
    # the plan's points are at 10 * (i / 32)^2 seconds: 14 is 1.9 s, 23 is 5.2 s
    self.rows["lines"].append(
      (
        t,
        lines[0].y[0],
        lines[3].y[0],
        probs[0],
        probs[3],
        stds[1],
        stds[2],
        edges[0].y[0],
        edges[1].y[0],
        edge_stds[0],
        edge_stds[1],
        lines[1].y[ahead],
        lines[2].y[ahead],
        m.position.y[on_path] if on_path >= 0 else NAN,
        m.velocity.x[14],
        m.velocity.x[23],
        path_x[23],
        *((lead.prob, lead.x[0], lead.v[0]) if lead is not None else (NAN,) * 3),
        m.meta.hardBrakePredicted,
        m.confidence.raw,
        likely,
      )
    )
    self.info["big_model"] = m.big

  def deviceMotion(self, t, m):
    o = m.orientationNED
    self.rows["motion"].append((t, o.x, o.y, o.z, m.angularVelocityDevice.z, m.accelerationDevice.x, m.accelerationDevice.y))

  def vehicleParameters(self, t, m):
    self.rows["vehicle"].append((t, m.steerRatio, m.stiffnessFactor, m.angleOffsetDeg, m.roll))

  def gpsLocation(self, t, m):
    fix = m.hasFix and m.horizontalAccuracy < 50
    self.rows["gps"].append(
      (
        t,
        *((m.latitude, m.longitude, m.altitude, m.bearingDeg, m.speed, m.horizontalAccuracy) if fix else (NAN,) * 6),
        m.unixTimestampMillis / 1000 if m.unixTimestampMillis > 1_500_000_000_000 else NAN,
      )
    )
    self.say(t, "gps_fix", bool(fix))

  gpsLocationExternal = gpsLocation

  def whiskersFactoryAeb(self, t, m):
    self.rows["aeb"].append(
      (
        t,
        m.state.raw,
        m.warning,
        m.braking,
        m.deceleration,
        m.brakePressure,
        m.leadSeen,
        m.leadDistance if m.leadSeen else NAN,
        m.leadSpeed if m.leadSeen else NAN,
        m.timeToCollision,
      )
    )

  def whiskersMapInfo(self, t, m):
    stop = next((s for s in m.stops if s.distance > -5), None)
    curve = next((c for c in m.curves if c.end > 0), None)
    self.rows["map"].append(
      (
        t,
        m.speedLimit or NAN,
        m.nextSpeedLimit or NAN,
        m.nextSpeedLimitDistance if m.nextSpeedLimit else NAN,
        *((stop.distance, stop.kind.raw, stop.facesUs) if stop is not None else (NAN,) * 3),
        *((curve.start, curve.radius, curve.advisorySpeed or NAN) if curve is not None else (NAN,) * 3),
        m.onRoute,
      )
    )
    self.say(t, "road", m.roadName)

  def navInstruction(self, t, m):
    self.rows["nav"].append((t, m.maneuverDistance, m.distanceRemaining))
    self.say(t, "maneuver", " ".join(x for x in (m.maneuverType, m.maneuverModifier) if x))

  def whiskersNavState(self, t, m):
    turn = next((turn for turn in m.turns if turn.tight), None)
    self.rows["navroad"].append((t, m.offRoute, *((turn.start, turn.steeringAngle) if turn is not None else (NAN, NAN))))

  def deviceState(self, t, m):
    cpu = m.cpuUsagePercent
    self.rows["device"].append(
      (
        t,
        m.maxTempC,
        m.memoryUsagePercent,
        sum(cpu) / len(cpu) if len(cpu) else NAN,
        m.freeSpacePercent,
        m.powerDrawW,
        m.fanSpeedPercentDesired,
        m.networkType.raw,
        m.networkStrength.raw,
        m.networkMetered,
        m.thermalStatus.raw,
        m.screenBrightnessPercent,
      )
    )
    self.say(t, "network", str(m.networkType))
    self.say(t, "thermal", str(m.thermalStatus))

  def peripheralState(self, t, m):
    self.rows["power"].append((t, m.voltage / 1000, m.fanSpeedRpm))

  def whiskersSpeedPlan(self, t, m):
    self.rows["slow"].append((t, m.slowedBy.raw))
    self.say(t, "slowed_by", str(m.slowedBy))

  def whiskersAttention(self, t, m):
    self.rows["attention"].append((t, m.sinceInput, m.state.raw))

  def soundPressure(self, t, m):
    self.rows["sound"].append((t, m.soundPressureWeightedDb))

  def whiskersCarState(self, t, m):
    self.rows["carextra"].append((t, m.wipers.raw, m.headlights.raw, m.outsideTemp if m.outsideTempValid else NAN, min(m.tirePressures, default=NAN)))

  def whiskersModelState(self, t, m):
    self.rows["which"].append((t, m.activeModel == "knav", m.routeConditioned))
    self.say(t, "model", m.activeModel)
    if m.knavError:
      self.say(t, "model_error", m.knavError)

  def narrowRoadCameraState(self, t, m):
    self.rows["camera"].append((t, m.integLines * max(m.gain, 0.01)))

  def lateralTorqueParameters(self, t, m):
    self.rows["torque"].append((t, m.latAccelFactorFiltered, m.frictionCoefficientFiltered))

  def lateralDelay(self, t, m):
    self.rows["delay"].append((t, m.lateralDelay))

  def extrinsicsCalibration(self, t, m):
    rpy, height = m.rpyCalib, m.height
    self.rows["calibration"].append((t, m.calPerc, *((rpy[1], rpy[2]) if len(rpy) == 3 else (NAN, NAN)), height[0] if len(height) else NAN))
    self.say(t, "calibration", str(m.calStatus))

  def accelerometer(self, t, m):
    v = m.acceleration.v
    if len(v) == 3:
      self.shake.append((t, abs(math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) - 9.81)))

  # *** things that happen ***

  def onroadEvents(self, t, m):
    self.say(t, "events", " ".join(sorted(str(e.name) for e in m)))

  def pandaStates(self, t, m):
    faults = sorted({str(f) for p in m for f in p.faults})
    self.say(t, "panda_faults", " ".join(faults))
    if len(m):
      self.say(t, "safety", str(m[0].safetyModel))
      self.say(t, "controls_allowed", bool(m[0].controlsAllowed))
      self.said["tx_blocked"] = m[0].safetyTxBlocked
      self.info.setdefault("tx_blocked", [m[0].safetyTxBlocked, 0])[1] = m[0].safetyTxBlocked

  def managerState(self, t, m):
    down = sorted(p.name for p in m.processes if p.shouldBeRunning and not p.running)
    self.say(t, "not_running", " ".join(down))
    for p in m.processes:
      if p.running and p.pid:
        if self.pids.get(p.name, p.pid) != p.pid:
          self.say(t, "restarted", p.name, always=True)
        self.pids[p.name] = p.pid

  def whiskersMark(self, t, m):
    self.say(t, "mark", " ".join(x for x in (str(m.kind), m.detail, f"{m.value:.1f}" if m.value else "") if x), always=True)

  def userBookmark(self, t, m):
    self.say(t, "bookmark", True, always=True)

  bookmarkButton = userBookmark

  def whiskersSpeech(self, t, m):
    if m.id and self.said.get("speech_id") != m.id:
      self.said["speech_id"] = m.id
      self.say(t, "speech", m.text, always=True)

  def whiskersRoadConditions(self, t, m):
    self.say(t, "road_notices", " ".join(str(n.kind) for n in m.notices))

  def whiskersLaneChange(self, t, m):
    self.say(t, "lane_change_waits_for", str(m.waitingFor))

  def logMessage(self, t, m):
    self._logged(t, m)

  def errorLogMessage(self, t, m):
    self._logged(t, m)

  def _logged(self, t, text):
    """Only warnings and worse, and of those the place in the program and the first words: the rest can hold anything."""
    try:
      entry = json.loads(text)
      if entry.get("levelnum", 0) < 30:
        return
      message = entry.get("msg", "")
      if isinstance(message, dict):
        message = message.get("event", "")
      where = f"{Path(str(entry.get('filename', ''))).name}:{entry.get('lineno', 0)}"
      words = re.sub(r"0x[0-9a-fA-F]+|[0-9a-f]{12,}|\d+", "#", str(message).splitlines()[0] if message else "")[:90]
      crash = str(entry.get("exc_info") or "").strip().splitlines()
      self.logged[f"{entry.get('level', '')} {where} {words}" + (f" [{re.sub(r'[0-9]+', '#', crash[-1])[:90]}]" if crash else "")] += 1
    except (ValueError, AttributeError, IndexError):
      self.logged["unreadable"] += 1

  def sentinel(self, t, m):
    self.say(t, "sentinel", str(m.type), always=True)

  def initData(self, t, m):
    self.info |= {"version": m.version, "commit": m.gitCommit, "branch": m.gitBranch, "dirty": bool(m.dirty), "device": str(m.deviceType)}
    for entry in m.params.entries:
      name, value = entry.key, bytes(entry.value)
      text = value.decode("ascii", errors="replace") if len(value) <= 20 else None
      if text is not None and KEEP_SETTING.fullmatch(text) and not SECRET_NAME.search(name):
        self.settings[name] = text

  def carParams(self, t, m):
    self.info |= {
      "car": m.carFingerprint,
      "op_long": bool(m.openpilotLongitudinalControl),
      "radar_unavailable": bool(m.radarUnavailable),
      "firmware": hashlib.sha256(b"".join(sorted(bytes(fw.fwVersion) for fw in m.carFw))).hexdigest()[:10] if len(m.carFw) else "",
    }

  def whiskersDriveMode(self, t, m):
    mode = m.mode.to_dict()
    try:
      features = json.loads(mode.pop("features", "") or "{}")
    except ValueError:
      features = {}
    for name, value in (mode | features).items():
      if isinstance(value, (list, dict)) or name.endswith("DEPRECATED"):
        continue
      if name not in self.modes:
        self.modes[name] = self.said[f"set.{name}"] = value
      self.say(t, f"set.{name}", value)
    state = m.state
    for name, value in (("destination", state.destinationSet), ("factory_aeb", str(state.factoryAeb)), ("clock", state.clockSet)):
      self.say(t, name, value)

  def encode(self, camera: str, m) -> None:
    span = self.frames.setdefault(camera, [m.segmentId, m.segmentId, 0])
    span[1] = max(span[1], m.segmentId)
    span[2] += 1

  # *** all of it ***

  HANDLED = frozenset(
    (
      "carState",
      "selfdriveState",
      "carControl",
      "carOutput",
      "controlsState",
      "longitudinalPlan",
      "radarState",
      "drivingModelData",
      "modelV2",
      "deviceMotion",
      "vehicleParameters",
      "gpsLocation",
      "gpsLocationExternal",
      "whiskersFactoryAeb",
      "whiskersMapInfo",
      "navInstruction",
      "whiskersNavState",
      "deviceState",
      "peripheralState",
      "whiskersSpeedPlan",
      "whiskersAttention",
      "soundPressure",
      "whiskersCarState",
      "whiskersModelState",
      "narrowRoadCameraState",
      "lateralTorqueParameters",
      "lateralDelay",
      "extrinsicsCalibration",
      "accelerometer",
      "onroadEvents",
      "pandaStates",
      "managerState",
      "whiskersMark",
      "userBookmark",
      "bookmarkButton",
      "whiskersSpeech",
      "whiskersRoadConditions",
      "whiskersLaneChange",
      "logMessage",
      "errorLogMessage",
      "sentinel",
      "initData",
      "carParams",
      "whiskersDriveMode",
    )
  )
  ENCODED = {"narrowRoadEncodeIdx": "road", "wideRoadEncodeIdx": "wide", "cabinEncodeIdx": "cabin", "qNarrowRoadEncodeIdx": "small"}
  INVALID_OK = frozenset(
    (
      "carState",
      "initData",
      "sentinel",
      "logMessage",
      "errorLogMessage",
      "managerState",
      "deviceState",
      "pandaStates",
      "onroadEvents",
      "selfdriveState",
      "carParams",
      "peripheralState",
      "accelerometer",
      "whiskersFactoryAeb",
      "whiskersDriveMode",
      "narrowRoadCameraState",
      "gpsLocation",
      "gpsLocationExternal",
      "extrinsicsCalibration",
      "lateralDelay",
      "lateralTorqueParameters",
      "carControl",
      "carOutput",
    )
  )

  def feed(self, event, can: bool = True) -> int | None:
    """One message. Gives back its time, or None for a kind that nobody knows."""
    try:
      kind = event.which()
    except Exception:  # from a version with messages that this one hasn't heard of
      self.counts["unknown kind"] += 1
      return None
    self.counts[kind] += 1
    t = event.logMonoTime
    if kind in self.HANDLED:
      if event.valid or kind in self.INVALID_OK:
        getattr(self, kind)(t, getattr(event, kind))
      else:
        self.counts[f"{kind} (not valid)"] += 1
    elif kind == "can" and can:
      self.can.update((frame.src, frame.address) for frame in event.can)
    elif camera := self.ENCODED.get(kind):
      if not self.frames.get(camera):
        self.info[f"{camera}_starts"] = t
      self.encode(camera, getattr(event, kind))
    return t

  def result(self, first: int, last: int) -> tuple[dict[str, np.ndarray], dict]:
    slots = np.arange(first // SLOT, last // SLOT + 1, dtype=np.int64)
    ends = (slots + 1) * SLOT - 1  # each tenth has what was last heard in it or before
    out: dict[str, np.ndarray] = {"slot": slots}
    for group, names in COLUMNS.items():
      rows = self.rows[group]
      if not rows:
        continue
      times = np.array([r[0] for r in rows], dtype=np.int64)
      order = np.argsort(times, kind="stable")  # processes write at the same time, so the log is only nearly in order
      values = np.array([r[1:] for r in rows], dtype=np.float64)[order]
      times = times[order]
      at = np.searchsorted(times, ends, side="right") - 1
      known = at >= 0
      known &= ends - times[np.maximum(at, 0)] <= FRESH[group] * 1e9 + SLOT
      picked = np.where(known[:, None], values[np.maximum(at, 0)], np.nan)
      for i, name in enumerate(names):
        # positions and times need all their digits
        out[name] = picked[:, i].astype(np.float64 if name in ("gps_lat", "gps_lon", "gps_time") else np.float32)
      if group == "car":
        for name, column, extreme in (("a_min", 2, np.fmin), ("a_max", 2, np.fmax), ("torque_peak", 7, np.fmax)):
          source = np.abs(values[:, column - 1]) if name == "torque_peak" else values[:, column - 1]
          out[name] = per_slot(times, source, slots, extreme)
    if self.shake:
      out["shake"] = per_slot(np.array([t for t, _ in self.shake], dtype=np.int64), np.array([v for _, v in self.shake]), slots, np.fmax)
    about = {
      "info": self.info,
      "settings": self.settings,
      "modes": self.modes,
      "context": self.context,
      "context_dropped": self.dropped_context,
      "messages": dict(self.counts),
      "logged": dict(self.logged.most_common(60)),
      "video_frames": self.frames,
      "can": {f"{bus}:{address:x}": count for (bus, address), count in sorted(self.can.items())},
    }
    return out, about


def per_slot(times: np.ndarray, values: np.ndarray, slots: np.ndarray, extreme) -> np.ndarray:
  found = np.full(len(slots), np.nan)
  at = times // SLOT - slots[0]
  inside = (at >= 0) & (at < len(slots))
  extreme.at(found, at[inside], values[inside])
  return found.astype(np.float32)


def extract(log, path: Path, can: bool = True) -> tuple[dict[str, np.ndarray], dict]:
  """The signals of one log file. Raises ValueError if there is nothing in it that tells the time of driving."""
  data, whole = decompress(path)
  extractor, first, last = Extractor(), None, None
  for event in events(log, data):
    if event is None:
      whole = False
      break
    t = extractor.feed(event, can)
    # initData and carParams are repeated at the start of every minute with the times they were first sent at
    if t is not None and event.which() in ("carState", "deviceState", "selfdriveState", "pandaStates"):
      first, last = (t if first is None else min(first, t)), (t if last is None else max(last, t))
  if first is None:
    raise ValueError("no messages")
  signals, about = extractor.result(first, last)
  about |= {
    "log": "full" if path.name.startswith("rlog") or ".rlog" in path.name else "short",
    "whole": whole,
    "bytes": path.stat().st_size,
    "first": first,
    "last": last,
  }
  return signals, about


# *** files ***


def find_logs(root: Path) -> dict[tuple[str, int], Path]:
  """The best log of each minute, in any of the layouts: the 3X's and pull_drives.py's, WhiskersCloud's, and the dashcam sync's."""
  found: dict[tuple[str, int], tuple[int, Path]] = {}

  def offer(drive: str, minute: int, path: Path, rank: int) -> None:
    try:
      if path.stat().st_size and ((drive, minute) not in found or rank < found[drive, minute][0]):
        found[drive, minute] = rank, path
    except OSError:
      pass

  for folder in sorted(root.iterdir()) if root.is_dir() else []:
    if not folder.is_dir():
      continue
    if m := MINUTE_FOLDER.fullmatch(folder.name):
      if (folder / "rlog.lock").exists():  # still being written
        continue
      for rank, name in enumerate(LOGS):
        offer(m[1], int(m[2]), folder / name, rank)
    elif (folder / "files").is_dir():
      for minute in (folder / "files").iterdir():
        if minute.name.isdigit():
          for rank, name in enumerate(LOGS):
            offer(folder.name, int(minute.name), minute / name, rank)
    elif m := DASHCAM.fullmatch(folder.name):
      for path in folder.iterdir():
        number, _, name = path.name.partition(".")
        if number.isdigit() and name in LOGS:
          offer(m[1], int(number), path, LOGS.index(name))
  return {key: path for key, (_, path) in sorted(found.items())}


def is_done(path: Path, target: Path) -> bool:
  """Whether the signals that are there were made by this version from a log at least as good."""
  try:
    about = json.loads(target.with_suffix(".json").read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return False
  if not target.is_file():
    return False
  kind = "full" if path.name.startswith("rlog") or ".rlog" in path.name else "short"
  if about.get("log") == "full" and kind == "short":
    return True  # the full log is gone, and what was made from it is better than what is left
  return about.get("version") == VERSION and about.get("log") == kind and about.get("bytes") == path.stat().st_size


def save(target: Path, signals: dict[str, np.ndarray], about: dict) -> None:
  target.parent.mkdir(parents=True, exist_ok=True)
  partial = target.with_name(f"{target.name}.{os.getpid()}.partial")  # two rounds of the pipeline at once must not take each other's file away
  with open(partial, "wb") as f:
    np.savez_compressed(f, **signals)
  written = target.with_suffix(f".json.{os.getpid()}.partial")
  written.write_text(json.dumps(about, separators=(",", ":"), default=str), encoding="utf-8")
  os.replace(partial, target)
  os.replace(written, target.with_suffix(".json"))


_log = None


def work(path: str, target: str, schema: str | None, name: tuple[str, int], can: bool) -> tuple[str, float]:
  """One minute, in a process of its own kind. Gives back what went wrong, if anything did."""
  global _log
  start = time.perf_counter()
  try:
    if _log is None:
      _log = load_schema(Path(schema) if schema else None)
    signals, about = extract(_log, Path(path), can)
    save(Path(target), signals, {"version": VERSION, "drive": name[0], "minute": name[1]} | about)
  except Exception as e:  # one spoiled minute must not end the others
    return f"{type(e).__name__}: {e}", time.perf_counter() - start
  return "", time.perf_counter() - start


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("drives", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--schema", help="folder with log.capnp, custom.capnp, deprecated.capnp and car.capnp")
  p.add_argument("--drive", action="append", help="only this one. Can be given more than once")
  p.add_argument("--jobs", type=int, default=1)
  p.add_argument("--limit", type=int, default=0, help="at most this many minutes, the newest drives first")
  p.add_argument("--no-can", action="store_true", help="don't count the car's messages: a third faster")
  p.add_argument("--stop-if", help="a command. When it succeeds, no more minutes are started, for example because the car was switched on")
  args = p.parse_args()

  logs = find_logs(args.drives)
  wanted = [
    (name, path, args.out / name[0] / f"{name[1]}.npz")
    for name, path in sorted(logs.items(), key=lambda kv: (kv[0][0], -kv[0][1]), reverse=True)
    if not args.drive or name[0] in args.drive
  ]
  waiting = [job for job in wanted if not is_done(job[1], job[2])]
  chosen = waiting[: args.limit] if args.limit else waiting
  failed, done, busy = {}, 0, 0.0
  stopped = False
  if chosen:
    with ProcessPoolExecutor(max(args.jobs, 1)) as pool:
      queue, running = list(reversed(chosen)), {}
      while queue or running:
        while queue and len(running) < max(args.jobs, 1) and not stopped:
          if args.stop_if and os.system(args.stop_if) == 0:
            stopped = True
            break
          name, path, target = queue.pop()
          running[pool.submit(work, str(path), str(target), args.schema, name, not args.no_can)] = name
        if not running:
          break
        future = next(as_completed(running))
        name = running.pop(future)
        problem, seconds = future.result()
        busy += seconds
        if problem:
          failed[f"{name[0]}--{name[1]}"] = problem
        else:
          done += 1
  print(
    json.dumps(
      {
        "minutes": len(wanted),
        "already": len(wanted) - len(waiting),
        "made": done,
        "left": len(waiting) - done - len(failed),
        "stopped": stopped,
        "seconds_each": round(busy / max(done + len(failed), 1), 2),
        "failed": failed,
      }
    )
  )
  return 0


if __name__ == "__main__":
  sys.exit(main())
