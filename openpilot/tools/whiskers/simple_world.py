"""A small driving world for closed-loop runs of the whole stack, with no game engine and no OpenGL.

A two-lane road with curves, roadside objects and one optional car ahead is projected through WhiskersPilot's own camera
intrinsics into the narrow and wide views, and the car moves by WhiskersPilot's own vehicle model with actuator lag. It
plugs into upstream's simulator bridge (tools/sim) in place of MetaDrive.

The pictures are crude and the driving model was trained on real video, so what it does here shows that the pieces work
together, not how it drives.
"""
from __future__ import annotations

import math
import time
from collections import deque

import cv2
import numpy as np

from opendbc.car.honda.interface import CarInterface
from opendbc.car.honda.values import CAR, CruiseButtons
from opendbc.car.hyundai.interface import CarInterface as HyundaiInterface
from opendbc.car.hyundai.values import CAR as HYUNDAI
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.sim.bridge.common import QueueMessage, QueueMessageType, SimulatorBridge
from openpilot.tools.sim.lib.common import H, SimulatorState, W, World, vec3

CAMERA_HEIGHT = 1.22
LANE = 3.6  # unless the scenario has another width
CAR_WIDTH, CAR_HEIGHT, CAR_LENGTH = 1.85, 1.45, 4.7
FRONT = 1.7  # camera to front bumper
STEER_LAG, ACCEL_LAG = 0.12, 0.25
SONATA_ACCEL_LAG = 0.4  # measured, see lead_scenarios.py
DRIVER_BRAKES = 2.0  # m/s^2
FAR = 260.0
DRAW_W, DRAW_H = W // 2, H // 2  # drawn at half size and enlarged, to keep up with 20 Hz on a CPU


GPS_ORIGIN = (32.75, -117.2)
GPS_LAG = 0.7           # s, as on the real 3X: road_memory.py


def on_earth(xy) -> tuple[float, float]:
  """(latitude, longitude) of a point of the road, with meters that are meters: x is north, y is east."""
  return GPS_ORIGIN[0] + float(xy[0]) / 111_132, GPS_ORIGIN[1] + float(xy[1]) / (111_320 * math.cos(math.radians(GPS_ORIGIN[0])))


class Road:
  """The center of the car's lane: 1 m samples of position and heading along a curvature profile."""

  def __init__(self, curves: list[tuple[float, float]], length: float = 6000.0):
    """curves: (length in m, radius in m or 0 for straight; positive curves right), repeated to fill the length."""
    curvature = []
    while len(curvature) < length:
      for distance, radius in curves:
        target = 1 / radius if radius else 0.0
        start = curvature[-1] if curvature else 0.0
        ramp = np.linspace(start, target, 40)  # an easement, as on real roads
        curvature += [*ramp, *np.full(max(int(distance) - 40, 0), target)]
    self.heading = np.cumsum(np.r_[0.0, curvature])[:-1]
    self.points = np.cumsum(np.stack((np.cos(self.heading), np.sin(self.heading)), axis=1), axis=0)

  def at(self, s: np.ndarray, right: np.ndarray | float = 0.0) -> np.ndarray:
    s = np.asarray(s, dtype=np.float64)
    index = np.arange(len(self.points))
    x, y, h = (np.interp(s, index, v) for v in (self.points[:, 0], self.points[:, 1], self.heading))
    return np.stack((x - np.sin(h) * right, y + np.cos(h) * right), axis=-1)

  def curves(self) -> list[tuple[float, float, float, float]]:
    """(start, end, radius, degrees to the right) of every curve tighter than 500 m, as a map would have them."""
    curvature = np.diff(self.heading)
    bends = np.r_[False, np.abs(curvature) > 1 / 500, False]
    edges = np.flatnonzero(bends[1:] != bends[:-1])
    return [(float(a), float(b), float(1 / np.abs(curvature[a:b]).max()), float(np.degrees(self.heading[b] - self.heading[a])))
            for a, b in zip(edges[::2], edges[1::2], strict=True)]

  def locate(self, xy: np.ndarray, near: float) -> tuple[float, float]:
    """(distance along, offset to the right) of a point, searching around a previous distance."""
    low = max(int(near) - 30, 0)
    window = self.points[low:int(near) + 60]
    i = low + int(np.argmin(((window - xy) ** 2).sum(axis=1)))
    h = self.heading[i]
    d = xy - self.points[i]
    return i + float(d @ (math.cos(h), math.sin(h))), float(d @ (-math.sin(h), math.cos(h)))


