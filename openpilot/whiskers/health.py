"""The page that says whether all is well (WhiskersPilot, idea 43). navweb.py serves these paths.

About a dozen lines, each green, amber or red with a plain sentence, and a button that makes a package for the agent: versions, settings, the last
logs' problems and drive records. What goes into the package is listed by name below, and every text in it is scrubbed: tokens, keys, places, Wi-Fi
names, addresses and the car's VIN stay on the device. With WhiskersHealthPage off, neither is answered.
"""
from __future__ import annotations

import base64
import datetime
import io
import json
import os
import re
import threading
import time
import zipfile
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import cloud_settings, drive_records, features
from openpilot.whiskers.policy import FORK_NAME, FORK_VERSION

PAGE = Path(__file__).with_name("health.html")
GREEN, AMBER, RED = "green", "amber", "red"
WIFI_FILES = Path("/data/etc/NetworkManager/system-connections")
MODEM_STATE = Path("/dev/shm/modem")
LOG_BYTES = 400_000  # of the newest logs
PROBLEMS_KEPT, RECORDS_KEPT = 200, 5
SERVICES = ['deviceState', 'managerState', 'gpsLocation', 'gpsLocationExternal']

# *** what may not leave the device ***

SECRET_PARAMS = (*cloud_settings.SECRETS, *cloud_settings.PRIVATE, "AssistNowToken", "GithubSshKeys", "GithubUsername", "HardwareSerial", "DongleId",
                 "NavDestination", "NavLastPosition", "NavStatus", "NavUnfinishedTrip", "WhiskersCalendarNext", "WhiskersCloudProxy")
# settings that say something about where the operator is
LEFT_OUT_SETTINGS = ("NavTilesPath", "WhiskersTimeZone", cloud_settings.CALIBRATION)
# what these log may name a street or a place, so only where it happened and what kind of error it was are taken
PLACE_DAEMONS = {"navd", "mapsd", "mapinfod", "roadd", "roadinfod", "navweb", "ui", "voiced", "listend"}
RECORD_FIELDS = ("drive", "started", "seconds", "modeChanges", "mode", "state", "history", "marks", "missing", "radarPoints")
LEFT_OUT = ["keys and tokens", "places, favorites and routes", "Wi-Fi and cellular names and numbers", "the car's VIN", "the device's serial number",
            "network addresses and links", "videos, sound and drive logs"]

PATTERNS = (
  re.compile(r"https?://[^\s\"'<>]+"),
  re.compile(r"\b(?:pk|sk|tk)\.[A-Za-z0-9_.-]{8,}"),
  re.compile(r"\btskey-[A-Za-z0-9-]+"),
  re.compile(r"(?i)\b(?:token|key|password|passwd|secret|authorization|bearer|psk|ssid)\b[\"']?\s*[:= ]\s*[\"']?[^\s\"',}\]]+"),
  re.compile(r"(?<![A-Za-z0-9_-])(?![0-9a-f]{40}(?![A-Za-z0-9_-]))(?=[A-Za-z_-]*\d)(?=[\d_-]*[A-Za-z])[A-Za-z0-9_-]{24,}"),  # keys, not commits
  re.compile(r"\b(?=[A-HJ-NPR-Z]*\d)(?=\d*[A-HJ-NPR-Z])[A-HJ-NPR-Z0-9]{17}\b"),  # a VIN
  re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+"),
  re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
  re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b"),
  re.compile(r"-?\b\d{1,3}\.\d{4,}"),  # a coordinate
)


def _strings(value) -> list[str]:
  if isinstance(value, dict):
    return [s for v in value.values() for s in _strings(v)]
  if isinstance(value, list):
    return [s for v in value for s in _strings(v)]
  return [value] if isinstance(value, str) else []


