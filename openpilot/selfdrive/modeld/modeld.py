#!/usr/bin/env python3
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, cast
import base64
import ctypes
import gc
from functools import cached_property
import os
os.environ['GMMU'] = '0' # for chestnut fast loading, noop for qcom
os.environ.setdefault('AM_POWER_LIMIT', '100')
from tinygrad.device import Buffer, Device
from tinygrad.dtype import DType, dtypes
from tinygrad.engine.realize import run_linear
from tinygrad.tensor import Tensor
from tinygrad.helpers import round_up
from tinygrad.uop.ops import UOp
if TYPE_CHECKING:
  from tinygrad.runtime.ops_amd import AMDDevice
import math
import pickle
import threading
import time
import numpy as np
import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.cereal.messaging import PubMaster, SubMaster
from openpilot.cereal.services import SERVICE_LIST
from openpilot.cereal.visionipc import VisionStreamType
from msgq.visionipc import VisionIpcClient, VisionBuf
from opendbc.car.car_helpers import get_demo_car_params
from openpilot.common.swaglog import cloudlog
from openpilot.common.params import Params
from openpilot.common.hardware import COMMA_HARDWARE
from openpilot.common.hardware.usb import cable_connected, usb_host_connected
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import config_realtime_process, DT_MDL
from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
from openpilot.common.transformations.model import get_warp_matrix
from openpilot.selfdrive.controls.lib.drive_helpers import get_accel_from_plan, should_stop, smooth_value, get_curvature_from_plan
from openpilot.selfdrive.modeld.parse_model_outputs import Parser
from openpilot.selfdrive.modeld.fill_model_msg import fill_model_msg, fill_driving_model_data, fill_pose_msg, PublishState
from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
from openpilot.selfdrive.modeld.helpers import chestnut_present, chestnut_compiled, load_model, wait_for_chestnut
from openpilot.selfdrive.modeld.helpers import knav_path
from openpilot.selfdrive.modeld.nav_inputs import NavInputs
from openpilot.common.git import get_commit
from openpilot.whiskers.camera_warp import CameraWarp
from openpilot.whiskers.lane_change import LaneChangeAssist
from openpilot.whiskers.model_guard import ModelGuard
from openpilot.whiskers.route_turn import TurnDesire
from openpilot.whiskers.signal_at_stop import SignalAtStop
from openpilot.whiskers.models import KNAV, ROUTE_MODELS, STOCK, ModelSelector, drives_the_car, normalize_mode, route_model_for

SEND_RAW_PRED = os.getenv('SEND_RAW_PRED')

NAV_SERVICES = ["navInstruction", "whiskersNavState", "whiskersCarState", "whiskersRoad", "whiskersMapInfo", "whiskersSpeedPlan"]  # WhiskersPilot: optional
LAT_SMOOTH_SECONDS = 0.0
LONG_SMOOTH_SECONDS = 0.3
MIN_LAT_CONTROL_SPEED = 0.3
BIG_MODEL_TIMEOUT = 60


def get_action_from_model(model_output: dict[str, np.ndarray], prev_action: log.ModelDataV2.Action,
                          lat_action_t: float, long_action_t: float, v_ego: float) -> log.ModelDataV2.Action:
  if 'action' not in model_output:
    plan = model_output['plan'][0]
    desired_accel = get_accel_from_plan(plan[:,Plan.VELOCITY][:,0],
                                        plan[:,Plan.ACCELERATION][:,0],
                                        ModelConstants.T_IDXS,
                                        action_t=long_action_t)
    desired_curvature = get_curvature_from_plan(plan[:,Plan.T_FROM_CURRENT_EULER][:,2],
                                                plan[:,Plan.ORIENTATION_RATE][:,2],
                                                ModelConstants.T_IDXS,
                                                v_ego,
                                                lat_action_t)
  else:
    desired_accel = model_output['action'][0,1]
    desired_curvature = model_output['action'][0,0] / (max(2.5, v_ego))**2
  stop = should_stop(v_ego, desired_accel)
  desired_accel = smooth_value(desired_accel, prev_action.desiredAcceleration, LONG_SMOOTH_SECONDS)
  if v_ego > MIN_LAT_CONTROL_SPEED:
    desired_curvature = smooth_value(desired_curvature, prev_action.desiredCurvature, LAT_SMOOTH_SECONDS)
  else:
    desired_curvature = prev_action.desiredCurvature

  return log.ModelDataV2.Action(desiredCurvature=float(desired_curvature),
                                desiredAcceleration=float(desired_accel),
                                shouldStop=bool(stop))