TIRE_TWIST = 32.0  # degrees at the wheel, and how soon the parked car's wheel follows an angle: recorded on 2026-12-31
PARKED_LAG = 0.06  # s
NUDGE = 30000.0  # as the simulated Sonata has it: 300 at the wheel, where 150 counts as steering


class SimpleWorld(World):
  def __init__(self, status_q, road: Road, speed: float, lead: list[tuple[float, float]] | None, lead_gap: float, seconds: float,
               trace: str | None = None, signals: list[tuple[float, float, str]] | None = None, route: dict | None = None,
               reveal: float | None = None, sonata: bool = False, gas: tuple[float, float] | None = None, map_info: dict | None = None,
               brake: list[tuple[float, float]] | None = None, presses: list[tuple[float, str]] | None = None,
               lane: float = LANE, lines: bool = True, place: float = 0.0, clutter: list[tuple[float, float, float]] | None = None,
               park: tuple[float, float] | None = None):
    """lead: (seconds after engaging, speed) breakpoints for the car ahead, or None. signals: when the driver holds the turn
    signal, (from, to, side) in seconds after engaging. route: the next maneuver as navd would describe it, with a driver who
    signals when asked to, and with "nudge" turns the wheel a little that way after it. With "from" it is set that many seconds after engaging.
    reveal: the car ahead can't be seen until it is this close, as when traffic in between changes lanes.
    gas: when the driver's foot is on the gas, (from, to) in seconds after engaging. brake: the same for the brake, any number of times.
    presses: the driver's buttons, (seconds after engaging, "set", "resume" or "cancel").
    map_info: what mapinfod would say: {"stop": m after engaging, to a stop sign} and, with "curves", the road's own curves,
    "limits": [(m after engaging, mph)], "highway": (where a ramp begins and where it becomes a highway, m after engaging, and the limit there, mph),
    "reach": m of road ahead that the map answers for. Without it the car takes it that there is no map.
    clutter: standing things that only the radar reports: (m after engaging, m to the left, from how far the radar has it). Nothing is there to hit.
    park: (seconds after engaging, degrees): the lever goes to Park, and in the two seconds before the driver turns the standing car's wheel that far.
    lines: without them it is a country road of two lanes' width. place: m to the right of the lane's middle, where the car is until it is engaged."""
    super().__init__(True)
    self.status_q, self.road, self.seconds, self.trace, self.lane = status_q, road, seconds, trace, lane
    self.car = None  # a SonataCar, when the bridge uses one
    self.reveal, self.gas, self.brake, self.presses = reveal, gas, brake or [], presses or []
    self.VM = VehicleModel(HyundaiInterface.get_non_essential_params(HYUNDAI.HYUNDAI_SONATA) if sonata else
                           CarInterface.get_non_essential_params(CAR.HONDA_CIVIC_2022))
    self.accel_lag = SONATA_ACCEL_LAG if sonata else ACCEL_LAG  # sonata_car.py changes both lags for the fitted car
    self.steer_lag = STEER_LAG
    self.lead_v = 0.0
    self.lead, self.lead_s = lead, 20.0 + FRONT + lead_gap
    self.lines, self.place, self.clutter, self.park = lines, place, clutter or [], park
    self.tires = 0.0  # degrees at the wheel, of the parked car
    self.s, self.offset = 20.0, place
    self.xy, self.yaw = road.at(self.s, place), float(road.heading[20])
    self.v, self.a, self.steer = speed, 0.0, 0.0
    self.initial_speed = speed
    self.yaw_rate = 0.0
    self.places: deque[tuple[float, np.ndarray]] = deque()  # where the car was, for GPS
    self.engaged_at: float | None = None
    self.last = time.monotonic()
    self.history: list[tuple[float, ...]] = []
    self.done = False
    self.signals = signals or []
    self.route = route
    self.may_change_lanes = bool(signals or route)
    if route is not None:
      self.nav_pm = messaging.PubMaster(['navInstruction', 'whiskersNavState'])
      self.nav_sm = messaging.SubMaster(['whiskersLaneChange'])
      self.asked_at: float | None = None
      self.nav_sent = -math.inf
    self.map_info, self.engaged_s = map_info, 0.0
    if map_info is not None:
      self.map_pm = messaging.PubMaster(['whiskersMapInfo'])
      self.map_sent = -math.inf
    camera = DEVICE_CAMERAS[("pc", "unknown")]
    half = np.array([[0.5], [0.5], [1.0]])
    self.intrinsics = {"narrow": camera.narrow_road.intrinsics * half, "wide": camera.wide_road.intrinsics * half}
    self.backgrounds = {name: self._background(k) for name, k in self.intrinsics.items()}
    rng = np.random.default_rng(1)
    n = 2600  # posts, bushes and patches give the model something to see motion by
    self.props = np.stack((rng.uniform(0, len(road.points), n), rng.choice([-1, 1], n) * rng.uniform(4.2, 26, n) - self.lane / 2,
                           rng.uniform(0.2, 2.2, n), rng.uniform(0.5, 5.0, n), rng.uniform(0.5, 1.2, n)), axis=1)
    self.patches = np.stack((rng.uniform(0, len(road.points), n), rng.uniform(-self.lane * 1.4, self.lane * 0.4, n), rng.uniform(0.1, 0.7, n),
                             rng.uniform(0.5, 6.0, n), rng.uniform(0.86, 1.1, n)), axis=1)
    self.image_lock = self  # the camera thread "acquires" a new picture

  # bridge interface

  def acquire(self):
    self.road_image, self.wide_road_image = self.render("narrow"), self.render("wide")

  def apply_controls(self, steer_angle, throttle_out, brake_out):
    now = time.monotonic()
    dt = min(now - self.last, 0.05)
    self.last = now
    if self.engaged_at is None:  # hold speed and lane until WhiskersPilot takes over
      self.v = self.initial_speed
      wanted_accel = 0.0
      wanted_steer = math.degrees(self.VM.get_steer_from_curvature(-self._road_curvature(), max(self.v, 1.0), 0.0))
      wanted_steer += 6.0 * (self.offset - self.place) + 60.0 * (self.yaw - float(np.interp(self.s, np.arange(len(self.road.heading)), self.road.heading)))
    elif self.car is not None:
      wanted_accel, wanted_steer = self.car.accel, self.car.steering_angle(self.v)
    else:
      wanted_accel, wanted_steer = float(throttle_out) * 1.6 - float(brake_out) * 4.0, float(steer_angle)  # the bridge's scaling
    if self.gas_pressed:
      wanted_accel = max(wanted_accel, 0.0) + 1.5
    if self.brake_pressed:
      wanted_accel = -DRIVER_BRAKES
    self.a += (wanted_accel - self.a) * min(dt / self.accel_lag, 1.0)
    steer_lag = self.steer_lag
    if self.turns_by_hand:
      wanted_steer = self.tires = self.park[1]
    elif self.parked:  # nothing turns the wheel but angles. The standing tires twist, and turn it back when it is let go
      steer_lag = PARKED_LAG
      wanted_steer = self.car.spas_angle if self.car is not None and self.car.spas_state == 5 else self.tires
    self.steer += (wanted_steer - self.steer) * min(dt / steer_lag, 1.0)
    self.tires = max(self.steer - TIRE_TWIST, min(self.steer + TIRE_TWIST, self.tires))
    self.v = max(0.0, self.v + self.a * dt)
    self.yaw_rate = float(-self.VM.calc_curvature(math.radians(self.steer), self.v, 0.0) * self.v)  # clockwise; steering left is positive
    self.yaw += self.yaw_rate * dt
    self.xy = self.xy + self.v * dt * np.array([math.cos(self.yaw), math.sin(self.yaw)])
    self.s, self.offset = self.road.locate(self.xy, self.s)
    if self.lead is not None:
      t = now - self.engaged_at if self.engaged_at is not None else 0.0
      self.lead_v = float(np.interp(t, *zip(*self.lead, strict=True))) if self.engaged_at is not None else self.v
      self.lead_s += self.lead_v * dt

  def _road_curvature(self) -> float:
    i = int(np.clip(self.s, 1, len(self.road.heading) - 2))
    return float(self.road.heading[i + 1] - self.road.heading[i])

  @property
  def gap(self) -> float:
    return self.lead_s - self.s - FRONT if self.lead is not None else math.inf

  @property
  def visible_gap(self) -> float:
    return self.gap if self.reveal is None or self.gap <= self.reveal else math.inf

  @property
  def radar_clutter(self) -> list[tuple[float, float]]:
    """(distance, side) of each that the radar has now. The scenarios with them are on straight roads"""
    if self.engaged_at is None:
      return []
    there = [(self.engaged_s + at - self.s - FRONT, side + self.offset, seen_from) for at, side, seen_from in self.clutter]
    return [(d, side) for d, side, seen_from in there if 0.5 < d < seen_from]

  def read_state(self):
    if self.engaged_at is None or self.done:
      return
    t = time.monotonic() - self.engaged_at
    self.history.append((t, self.v, self.offset, self.gap, self.a, self.steer, self._road_curvature(), self.yaw_rate / max(self.v, 0.1)))
    left_lane = self.offset > self.lane / 2 or self.offset < -self.lane / 2 - self.lane * self.may_change_lanes
    reason = "collision" if self.gap <= 0 else "left_lane" if left_lane else "timeout" if t > self.seconds else None
    if reason is not None:
      self.done = True
      h = np.array(self.history)
      if self.trace is not None:
        np.savetxt(self.trace, h, header="t speed offset gap accel steer_deg road_curvature car_curvature", fmt="%.5g")
      self.status_q.put(QueueMessage(QueueMessageType.TERMINATION_INFO, {
        "reason": reason, "seconds": round(t, 1), "distance_m": round(float(np.trapezoid(h[:, 1], h[:, 0]))), "speed_min": round(float(h[:, 1].min()), 1),
        "speed_max": round(float(h[:, 1].max()), 1), "speed_end": round(self.v, 1),
        "speed_min_after_gas": round(float(h[h[:, 0] > self.gas[1], 1].min()), 1) if self.gas is not None and t > self.gas[1] else None,
        "lane_offset_max_m": round(float(np.abs(h[:, 2]).max()), 2),
        "lane_offset_end_m": round(self.offset, 2),
        "road_edge_m": None if self.lines else {"least": round(float((self.lane - CAR_WIDTH) / 2 - h[:, 2].max()), 2),
                                                "last_10_s": round(float((self.lane - CAR_WIDTH) / 2 - np.median(h[h[:, 0] > t - 10, 2])), 2)},
        "line_gap_min_m": None if self.may_change_lanes or not self.lines else round(float((self.lane - CAR_WIDTH) / 2 - np.abs(h[:, 2]).max()), 2),
        "gap_min_m": round(float(h[:, 3].min()), 1) if self.lead is not None else None,
        "steer_parked_deg": round(float(np.interp(self.park[0], h[:, 0], h[:, 5])), 1) if self.park is not None else None,
        "steer_end_deg": round(self.steer, 1),
        "hardest_brake": round(float(h[:, 4].min()), 1), "impact_mph": round(max(self.v - self.lead_v, 0.0) * 2.237, 1) if reason == "collision" else None,
        "car": self.car.report() if self.car is not None else None}))
      self.exit_event.set()

  @property
  def gas_pressed(self) -> bool:
    return self.gas is not None and self.engaged_at is not None and self.gas[0] <= time.monotonic() - self.engaged_at < self.gas[1]

  @property
  def parked(self) -> bool:
    return self.park is not None and self.engaged_at is not None and time.monotonic() - self.engaged_at >= self.park[0]

  @property
  def turns_by_hand(self) -> bool:
    return self.park is not None and self.engaged_at is not None and 0.0 <= self.park[0] - (time.monotonic() - self.engaged_at) < 2.0

  @property
  def brake_pressed(self) -> bool:
    return self.engaged_at is not None and any(a <= time.monotonic() - self.engaged_at < b for a, b in self.brake)

  def read_sensors(self, state: SimulatorState):
    if state.is_engaged and self.engaged_at is None:
      self.engaged_at = time.monotonic()
      self.engaged_s = self.s
    if self.gas_pressed:
      state.user_gas = 0.3
    if self.route is not None and self.route.get("nudge") and self.asked_at is not None and 2.5 < time.monotonic() - self.asked_at < 3.1:
      state.user_torque = NUDGE if self.asked_side == "left" else -NUDGE
    if self.turns_by_hand:
      state.user_torque = math.copysign(NUDGE, self.park[1])
    if self.brake_pressed:
      state.user_brake = 0.3
    for at, button in self.presses:
      if self.engaged_at is not None and at <= time.monotonic() - self.engaged_at < at + 0.1:
        state.cruise_button = {"set": CruiseButtons.DECEL_SET, "resume": CruiseButtons.RES_ACCEL, "cancel": CruiseButtons.CANCEL}[button]
    if self.map_info is not None and self.engaged_at is not None and time.monotonic() - self.map_sent >= 1.0:  # as mapinfod, once a second
      self._send_map()
    side = self._signal()
    state.left_blinker, state.right_blinker = side == "left", side == "right"
    state.velocity = vec3(self.v * math.cos(self.yaw), self.v * math.sin(self.yaw), 0.0)
    state.bearing = state.imu.bearing = math.degrees(self.yaw) % 360
    state.steering_angle = self.steer
    now = time.monotonic()
    self.places.append((now, np.array(self.xy)))
    while len(self.places) > 1 and self.places[1][0] <= now - GPS_LAG:
      self.places.popleft()
    state.gps.latitude, state.gps.longitude = on_earth(self.places[0][1])
    # sensor axes, as locationd reads them: device (forward, right, down) is (-z, -y, -x)
    state.imu.gyroscope = vec3(-self.yaw_rate, 0.0, 0.0)
    state.imu.accelerometer = vec3(9.81, -self.v * self.yaw_rate, -self.a)
    state.valid = True

  def _signal(self) -> str:
    if self.engaged_at is None:
      return ""
    now = time.monotonic()
    t = now - self.engaged_at
    if self.route is not None and t >= self.route.get("from", 0.0):
      if now - self.nav_sent >= 1.0:  # as navd, once a second
        self._send_route(self.route["distance"] - float(np.trapezoid([h[1] for h in self.history], [h[0] for h in self.history])))
        self.nav_sent = now
      self.nav_sm.update(0)
      asked = str(self.nav_sm['whiskersLaneChange'].signalPrompt)
      if asked != "none" and self.asked_at is None:
        self.asked_at, self.asked_side = now, asked
      # a driver takes a moment to react, then taps the stalk
      if self.asked_at is not None and 1.0 < now - self.asked_at < 4.0:
        return self.asked_side
    if "signal" in (self.map_info or {}):  # m after engaging, or after the beginning of the exit, instead of seconds
      begins, ends = self.map_info["signal"]
      exit_ = self.map_info.get("exit", {"at": self.engaged_s})
      return ("left" if "left" in exit_ else "right") if begins <= self.s - exit_["at"] < ends else ""
    return next((side for start, end, side in self.signals if start <= t < end), "")

  def _send_route(self, distance: float) -> None:
    instruction = messaging.new_message('navInstruction', valid=True)
    instruction.navInstruction = {"maneuverPrimaryText": "Exit 1", "maneuverDistance": max(distance, 0.0), "maneuverType": self.route["type"],
                                  "maneuverModifier": self.route["modifier"]}
    state = messaging.new_message('whiskersNavState', valid=True)
    if self.route["type"] == "turn":  # one that is too tight for the car
      if distance > -11:
        state.whiskersNavState = {"steeringAngleLimit": 90., "turns": [{"start": distance - 11, "end": distance + 11, "radius": 11.5, "heading": 90.,
                                                                        "steeringAngle": 213., "tight": True}]}
    else:
      state.whiskersNavState = {"motorway": True, "laneGuides": [{"distance": distance, "valid": self.route["lanes"]}]}
    self.nav_pm.send('navInstruction', instruction)
    self.nav_pm.send('whiskersNavState', state)

  def _send_map(self) -> None:
    self.map_sent = time.monotonic()
    message = messaging.new_message('whiskersMapInfo', valid=True)
    info = message.whiskersMapInfo
    info.onRoute = not {"branches", "exit"} & set(self.map_info)
    if "branches" in self.map_info:  # (m after engaging, degrees to the right, a driveway)
      info.branches = [{"distance": at - (self.s - self.engaged_s), "heading": heading, "service": service}
                       for at, heading, service in self.map_info["branches"] if 0 < at - (self.s - self.engaged_s) < 300]
    if "exit" in self.map_info:
      # an exit, "at" m on this road, whose curve begins "curve" m later with that "radius". The map sees 100 m late that the car took it
      exit_ = self.map_info["exit"]
      fork = exit_["at"] - self.s
      curve = {"start": fork + exit_["curve"], "end": fork + exit_["curve"] + 150, "radius": exit_["radius"], "heading": 66.}
      info.motorway = not (exit_["taken"] and fork < -100)
      info.onRamp = not info.motorway
      if 0 < fork < 400:
        info.exits = [{"distance": fork, "right": "left" not in exit_, "curves": [curve]}]
      elif info.onRamp and curve["end"] > 0:
        info.curves = [curve]
    info.reach = self.map_info.get("reach", 0.0)
    if "stop" in self.map_info:
      info.stops = [{"distance": self.map_info["stop"] - (self.s - self.engaged_s), "kind": "stopSign", "facesUs": True}]
    if "limits" in self.map_info:  # (m after engaging, mph)
      driven = self.s - self.engaged_s
      info.speedLimit = next((mph * CV.MPH_TO_MS for at, mph in reversed(self.map_info["limits"]) if at <= driven), 0.0)
      ahead = next(((at - driven, mph) for at, mph in self.map_info["limits"] if at > driven), None)
      if ahead is not None:
        info.nextSpeedLimitDistance, info.nextSpeedLimit = ahead[0], ahead[1] * CV.MPH_TO_MS
    if "highway" in self.map_info:
      begins, ends, mph = self.map_info["highway"]
      if begins <= (driven := self.s - self.engaged_s) < ends:
        info.highwayDistance, info.highwayLimit = ends - driven, mph * CV.MPH_TO_MS
    if self.map_info.get("curves"):
      info.curves = [{"start": start - self.s, "end": end - self.s, "radius": radius, "heading": heading}
                     for start, end, radius, heading in self.road.curves() if end > self.s and start < self.s + 600]
    self.map_pm.send('whiskersMapInfo', message)

  def tick(self):
    pass

  def read_cameras(self):
    pass

  def reset(self):
    pass

  def close(self, reason: str):
    self.exit_event.set()

  # pictures

  def _project(self, xy: np.ndarray, up: np.ndarray | float, k: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    d = xy - self.xy
    c, s = math.cos(self.yaw), math.sin(self.yaw)
    forward, right = d[..., 0] * c + d[..., 1] * s, -d[..., 0] * s + d[..., 1] * c
    z = np.maximum(forward, 0.4)
    return np.stack((k[0, 2] + k[0, 0] * right / z, k[1, 2] + k[1, 1] * (CAMERA_HEIGHT - up) / z), axis=-1), forward

  def _strip(self, image, k, s, left, right, color):
    a, _ = self._project(self.road.at(s, left), 0.0, k)
    b, _ = self._project(self.road.at(s, right), 0.0, k)
    self._fill(image, np.vstack((a, b[::-1])), color)

  @staticmethod
  def _fill(image, points, color):
    cv2.fillPoly(image, [np.round(np.clip(points, -20000, 20000) * 16).astype(np.int32)], color, cv2.LINE_AA, 4)

  @staticmethod
  def _background(k: np.ndarray) -> np.ndarray:
    horizon = int(k[1, 2])
    image = np.empty((DRAW_H, DRAW_W, 3), dtype=np.uint8)
    image[:horizon] = np.linspace((120, 160, 210), (205, 215, 225), horizon)[:, None]
    image[horizon:] = np.linspace((112, 122, 84), (88, 100, 62), DRAW_H - horizon)[:, None]
    return image

  def render(self, camera: str) -> np.ndarray:
    k, image = self.intrinsics[camera], self.backgrounds[camera].copy()
    s = self.s + np.r_[np.linspace(0.5, 40, 40), np.geomspace(42, FAR, 60)]
    shoulder = 1.2 if self.lines else 0.0
    self._strip(image, k, s, -self.lane * 1.5 - shoulder, self.lane / 2 + shoulder, (92, 92, 95))
    for at, side, width, length, shade in self.patches[(self.patches[:, 0] > self.s + 1) & (self.patches[:, 0] < self.s + 70)]:
      self._strip(image, k, np.array([at, at + length]), side, side + width, tuple(int(92 * shade) for _ in range(3)))
    if self.lines:
      self._strip(image, k, s, self.lane / 2 - 0.08, self.lane / 2 + 0.08, (235, 235, 235))
      self._strip(image, k, s, -self.lane * 1.5 - 0.08, -self.lane * 1.5 + 0.08, (235, 200, 60))
    for dash in np.arange(math.ceil(self.s / 12.2) * 12.2 - 12.2, self.s + 150, 12.2) if self.lines else ():
      a, b = max(dash, self.s + 0.5), dash + 3.05
      if b > a:
        self._strip(image, k, np.linspace(a, b, 5), -self.lane / 2 - 0.07, -self.lane / 2 + 0.07, (235, 235, 235))
    near = self.props[(self.props[:, 0] > self.s + 3) & (self.props[:, 0] < self.s + 160)]
    for at, side, width, height, shade in near[np.argsort(-near[:, 0])]:
      base = self.road.at(np.array([at, at]), np.array([side, side + width]))
      low, forward = self._project(base, 0.0, k)
      high, _ = self._project(base, height, k)
      if forward.min() > 2:
        self._fill(image, np.vstack((low, high[::-1])), (int(60 * shade), int(84 * shade), int(48 * shade)))
    if self.lead is not None and self.visible_gap < FAR:
      self._draw_car(image, k)
    return image

  def _draw_car(self, image, k):
    def quad(s, left, right, low, high, color):
      ground = self.road.at(np.array([s, s]), np.array([left, right]))
      a, forward = self._project(ground, low, k)
      b, _ = self._project(ground, high, k)
      if forward.min() > 0.8:
        self._fill(image, np.vstack((a, b[::-1])), color)

    back, half = self.lead_s, CAR_WIDTH / 2
    self._strip(image, k, np.array([back - 0.1, back + CAR_LENGTH]), -half - 0.1, half + 0.1, (35, 35, 38))  # shadow
    quad(back + CAR_LENGTH, -half, half, 0.25, 0.9, (70, 74, 82))
    quad(back + 1.2, -half * 0.8, half * 0.8, 0.8, CAR_HEIGHT, (40, 46, 56))
    quad(back, -half, half, 0.28, 1.0, (150, 154, 162))
    quad(back + 0.4, -half * 0.8, half * 0.8, 1.0, CAR_HEIGHT, (52, 60, 72))
    quad(back, -half, half, 0.22, 0.36, (40, 40, 44))
    lit = (255, 40, 30) if self.lead_v < 0.5 else (170, 22, 22)
    for side in (-1, 1):
      quad(back - 0.02, *sorted((side * half * 0.98, side * half * 0.62)), 0.68, 0.86, lit)
      quad(back - 0.02, *sorted((side * half * 0.95, side * half * 0.7)), 0.0, 0.3, (18, 18, 20))
    quad(back - 0.02, -0.26, 0.26, 0.5, 0.63, (225, 225, 220))


def fast_nv12(rgb: np.ndarray) -> bytes:
  """A half-size RGB picture to a full-size frame in the NV12 layout camerad uses."""
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
  h, w = rgb.shape[:2]
  i420 = cv2.cvtColor(rgb, cv2.COLOR_RGB2YUV_I420)
  stride, y_height, _, size = get_nv12_info(W, H)
  out = np.zeros(size, dtype=np.uint8)
  out[:stride * H].reshape(H, stride)[:, :W] = cv2.resize(i420[:h], (W, H), interpolation=cv2.INTER_LINEAR)
  chroma = i420[h:].reshape(2, h // 2, w // 2)
  uv = out[stride * y_height:stride * (y_height + H // 2)].reshape(H // 2, stride)
  for c in range(2):
    uv[:, c:W:2] = cv2.resize(chroma[c], (W // 2, H // 2), interpolation=cv2.INTER_NEAREST)
  return out.tobytes()


class SimpleBridge(SimulatorBridge):
  def __init__(self, sonata: bool = False, radar_wiring: str = "stock", radar_points: bool = True, car_model: str = "simple",
               seed: int | None = None, **world):
    super().__init__(True, False)
    self.world_args = world | {"sonata": sonata}
    self.sonata, self.radar_wiring, self.radar_points = sonata, radar_wiring, radar_points
    self.car_model, self.seed = car_model, seed
    self.test_run = True

  def spawn_world(self, q):
    from openpilot.tools.sim.lib.camerad import Camerad
    Camerad.rgb_to_yuv = lambda _self, rgb: fast_nv12(rgb)
    world = SimpleWorld(q, **self.world_args)
    if self.sonata:
      from openpilot.tools.sim.bridge import common
      from openpilot.tools.whiskers.sonata_car import SonataCar
      world.car = SonataCar(world, self.radar_wiring, radar_points=self.radar_points, car_model=self.car_model, seed=self.seed)
      common.SimulatedCar = lambda: world.car
    return world


assert ModelConstants.MODEL_RUN_FREQ == 20