def known_secrets(params: Params) -> list[str]:
  """The actual values on this device, so that one that no pattern knows is found too. Longest first."""
  found: set[str] = set()
  for key in SECRET_PARAMS:
    try:
      found.update(_strings(params.get(key)))
    except Exception:
      pass
  for key in ("CarParamsPersistent", "CarParamsCache", "CarParams"):
    try:
      if raw := params.get(key):
        from openpilot.cereal import messaging
        from opendbc.car.structs import car
        found.add(messaging.log_from_bytes(raw, car.CarParams).carVin)
    except Exception:
      pass
  try:
    for file in WIFI_FILES.iterdir():
      found.add(file.name.removesuffix(".nmconnection"))
      found.update(re.findall(r"(?m)^(?:ssid|psk|password)=(.+)$", file.read_text(errors="replace")))
  except OSError:
    pass
  try:
    modem = json.loads(MODEM_STATE.read_bytes())
    found.update(str(modem.get(key, "")) for key in ("imei", "iccid", "ip_address", "operator"))
  except (OSError, ValueError):
    pass
  return sorted((s for s in found if len(s.strip()) >= 4), key=len, reverse=True)


class Scrubber:
  def __init__(self, params: Params):
    self.known = known_secrets(params)

  def text(self, value: str) -> str:
    for secret in self.known:
      value = value.replace(secret, "<left out>")
    for pattern in PATTERNS:
      value = pattern.sub("<left out>", value)
    return value

  def any(self, value):
    if isinstance(value, dict):
      return {self.text(str(k)): self.any(v) for k, v in value.items()}
    if isinstance(value, list):
      return [self.any(v) for v in value]
    return self.text(value) if isinstance(value, str) else value


# *** logs ***

def log_lines(folder: Path | None = None, limit: int = LOG_BYTES) -> list[dict]:
  """The newest of openpilot's log, oldest first. Half-written and spoiled lines, as after a power cut, are skipped."""
  folder = folder or Path(Paths.swaglog_root())
  try:
    files = sorted((f for f in folder.glob("swaglog*") if f.is_file()), key=lambda f: (f.stat().st_mtime, f.name), reverse=True)
  except OSError:
    return []
  chunks, left = [], limit
  for file in files:
    if left <= 0:
      break
    try:
      with open(file, "rb") as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - left))
        data = f.read(left)
    except OSError:
      continue
    chunks.append(data)
    left -= len(data)
  found = []
  for line in b"\n".join(reversed(chunks)).split(b"\n"):
    try:
      record = json.loads(line)
    except ValueError:
      continue
    if isinstance(record, dict):
      found.append(record)
  return found


def level(record: dict) -> int:
  value = record.get("levelnum")
  return value if isinstance(value, int) else 0


def problem(record: dict, scrub: Scrubber) -> str:
  ctx = record.get("ctx")
  daemon = str(ctx.get("daemon", "manager") if isinstance(ctx, dict) else "?")
  created = record.get("created")
  when = f"{datetime.datetime.fromtimestamp(created, datetime.UTC):%Y-%m-%d %H:%M:%S}" if isinstance(created, int | float) else "?"
  head = f"{when} {record.get('level', '?')} {daemon} {record.get('filename', '?')}:{record.get('lineno', '?')}"
  trace = str(record.get("exc_info") or "").strip().splitlines()
  if daemon in PLACE_DAEMONS:
    return head + (f" {scrub.text(trace[-1].split(':')[0])}" if trace else "")
  message = scrub.text(str(record.get("msg", ""))[:400])
  return "\n".join([f"{head} {message}", *(scrub.text(line)[:300] for line in trace[-6:])])


# *** the lines ***

def ago(seconds: float) -> str:
  if seconds < 90:
    return "just now"
  for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
    if seconds >= size:
      count = round(seconds / size)
      return f"{count} {word}{'' if count == 1 else 's'} ago"
  return "just now"


def version(params: Params) -> tuple[str, str]:
  commit, branch = (params.get("GitCommit") or "")[:7], params.get("GitBranch") or "unknown branch"
  text = f"{FORK_NAME} {FORK_VERSION}, {commit or 'unknown commit'} on {branch}. "
  checked = params.get("LastUpdateTime")
  if params.get_bool("DisableUpdates"):
    return AMBER, text + "Updates are turned off."
  if checked is None:
    return AMBER, text + "It hasn't checked for an update yet."
  age = (datetime.datetime.now(datetime.UTC).replace(tzinfo=None) - checked).total_seconds()
  return AMBER if age > 14 * 86400 else GREEN, text + f"Last update check {ago(age)}."


