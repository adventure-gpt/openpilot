"""WhiskersPilot fork policy.

This module is the one place where WhiskersPilot's behavior intentionally departs from upstream openpilot.
Upstream files only call into it through small, clearly marked hooks, so an upstream sync is a merge of those
hooks plus this package, not a hunt through scattered patches.

Departures (all approved by the operator, see BRIEF.md / docs/whiskerspilot/):

* Driver monitoring is off. dmonitoringd publishes a neutral, valid driverMonitoringState instead of running the
  policy, dmonitoringmodeld does not run, and the cabin camera is not a safety-relevant input. It can be turned
  back on with the WhiskersDriverMonitoring param. No panda safety limit depends on it.
* The release-channel gate is gone: developer features (WhiskersPilot longitudinal alpha, maneuver modes, navigation)
  are never hidden and DEVELOPMENT_ONLY params are never cleared, whatever the branch is called.
* WhiskersPilot longitudinal (alpha) and navigation default to on (params_keys.h defaults).
* comma's servers are not used: no registration, sign-in, uploads, remote access, prime or pairing, and no map, directions or GPS
  assistance through comma's API. There is no setting for it. The code stays, for upstream syncs, behind comma_servers_allowed().
* The training guide is gone: never shown, never waited for, whatever happened to the device's storage. The terms are still asked once.
* Opt-in, off by default: braking up to 6 m/s^2 when 3.5 doesn't avoid the car ahead (hard_brake.py). It is the one panda limit that
  differs from upstream's, in our opendbc fork, and only while the setting is on.
"""
from __future__ import annotations

import os

from openpilot.common.params import Params
from openpilot.common.version import training_version

FORK_NAME = "WhiskersPilot"
FORK_VERSION = "0.1.0"
FORK_REPO = "adventure-gpt/openpilot"
FORK_BRANCH = "whiskerspilot"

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


# Upstream registers the device with comma, stays connected to comma's servers and uploads every drive. This build does none of it.
# Deliberately a constant and not a param or an environment variable: nothing that happens on the device can turn it on.
# Before ever changing it, delete the drives on the device: they were recorded without driver monitoring.
COMMA_SERVERS = False


def comma_servers_allowed(params: Params | None = None) -> bool:
  """Whether anything may talk to comma's servers. Never while driver monitoring is off, whatever COMMA_SERVERS says."""
  return COMMA_SERVERS and driver_monitoring_enabled(params)


def os_download_allowed(params: Params | None = None) -> bool:
  """Whether an update may fetch a new version of comma's operating system (AGNOS), which only comma's file server has.

  Opt-in. It is a plain download: no sign-in, no device ID, nothing uploaded.
  """
  params = params if params is not None else Params()
  return params.get_bool("WhiskersOsDownload")


def own_branch(name: str) -> bool:
  """Branches offered on the device. The GitHub fork also has comma's, and those use comma's servers."""
  return name == FORK_BRANCH or name.startswith(FORK_BRANCH + "-")


# Upstream shows its training guide on every new installation, after every reset and when the guide changes, and doesn't drive before it's
# completed. The operator knows it, and half of it is about the driver monitoring and data sharing that this build doesn't have.
TRAINING_GUIDE = False


def training_completed(params: Params) -> bool:
  """Whether the training guide is out of the way. A constant, so that no lost, reset or outdated param can bring it back."""
  return not TRAINING_GUIDE or params.get("CompletedTrainingVersion") == training_version


def complete_training(params: Params) -> None:
  """Record it as completed too, for anything else that reads the param, such as stock openpilot after a branch switch."""
  if not TRAINING_GUIDE:
    params.put("CompletedTrainingVersion", training_version, block=True)


def version_string(openpilot_version: str) -> str:
  return f"{FORK_NAME} {FORK_VERSION} (openpilot {openpilot_version})"