class ChestnutGpuState:
  # GPU metrics require modeld's GPU context
  def __init__(self, pm: PubMaster, big: bool):
    self.pm = pm
    self.big = big
    self.valid = True
    self.sends = 0
    self.metrics = {}

  @cached_property
  def power_limit(self) -> int:
    smu = cast("AMDDevice", Device["AMD"]).iface.dev_impl.smu
    return smu._send_msg(smu.smu_mod.PPSMC_MSG_GetPptLimit, 0, read_back_arg=True, timeout=100)

  def send(self) -> None:
    msg = messaging.new_message('chestnutGpuState')
    state = msg.chestnutGpuState
    self.sends += 1
    if self.big and "AMD" in Device._opened_devices and self.sends % 100 == 1:
      try:
        smu = cast("AMDDevice", Device["AMD"]).iface.dev_impl.smu
        metrics_t = smu.smu_mod.SmuMetricsExternal_t
        smu._send_msg(smu.smu_mod.PPSMC_MSG_TransferTableSmu2Dram, smu.smu_mod.TABLE_SMU_METRICS, timeout=100)
        metrics_buf = bytearray(smu.adev.vram.view(smu.driver_table_paddr, ctypes.sizeof(metrics_t))[:])
        metrics = metrics_t.from_buffer(metrics_buf).SmuMetrics
        self.metrics = {'tempC': metrics.AvgTemperature[smu.smu_mod.TEMP_HOTSPOT],
                        'memoryTempC': metrics.AvgTemperature[smu.smu_mod.TEMP_MEM],
                        'powerDrawW': metrics.AverageSocketPower,
                        'powerLimitW': self.power_limit,
                        'gpuUsagePercent': metrics.AverageGfxActivity,
                        'gpuClockMhz': metrics.AverageGfxclkFrequencyPostDs,
                        'fanSpeedRpm': metrics.AvgFanRpm}
        self.valid = True
      except Exception:
        if self.valid:
          cloudlog.exception("chestnut state read failed")
        self.valid = False
        self.metrics.clear()
    if self.big:
      for k, v in self.metrics.items():
        setattr(state, k, v)

    msg.valid = not self.big or (self.valid and bool(self.metrics))
    self.pm.send('chestnutGpuState', msg)


class FrameMeta:
  frame_id: int = 0
  timestamp_sof: int = 0
  timestamp_eof: int = 0

  def __init__(self, vipc=None):
    if vipc is not None:
      self.frame_id, self.timestamp_sof, self.timestamp_eof = vipc.frame_id, vipc.timestamp_sof, vipc.timestamp_eof


def input_view(buffer: Buffer, shape: tuple[int, ...], dtype: DType, offset: int) -> Tensor:
  view = buffer.view(math.prod(shape) * dtype.itemsize, offset).ensure_allocated()
  return Tensor(UOp.from_buffer(view, dtype)).reshape(shape)


def compile_copy(tensor: Tensor) -> Callable[[], Tensor]:
  fn, externs = Tensor.export(tensor)
  linked = Tensor.link(Tensor.compile(fn), externs)

  def copy():
    run_linear(linked, input_uops=externs, jit=True)
    return tensor
  return copy


