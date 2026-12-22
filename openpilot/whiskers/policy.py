"""WhiskersPilot fork policy.

This module is the one place where WhiskersPilot's behavior intentionally departs from upstream openpilot.
Upstream files only call into it through small, clearly marked hooks, so an upstream sync is a merge of those
hooks plus this package, not a hunt through scattered patches.

Departures (all approved by the operator, see BRIEF.md / docs/whiskerspilot/):

* Driver monitoring is off. dmonitoringd publishes a neutral, valid driverMonitoringState instead of running the
  policy, dmonitoringmodeld does not run, and the cabin camera is not a safety-relevant input. It can be turned
  back on with the WhiskersDriverMonitoring param. No panda safety limit depends on it.
* The release-channel gate is gone: developer features (openpilot longitudinal alpha, maneuver modes, navigation)
  are never hidden and DEVELOPMENT_ONLY params are never cleared, whatever the branch is called.
* openpilot longitudinal (alpha) and navigation default to on (params_keys.h defaults).
* Opt-in, off by default: braking up to 6 m/s^2 when 3.5 doesn't avoid the car ahead (hard_brake.py). It is the one panda limit that
  differs from upstream's, in our opendbc fork, and only while the setting is on.
"""
from __future__ import annotations

import os

from openpilot.common.params import Params

FORK_NAME = "WhiskersPilot"
FORK_VERSION = "0.1.0"
FORK_REPO = "adventure-gpt/openpilot"
FORK_BRANCH = "whiskerspilot"
INSTALLER_URL = f"installer.comma.ai/{FORK_REPO.split('/', maxsplit=1)[0]}/{FORK_BRANCH}"

# Upstream locks developer features on release channels. WhiskersPilot never does.
DEVELOPER_FEATURES_LOCKABLE = False


def developer_features_locked(release_channel: bool) -> bool:
  """Whether developer features (alpha longitudinal, maneuver modes, navigation toggles) are hidden/cleared.

  Upstream: True on release channels. WhiskersPilot: never.
  """
  return bool(release_channel) and DEVELOPER_FEATURES_LOCKABLE


def driver_monitoring_enabled(params: Params | None = None) -> bool:
  """Driver monitoring is off in WhiskersPilot unless explicitly turned back on.

  WHISKERS_DM=1/0 overrides the param (tests, process replay of the stock policy).
  """
  env = os.environ.get("WHISKERS_DM")
  if env is not None:
    return env.strip().lower() in ("1", "true", "yes", "on")
  params = params if params is not None else Params()
  return params.get_bool("WhiskersDriverMonitoring")


def version_string(openpilot_version: str) -> str:
  return f"{FORK_NAME} {FORK_VERSION} (openpilot {openpilot_version})"
