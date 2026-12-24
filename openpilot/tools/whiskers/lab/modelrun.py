"""Run a driving model, and if asked the planner, over a recorded minute, as modeld, radard and plannerd would.

The model sees the recorded pictures through the same warps as on the device, and its outputs go through modeld's own fill_model_msg, radard's RadarD
and plannerd's LongitudinalPlanner. It is open loop: the car in the recording drives as it drove, whatever the model says.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from opendbc.car.structs import car as car_structs
from openpilot.cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.driver import Warp

NO_CRUISE_LIMIT = 145.0  # km/h. The replay asks what the model and the leads do, not what the set speed does


@dataclass
class Step:
  t: float  # seconds into the minute
  v_ego: float
  outputs: dict
  car: object  # carState
  car_curvature: float
  model: object = None  # modelV2 as the device would have published it
  radar: object = None
  a_target: float = 0.0
  should_stop: bool = False
  plan_speeds: np.ndarray | None = None
  curvature: float = 0.0  # what the model asks of the steering
  accel: float = 0.0  # and of gas and brake


def camera_of(messages: list):
  """The device's cameras, as modeld picks them."""
  device = next((str(m.deviceState.deviceType) for m in messages if m.which() == "deviceState"), None) or \
      next((str(m.initData.deviceType) for m in messages if m.which() == "initData"), "tizi")
  sensor = next((str(m.narrowRoadCameraState.sensor) for m in messages if m.which() == "narrowRoadCameraState"), "ar0231")
  return DEVICE_CAMERAS.get((device, sensor)) or DEVICE_CAMERAS[("tici", "ar0231")]


def scaled(intrinsics: np.ndarray, camera, width: int, height: int) -> np.ndarray:
  """The same camera recorded at another size, as qcamera.ts is."""
  return np.diag([width / camera.width, height / camera.height, 1.0]) @ intrinsics


class Pictures:
  """The model's two inputs, frame by frame, from a minute's video."""

  def __init__(self, minute: library.Minute, cameras, rpy: np.ndarray):
    road = minute.video.get("road") or minute.video.get("small")
    if road is None:
      raise ValueError(f"no road video in {minute.folder}")
    wide = minute.video.get("wide") if "road" in minute.video else None
    self.rpy = rpy
    self.small = "road" not in minute.video
    self.road = self._open(road, cameras.narrow_road, False)
    # without the wide camera both inputs come from the narrow one, as modeld does on a device that has only one
    self.wide = self._open(wide, cameras.wide_road, True) if wide else None
    self.narrow_as_wide = None
    if self.wide is None:
      w, h = library.video_size(road)
      self.narrow_as_wide = Warp(rpy, scaled(cameras.narrow_road.intrinsics, cameras.narrow_road, w, h), True, w, h)

  def _open(self, path: Path, camera, wide: bool):
    w, h = library.video_size(path)
    return Warp(self.rpy, scaled(camera.intrinsics, camera, w, h), wide, w, h), library.planes(path)

  def __iter__(self) -> Iterator[np.ndarray]:
    warp, frames = self.road
    for planes in frames:
      main = warp(*planes)
      if self.wide is None:
        yield np.stack((main, self.narrow_as_wide(*planes)))
        continue
      other = next(self.wide[1], None)
      if other is None:
        return
      yield np.stack((main, self.wide[0](*other)))


class Planner:
  """radard and plannerd on the model's output, with openpilot in charge of gas and brake the whole time."""

  def __init__(self, CP):
    from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
    from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
    from openpilot.selfdrive.controls.radard import RadarD
    CP = CP.as_builder()
    CP.openpilotLongitudinalControl = True
    self.radard = RadarD(CP.radarDelay)
    self.planner = LongitudinalPlanner(CP)
    self.data = {s: log.Event.new_message().init(s) for s in ("carState", "selfdriveState", "controlsState", "vehicleParameters", "radarTracks")}
    self.data["selfdriveState"].enabled = True
    self.data["controlsState"].longControlState = LongCtrlState.pid
    self.frame = 0
    self.seen, self.alive = {"modelV2": False, "radarTracks": False}, {"radarTracks": True}
    self.recv_frame = {"carState": 0}
    self.logMonoTime = {"modelV2": 0}

  def __getitem__(self, name: str):
    return self.data[name]

  def all_checks(self) -> bool:
    return True

  def feed(self, msg) -> None:
    kind = msg.which()
    if kind == "carState":
      car = msg.carState.as_builder()
      car.vCruise = NO_CRUISE_LIMIT
      self.data[kind] = car
    elif kind == "selfdriveState":
      self.data[kind].personality = msg.selfdriveState.personality
    elif kind in ("vehicleParameters", "radarTracks"):
      self.data[kind] = getattr(msg, kind)
      self.seen[kind] = True

  def update(self, model_msg) -> tuple[object, float, bool, np.ndarray]:
    self.frame += 1
    self.data["modelV2"] = model_msg.modelV2
    self.seen["modelV2"], self.recv_frame["carState"], self.logMonoTime["modelV2"] = True, self.frame, model_msg.logMonoTime
    self.radard.update(self, self.data["radarTracks"])
    self.data["radarState"] = self.radard.radar_state
    self.planner.update(self)
    return self.data["radarState"], float(self.planner.output_a_target), bool(self.planner.output_should_stop), self.planner.v_desired_trajectory.copy()