class ModelState:
  prev_desire: np.ndarray  # for tracking the rising edge of the pulse
  camera_warp: CameraWarp | None = None  # WhiskersPilot: set before the models are made, and they don't copy the pictures

  def __init__(self, cam_w: int, cam_h: int, chestnut: bool, route_model: str | None = None):
    # WhiskersPilot: route_model is one of ROUTE_MODELS. Whichever it is, everything outside of the loading calls it KNAV
    self.name = 'big' if chestnut else KNAV if route_model in ROUTE_MODELS else STOCK
    jits = load_model(ROUTE_MODELS[route_model].file if route_model in ROUTE_MODELS else 'driving', chestnut)
    self.model_device = jits['input_specs']['new_img'][2]
    self.input_shapes = {name: (shape, np.dtype(dtype)) for name, (shape, dtype, _) in jits['input_specs'].items()}
    self.state_pairs = {name: f'next_{name}' for name in self.input_shapes if f'next_{name}' in jits['metadata']['output_shapes']}
    self.vision_input_names = ('img', 'big_img')
    self.output_slices = pickle.loads(base64.b64decode(jits['metadata']['metadata']['output_slices']))
    self.metadata = dict(jits['metadata']['metadata'])
    # WhiskersPilot: route-conditioned models (k-model) take the mapsd map frame and an Odin maneuver vector
    nav_inputs = NavInputs(self.input_shapes, self.metadata) if {'nav_map', 'navigation'} & set(self.input_shapes) else None
    self.nav: NavInputs | None = nav_inputs

    self.prev_desire = np.zeros(ModelConstants.DESIRE_LEN, dtype=np.float32)
    self.chestnut = chestnut

    stride, y_height, uv_height, _ = get_nv12_info(cam_w, cam_h)
    self.frame_copy_size = stride * (y_height + uv_height)
    self.camera_warp = None if chestnut else type(self).camera_warp  # its own from here on: pack_inputs depends on it
    self.pack_inputs()
    self.run_warp = load_model(f'driving_warp_{cam_w}x{cam_h}', chestnut)['run']
    self.run_model = jits['run']
    self.outputs = {name: Tensor(np.zeros(shape, dtype=dtype), device=device).realize() for name, (shape, dtype, device) in jits['output_specs'].items()}
    self.copy_outputs = compile_copy(self.outputs['outputs'].to('CPU'))
    self.parser = Parser()

  def pack_inputs(self) -> None:
    # Pack host inputs into one upload to reduce USB transfer overhead for the eGPU.
    self.input_queues = {name: Tensor(np.zeros(shape, dtype=dtype), device=self.model_device).realize()
                         for name, (shape, dtype) in self.input_shapes.items() if name in self.state_pairs}
    shapes = {'tfm': (2, 3, 3)} | {name: shape for name, (shape, _) in self.input_shapes.items()
                                   if name not in self.state_pairs and name != 'new_img'}
    npy_size = sum(round_up(math.prod(shape) * 4, 128) for shape in shapes.values())
    copied = 2 if self.camera_warp is None else 0
    self.packed_input = np.zeros(npy_size + copied * self.frame_copy_size, dtype=np.uint8)
    self.input_host = Tensor(self.packed_input, device='NPY')
    self.input_device = self.input_host.to(self.model_device)
    self.copy_inputs = compile_copy(self.input_device)
    self.copy_inputs()
    self.npy = {}
    offset = 0
    for name, shape in shapes.items():
      self.npy[name] = np.ndarray(shape, dtype=np.float32, buffer=self.packed_input, offset=offset)
      self.input_queues[name] = input_view(self.input_device._buffer(), shape, dtypes.float32, offset)
      offset += round_up(self.npy[name].nbytes, 128)
    self.warp_inputs = {'M_inv': self.input_queues.pop('tfm')}
    if self.camera_warp is None:
      self.frames = self.packed_input[npy_size:].reshape(2, self.frame_copy_size)
      self.warp_inputs['input_frame'] = input_view(self.input_device._buffer(), self.frames.shape, dtypes.uint8, npy_size)

  def slice_outputs(self, model_outputs: np.ndarray, output_slices: dict[str, slice]) -> dict[str, np.ndarray]:
    return {k: model_outputs[np.newaxis, v] for k,v in output_slices.items()}

  def run(self, bufs: Mapping[str, VisionBuf | np.ndarray], transforms: dict[str, np.ndarray],
          inputs: dict[str, np.ndarray], after_enqueue: Callable[[], None] | None = None) -> dict[str, np.ndarray]:
    for i, key in enumerate(self.vision_input_names):
      if self.camera_warp is None:
        np.copyto(self.frames[i], np.frombuffer(bufs[key].data, dtype=np.uint8, count=self.frame_copy_size))
      self.npy['tfm'][i] = transforms[key]

    # Model decides when action is completed, so desire input is just a pulse triggered on rising edge
    inputs['desire_pulse'][0] = 0
    self.npy['desire'][:] = np.where(inputs['desire_pulse'] - self.prev_desire > .99, inputs['desire_pulse'], 0)
    self.prev_desire[:] = inputs['desire_pulse']
    self.npy['traffic_convention'][:] = inputs['traffic_convention']
    self.npy['action_t'][:] = inputs['action_t']
    for name in ('nav_map', 'navigation'):
      if name in self.npy:
        value = inputs.get(name)
        if value is None:
          self.npy[name].fill(0.0)
        else:
          self.npy[name][:] = value

    self.copy_inputs()
    if self.camera_warp is None:
      self.input_queues['new_img'] = self.run_warp(**self.warp_inputs)
    else:
      self.input_queues['new_img'] = self.camera_warp(*(bufs[key].data for key in self.vision_input_names), **self.warp_inputs)
    self.run_model(output_buffers=self.outputs, **self.input_queues)
    if self.chestnut and (err := Device[cast(str, self.outputs['outputs'].device)].error_state.host.view(fmt='q')[0]):
      raise RuntimeError(f"chestnut failed with {err}")
    if after_enqueue is not None:
      after_enqueue()
    model_output = self.copy_outputs().numpy()[0]
    if self.chestnut and not np.all(np.isfinite(model_output)):
      raise RuntimeError("model output not finite")
    for name, next_name in self.state_pairs.items():
      self.input_queues[name], self.outputs[next_name] = self.outputs[next_name], self.input_queues[name]
    outputs_dict = self.parser.parse_outputs(self.slice_outputs(model_output, self.output_slices))

    if SEND_RAW_PRED:
      outputs_dict['raw_pred'] = model_output.copy()
    return outputs_dict

  def warmup(self) -> None:
    dummy_frames = {k: np.zeros(self.frame_copy_size, dtype=np.uint8) for k in self.vision_input_names}
    eye = np.eye(3, dtype=np.float32)
    dims = {'desire_pulse': ModelConstants.DESIRE_LEN, 'traffic_convention': 2, 'action_t': 2}
    self.run(dummy_frames, dict.fromkeys(self.vision_input_names, eye), {k: np.zeros(v, dtype=np.float32) for k, v in dims.items()})
    self.reset()

  def reset(self) -> None:
    """Drop all temporal context, as at startup. Required whenever this model takes over from another one."""
    self.packed_input[:] = 0
    for key in self.state_pairs:
      # assign(0) would compile a kernel
      buf = self.input_queues[key]._buffer()
      buf.copy_from(Tensor(np.zeros(buf.nbytes, dtype=np.uint8), device='NPY')._buffer())
    self.prev_desire[:] = 0
    if self.nav is not None:
      self.nav.reset()