def space(params: Params) -> tuple[str, str]:
  stat = os.statvfs(Paths.log_root())
  free, total = stat.f_bavail * stat.f_frsize / 1e9, stat.f_blocks * stat.f_frsize / 1e9
  state = RED if free < 3 else AMBER if free < 10 else GREEN
  return state, f"{free:.0f} of {total:.0f} GB free." + (" Old drives are being deleted to make room." if state != GREEN else "")


def pc_copy() -> float | None:
  """When dashcam_sync.py last got to the end."""
  try:
    return float((drive_records.folder() / "last_pc_copy").read_text())
  except (OSError, ValueError):
    return None


def archive() -> dict:
  """What cloud.py heard about the archive on the operator's computer: text, problem, at. Empty if there is none."""
  try:
    said = json.loads((drive_records.folder() / "archive.json").read_text())
    return {"text": str(said["text"])[:400], "problem": bool(said["problem"]), "at": float(said["at"])}
  except (OSError, ValueError, KeyError, TypeError):
    return {}


def copies(params: Params) -> tuple[str, str]:
  now = time.time()  # noqa: TID251
  pc = pc_copy()
  parts = [f"Copied to your computer {ago(now - pc)}." if pc else "Never copied to your computer."]
  recent = pc is not None and now - pc < 7 * 86400
  if features.on(params, "WhiskersCloud"):
    status = params.get("WhiskersCloudStatus")
    last = status.get("lastUpload") if isinstance(status, dict) else None
    parts.append(f"Cloud: last upload {ago(now - last)}." if isinstance(last, int | float) else "Cloud: nothing uploaded since the device started.")
    recent |= isinstance(last, int | float) and now - last < 7 * 86400
  else:
    parts.append("Cloud copies are off.")
  if kept := archive():
    parts.append(f"The archive on your computer, {ago(now - kept['at'])}: {kept['text']}")
  return GREEN if recent and not kept.get("problem") else AMBER, " ".join(parts)


def temperature(sm) -> tuple[str, str]:
  if not sm.seen['deviceState']:
    return AMBER, "Not known right now."
  device = sm['deviceState']
  status = str(device.thermalStatus)
  state = {"ok": GREEN, "overheated": AMBER}.get(status, RED)
  note = {GREEN: "Fine.", AMBER: "Warm: it can't be switched on until it has cooled down.", RED: "Too hot: it stops until it has cooled down."}[state]
  return state, f"{device.maxTempC:.0f} °C ({device.maxTempC * 9 / 5 + 32:.0f} °F). {note}"


def memory(sm) -> tuple[str, str]:
  if not sm.seen['deviceState']:
    return AMBER, "Not known right now."
  used = sm['deviceState'].memoryUsagePercent
  return (RED if used >= 90 else AMBER if used >= 80 else GREEN), f"{used}% of the memory is in use."


def processor(sm) -> tuple[str, str]:
  if not sm.seen['deviceState'] or not len(sm['deviceState'].cpuUsagePercent):
    return AMBER, "Not known right now."
  cores = list(sm['deviceState'].cpuUsagePercent)
  used = sum(cores) / len(cores)
  return (AMBER if used >= 80 else GREEN), f"The processor is {used:.0f}% busy."


def errors(params: Params) -> tuple[str, str]:
  since = time.time() - 86400  # noqa: TID251
  found = [r for r in log_lines() if level(r) >= 40 and isinstance(r.get("created"), int | float) and r["created"] > since]
  if not found:
    return GREEN, "No errors in the log of the last day."
  where = found[-1]
  ctx = where.get("ctx")
  daemon = ctx.get("daemon", "manager") if isinstance(ctx, dict) else "?"
  return (RED if len(found) > 50 else AMBER), f"{len(found)} errors in the last day, the newest one from {daemon} ({where.get('filename', '?')})."


