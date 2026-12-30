"""When this fork's own processes run (WhiskersPilot). process_config.py only lists them.

None of them is needed to drive: if one stops, the drive goes on without what it does, and selfdrived says nothing about it.
"""
from __future__ import annotations

from openpilot.common.params import Params
from openpilot.whiskers import features

# encoderd is upstream's, and only records: video_restart.py starts it again, and video_stopped.py tells the driver
NOT_NEEDED_TO_DRIVE = frozenset({"encoderd", "researchd", "mapinfod", "voiced", "listend", "roadinfod", "cloudd", "roadmemd", "signsd"})


def map_info(started: bool, params: Params, CP) -> bool:
  return started and features.on(params, "WhiskersMapInfo")


def road_memory(started: bool, params: Params, CP) -> bool:
  return started and features.on(params, "WhiskersRoadMemory")


def road_signs(started: bool, params: Params, CP) -> bool:
  """The camera part has its own setting. For the map's stop signs alone it runs too, without the network."""
  return started and (features.on(params, "WhiskersSignCamera") or features.on(params, "WhiskersSeenStops"))


def voice(started: bool, params: Params, CP) -> bool:
  directions = params.get_bool("NavigationEnabled") and features.on(params, "WhiskersSpokenDirections")
  return started and (directions or features.on(params, "WhiskersVoiceCommands"))


def listening(started: bool, params: Params, CP) -> bool:
  return started and features.on(params, "WhiskersVoiceCommands")


def road_conditions(started: bool, params: Params, CP) -> bool:
  return started and params.get_bool("NavigationEnabled") and features.on(params, "WhiskersRoadConditions")


def cloud(started: bool, params: Params, CP) -> bool:
  """Also while driving, when it only waits: it has to notice at once that the car was started, and stop."""
  return features.on(params, "WhiskersCloud") and bool(params.get("WhiskersCloudUrl"))