if not COMMA_HARDWARE and os.getenv("WHISKERS_PC_ONNX"):
  # WhiskersPilot: real-time inference on a PC GPU for simulation and replay
  from openpilot.tools.whiskers.lab.ort_model import OrtModelState as ModelState  # type: ignore[no-redef]


def load_knav(cam_w: int, cam_h: int, mode: str, route_model: str = KNAV) -> tuple[ModelState | None, str]:
  """A route-conditioned k-model, or None and why it is unavailable."""
  if mode == STOCK:
    return None, "disabled (driving model set to stock)"
  path = knav_path(route_model)
  if not path.is_file():
    return None, "not built"
  if path.stat().st_size < 1024:  # the build leaves a note instead of the model when it can't compile it
    return None, path.read_text(errors="replace").strip() or "not built"
  try:
    knav = ModelState(cam_w, cam_h, False, route_model)
  except Exception as e:
    cloudlog.exception("k-model load failed")
    return None, f"load failed: {e}"[:200]
  if knav.nav is None:
    return None, "model has no navigation inputs"
  return knav, ""


def load_route_model(cam_w: int, cam_h: int, mode: str, params: Params) -> tuple[ModelState | None, str, ModelGuard, str, str]:
  """The route model the mode wants, or else the standard one. Returns it (or None), why there is none, its crash guard,
  which one it is and why it isn't the wanted one."""
  commit, choice_error = get_commit(), ""
  wanted = route_model_for(mode)
  for name in dict.fromkeys((wanted, KNAV)):
    guard = ModelGuard(params, commit, name)  # a k-model that takes modeld down with it doesn't get to do it twice
    if guard.blocked and mode != STOCK:
      model, error = None, guard.blocked
    else:
      guard.arm()
      model, error = load_knav(cam_w, cam_h, mode, name)
      guard.disarm()
    if model is not None or mode == STOCK:
      break
    if name == wanted != KNAV:
      choice_error = error
      cloudlog.error(f"{name} unavailable, using the standard route model: {error}")
  return model, error, guard, name, choice_error