def gps(params: Params, sm) -> tuple[str, str]:
  for name in ('gpsLocationExternal', 'gpsLocation'):
    if sm.seen[name] and sm.alive[name] and sm[name].hasFix:
      return GREEN, "GPS has a position."
  aid = params.get("WhiskersGpsAid")
  aid = aid if isinstance(aid, dict) else {}
  seconds, at = aid.get("firstFixSeconds"), aid.get("fixAt")
  if not isinstance(seconds, int) or not isinstance(at, int | float):
    return AMBER, "No position yet. GPS runs while the car is on and needs to see the sky."
  helped = ", with downloaded orbit data" if aid.get("aided") else ""
  return GREEN if seconds < 60 else AMBER, f"Last drive's first position came after {seconds} seconds{helped}, {ago(time.time() - at)}."  # noqa: TID251


def radar(params: Params) -> tuple[str, str]:
  for drive in reversed(drive_records.recorded()):
    points = drive_records.read(drive).get("radarPoints")
    if isinstance(points, int):
      if points:
        return GREEN, f"The radar reported up to {points} objects at once in the last drive."
      return AMBER, "The radar reported no objects in the last drive."
  return AMBER, "No drive has been recorded with a radar count yet."


# Maps are made on the computer and copied over by hand (tools/whiskers/maps.py, map_details.py): nothing renews them. After half a year a
# building season's changes can be missing, after a year a whole one is. The date is the one written in the file, never the file's: that is when
# it was copied.
MAP_AMBER_DAYS, MAP_RED_DAYS = 180, 365


def dated(what: str, written: object) -> tuple[str, str]:
  """A line about map data from the date that its file gives, as 2026-12-23 or a time that starts so."""
  try:
    day = datetime.date.fromisoformat(str(written)[:10])
  except ValueError:
    return AMBER, f"{what}: the file doesn't say how old it is."
  days = max((datetime.datetime.now(datetime.UTC).date() - day).days, 0)
  age = "today" if days == 0 else "1 day ago" if days == 1 else f"{days} days ago"
  text = f"{what} {day:%B} {day.day}, {day.year}, {age}."
  if days <= MAP_AMBER_DAYS:
    return GREEN, text
  return RED if days > MAP_RED_DAYS else AMBER, f"{text} Make a new one on your computer."


def map_file(params: Params) -> tuple[str, str]:
  from openpilot.selfdrive.navigation.pmtiles import LocalTiles, PMTiles
  from openpilot.selfdrive.navigation.tile_sources import local_archive
  path = local_archive(params)
  if path is None:
    return AMBER, "There is no offline map on the device."
  archive = PMTiles(LocalTiles(path))
  try:
    about = archive.metadata()
  finally:
    archive.close()
  if day := about.get("planetiler:osm:osmosisreplicationtime"):  # how new OpenStreetMap was that it was made of
    return dated("The offline map's data is from", day)
  return dated("The offline map was made", about.get("planetiler:buildtime"))


def map_details(params: Params) -> tuple[str, str]:
  """Speed limits and stop signs. With several files which one is used depends on the place, so the oldest counts."""
  from openpilot.selfdrive.navigation import map_details as md
  from openpilot.selfdrive.navigation.tile_sources import media_dir
  if not features.on(params, "WhiskersMapInfo"):
    return GREEN, "Road details from the map are turned off."
  found = []
  for path in md.files_in(media_dir()):
    details = md.MapDetails(path)
    try:
      found.append(str(dict(details.db.execute("SELECT key, value FROM meta")).get("made", "")))
    finally:
      details.close()
  if not found:
    return AMBER, "There are no speed limits or stop signs from a map on the device."
  return dated("The map's speed limits and stop signs were made", min(found))


def model(params: Params) -> tuple[str, str]:
  status = params.get("WhiskersModelStatus")
  if not isinstance(status, dict):
    return GREEN, "The driving model is loaded at the start of a drive."
  if status.get("knav_error"):
    return AMBER, "The route model couldn't be used, so the standard model drives."
  return GREEN, f"The {status.get('initial_model', 'standard')} driving model is loaded."


def processes(sm) -> tuple[str, str]:
  if not sm.seen['managerState']:
    return AMBER, "WhiskersPilot's processes didn't report."
  missing = sorted(p.name for p in sm['managerState'].processes if p.shouldBeRunning and not p.running)
  if missing:
    return RED, f"Not running: {', '.join(missing)}."
  return GREEN, "Everything that should be running is."


