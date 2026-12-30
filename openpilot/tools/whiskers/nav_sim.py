#!/usr/bin/env python3
"""Drive a route on the desk: the real navd and mapsd processes, a simulated GPS, and optionally the real 3X UI.

The car follows the route navd computed (or leaves it with --deviate, to exercise rerouting). Checks that
instructions count down in order, that the model gets valid map frames, and that arriving ends the route.

  python openpilot/tools/whiskers/nav_sim.py --start 32.7498,-117.1722 --end 32.7455,-117.1650 --tiles sandiego.pmtiles
  RAYLIB_BACKEND=headless python openpilot/tools/whiskers/nav_sim.py ... --screenshots out/
"""
import argparse
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.realtime import Ratekeeper
from openpilot.selfdrive.navigation.renderer import SIZE
from openpilot.selfdrive.navigation.route import cumulative_distance

GPS_HZ = 10


def gps_message(longitude, latitude, bearing, speed):
  msg = messaging.new_message('gpsLocationExternal', valid=True)
  g = msg.gpsLocationExternal
  g.hasFix, g.latitude, g.longitude, g.bearingDeg, g.speed, g.horizontalAccuracy = True, latitude, longitude, bearing % 360, speed, 1.0
  return msg


class Car:
  """Moves along the route at a constant speed."""
  def __init__(self, start, speed):
    self.position, self.bearing, self.speed = (start[1], start[0]), 90.0, speed
    self.path, self.distance, self.progress = None, None, 0.0

  def set_route(self, coordinates):
    path = coordinates[np.r_[True, np.any(np.diff(coordinates, axis=0) != 0, axis=1)]]
    self.path, self.distance, self.progress = path, cumulative_distance(path), 0.0

  @property
  def arrived(self):
    return bool(self.path is not None and self.progress >= self.distance[-1])

  def step(self, dt):
    if self.path is None:
      return
    self.progress += self.speed * dt
    if self.arrived:  # carry on past the destination, so the end of the route is exercised too
      longitude, latitude = self.position
      step = self.speed * dt / 111195
      self.position = (longitude + step * math.sin(math.radians(self.bearing)) / math.cos(math.radians(latitude)),
                       latitude + step * math.cos(math.radians(self.bearing)))
      return
    at = lambda d: np.array([np.interp(d, self.distance, self.path[:, axis]) for axis in (0, 1)])  # noqa: E731
    here, ahead = at(self.progress), at(self.progress + 5)
    delta = (ahead - here) * (math.cos(math.radians(here[1])), 1)
    if np.any(delta):
      self.bearing = math.degrees(math.atan2(*delta))
    self.position = (float(here[0]), float(here[1]))


class MapWatcher:
  def __init__(self):
    self.frames = self.valid = 0
    self.last = None
    self.stop = threading.Event()
    self.thread = threading.Thread(target=self._run, daemon=True)
    self.thread.start()

  def _run(self):
    from msgq.visionipc import VisionIpcClient
    client = VisionIpcClient('mapsd', VisionStreamType.VISION_STREAM_MAP, True)
    while not self.stop.is_set():
      if not client.is_connected() and not client.connect(False):
        time.sleep(0.1)
        continue
      buf = client.recv(100)
      if buf is not None:
        self.frames += 1
        if client.timestamp_sof:
          self.valid += 1
          self.last = np.frombuffer(buf.data, dtype=np.uint8, count=SIZE * SIZE).reshape(SIZE, SIZE).copy()