def send_model_state(pm: PubMaster, model: ModelState, selector: ModelSelector, mode: str, knav_error: str,
                     pending: str, instruction_valid: bool) -> None:
  msg = messaging.new_message('whiskersModelState', valid=True)
  st = msg.whiskersModelState
  st.activeModel = model.name
  st.requestedMode = mode
  st.knavAvailable = selector.knav_available
  st.knavError = knav_error
  st.pendingModel = pending
  st.switchCount = selector.switch_count
  nav = model.nav
  st.navMapValid = bool(nav is not None and nav.map_valid)
  st.navInstructionValid = bool(instruction_valid)
  st.routeConditioned = bool(nav is not None and nav.map_valid and instruction_valid)
  st.navOdinType = nav.odin_type if nav is not None else -1
  st.navDistanceInput = nav.distance_input if nav is not None else 0.0
  pm.send('whiskersModelState', msg)


def run_modeld(demo=False):
  cloudlog.warning("modeld init")

  # a cable is a chestnut on its way, unless a USB host is on it
  CHESTNUT = chestnut_compiled() and (chestnut_present() or (cable_connected() and not usb_host_connected()))
  if CHESTNUT:
    from tinygrad.runtime.ops_amd import AMDDevice
    AMDDevice.wait_timeout_ms = 3000
  params = Params()
  params.put_bool("ChestnutLoading", CHESTNUT)
  params.remove("ChestnutActive")

  gc.disable()

  # visionipc clients
  while True:
    available_streams = VisionIpcClient.available_streams("camerad", block=False)
    if available_streams:
      use_extra_client = VisionStreamType.VISION_STREAM_WIDE_ROAD in available_streams and VisionStreamType.VISION_STREAM_NARROW_ROAD in available_streams
      main_wide_camera = VisionStreamType.VISION_STREAM_NARROW_ROAD not in available_streams
      break
    time.sleep(.1)

  vipc_client_main_stream = VisionStreamType.VISION_STREAM_WIDE_ROAD if main_wide_camera else VisionStreamType.VISION_STREAM_NARROW_ROAD
  vipc_client_main = VisionIpcClient("camerad", vipc_client_main_stream, True)
  vipc_client_extra = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_WIDE_ROAD, False)
  cloudlog.warning(f"vision stream set up, main_wide_camera: {main_wide_camera}, use_extra_client: {use_extra_client}")

  while not vipc_client_main.connect(False):
    time.sleep(0.1)
  while use_extra_client and not vipc_client_extra.connect(False):
    time.sleep(0.1)

  cam_w, cam_h = vipc_client_main.width, vipc_client_main.height
  assert cam_w is not None and cam_h is not None
  cloudlog.warning(f"connected main cam with buffer size: {vipc_client_main.buffer_len} ({cam_w} x {cam_h})")
  if use_extra_client:
    cloudlog.warning(f"connected extra cam with buffer size: {vipc_client_extra.buffer_len} ({vipc_client_extra.width} x {vipc_client_extra.height})")

  st = time.monotonic()
  cloudlog.warning("loading model")
  model = None
  if CHESTNUT:
    big_model = None
    def load_big():
      nonlocal big_model
      try:
        wait_for_chestnut()
        m = ModelState(cam_w, cam_h, True)
        m.warmup()
        big_model = m
      except Exception:
        cloudlog.exception("big model load failed")
    loader = threading.Thread(target=load_big, daemon=True)
    loader.start()
    loader.join(BIG_MODEL_TIMEOUT)
    model = big_model
    if model is None and not params.get_bool("ChestnutRetry"):
      # a crank can cut the chestnut power during the load, retry once with an onroad cycle
      cloudlog.error("big model load failed, cycling onroad to retry")
      params.put_bool("ChestnutRetry", True)
      params.put_bool("OnroadCycleRequested", True)
    else:
      params.put_bool("ChestnutActive", model is not None)

  ModelState.camera_warp = CameraWarp.load(cam_w, cam_h) if use_extra_client else None  # it needs two buffers
  cloudlog.warning(f"the pictures are {'copied' if ModelState.camera_warp is None else 'read where the camera puts them'}")
  small_model = ModelState(cam_w, cam_h, False) if model is None or CHESTNUT else None
  if model is None:
    model = small_model
  assert model is not None
  params.put_bool("ChestnutLoading", False)

  # WhiskersPilot: route-conditioned driving with comma's k-model, chosen by WhiskersDrivingModel
  driving_mode = normalize_mode(params.get("WhiskersDrivingModel"))
  if model.chestnut:
    knav_model, knav_error, guard, route_model, choice_error = None, "big model active", ModelGuard(params, get_commit()), KNAV, ""
  else:
    knav_model, knav_error, guard, route_model, choice_error = load_route_model(cam_w, cam_h, driving_mode, params)
  # mapsd draws the map headed as this model was trained with
  heading_window = ROUTE_MODELS[route_model].heading_window
  if knav_model is not None:
    heading_window = float(knav_model.metadata.get("nav_heading_half_window", heading_window))
  selector = ModelSelector(driving_mode, knav_model is not None, initial_route_active=params.get("NavDestination") is not None)
  local_models = {STOCK: small_model, KNAV: knav_model}
  if not model.chestnut:
    model = local_models[selector.active]
    assert model is not None
  params.put("WhiskersModelStatus", {"mode": driving_mode, "knav_available": knav_model is not None, "knav_error": knav_error,
                                     "initial_model": model.name, "route_model": route_model, "choice_error": choice_error,
                                     "heading_window": heading_window}, block=True)
  knav_note = 'available' if knav_model is not None else 'unavailable: ' + knav_error
  cloudlog.warning(f"models loaded in {time.monotonic() - st:.1f}s, modeld starting with {model.name} (mode {driving_mode}, k-model {knav_note})")

  config_realtime_process(7, 54)

  # messaging
  pub_socks = ["modelV2", "drivingModelData", "cameraOdometry", "whiskersModelState", "whiskersLaneChange"] + (["chestnutGpuState"] if CHESTNUT else [])
  pm = PubMaster(pub_socks)
  sm = SubMaster(["deviceState", "carState", "narrowRoadCameraState", "extrinsicsCalibration", "driverMonitoringState",
                  "carControl", "controlsState", "lateralDelay", *NAV_SERVICES],
                 ignore_alive=NAV_SERVICES, ignore_avg_freq=NAV_SERVICES, ignore_valid=NAV_SERVICES)

  publish_state = PublishState()
  params = Params()
  chestnut_state = ChestnutGpuState(pm, model.chestnut) if CHESTNUT else None

  # setup filter to track dropped frames
  frame_dropped_filter = FirstOrderFilter(0., 10., 1. / ModelConstants.MODEL_RUN_FREQ)
  frame_id = 0
  last_vipc_frame_id = 0
  run_count = 0

  model_transform_main = np.zeros((3, 3), dtype=np.float32)
  model_transform_extra = np.zeros((3, 3), dtype=np.float32)
  extrinsics_calibration_seen = False
  buf_main, buf_extra = None, None
  meta_main = FrameMeta()
  meta_extra = FrameMeta()

  if demo:
    CP = get_demo_car_params()
  else:
    CP = messaging.log_from_bytes(params.get("CarParams", block=True), car.CarParams)
  cloudlog.info("modeld got CarParams: %s", CP.brand)

  # TODO this needs more thought, use .2s extra for now to estimate other delays
  # TODO Move smooth seconds to action function
  long_delay = CP.longitudinalActuatorDelay + LONG_SMOOTH_SECONDS
  prev_action = log.ModelDataV2.Action()

  DH = LaneChangeAssist(CP, params)  # WhiskersPilot: upstream's DesireHelper, unless one of the lane change settings is on
  turn_desire = TurnDesire(params)  # WhiskersPilot: turns of the route
  signal_at_stop = SignalAtStop(params)  # WhiskersPilot
  last_model = None

  while True:
    # Keep receiving frames until we are at least 1 frame ahead of previous extra frame
    while meta_main.timestamp_sof < meta_extra.timestamp_sof + 25000000:
      buf_main = vipc_client_main.recv()
      meta_main = FrameMeta(vipc_client_main)
      if buf_main is None:
        break

    if buf_main is None:
      cloudlog.debug("vipc_client_main no frame")
      continue

    if use_extra_client:
      # Keep receiving extra frames until frame id matches main camera
      while True:
        buf_extra = vipc_client_extra.recv()
        meta_extra = FrameMeta(vipc_client_extra)
        if buf_extra is None or meta_main.timestamp_sof < meta_extra.timestamp_sof + 25000000:
          break

      if buf_extra is None:
        cloudlog.debug("vipc_client_extra no frame")
        continue

      if abs(meta_main.timestamp_sof - meta_extra.timestamp_sof) > 10000000:
        cloudlog.error(f"frames out of sync! main: {meta_main.frame_id} ({meta_main.timestamp_sof / 1e9:.5f}),\
                         extra: {meta_extra.frame_id} ({meta_extra.timestamp_sof / 1e9:.5f})")

    else:
      # Use single camera
      buf_extra = buf_main
      meta_extra = meta_main

    sm.update(0)
    desire = DH.desire
    is_rhd = sm["driverMonitoringState"].isRHD
    frame_id = sm["narrowRoadCameraState"].frameId
    v_ego = max(sm["carState"].vEgo, 0.)
    lat_delay = sm["lateralDelay"].lateralDelay + LAT_SMOOTH_SECONDS
    if sm.updated["extrinsicsCalibration"] and sm.seen['narrowRoadCameraState'] and sm.seen['deviceState']:
      device_from_calib_euler = np.array(sm["extrinsicsCalibration"].rpyCalib, dtype=np.float32)
      dc = DEVICE_CAMERAS[(str(sm['deviceState'].deviceType), str(sm['narrowRoadCameraState'].sensor))]
      main_intrinsics = dc.wide_road.intrinsics if main_wide_camera else dc.narrow_road.intrinsics
      model_transform_main = get_warp_matrix(device_from_calib_euler, main_intrinsics, False).astype(np.float32)
      has_wide_camera = use_extra_client or main_wide_camera
      extra_intrinsics = dc.wide_road.intrinsics if has_wide_camera else dc.narrow_road.intrinsics
      model_transform_extra = get_warp_matrix(device_from_calib_euler, extra_intrinsics, True).astype(np.float32)
      extrinsics_calibration_seen = True

    traffic_convention = np.zeros(2)
    traffic_convention[int(is_rhd)] = 1

    vec_desire = np.zeros(ModelConstants.DESIRE_LEN, dtype=np.float32)
    if desire >= 0 and desire < ModelConstants.DESIRE_LEN:
      vec_desire[desire] = 1

    # tracked dropped frames
    vipc_dropped_frames = max(0, meta_main.frame_id - last_vipc_frame_id - 1)
    frames_dropped = frame_dropped_filter.update(min(vipc_dropped_frames, 10))
    if run_count < 10: # let frame drops warm up
      frame_dropped_filter.x = 0.
      frames_dropped = 0.
    run_count = run_count + 1

    frame_drop_ratio = frames_dropped / (1 + frames_dropped)

    bufs = {name: buf_extra if 'big' in name else buf_main for name in model.vision_input_names}
    transforms = {name: model_transform_extra if 'big' in name else model_transform_main for name in model.vision_input_names}
    frame_delay = DT_MDL # compensate for time passed since the frame was captured: current_time - timestamp_eof is 50ms on average
    action_delay = DT_MDL / 2 # middle of the interval between model output (current state) and next frame (expected state)
    lat_action_t = lat_delay + frame_delay + action_delay
    long_action_t = long_delay + frame_delay + action_delay
    inputs: dict[str, np.ndarray] = {
      'desire_pulse': vec_desire,
      'traffic_convention': traffic_convention,
      'action_t': np.array([lat_action_t, long_action_t], dtype=np.float32),
    }

    # WhiskersPilot: pick the driving model (switches only while it doesn't move the car) and feed route inputs to the k-model
    route_active = bool(sm.valid['navInstruction'] and sm.alive['navInstruction'])
    selection = None
    if not model.chestnut:
      selection = selector.update(route_active, drives_the_car(sm['carControl'], sm['carState'], CP.openpilotLongitudinalControl), time.monotonic(),
                                  ended=lambda: params.get("NavDestination") is None)
      if selection.switched:
        new_model = local_models[selection.active]
        assert new_model is not None
        if new_model.name != KNAV:
          guard.disarm()
        new_model.reset()
        cloudlog.warning(f"switching driving model {model.name} -> {new_model.name} (route active: {route_active})")
        model = new_model
        run_count = 0
        bufs = {name: buf_extra if 'big' in name else buf_main for name in model.vision_input_names}
        transforms = {name: model_transform_extra if 'big' in name else model_transform_main for name in model.vision_input_names}
    instruction_valid = model.nav.update(sm, inputs, vec_desire) if model.nav is not None else False
    # WhiskersPilot: after the map hides what upstream asks for
    turn = turn_desire.update(sm, last_model, sm['carControl'].latActive, instruction_valid, DH.signal_ours)
    if turn != log.Desire.none and desire == log.Desire.none:
      vec_desire[turn] = 1
    if run_count % 10 == 0:
      send_model_state(pm, model, selector, driving_mode, knav_error, selection.pending if selection is not None else "", instruction_valid)

    if model.name == KNAV:
      guard.arm()
    mt1 = time.perf_counter()
    try:
      send_chestnut = (chestnut_state is not None and
                       run_count % round(ModelConstants.MODEL_RUN_FREQ / SERVICE_LIST['chestnutGpuState'].frequency) == 0)
      model_output = model.run(bufs, transforms, inputs, chestnut_state.send if send_chestnut else None)
    except Exception:
      if model.name == KNAV and small_model is not None:
        # WhiskersPilot: a failing k-model falls back to the stock model for the rest of the drive
        cloudlog.exception("k-model failed, falling back to the stock model")
        knav_error = "runtime failure, fell back to stock"
        selector.mark_knav_failed()
        guard.disarm()
        selector.active = STOCK
        small_model.reset()
        model = small_model
        run_count = -1  # report it with the very next frame, so selfdrived can alert the driver
        model_output = None
      elif not model.chestnut:
        raise
      else:
        # fallback to small model
        cloudlog.exception("big model failed, fall back to small")
        params.put_bool("ChestnutActive", False)
        model = small_model
        assert model is not None
        if chestnut_state is not None:
          chestnut_state.big = False
        run_count = 0
        model_output = None
    mt2 = time.perf_counter()
    model_execution_time = mt2 - mt1
    if model.name == KNAV and model_output is not None:
      guard.ran()
    if COMMA_HARDWARE and model_output is not None and run_count > 20 and selector.note_execution_time(model_execution_time):
      knav_error = "too slow on this device"
      cloudlog.error(f"k-model can't hold the frame rate ({model_execution_time * 1e3:.0f} ms), returning to the stock model")

    if model_output is not None:
      modelv2_send = messaging.new_message('modelV2')
      drivingdata_send = messaging.new_message('drivingModelData')
      posenet_send = messaging.new_message('cameraOdometry')

      if not sm['carControl'].latActive:
        prev_action.desiredCurvature = sm['controlsState'].curvature
      action = get_action_from_model(model_output, prev_action, lat_action_t, long_action_t, v_ego)
      prev_action = action
      fill_model_msg(modelv2_send, model_output, action,
                     publish_state, meta_main.frame_id, meta_extra.frame_id, frame_id,
                     frame_drop_ratio, meta_main.timestamp_eof, model_execution_time, extrinsics_calibration_seen)
      modelv2_send.modelV2.big = model.chestnut

      desire_state = modelv2_send.modelV2.meta.desireState
      l_lane_change_prob = desire_state[log.Desire.laneChangeLeft]
      r_lane_change_prob = desire_state[log.Desire.laneChangeRight]
      lane_change_prob = l_lane_change_prob + r_lane_change_prob
      last_model = modelv2_send.modelV2
      # WhiskersPilot
      changing = DH.lane_change_state == log.LaneChangeState.laneChangeStarting
      DH.signal_for_turn = signal_at_stop.update(sm, modelv2_send.modelV2, turn_desire.for_turn(sm['carState']), changing)
      DH.update(sm['carState'], sm['carControl'].latActive, lane_change_prob, modelv2_send.modelV2, sm)
      modelv2_send.modelV2.meta.laneChangeState = DH.lane_change_state
      modelv2_send.modelV2.meta.laneChangeDirection = DH.lane_change_direction

      fill_driving_model_data(drivingdata_send, modelv2_send, model_output)
      fill_pose_msg(posenet_send, model_output, meta_main.frame_id, vipc_dropped_frames, meta_main.timestamp_eof, extrinsics_calibration_seen)
      if DH.settings.any or turn_desire.tries or turn_desire.finishes:  # before modelV2, which selfdrived shows it with
        lane_change_send = messaging.new_message('whiskersLaneChange', valid=True)
        DH.fill(lane_change_send.whiskersLaneChange)
        lane_change_send.whiskersLaneChange.turnOurs, lane_change_send.whiskersLaneChange.turnWaits = turn_desire.takes, turn_desire.waits
        lane_change_send.whiskersLaneChange.turnFinish = turn_desire.finish
        pm.send('whiskersLaneChange', lane_change_send)
      pm.send('modelV2', modelv2_send)
      pm.send('drivingModelData', drivingdata_send)
      pm.send('cameraOdometry', posenet_send)
    last_vipc_frame_id = meta_main.frame_id

def main(demo=False):
  try:
    run_modeld(demo)
  except KeyboardInterrupt:
    ModelGuard.release(Params())  # a normal shutdown is not a crash
    raise


if __name__ == "__main__":
  try:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--demo', action='store_true', help='A boolean for demo mode.')
    args = parser.parse_args()
    main(demo=args.demo)
  except KeyboardInterrupt:
    cloudlog.warning("got SIGINT")
