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
  assistance through comma's API. They can be turned on, for research drives with driver monitoring to compare with, see comma_servers.py.
  Each use has its own setting (COMMA_USES) behind the main one. All off by default, and drives from before never go along.
* The training guide is gone: never shown, never waited for, whatever happened to the device's storage. The terms are still asked once.
* Braking up to 6 m/s^2 when 3.5 doesn't avoid the car ahead (hard_brake.py). It is the one panda limit that differs from upstream's, in our
  opendbc fork, and only while its setting is on, which it is by default.
"""
from __future__ import annotations

import os

from openpilot.common.params import Params
from openpilot.common.version import training_version
from openpilot.whiskers.models import STOCK, normalize_mode

FORK_NAME = "WhiskersPilot"
FORK_VERSION = "0.1.0"
HOME_BUILD = "home43-panda"  # the home screen shows it: raise it with every new build that goes to the car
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


def shadow_dm_enabled(params: Params | None = None) -> bool:
  """Whether the driver monitoring model runs only for the log, while driver monitoring is off. It never reaches the car, see dm.py.

  Only next to the stock driving model: the route model already takes most of the time that the GPU has for a frame.
  """
  params = params if params is not None else Params()
  return params.get_bool("WhiskersShadowDm") and not driver_monitoring_enabled(params) and normalize_mode(params.get("WhiskersDrivingModel")) == STOCK


# Upstream registers the device with comma, stays connected to comma's servers and uploads every drive. This build does none of it, unless
# the operator turns it on, each use by itself. That takes effect when WhiskersPilot starts, and ends at once when it is turned off.
COMMA_DRIVES = "WhiskersCommaDrives"    # uploads, what comma connect can list and fetch, and the system logs
COMMA_REMOTE = "WhiskersCommaRemote"    # the lasting connection: status, live video, snapshots, SSH from anywhere
COMMA_ACCOUNT = "WhiskersCommaAccount"  # pairing, prime, notifications, Firehose's page
COMMA_GPS = "WhiskersCommaGps"          # where the satellites are, for the u-blox chip of older devices
COMMA_USES = (COMMA_DRIVES, COMMA_REMOTE, COMMA_ACCOUNT, COMMA_GPS)


def comma_use_names(uses: set[str]) -> str:
  """For people: "account, drives"."""
  return ", ".join(sorted(use.removeprefix("WhiskersComma").lower() for use in uses))


def comma_uses_chosen(params: Params | None = None) -> set[str]:
  """What comma's servers are to be used for. Nothing without the main setting, and nothing without driver monitoring: comma's policy asks for
  it, and there is no way around that."""
  params = params if params is not None else Params()
  if not params.get_bool("WhiskersCommaServers") or not driver_monitoring_enabled(params):
    return set()
  return {use for use in COMMA_USES if params.get_bool(use)}


def comma_uses_active(params: Params | None = None) -> set[str]:
  """What was chosen when WhiskersPilot started, set in comma_servers.apply_setting(), less what was turned off since."""
  params = params if params is not None else Params()
  return set((params.get("WhiskersCommaActive") or "").split()) & set(COMMA_USES)


def comma_uses_allowed(params: Params | None = None) -> set[str]:
  params = params if params is not None else Params()
  active = comma_uses_active(params)
  return active & comma_uses_chosen(params) if active else active


def comma_allowed(use: str, params: Params | None = None) -> bool:
  """Whether comma's servers may be used for this, one of COMMA_USES."""
  return use in comma_uses_allowed(params)


def comma_servers_allowed(params: Params | None = None) -> bool:
  """Whether anything may talk to comma's servers. Only for what every use needs, such as registration. A use asks comma_allowed()."""
  return bool(comma_uses_allowed(params))


def os_download_allowed(params: Params | None = None) -> bool:
  """Whether an update may fetch a new version of comma's operating system (AGNOS), which only comma's file server has.

  Opt-in. It is a plain download: no sign-in, no device ID, nothing uploaded.
  """
  params = params if params is not None else Params()
  return params.get_bool("WhiskersOsDownload")


# The versions of comma's operating system that were seen to run this fork on a comma 3X. The updater offers no other, also with the download allowed:
# a new system is built for the comma four first, and a 3X that can't run it has to be reflashed by hand. Add a version once it has run on the 3X.
TESTED_AGNOS = ("20.8",)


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