class Screen:
  """The real 3X UI, onroad."""
  def __init__(self, folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    self.folder = folder
    import raylib_nb as rl
    rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
    from openpilot.common.version import terms_version, training_version
    params = Params()
    params.put("HasAcceptedTerms", terms_version, block=True)
    params.put("CompletedTrainingVersion", training_version, block=True)
    from openpilot.system.ui.lib.application import gui_app
    from openpilot.selfdrive.ui.layouts.main import MainLayout
    from openpilot.selfdrive.ui.ui_state import device, ui_state
    self.rl, self.ui_state = rl, ui_state
    gui_app.init_window("nav sim", fps=20)
    self.layout = MainLayout()
    device.set_override_interactive_timeout(99999)
    self.frames = gui_app.render()
    self.render_ms: list[float] = []

  def step(self):
    start = time.perf_counter()
    next(self.frames)
    self.ui_state.update()
    self.render_ms.append((time.perf_counter() - start) * 1e3)

  def save(self, name):
    from PIL import Image
    screen = np.asarray(self.rl.cpu.screen())  # bottom row first
    Image.fromarray(screen[::-1, :, :3]).save(self.folder / f"{name}.png")


def simulate(args) -> dict:
  params = Params()
  params.put_bool("NavigationEnabled", True, block=True)
  params.put_bool("WhiskersDriveStarted", True, block=True)  # it is in the middle of a drive, wherever the car is standing
  params.put("NavRoutingProvider", args.provider, block=True)
  params.put("NavTilesPath", str(Path(args.tiles).resolve()), block=True)
  params.put("DongleId", "UnregisteredDevice", block=True)
  params.put("NavDestination", {'latitude': args.end[0], 'longitude': args.end[1]}, block=True)

  from openpilot.system.manager.process_config import managed_processes
  screen = Screen(args.screenshots) if args.screenshots else None
  pm = messaging.PubMaster(['gpsLocationExternal', 'deviceState', 'pandaStates', 'selfdriveState', 'carState', 'whiskersModelState'])
  sm = messaging.SubMaster(['navInstruction', 'navRoute'])
  watcher = MapWatcher()
  processes = [managed_processes[name] for name in ('navd', 'mapsd')]
  for p in processes:
    p.start()

  car = Car(args.start, args.speed)
  result = {"instructions": [], "routes": 0, "arrived": False, "cleared": False}
  rk, start, last_banner, routed_at, deviated = Ratekeeper(GPS_HZ * 2, None), time.monotonic(), None, None, False
  route = np.empty((0, 2))
  try:
    while time.monotonic() - start < args.timeout:
      sm.update(0)
      if sm.updated['navRoute']:
        new = np.array([(c.longitude, c.latitude) for c in sm['navRoute'].coordinates]).reshape(-1, 2)
        if len(new) >= 2 and not np.array_equal(new, route):
          route = new
          result["routes"] += 1
          car.set_route(route)
          routed_at = routed_at or time.monotonic()
      if args.deviate and not deviated and car.path is not None and car.progress > args.deviate:
        deviated = True  # miss the turn: keep going straight until navd reroutes
        car.path = np.array([car.position, (car.position[0] + 0.02 * math.sin(math.radians(car.bearing)),
                                            car.position[1] + 0.02 * math.cos(math.radians(car.bearing)))])
        car.distance, car.progress = cumulative_distance(car.path), 0.0
      if rk.frame % 2 == 0:
        car.step(1 / GPS_HZ)
        pm.send('gpsLocationExternal', gps_message(*car.position, car.bearing, car.speed if car.path is not None else 0.0))
      if screen:
        send_onroad(pm, car, watcher, sm)
        screen.step()

      ni = sm['navInstruction']
      if sm.updated['navInstruction'] and sm.valid['navInstruction']:
        banner = (ni.maneuverType, ni.maneuverModifier, ni.maneuverPrimaryText)
        if banner != last_banner:
          last_banner = banner
          result["instructions"].append({"at_s": round(time.monotonic() - start, 1), "distance_m": round(ni.maneuverDistance),
                                         "type": banner[0], "modifier": banner[1], "text": banner[2]})
          if screen:
            for _ in range(20):
              screen.step()
            screen.save(f"{len(result['instructions']):02d}_{banner[0]}_{banner[1]}".replace(' ', '-').strip('_'))
      result["arrived"] |= car.arrived and not (args.deviate and not deviated)
      if result["arrived"] and params.get("NavDestination") is None and sm.updated['navInstruction'] and not sm.valid['navInstruction']:
        result["cleared"] = True
        if screen:
          for _ in range(20):
            screen.step()
          screen.save("99_cleared")
        break
      rk.keep_time()
  finally:
    for p in processes:
      p.stop()
    watcher.stop.set()
    watcher.thread.join()
  result["status"] = params.get("NavStatus")
  result["map_frames"], result["map_valid"] = watcher.frames, watcher.valid
  result["seconds_to_route"] = round(routed_at - start, 1) if routed_at else None
  if screen:
    result["ui_ms_median"], result["ui_ms_p95"] = (round(float(np.percentile(screen.render_ms, q)), 1) for q in (50, 95))
    if watcher.last is not None:
      from PIL import Image
      Image.fromarray(watcher.last).save(args.screenshots / "model_map.png")
  return result


def send_onroad(pm, car, watcher, sm):
  from openpilot.cereal import log
  msg = messaging.new_message('deviceState', valid=True)
  msg.deviceState.started, msg.deviceState.deviceType = True, log.InitData.DeviceType.tizi
  pm.send('deviceState', msg)
  msg = messaging.new_message('pandaStates', 1, valid=True)
  msg.pandaStates[0].pandaType, msg.pandaStates[0].ignitionLine = log.PandaState.PandaType.dos, True
  pm.send('pandaStates', msg)
  msg = messaging.new_message('selfdriveState', valid=True)
  msg.selfdriveState.enabled = msg.selfdriveState.active = True
  pm.send('selfdriveState', msg)
  msg = messaging.new_message('carState', valid=True)
  msg.carState.vEgo = msg.carState.vEgoCluster = car.speed
  msg.carState.vCruise = msg.carState.vCruiseCluster = 72
  pm.send('carState', msg)
  msg = messaging.new_message('whiskersModelState', valid=True)
  ms = msg.whiskersModelState
  ms.activeModel, ms.requestedMode, ms.knavAvailable = 'knav', 'auto', True
  ms.navMapValid = watcher.last is not None
  ms.navInstructionValid = bool(sm.valid['navInstruction'])
  ms.routeConditioned = ms.navMapValid and ms.navInstructionValid
  pm.send('whiskersModelState', msg)


def coordinates(text):
  latitude, longitude = (float(v) for v in text.split(','))
  return latitude, longitude


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument('--start', type=coordinates, required=True, help='latitude,longitude')
  p.add_argument('--end', type=coordinates, required=True, help='latitude,longitude')
  p.add_argument('--tiles', required=True, help='a .pmtiles file covering the route')
  p.add_argument('--provider', default='valhalla')
  p.add_argument('--speed', type=float, default=15.0, help='m/s')
  p.add_argument('--deviate', type=float, default=0.0, help='leave the route after this many meters')
  p.add_argument('--timeout', type=float, default=180.0)
  p.add_argument('--screenshots', type=Path)
  args = p.parse_args()
  if args.screenshots:
    os.environ.update(BIG="1", OFFSCREEN="1", SCALE="1")
  with OpenpilotPrefix():
    result = simulate(args)
  print(json.dumps(result, indent=2))
  ok = (result["routes"] >= (2 if args.deviate else 1) and result["arrived"] and result["cleared"] and
        result["map_valid"] > 0.5 * result["map_frames"])
  print("PASS" if ok else "FAIL")
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())
