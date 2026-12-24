"""Presets for research drives (WhiskersPilot).

A preset only changes the settings it is about, and remembers what they were. Any other setting can be changed next to it: what a drive was
really driven with is in its record and in its logs, whatever the preset is called. Drives made with a preset are kept: the deleter takes them
last. docs/whiskerspilot/RESEARCH-LOGGING.md has the background.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers.models import STOCK
from openpilot.whiskers.policy import COMMA_USES

PRESET, SAVED = "WhiskersResearch", "WhiskersResearchSaved"
EVERYDAY = "everyday"


@dataclass(frozen=True)
class Preset:
  title: str
  summary: str
  settings: dict[str, bool | str] = field(default_factory=dict)
  risk: str = ""  # what the operator has to accept first


EVERY_USE: dict[str, bool | str] = dict.fromkeys(COMMA_USES, True)  # of comma's servers, as stock openpilot does
PRESETS: dict[str, Preset] = {
  EVERYDAY: Preset("Everyday", "Your own settings. Everything is recorded, and the oldest drives make room for new ones."),
  "aeb": Preset("Factory AEB", "The car keeps its own cruise control, radar and emergency braking. WhiskersPilot only steers.",
                {"AlphaLongitudinalEnabled": False}),
  "longitudinal": Preset("WhiskersPilot Gas and Brake", "WhiskersPilot controls the speed. On the usual wiring the car's own emergency braking is off.",
                         {"AlphaLongitudinalEnabled": True}),
  "dm": Preset("Driver Monitoring, Local", "The standard driver monitoring, with the cabin camera's video. Nothing leaves the device.",
               {"WhiskersDriverMonitoring": True, "RecordFront": True, "WhiskersShadowDm": False, "WhiskersCommaServers": False,
                "WhiskersCommaWithoutDm": False}),
  "comma": Preset("Driver Monitoring with comma", "The standard driver monitoring, connected to comma's servers. Drives made with it are uploaded to comma.",
                  {"WhiskersDriverMonitoring": True, "WhiskersShadowDm": False, "WhiskersCommaServers": True, "WhiskersCommaWithoutDm": False} | EVERY_USE),
  "shadow-dm": Preset("Shadow Driver Monitoring", "Driver monitoring stays off. What it would have seen and done is only logged, on this device.",
                      {"WhiskersDriverMonitoring": False, "WhiskersShadowDm": True, "RecordFront": True, "WhiskersDrivingModel": STOCK,
                       "WhiskersCommaServers": False, "WhiskersCommaWithoutDm": False}),
  "comma-without-dm": Preset("comma Without Driver Monitoring", "Connected to comma's servers with driver monitoring off.",
                             {"WhiskersDriverMonitoring": False, "WhiskersCommaServers": True, "WhiskersCommaWithoutDm": True} | EVERY_USE,
                             "comma's policy is to ban devices without driver monitoring from its servers. The drives it gets show that it is off. " +
                             "It can cost this device its access for good."),
}


class NotNow(Exception):
  """The preset can't be changed. The text says why."""


class RiskNotAccepted(NotNow):
  pass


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
  settings = PRESETS[current(params)].settings
  for key, before in (saved if isinstance(saved, dict) else {}).items():
    if key in settings and params.get(key) == settings[key]:
      _put(params, key, before)
  params.remove(PRESET)
  params.remove(SAVED)


def choose(params: Params, name: str, accept_risk: bool = False) -> None:
  """Use a preset from the next drive on. comma's servers also take a restart, see needs_restart()."""
  if name not in PRESETS:
    raise NotNow(f"There is no preset {name}. There are: {', '.join(PRESETS)}.")
  if not parked(params):
    raise NotNow("Only while parked: a drive should have one mode from start to end.")
  preset = PRESETS[name]
  if preset.risk and not accept_risk:
    raise RiskNotAccepted(preset.risk)
  _put_back(params)
  if name != EVERYDAY:
    params.put(SAVED, {key: params.get(key) for key in preset.settings}, block=True)  # first, so that a power cut can't lose them
    params.put(PRESET, name, block=True)
    for key, value in preset.settings.items():
      _put(params, key, value)
  cloudlog.event("whiskers_research_preset", preset=name)


def changed_since(params: Params) -> list[str]:
  """The preset's settings that were changed by hand."""
  return [key for key, value in PRESETS[current(params)].settings.items() if params.get(key) != value]


def needs_restart(params: Params) -> bool:
  """Connecting to comma's servers starts with WhiskersPilot. Everything else applies from the next drive."""
  from openpilot.whiskers import comma_servers
  return comma_servers.needs_restart(params)