_lock = threading.Lock()
_sm = None


def live(wait: float = 1.5):
  """One subscriber for the life of the web server: each one takes a place in the message queues."""
  global _sm
  import openpilot.cereal.messaging as messaging
  with _lock:
    if _sm is None:
      _sm = messaging.SubMaster(SERVICES)
    deadline = time.monotonic() + wait
    fresh: set[str] = set()
    while not {'deviceState', 'managerState'} <= fresh and time.monotonic() < deadline:
      _sm.update(100)
      fresh |= {s for s in SERVICES if _sm.updated[s]}
    return _sm


def lines(params: Params, sm) -> list[dict]:
  checks: tuple[tuple[str, Callable], ...] = (
    ("Version", lambda: version(params)), ("Storage", lambda: space(params)), ("Copies", lambda: copies(params)),
    ("Temperature", lambda: temperature(sm)), ("Memory", lambda: memory(sm)), ("Processor", lambda: processor(sm)),
    ("Errors", lambda: errors(params)), ("GPS", lambda: gps(params, sm)), ("Radar", lambda: radar(params)), ("Map", lambda: map_file(params)),
    ("Limits and signs", lambda: map_details(params)), ("Driving model", lambda: model(params)), ("Processes", lambda: processes(sm)),
  )
  found = []
  for name, check in checks:
    try:
      state, text = check()
    except Exception:
      cloudlog.exception(f"health: {name}")
      state, text = AMBER, "Couldn't check this."
    found.append({"name": name, "state": state, "text": text})
  return found


# *** the package ***

def package(params: Params, health: list[dict]) -> tuple[bytes, list[dict]]:
  """The zip and what is in it. Only what is named here goes in."""
  scrub = Scrubber(params)
  saved = cloud_settings.backup(params)["settings"]  # without the private part and the secrets
  settings = {key: value for key, value in saved.items() if key not in LEFT_OUT_SETTINGS}
  versions = {"fork": FORK_VERSION, "openpilot": params.get("Version"), "commit": params.get("GitCommit"), "branch": params.get("GitBranch")}
  problems = [problem(r, scrub) for r in log_lines() if level(r) >= 30][-PROBLEMS_KEPT:]
  records = []
  for drive in drive_records.recorded()[-RECORDS_KEPT:]:
    record = drive_records.read(drive)
    records.append(scrub.any({key: record[key] for key in RECORD_FIELDS if key in record}))

  files = (
    ("versions.json", "which software is installed", json.dumps(scrub.any(versions), indent=1)),
    ("health.json", "the lines of this page", json.dumps(scrub.any(health), indent=1)),
    ("settings.json", "your settings, without keys, places or calibration", json.dumps(scrub.any(settings), indent=1, sort_keys=True)),
    ("problems.txt", "the last warnings and errors of the log", "\n".join(problems) + "\n"),
    ("records.json", "how the last drives were driven", json.dumps(records, indent=1)),
  )
  data = io.BytesIO()
  with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
    for name, _, content in files:
      z.writestr(name, content)
  return data.getvalue(), [{"name": name, "what": what, "bytes": len(content.encode())} for name, what, content in files]


# *** the phone page's API ***

def _off(handler) -> bool:
  if features.on(handler.server.params, "WhiskersHealthPage"):
    return False
  handler._error(HTTPStatus.NOT_FOUND, "The health page is turned off in Settings, Whiskers, Setup.")
  return True


def _page(handler, query) -> None:
  handler._send(HTTPStatus.OK, PAGE.read_bytes(), 'text/html; charset=utf-8')


def _health(handler, query) -> None:
  if not _off(handler):
    handler._json({"lines": lines(handler.server.params, live())})


def _package(handler, body) -> None:
  if _off(handler):
    return
  data, files = package(handler.server.params, lines(handler.server.params, live()))
  handler._json({"files": files, "leftOut": LEFT_OUT, "zip": base64.b64encode(data).decode()})


GET: dict[str, Callable] = {"/health": _page, "/api/health": _health}   # path: function(handler, query as a dict of lists)
POST: dict[str, Callable] = {"/api/health/package": _package}  # path: function(handler, body as a dict)
