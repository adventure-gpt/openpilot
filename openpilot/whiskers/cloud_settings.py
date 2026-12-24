"""The settings, favorites and calibration worth keeping somewhere else, without keys and tokens (WhiskersPilot, idea 30).

backup() lists what goes into it by name, so that a setting added later, which may be a secret, stays out until it is added here. On the device,
`python -m openpilot.whiskers.cloud_settings restore` reads such a backup from its input; tools/whiskers/cloud_deploy.py runs that over SSH.
Calibration describes how the camera is mounted: an old one is only put back if asked for, with --calibration.
"""
from __future__ import annotations

import base64
import json
import sys

from openpilot.common.params import Params, UnknownKeyName
from openpilot.whiskers import features

CALIBRATION = "CalibrationParams"
# left out on purpose: tokens, keys, private addresses, SSH access, and everything about comma's servers and driver monitoring, whose risks have to
# be accepted on the device itself
SETTINGS = (
  "AlphaLongitudinalEnabled", "DisengageOnAccelerator", "ExperimentalMode", "GsmMetered", "GsmRoaming", "IsLdwEnabled", "IsMetric", "LanguageSetting",
  "LongitudinalPersonality", "OpenpilotEnabledToggle", "RecordAudio", "RecordFront",
  "NavigationEnabled", "NavFavorites", "NavGeocoder", "NavRoutingProvider", "NavTilesPath", "NavTilesSource", "NavValhallaUrl", "NavWebEnabled",
  "WhiskersAutoLaneChange", "WhiskersDrivingModel", "WhiskersRadarOnCameraSide", "WhiskersRouteLaneChange", "WhiskersTightTurnAngle",
  "WhiskersTimeZone", "WhiskersTurnSignals", "WhiskersStrongBraking",
)


def names() -> list[str]:
  return sorted({*SETTINGS, *(feature.param for feature in features.FEATURES)})


def backup(params: Params) -> dict:
  """Only what was set: what isn't in it has its default."""
  settings: dict = {}
  for name in (*names(), CALIBRATION):
    try:
      value = params.get(name)
    except UnknownKeyName:
      continue
    if value is None:
      continue
    settings[name] = {"base64": base64.b64encode(value).decode()} if isinstance(value, bytes) else value
  return {"format": 1, "settings": settings}


def restore(params: Params, data: dict, calibration: bool = False) -> tuple[list[str], list[str]]:
  """Puts back what differs. Returns what was changed, and what couldn't be. Nothing outside the lists above is written, whatever the backup says."""
  changed, failed = [], []
  allowed = {*names(), *([CALIBRATION] if calibration else [])}
  for name, value in data["settings"].items():
    if name not in allowed:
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


def main() -> int:
  if sys.argv[1:2] != ["restore"]:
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