class Replay:
  """One drive through one model. `model` is lab/driver.py's OnnxDriver, or anything with its step()."""

  def __init__(self, model, plan: bool = False):
    self.model, self.plan = model, plan

  def run(self, minute: library.Minute, messages: list | None = None) -> Iterator[Step]:
    from openpilot.selfdrive.modeld.fill_model_msg import PublishState, fill_model_msg
    from openpilot.selfdrive.modeld.modeld import LAT_SMOOTH_SECONDS, LONG_SMOOTH_SECONDS, get_action_from_model
    if messages is None:
      messages = list(LogReader(str(minute.log), sort_by_time=True))
    CP = next((m.carParams for m in messages if m.which() == "carParams"), None)
    if CP is None:
      raise ValueError(f"no carParams in {minute.log}")
    calibrated = [np.array(m.extrinsicsCalibration.rpyCalib) for m in messages
                  if m.which() == "extrinsicsCalibration" and len(m.extrinsicsCalibration.rpyCalib) == 3]
    pictures = iter(Pictures(minute, camera_of(messages), calibrated[-1] if calibrated else np.zeros(3)))
    frames = [m for m in messages if m.which() == "narrowRoadEncodeIdx"] or [m for m in messages if m.which() == "narrowRoadCameraState"]
    if not frames:
      raise ValueError(f"no camera frames in {minute.log}")
    frame_times = [m.logMonoTime for m in frames]

    lat_action_t = CP.steerActuatorDelay + LAT_SMOOTH_SECONDS + 1.5 * DT_MDL
    long_action_t = CP.longitudinalActuatorDelay + LONG_SMOOTH_SECONDS + 1.5 * DT_MDL
    planner = Planner(CP) if self.plan else None
    previous = log.ModelDataV2.Action()
    publish = PublishState()
    car, curvature, traffic, start = car_structs.CarState.new_message(), 0.0, (1.0, 0.0), frame_times[0]
    pending = 0
    for msg in messages:
      kind = msg.which()
      if kind == "carState":
        car = msg.carState
      elif kind == "controlsState":
        curvature = msg.controlsState.curvature
      elif kind == "driverMonitoringState" and msg.driverMonitoringState.isRHD:
        traffic = (0.0, 1.0)
      if planner is not None:
        planner.feed(msg)
      while pending < len(frame_times) and msg.logMonoTime >= frame_times[pending]:
        images = next(pictures, None)
        if images is None:
          return
        v_ego = max(car.vEgo, 0.0)
        outputs = self.model.step(images, (lat_action_t, long_action_t), traffic)
        previous.desiredCurvature = curvature  # the model doesn't steer here: modeld smooths from the car's own curvature then
        action = get_action_from_model(outputs, previous, lat_action_t, long_action_t, v_ego)
        previous = action
        step = Step((frame_times[pending] - start) * 1e-9, v_ego, outputs, car, curvature)
        if planner is not None:
          import openpilot.cereal.messaging as messaging
          model_msg = messaging.new_message("modelV2")
          fill_model_msg(model_msg, outputs, action, publish, pending, pending, pending, 0.0, frame_times[pending], 0.0, True)
          step.model = model_msg.modelV2
          step.radar, step.a_target, step.should_stop, step.plan_speeds = planner.update(model_msg)
        step.curvature, step.accel = float(action.desiredCurvature), float(action.desiredAcceleration)
        pending += 1
        yield step


def load_model(path: Path | str):
  from openpilot.tools.whiskers.lab.driver import OnnxDriver
  return OnnxDriver(str(path))
