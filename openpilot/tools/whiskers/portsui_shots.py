#!/usr/bin/env python3
"""Pictures of the stop colors, steering bar, stopped timer and side view on the driving screen, with a made-up road and cabin, also dark and
beside the map. It checks what a picture can be checked for: that the side view is the right window, mirrored, and hidden when it should be.

  python openpilot/tools/whiskers/portsui_shots.py out/
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.update(BIG="1", OFFSCREEN="1", SCALE="1")

import numpy as np

from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix

WIDTH, HEIGHT = 1928, 1208
# Y, U, V of what is painted where the side windows are in the cabin camera's picture: blue for the car's left (the picture's right), green for the right
WINDOWS = {"left": ((1571, 539), (90, 200, 100)), "right": ((315, 548), (150, 90, 80))}
SERVICES = ['deviceState', 'pandaStates', 'selfdriveState', 'carState', 'carControl', 'carOutput', 'controlsState', 'vehicleParameters',
            'longitudinalPlan', 'modelV2', 'extrinsicsCalibration', 'radarState', 'narrowRoadCameraState', 'navInstruction', 'navRoute']


def nv12(y: np.ndarray, u: np.ndarray, v: np.ndarray) -> bytes:
  uv = np.empty((HEIGHT // 2, WIDTH), dtype=np.uint8)
  uv[:, 0::2], uv[:, 1::2] = u, v
  return y.tobytes() + uv.tobytes()


def road(light: float) -> bytes:
  """Sky, grass, a road that narrows to the horizon, and its markings. light: 1 is day."""
  rows, columns = np.mgrid[0:HEIGHT, 0:WIDTH]
  horizon = 604
  below = np.clip((rows - horizon) / (HEIGHT - horizon), 0, 1)
  half = 40 + below * 1100
  offset = np.abs(columns - WIDTH / 2)
  y = np.where(rows < horizon, 205, np.where(offset < half, 120, 90)).astype(np.float32)
  line = (rows > horizon) & (np.abs(offset - half * 0.9) < 3 + below * 12)
  y[line] = 220
  return nv12((y * light).astype(np.uint8), np.full((HEIGHT // 2, WIDTH // 2), 128, np.uint8), np.full((HEIGHT // 2, WIDTH // 2), 128, np.uint8))


def cabin() -> bytes:
  y = np.full((HEIGHT, WIDTH), 60, np.uint8)
  u, v = np.full((HEIGHT // 2, WIDTH // 2), 128, np.uint8), np.full((HEIGHT // 2, WIDTH // 2), 128, np.uint8)
  for which, ((cx, cy), (luma, cb, cr)) in WINDOWS.items():
    rows, columns = slice(cy - 230, cy + 120), slice(cx - 250, cx + 250)
    y[rows, columns] = luma
    u[(cy - 230) // 2:(cy + 120) // 2, (cx - 250) // 2:(cx + 250) // 2] = cb
    v[(cy - 230) // 2:(cy + 120) // 2, (cx - 250) // 2:(cx + 250) // 2] = cr
    # a white post at the side of the window that is toward the car's front: toward the middle of the camera's picture
    post = cx - 220 if which == "left" else cx + 200
    y[cy - 230:cy + 120, post:post + 24] = 235
  return nv12(y, u, v)


def main(out: Path) -> None:
  import raylib_nb as rl
  from msgq.visionipc import VisionIpcServer
  from opendbc.car.car_helpers import interfaces
  from opendbc.car.hyundai.values import CAR
  from openpilot.cereal import log, messaging
  from openpilot.cereal.visionipc import VisionStreamType
  from openpilot.common.version import terms_version, training_version
  from openpilot.selfdrive.modeld.constants import ModelConstants

  params = Params()
  for key, value in (("HasAcceptedTerms", terms_version), ("CompletedTrainingVersion", training_version), ("DongleId", "UnregisteredDevice")):
    params.put(key, value, block=True)
  for key in ("WhiskersStopColors", "WhiskersSteeringBar", "WhiskersStoppedTimer", "WhiskersSideView"):
    params.put_bool(key, True, block=True)
  params.put_bool("NavigationEnabled", True, block=True)
  params.put_bool("WhiskersDriveStarted", True, block=True)  # it is in the middle of a drive, wherever the car is standing
  CP = interfaces[CAR.HYUNDAI_SONATA].get_non_essential_params(CAR.HYUNDAI_SONATA)
  CP.openpilotLongitudinalControl, CP.alphaLongitudinalAvailable = True, False
  params.put("CarParamsPersistent", CP.to_bytes(), block=True)

  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.ui.layouts.main import MainLayout, MainState
  from openpilot.selfdrive.ui.ui_state import device, ui_state
  from openpilot.system.ui.lib.application import gui_app
  camera = VisionIpcServer("camerad")
  camera.create_buffers(VisionStreamType.VISION_STREAM_NARROW_ROAD, 4, WIDTH, HEIGHT)
  camera.create_buffers(VisionStreamType.VISION_STREAM_CABIN, 4, WIDTH, HEIGHT)
  camera.start_listener()
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("portsui shots", fps=20)
  layout = MainLayout()
  device.set_override_interactive_timeout(99999)
  frames = gui_app.render()
  pm = messaging.PubMaster(SERVICES)
  view = layout._layouts[MainState.ONROAD]
  pictures = {"day": road(1.0), "dark": road(0.13)}
  cabin_frame = cabin()
  frame_id = 0

  def send(s: dict) -> None:
    nonlocal frame_id
    frame_id += 1
    camera.send(VisionStreamType.VISION_STREAM_NARROW_ROAD, pictures[s.get('light', 'day')], frame_id, frame_id, frame_id)
    camera.send(VisionStreamType.VISION_STREAM_CABIN, cabin_frame, frame_id, frame_id, frame_id)

    def message(service: str, *size):
      m = messaging.new_message(service, *size, valid=True)
      return m, getattr(m, service)

    m, ds = message('deviceState')
    ds.started, ds.deviceType = True, log.InitData.DeviceType.tizi
    pm.send('deviceState', m)
    m, pandas = message('pandaStates', 1)
    pandas[0].pandaType, pandas[0].ignitionLine = log.PandaState.PandaType.tres, True
    pm.send('pandaStates', m)
    m, ss = message('selfdriveState')
    ss.state, ss.enabled, ss.active = "enabled", True, True
    if alert := s.get('alert'):
      ss.alertText1, ss.alertText2, ss.alertSize, ss.alertType = alert
    pm.send('selfdriveState', m)
    speed, blinker = s.get('speed', 12.0), s.get('blinker')
    m, CS = message('carState')
    CS.vEgo = CS.vEgoCluster = speed
    CS.standstill = speed == 0
    CS.gearShifter = 'drive'
    CS.leftBlinker, CS.rightBlinker = blinker == 'left', blinker == 'right'
    pm.send('carState', m)
    m, CC = message('carControl')
    CC.latActive = True
    pm.send('carControl', m)
    m, output = message('carOutput')
    output.actuatorsOutput.torque = -s.get('torque', 0.0)
    pm.send('carOutput', m)
    m, controls = message('controlsState')
    controls.lateralControlState.init('torqueState')
    pm.send('controlsState', m)
    pm.send('vehicleParameters', message('vehicleParameters')[0])
    pm.send('radarState', message('radarState')[0])
    m, sensor = message('narrowRoadCameraState')
    sensor.sensor = 'ox03c10'
    pm.send('narrowRoadCameraState', m)
    m, calibration = message('extrinsicsCalibration')
    calibration.calStatus, calibration.rpyCalib, calibration.height = 'calibrated', [0.0, 0.0, 0.0], [1.22]
    pm.send('extrinsicsCalibration', m)

    # the model's plan: from this speed, slowing this much, down to this
    t = np.array(ModelConstants.T_IDXS)
    decel, lowest = s.get('decel', 0.0), s.get('lowest', 0.0)
    velocity = np.maximum(speed - decel * t, min(lowest, speed))
    x = np.concatenate([[0.0], np.cumsum((velocity[1:] + velocity[:-1]) / 2 * np.diff(t))])
    accel = np.where(velocity > lowest, -decel, 0.0)
    m, model = message('modelV2')
    model.position.x, model.position.y, model.position.z = x.tolist(), [0.0] * len(t), [0.0] * len(t)
    model.velocity.x, model.acceleration.x = velocity.tolist(), accel.tolist()
    far = np.linspace(0, 150, len(t)).tolist()
    for line, offset in zip(model.init('laneLines', 4), (-5.4, -1.8, 1.8, 5.4), strict=True):
      line.x, line.y, line.z = far, [offset] * len(t), [1.22] * len(t)
    for edge, offset in zip(model.init('roadEdges', 2), (-7.0, 7.0), strict=True):
      edge.x, edge.y, edge.z = far, [offset] * len(t), [1.22] * len(t)
    model.laneLineProbs, model.roadEdgeStds = [0.3, 0.9, 0.9, 0.3], [0.5, 0.5]
    pm.send('modelV2', m)
    m, plan = message('longitudinalPlan')
    plan.speeds, plan.accels, plan.aTarget = velocity[:17].tolist(), accel[:17].tolist(), float(accel[0])
    pm.send('longitudinalPlan', m)
    navigating = s.get('map', False)
    m, ni = message('navInstruction')
    m.valid = navigating
    ni.maneuverType, ni.maneuverModifier, ni.maneuverPrimaryText, ni.maneuverDistance = 'turn', 'right', 'Main Street', 240.0
    pm.send('navInstruction', m)
    m = message('navRoute')[0]
    m.valid = navigating
    pm.send('navRoute', m)

  def shot(name: str, **scene) -> np.ndarray:
    from PIL import Image
    if scene.get('map'):
      destinations.set_destination(params, destinations.make_place(32.7317, -117.1465, "Balboa Park", "San Diego"))
    else:
      destinations.clear_destination(params)
    ui_state.update_params()
    view.overlays._frame = 0  # read the settings again
    view.model_renderer._stop_colors._messages = 0
    for _ in range(30):
      send(scene)
      next(frames)
      ui_state.update()
      time.sleep(0.01)
    ui_state.started_time = min(ui_state.started_time, time.monotonic() - 120)
    if standing := scene.get('standing'):
      for overlay in view.overlays.overlays:
        if hasattr(overlay, 'clock'):
          overlay.clock._since = time.monotonic() - standing
    for _ in range(4):
      send(scene)
      next(frames)
      ui_state.update()
    screen = np.asarray(rl.cpu.screen())[::-1, :, :3].copy()
    assert screen.std() > 5, f"{name} is blank"
    Image.fromarray(screen).save(out / f"portsui_{name}.png", compress_level=1)
    return screen

  out.mkdir(parents=True, exist_ok=True)
  stop, slow = {'speed': 14.0, 'decel': 2.2}, {'speed': 25.0, 'decel': 1.2, 'lowest': 15.0}
  for light in ("day", "dark"):
    shot(f"path_stop_{light}", light=light, **stop)
    shot(f"path_slow_{light}", light=light, **slow)
  shot("path_cruise", speed=25.0)
  shot("path_stop_map", map=True, **stop)
  params.put_bool("WhiskersStopColors", False, block=True)
  shot("path_stop_setting_off", **stop)
  params.put_bool("WhiskersStopColors", True, block=True)

  shot("steering_low", torque=0.3, speed=20.0)
  shot("steering_high", torque=-0.85, speed=20.0)
  shot("steering_full_dark", torque=1.0, speed=20.0, light="dark")
  shot("steering_full_map", torque=1.0, speed=20.0, map=True)

  shot("stopped", speed=0.0, standing=83)
  shot("stopped_long_map", speed=0.0, standing=4000, map=True, light="dark")

  lane_change = ("Steer Left to Start Lane Change Once Safe", "", "small", "preLaneChangeLeft/warning")

  def check_side(screen: np.ndarray, which: str | None) -> None:
    """The window's color where the view is, on the side of the signal, with its post toward the front of the car: at the left, mirrored."""
    camera_rect = view._content_rect
    zones_size = min(480, camera_rect.width * 0.3)
    top = int(camera_rect.y + camera_rect.height - zones_size - 260)
    for side in ("left", "right"):
      x = int(camera_rect.x + 260 if side == "left" else camera_rect.x + camera_rect.width - 260 - zones_size)
      middle = screen[int(top + zones_size * 0.35), int(x + zones_size * 0.5)].astype(int)
      r, g, b = middle
      shown = "left" if b > r + 60 and b > g + 20 else "right" if g > r + 60 and g > b + 20 else None
      assert shown == (which if which == side else None), f"{which}: {side} shows {shown} {middle}"
      if which == side:
        row = screen[int(top + zones_size * 0.35), x:x + int(zones_size)].astype(int)
        white = row[9:int(zones_size) - 8].min(axis=1)  # not the frame. The window has a color, so one of its channels is low, and at night all is dimmer
        post = 9 + np.flatnonzero(white > 0.8 * white.max()) if white.max() > 100 else np.empty(0)
        assert len(post), "no post"
        # the post is toward the car's front, which in a mirror is the inner side: at the right of the left view, and at the left of the right one
        assert (post.mean() > zones_size / 2) == (side == "left"), f"{side}: the post is at {post.mean():.0f}, not mirrored"

  check_side(shot("side_left", blinker="left", speed=8.0), "left")
  check_side(shot("side_right_dark", blinker="right", speed=8.0, light="dark"), "right")
  check_side(shot("side_left_map", blinker="left", speed=8.0, map=True), "left")
  check_side(shot("side_right_map", blinker="right", speed=8.0, map=True), "right")
  check_side(shot("side_lane_change", blinker="left", speed=25.0, alert=lane_change), "left")
  check_side(shot("side_hidden_alert", blinker="left", alert=("Take Control", "Turn Exceeds Steering Limit", "mid", "steerSaturated/warning")), None)
  check_side(shot("side_no_signal"), None)
  assert not params.get_bool("IsDriverViewEnabled"), "the side view must not start the driver monitoring preview"
  layout._layouts.clear()
  gui_app.close()


if __name__ == "__main__":
  with OpenpilotPrefix():
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "portsui_shots"))
