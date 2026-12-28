"""Presets for research drives (WhiskersPilot).

A preset only changes the settings it is about, and remembers what they were. Any other setting can be changed next to it: what a drive was
really driven with is in its record and in its logs, whatever the preset is called. Drives made with a preset are kept: the deleter takes them
last. docs/whiskerspilot/RESEARCH-LOGGING.md has the background.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.models import KNAV, STOCK
from openpilot.whiskers.policy import COMMA_USES

PRESET, SAVED = "WhiskersResearch", "WhiskersResearchSaved"
EVERYDAY = "everyday"


@dataclass(frozen=True)
class Preset:
  title: str
  summary: str
  settings: dict[str, bool | str] = field(default_factory=dict)


EVERY_USE: dict[str, bool | str] = dict.fromkeys(COMMA_USES, True)  # of comma's servers, as stock openpilot does
CLOUD_BACK: dict[str, bool | str] = {"WhiskersCloud": True}  # also set by a preset that ends comma's servers, as their switch does
PRESETS: dict[str, Preset] = {
  EVERYDAY: Preset("Everyday", "Your own settings. Everything is recorded, and the oldest drives make room for new ones."),
  "aeb": Preset("Factory AEB", "The car keeps its own cruise control, radar and emergency braking. WhiskersPilot only steers.",
                {"AlphaLongitudinalEnabled": False}),
  "longitudinal": Preset("WhiskersPilot Gas and Brake", "WhiskersPilot controls the speed. On the usual wiring the car's own emergency braking is off.",
                         {"AlphaLongitudinalEnabled": True}),
  "dm": Preset("Driver Monitoring, Local", "The standard driver monitoring, with the cabin camera's video. Nothing goes to comma.",
               {"WhiskersDriverMonitoring": True, "RecordFront": True, "WhiskersShadowDm": False, "WhiskersCommaServers": False}),
  "comma": Preset("Comma Connect",
                  "Driver monitoring on and comma's servers on for account, drives and remote. Drives go to comma instead of WhiskersCloud.",
                  {"WhiskersDriverMonitoring": True, "WhiskersShadowDm": False, "WhiskersCommaServers": True, "WhiskersCloud": False} | EVERY_USE),
  "cloud": Preset("WhiskersCloud",
                  "Your own cloud, with driver monitoring and comma off. Tests the default path over Wi-Fi or Webbing LTE.",
                  {"WhiskersDriverMonitoring": False, "WhiskersShadowDm": False, "WhiskersCommaServers": False, "WhiskersCloud": True}),
  "dm-cloud": Preset("Driver Monitoring + WhiskersCloud",
                     "Local driver monitoring on, comma off, and drives to WhiskersCloud.",
                     {"WhiskersDriverMonitoring": True, "RecordFront": True, "WhiskersShadowDm": False, "WhiskersCommaServers": False,
                      "WhiskersCloud": True}),
  "route-model": Preset("Route Model",
                        "Always use the navigation-conditioned k-model. Set a destination to test route following; compare with Stock Model.",
                        {"WhiskersDrivingModel": KNAV, "NavigationEnabled": True}),
  "stock-model": Preset("Stock Model",
                        "Always use the stock 1.0 model, even with a destination; compare with Route Model.",
                        {"WhiskersDrivingModel": STOCK}),
  "lane-changes": Preset("Lane Changes",
                         "Lane changes on the turn signal and for the route.",
                         {"WhiskersAutoLaneChange": True, "WhiskersRouteLaneChange": True}),
  "standard-braking": Preset("Standard Braking",
                             "Stronger Emergency Braking off; compare with the default.",
                             {"WhiskersStrongBraking": False}),
  "shadow-dm": Preset("Shadow Driver Monitoring", "Driver monitoring stays off. What it would have seen and done is only logged.",
                      {"WhiskersDriverMonitoring": False, "WhiskersShadowDm": True, "RecordFront": True, "WhiskersDrivingModel": STOCK,
                       "WhiskersCommaServers": False}),
}


class NotNow(Exception):
  """The preset can't be changed. The text says why."""


def parked(params: Params) -> bool:
  return params.get("IsOffroad") is not False  # nothing is there while WhiskersPilot isn't running


def current(params: Params) -> str:
  name = params.get(PRESET)
  return name if name in PRESETS else EVERYDAY


def _put(params: Params, key: str, value) -> None:
  if value is None:
    params.remove(key)
  else:
    params.put(key, value, block=True)


def _put_back(params: Params) -> None:
  """Undo the preset in use, except for what was changed by hand since."""
  saved = params.get(SAVED)
  settings = CLOUD_BACK | PRESETS[current(params)].settings
  for key, before in (saved if isinstance(saved, dict) else {}).items():
    if key in settings and params.get(key) == settings[key]:
      _put(params, key, before)
  params.remove(PRESET)
  params.remove(SAVED)


def choose(params: Params, name: str) -> None:
  """Use a preset from the next drive on. comma's servers also take a restart, see needs_restart()."""
  if name not in PRESETS:
    raise NotNow(f"There is no preset {name}. There are: {', '.join(PRESETS)}.")
  if not parked(params):
    raise NotNow("Only while parked: a drive should have one mode from start to end.")
  preset = PRESETS[name]
  _put_back(params)
  if name != EVERYDAY:
    settings = preset.settings
    if settings.get("WhiskersCommaServers") is False and params.get_bool("WhiskersCommaServers"):
      settings = CLOUD_BACK | settings
    params.put(SAVED, {key: params.get(key) for key in settings}, block=True)  # first, so that a power cut can't lose them
    params.put(PRESET, name, block=True)
    for key, value in settings.items():
      _put(params, key, value)
  cloudlog.event("whiskers_research_preset", preset=name)


def changed_since(params: Params) -> list[str]:
  """The preset's settings that were changed by hand."""
  return [key for key, value in PRESETS[current(params)].settings.items() if params.get(key) != value]


def needs_restart(params: Params) -> bool:
  """Connecting to comma's servers starts with WhiskersPilot. Everything else applies from the next drive."""
  from openpilot.whiskers import comma_servers
  return comma_servers.needs_restart(params)
