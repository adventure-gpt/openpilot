"""A feature's new default also reaches devices that are already installed (WhiskersPilot).

manager writes every default into the settings at the first start, so by itself a new one would only be for new installations. Here, at each start:
a setting that still is what the default was follows it, once, and one that differs was chosen and stays. Off that was chosen while off was the default
can't be told from the default, so it follows too. Once it is turned off again, it stays off.
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.features import FEATURES, Value

PARAM = "WhiskersDefaults"  # the defaults that this device has followed so far
ALSO: dict[str, Value] = {"WhiskersStrongBraking": True, "WhiskersRouteLaneChange": True}  # those that aren't in features.py
# what changed on 2026-12-23 and 24, before anything was written down
BEFORE: dict[str, Value] = {
  "WhiskersSmoothStops": False, "WhiskersLongFollow": False, "WhiskersGreenLight": False, "WhiskersAttentionCheck": 0, "WhiskersSpeedChime": 0,
  "WhiskersSteeringBar": False, "WhiskersStoppedTimer": False, "WhiskersNightScreen": False, "WhiskersLargeText": False,
  "WhiskersCloud": False, "WhiskersCloudCellular": False, "WhiskersCloudVideo": "small", "WhiskersStrongBraking": False,
  "WhiskersRouteLaneChange": False,  # until 2026-12-30: then it began to wait for the nudge
}


def follow(params: Params) -> list[str]:
  """The settings that were changed."""
  known = params.get(PARAM)
  known = BEFORE | (known if isinstance(known, dict) else {})
  defaults = {feature.param: feature.default for feature in FEATURES} | ALSO
  changed = [param for param, default in defaults.items() if known.get(param, default) != default and params.get(param) == known[param]]
  if "WhiskersCloud" in changed and params.get_bool("WhiskersCommaServers"):
    changed.remove("WhiskersCloud")  # off because comma gets the drives: it comes back on with comma's switch
  for param in changed:
    params.put(param, defaults[param], block=True)
  if changed:
    cloudlog.event("whiskers_new_defaults", settings=changed)
  if params.get(PARAM) != defaults:
    params.put(PARAM, defaults, block=True)
  return changed
