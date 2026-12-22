"""Navigation inputs for route-conditioned driving models (k-model).

Ported from comma's experimental k-model branch (commit 5ee4d510, "modeld: wire nav_map, odin navigation, and mapsd
heading window"): the mapsd VisionIPC map frame becomes the nav_map input, the current navInstruction is encoded as
a 46-way Valhalla Odin one-hot plus a scaled distance, and both are zeroed when stale or invalid so the model never
acts on old route information. WhiskersPilot moved the logic out of modeld's main loop so it can be tested.
"""
from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

from openpilot.cereal.visionipc import VisionStreamType
from openpilot.selfdrive.navigation.helpers import MAX_ADVANCE_SECONDS
from openpilot.selfdrive.navigation.odin import NAV_VECTOR_LEN, encode_nav_instruction

MAP_STALE_SECONDS = 1.5   # a map frame older than this is dropped (mapsd runs at 20 Hz)
MAP_RECONNECT_SECONDS = 1.0
# desire entries the map makes redundant: turnLeft, turnRight, keepLeft, keepRight
MAP_SUPPRESSED_DESIRES = [1, 2, 5, 6]


class NavInputs:
  def __init__(self, input_shapes: dict, metadata: dict, vipc_factory: Callable | None = None,
               clock: Callable[[], float] = time.monotonic):
    self.has_map = 'nav_map' in input_shapes
    self.has_navigation = 'navigation' in input_shapes
    self.distance_mode = str(metadata.get('nav_distance_mode', 'linear'))
    self.include_destination = str(metadata.get('nav_include_destination', '0')) == '1'
    self.clock = clock
    map_shape = input_shapes['nav_map'][0] if self.has_map else (1, 1, 256, 256)
    self.nav_map = np.zeros(map_shape, dtype=np.float32)
    self.navigation = np.zeros((1, NAV_VECTOR_LEN), dtype=np.float32)
    self.last_map_ts = 0.0
    self.last_connect = -np.inf
    self.client = None
    if self.has_map:
      if vipc_factory is None:
        from msgq.visionipc import VisionIpcClient
        self.client = VisionIpcClient("mapsd", VisionStreamType.VISION_STREAM_MAP, True)
      else:
        self.client = vipc_factory()

  @property
  def active(self) -> bool:
    return self.has_map or self.has_navigation

  @property
  def map_valid(self) -> bool:
    return self.last_map_ts > 0.0

  def _update_map(self) -> None:
    now = self.clock()
    client = self.client
    if not client.is_connected() and now - self.last_connect >= MAP_RECONNECT_SECONDS:
      self.last_connect = now
      client.connect(False)
    if client.is_connected():
      buf = client.recv(timeout_ms=0)
      if buf is not None:
        if client.timestamp_sof > 0:
          self.nav_map[:] = np.frombuffer(buf.data, dtype=np.uint8, count=self.nav_map.size).reshape(self.nav_map.shape)
          self.last_map_ts = now
        else:
          # mapsd publishes black frames with a zero timestamp when it has no usable map
          self.nav_map.fill(0.0)
          self.last_map_ts = 0.0
    if self.last_map_ts > 0.0 and now - self.last_map_ts > MAP_STALE_SECONDS:
      self.nav_map.fill(0.0)
      self.last_map_ts = 0.0

  def update(self, sm, inputs: dict, vec_desire: np.ndarray) -> bool:
    """Fill inputs['nav_map'] / inputs['navigation'] for the model; returns whether the instruction is valid."""
    instruction_valid = False
    if self.has_map:
      self._update_map()
      if self.map_valid:
        vec_desire[MAP_SUPPRESSED_DESIRES] = 0.0
      inputs['nav_map'] = self.nav_map
    if self.has_navigation:
      ni = sm['navInstruction']
      instruction_valid = bool(sm.valid['navInstruction'] and sm.alive['navInstruction'])
      if self.has_map and not self.map_valid:
        instruction_valid = False  # both or neither: mapsd withholds the map when the car is off the route
      # navd publishes once a second; in between, the maneuver gets closer at the car's speed
      age = (sm.logMonoTime['carState'] - sm.logMonoTime['navInstruction']) * 1e-9
      traveled = max(sm['carState'].vEgo, 0.0) * min(max(age, 0.0), MAX_ADVANCE_SECONDS)
      encode_nav_instruction(ni.maneuverType, ni.maneuverModifier, float(ni.maneuverDistance) - traveled,
                             valid=instruction_valid, distance_mode=self.distance_mode,
                             include_destination=self.include_destination, out=self.navigation)
      inputs['navigation'] = self.navigation
    return instruction_valid

  def reset(self) -> None:
    self.nav_map.fill(0.0)
    self.navigation.fill(0.0)
    self.last_map_ts = 0.0

  @property
  def odin_type(self) -> int:
    hot = np.flatnonzero(self.navigation[0, :-1])
    return int(hot[0]) if len(hot) else -1

  @property
  def distance_input(self) -> float:
    return float(self.navigation[0, -1])
