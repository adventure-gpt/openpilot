#!/usr/bin/env python3
"""Render the 3X driving view headlessly from a recorded drive, without and with navigation, as if WhiskersPilot were in the given state.

  python openpilot/tools/whiskers/onroad_shots.py <folder with fcamera.hevc and rlog.zst> out/ --at 8 --tiles sandiego.pmtiles

The camera, the model and the car are the recording's. The state is not, and the route is where the recorded car went next.
Without --tiles the panel says that there is no map.
"""
import argparse
import os
import time
from pathlib import Path

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.update(BIG="1", OFFSCREEN="1", SCALE="1")

import numpy as np

from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix

REPLAYED = ('carState', 'controlsState', 'modelV2', 'radarState', 'longitudinalPlan', 'narrowRoadCameraState', 'extrinsicsCalibration', 'carParams')
STATES = ('enabled', 'disabled', 'overriding')


def read_drive(folder: Path, at: float):
  """The last message of each kind at that moment, the camera's frame, and the car's way from there."""
  from openpilot.tools.lib.framereader import FrameReader
  from openpilot.tools.lib.logreader import LogReader
  messages, way, start = {}, [], None
  for m in LogReader(str(folder / "rlog.zst")):
    which = m.which()
    if which == 'narrowRoadCameraState' and start is None:
      start = m.logMonoTime
    now = 0. if start is None else (m.logMonoTime - start) / 1e9
    if which == 'gpsLocationExternal':
      if now <= at or not way:
        way = [m.gpsLocationExternal]
      elif m.gpsLocationExternal.speed > 1:
        way.append(m.gpsLocationExternal)
    if which in REPLAYED and (now <= at or which not in messages):
      messages[which] = m.as_builder()
  frames = FrameReader(str(folder / "fcamera.hevc"), pix_fmt='nv12')
  return messages, frames.get(round(at * 20)), (frames.w, frames.h), way


def main(args) -> None:
  import raylib_nb as rl
  from msgq.visionipc import VisionIpcServer
  from openpilot.cereal import log, messaging
  from openpilot.cereal.visionipc import VisionStreamType
  from openpilot.common.version import terms_version, training_version
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.navigation.route import cumulative_distance
  recorded, image, (width, height), way = read_drive(args.drive, args.at)

  params = Params()
  for key, value in (("HasAcceptedTerms", terms_version), ("CompletedTrainingVersion", training_version), ("DongleId", "UnregisteredDevice")):
    params.put(key, value, block=True)
  params.put_bool("NavigationEnabled", True, block=True)
  params.put_bool("WhiskersDriveStarted", True, block=True)  # it is in the middle of a drive, wherever the car is standing
  if args.tiles:
    params.put("NavTilesPath", str(args.tiles.resolve()), block=True)

  from openpilot.selfdrive.ui.layouts.main import MainLayout
  from openpilot.selfdrive.ui.ui_state import device, ui_state
  from openpilot.system.ui.lib.application import gui_app
  camera = VisionIpcServer("camerad")
  camera.create_buffers(VisionStreamType.VISION_STREAM_NARROW_ROAD, 4, width, height)
  camera.start_listener()
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("onroad shots", fps=20)
  layout = MainLayout()
  device.set_override_interactive_timeout(99999)
  frames = gui_app.render()
  pm = messaging.PubMaster(list(REPLAYED) + ['deviceState', 'pandaStates', 'selfdriveState', 'gpsLocationExternal', 'navInstruction', 'navRoute',
                                              'whiskersModelState', 'carControl'])
  route = np.array([(g.longitude, g.latitude) for g in way])
  frame_id = 0

  def send(state: str, navigating: bool) -> None:
    nonlocal frame_id
    frame_id += 1
    camera.send(VisionStreamType.VISION_STREAM_NARROW_ROAD, np.ascontiguousarray(image).tobytes(), frame_id, frame_id, frame_id)
    for which, m in recorded.items():
      m.logMonoTime, m.valid = time.monotonic_ns(), True
      pm.send(which, m)
    m = messaging.new_message('deviceState', valid=True)
    m.deviceState.started, m.deviceState.deviceType = True, log.InitData.DeviceType.tizi
    pm.send('deviceState', m)
    m = messaging.new_message('pandaStates', 1, valid=True)
    m.pandaStates[0].pandaType, m.pandaStates[0].ignitionLine = log.PandaState.PandaType.tres, True
    pm.send('pandaStates', m)
    m = messaging.new_message('selfdriveState', valid=True)
    m.selfdriveState.state, m.selfdriveState.enabled = state, state != 'disabled'
    m.selfdriveState.active = state != 'disabled'
    pm.send('selfdriveState', m)
    m = messaging.new_message('carControl', valid=True)
    m.carControl.enabled = m.carControl.latActive = state == 'enabled'  # overriding is the driver's hands here, as with the turn signal's pause
    pm.send('carControl', m)
    m = messaging.new_message('gpsLocationExternal', valid=True)
    m.gpsLocationExternal = way[0]
    pm.send('gpsLocationExternal', m)
    m = messaging.new_message('navInstruction', valid=navigating)
    ni, left = m.navInstruction, float(cumulative_distance(route)[-1])
    ni.maneuverType, ni.maneuverModifier, ni.maneuverPrimaryText = args.maneuver
    ni.maneuverDistance, ni.distanceRemaining, ni.timeRemaining = args.maneuver_distance, left, left / 10
    pm.send('navInstruction', m)
    m = messaging.new_message('navRoute', valid=navigating)
    points = m.navRoute.init('coordinates', len(route) if navigating else 0)
    for point, (longitude, latitude) in zip(points, route, strict=False):
      point.longitude, point.latitude = float(longitude), float(latitude)
    pm.send('navRoute', m)
    m = messaging.new_message('whiskersModelState', valid=True)
    ms = m.whiskersModelState
    ms.activeModel, ms.requestedMode, ms.knavAvailable = 'knav', 'auto', True
    ms.navMapValid = ms.navInstructionValid = ms.routeConditioned = navigating
    pm.send('whiskersModelState', m)

  def shot(name: str, state: str, navigating: bool) -> None:
    from PIL import Image
    for _ in range(30):
      send(state, navigating)
      next(frames)
      ui_state.update()
    Image.fromarray(np.asarray(rl.cpu.screen())[::-1, :, :3]).save(args.out / f"{name}.png")

  args.out.mkdir(parents=True, exist_ok=True)
  for state in args.states:
    shot(f"onroad_{state}", state, False)
  destinations.set_destination(params, destinations.make_place(float(route[-1][1]), float(route[-1][0]), "Destination", ""))
  for state in args.states:
    shot(f"onroad_{state}_navigation", state, True)
  layout._layouts.clear()
  gui_app.close()


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument('drive', type=Path)
  p.add_argument('out', type=Path)
  p.add_argument('--at', type=float, default=8.0, help='seconds into the recording')
  p.add_argument('--tiles', type=Path, help='a .pmtiles file that covers the drive')
  p.add_argument('--states', nargs='+', choices=STATES, default=['enabled'])
  p.add_argument('--maneuver', nargs=3, default=['turn', 'right', ''], metavar=('TYPE', 'MODIFIER', 'STREET'))
  p.add_argument('--maneuver-distance', type=float, default=240.0, help='meters')
  arguments = p.parse_args()
  with OpenpilotPrefix():
    main(arguments)
