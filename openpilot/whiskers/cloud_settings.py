"""The settings, favorites and calibration worth keeping somewhere else (WhiskersPilot, idea 30). The one place that reads and filters them: the
cloud uploader, the device's own backup file (upkeep.py), the operator's computer and the health page's package all use it.

backup() lists what goes into it by name, so that a setting added later, which may be a secret, stays out until it is added here. There are three
parts:

* settings: may go anywhere of the operator's own, the cloud included
* private:  places and private addresses. Only for the operator's computer, never for the cloud or a package for somebody else
* secrets:  keys and tokens. Only on an explicit request, into a file on the operator's computer

On the device, `python -m openpilot.whiskers.cloud_settings export` writes a backup with the private part to its output, and `restore` reads one from
its input; the operator's computer runs both over SSH. Calibration describes how the camera is mounted: an old one is only put back if asked for,
with --calibration.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

from openpilot.common.hardware import PC
from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params, UnknownKeyName
from openpilot.common.utils import atomic_write
from openpilot.whiskers import features

CALIBRATION = "CalibrationParams"
# left out on purpose: tokens, keys, SSH access, and everything about comma's servers and driver monitoring, whose risks have to be accepted on the
# device itself
SETTINGS = (
  "AlphaLongitudinalEnabled", "DisengageOnAccelerator", "ExperimentalMode", "GsmMetered", "GsmRoaming", "IsLdwEnabled", "IsMetric", "LanguageSetting",
  "LongitudinalPersonality", "OpenpilotEnabledToggle", "RecordAudio", "RecordFront",
  "NavigationEnabled", "NavGeocoder", "NavRoutingProvider", "NavTilesPath", "NavTilesSource", "NavWebEnabled",
  "WhiskersAutoLaneChange", "WhiskersDrivingModel", "WhiskersRadarOnCameraSide", "WhiskersRouteLaneChange", "WhiskersTightTurnAngle",
  "WhiskersTimeZone", "WhiskersTurnSignals", "WhiskersStrongBraking",
)
PRIVATE = ("NavFavorites", "NavRecents", "NavValhallaUrl")
STAYS_ON = "WhiskersIgnoreRadarPoints"  # about what the car's radar was told, not a preference: a copy from before that must not turn it off
SECRETS = ("MapboxToken", "NavTilesUrl", "NavWebToken", "WhiskersCalendarUrl", "WhiskersCloudToken", "WhiskersCloudUrl", "WhiskersShareToken")


def names() -> list[str]:
  return sorted({*SETTINGS, *(feature.param for feature in features.FEATURES)})


def _read(params: Params, keys) -> dict:
  """Only what was set: what isn't in it has its default. A value that can't be read counts as not set."""
  found: dict = {}
  for name in keys:
    try:
      value = params.get(name)
    except UnknownKeyName:
      continue
    if value is None:
      continue
    found[name] = {"base64": base64.b64encode(value).decode()} if isinstance(value, bytes) else value
  return found


def install_of(params: Params) -> str | None:
  """When this installation began, which a reset changes. It tells the computer which backups are from before."""
  date = params.get("InstallDate")
  return date.isoformat() if date is not None else None


def backup(params: Params, private: bool = False, secrets: bool = False) -> dict:
  keys = [*names(), CALIBRATION]
  if params.get_bool("WhiskersCommaServers"):
    keys.remove("WhiskersCloud")  # off because comma gets the drives, and that isn't in a backup
  data: dict = {"format": 1, "settings": _read(params, keys)}
  if private:
    data["private"] = _read(params, PRIVATE)
    data["install"] = install_of(params)
  if secrets:
    data["secrets"] = _read(params, SECRETS)
  return data


def restore(params: Params, data: dict, calibration: bool = False) -> tuple[list[str], list[str]]:
  """Puts back what differs. Returns what was changed, and what couldn't be. Nothing outside the lists above is written, whatever the backup says."""
  changed, failed = [], []
  allowed = {"settings": {*names(), *([CALIBRATION] if calibration else [])}, "private": set(PRIVATE), "secrets": set(SECRETS)}
  for part, keys in allowed.items():
    values = data.get(part)
    for name, value in (values.items() if isinstance(values, dict) else ()):
      if name not in keys or (name == STAYS_ON and params.get_bool(name)):
        continue
      try:
        if name == CALIBRATION:
          value = base64.b64decode(value["base64"], validate=True)
        if params.get(name) != value:
          params.put(name, value, block=True)
          changed.append(name)
      except (UnknownKeyName, TypeError, ValueError, KeyError):
        failed.append(name)
  return sorted(changed), sorted(failed)


# *** the device's own backup file ***

def data_folder() -> Path:
  """Where the device keeps what has to outlive its settings. With a prefix, as in every test, a folder of its own: run on a real 3X, the tests once
  wrote over its settings backup and its GPS data."""
  return Path(Paths.comma_home() if PC or os.environ.get("OPENPILOT_PREFIX") else "/data")


def backup_file() -> Path:
  """Outside the folder of the settings, so that what clears or spoils that one leaves this one."""
  return data_folder() / "whiskers_settings_backup.json"


def write_durably(path: Path, data: bytes) -> None:
  """In one step, and on the storage before the old one is gone: after a power cut there is the old file or the new one."""
  path.parent.mkdir(parents=True, exist_ok=True)
  with atomic_write(str(path), "wb", overwrite=True) as f:
    f.write(data)
    f.flush()
    os.fsync(f.fileno())
  if os.name == "posix":
    folder = os.open(path.parent, os.O_RDONLY)
    try:
      os.fsync(folder)
    finally:
      os.close(folder)


def encode(data: dict) -> bytes:
  return json.dumps(data, sort_keys=True, indent=1).encode()


def main() -> int:
  command = sys.argv[1] if len(sys.argv) > 1 else ""
  if command == "export":
    sys.stdout.write(encode(backup(Params(), private=True, secrets="--with-secrets" in sys.argv)).decode())
    return 0
  if command != "restore":
    print(__doc__)
    return 2
  params = Params()
  if not params.get_bool("IsOffroad"):
    print("not while the car is on")
    return 1
  changed, failed = restore(params, json.load(sys.stdin), "--calibration" in sys.argv)
  print(json.dumps({"changed": changed, "failed": failed}))
  return 0


if __name__ == "__main__":
  sys.exit(main())
