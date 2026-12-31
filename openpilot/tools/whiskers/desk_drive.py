#!/usr/bin/env python3
"""A drive on the desk: the 3X's own cameras, driving model, video encoder, map and driving screen, all at once, with a made-up car.

It answers what no computer can: whether the driving model keeps 20 frames a second while everything else that is heavy runs, how long the
screen takes for a frame, and whether everything on the screen can be drawn by this graphics chip. Over SSH, parked, with nothing plugged in:

  sudo systemctl stop comma
  cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/tools/whiskers/desk_drive.py --seconds 60 --pictures /data/tmp/desk
  sudo systemctl start comma

Nothing of it can reach a car: panda's process doesn't run, and neither does anything that controls. Settings, messages and files are in a place
of their own, which is removed afterwards. The extra parts of the screen are all switched on, the usual ones and those that are off by default.
The fan stands still, since panda drives it, so it ends early when the 3X gets hot. The map shows a public place, Boston Common, or --at.

On a 5 volt supply this load can be too much: the 3X then loses power and restarts ("Under Voltage Lock Out" in dmesg), as it did twice on the desk
with everything on the screen. So the screen stays dim, and it ends early when the voltage sags. In the car the harness supplies it.
"""
import argparse
import itertools
import json
import math
import multiprocessing
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from openpilot.cereal import log, messaging
from openpilot.common.hardware import COMMA_HARDWARE, HARDWARE
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix

MPH, PSI, METERS_PER_DEGREE = 0.44704, 6.894757, 111_320.0
TOO_HOT = 88.0  # °C. openpilot's own limit for driving is higher
TOO_LOW = 4.55  # V, of a 5 V supply
PROCESSES = ("camerad", "encoderd", "modeld", "mapsd", "signsd")
SETTINGS = ("WhiskersStopColors", "WhiskersSteeringBar", "WhiskersStoppedTimer", "WhiskersSideView", "WhiskersSpeedLimitSign", "WhiskersLeadMarker",
            "WhiskersBlindSpotMarks", "WhiskersOutsideTemp", "WhiskersTirePressure", "WhiskersStopAhead", "WhiskersLargeText", "WhiskersNightScreen",
            "WhiskersSignCamera")
FED = ("deviceState", "pandaStates", "selfdriveState", "carState", "carControl", "carOutput", "controlsState", "vehicleParameters", "radarState",
       "extrinsicsCalibration", "driverMonitoringState", "lateralDelay", "longitudinalPlan", "whiskersCarState", "whiskersMapInfo", "navInstruction",
       "navRoute", "gpsLocationExternal")
WARM_UP = 15.0  # s until the models are loaded and the drop filter has settled


def screen(pictures: str | None) -> None:
  """The real UI, which also saves what it shows every few seconds."""
  import raylib_nb as rl
  from PIL import Image
  from openpilot.selfdrive.ui import ui
  set_brightness = HARDWARE.set_screen_brightness
  HARDWARE.set_screen_brightness = lambda percentage: set_brightness(min(percentage, 25))
  if pictures:
    shown, end_drawing = 0, rl.end_drawing

    def save_and_end() -> None:
      nonlocal shown
      shown += 1
      if shown % 120 == 0:
        image = rl.load_image_from_screen()
        size = (image.width, image.height)
        Image.frombytes("RGBA", size, image.to_bytes(size[0] * size[1] * 4)).convert("RGB").save(f"{pictures}/desk_{shown // 120:02d}.png")
        rl.unload_image(image)
      end_drawing()
    rl.end_drawing = save_and_end
  ui.main()


def hottest() -> float:
  found = []
  for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
    try:
      if (zone / "type").read_text().startswith(("cpu", "gpu")):
        value = int((zone / "temp").read_text())
        found.append(value / 1000 if value > 1000 else float(value))
    except (OSError, ValueError):
      pass
  return max((t for t in found if t < 150), default=0.0)


def supply() -> tuple[float, float]:
  """Volts and watts at the input, (0, 0) if this device can't tell."""
  for meter in Path("/sys/class/hwmon").glob("hwmon*"):
    try:
      if (meter / "name").read_text().startswith("ina"):
        return int((meter / "in1_input").read_text()) / 1e3, int((meter / "power1_input").read_text()) / 1e6
    except (OSError, ValueError):
      pass
  return 0.0, 0.0


def used_cpu() -> dict[int, tuple[str, float]]:
  """pid -> (name, seconds of processor time)"""
  tick, found = os.sysconf("SC_CLK_TCK"), {}
  for stat in Path("/proc").glob("[0-9]*/stat"):
    try:
      head, _, rest = stat.read_text().rpartition(")")
      fields = rest.split()
      found[int(head.split()[0])] = (head.partition("(")[2], (int(fields[11]) + int(fields[12])) / tick)
    except (OSError, ValueError, IndexError):
      pass
  return found


class Car:
  """What the car, the route and the rest of openpilot would say, 20 times a second."""

  def __init__(self, latitude: float, longitude: float, route: bool):
    self.pm = messaging.PubMaster(list(FED))
    self.latitude, self.longitude, self.route = latitude, longitude, route
    self.frame = 0
    self.along = 0.0  # m

  def place(self, along: float) -> tuple[float, float]:
    """A road that winds west: latitude and longitude after that many meters."""
    north = 60 * math.sin(along / 200)
    return self.latitude + north / METERS_PER_DEGREE, self.longitude - along / (METERS_PER_DEGREE * math.cos(math.radians(self.latitude)))

  def send(self, service: str, message) -> None:
    self.pm.send(service, message)

  def step(self) -> None:
    self.frame += 1
    now = self.frame / 20
    part = int(now / 8) % 4  # 0: cruising, 1: a signal and a car beside, 2: braking for a stop, 3: standing
    speed = {0: 15.0, 1: 9.0, 2: 6.0, 3: 0.0}[part]
    self.along += speed / 20

    def message(service: str, *size):
      m = messaging.new_message(service, *size, valid=True)
      return m, getattr(m, service)

    if self.frame % 10 == 1:
      m, device = message('deviceState')
      device.started, device.deviceType, device.networkType = True, log.InitData.DeviceType.tizi, 'wifi'
      self.send('deviceState', m)
      self.send('driverMonitoringState', message('driverMonitoringState')[0])
      m, delay = message('lateralDelay')
      delay.lateralDelay = 0.2
      self.send('lateralDelay', m)
      m, calibration = message('extrinsicsCalibration')
      calibration.calStatus, calibration.rpyCalib, calibration.height = 'calibrated', [0.0, 0.0, 0.0], [1.22]
      self.send('extrinsicsCalibration', m)
    if self.frame % 2 == 1:
      m, pandas = message('pandaStates', 1)
      pandas[0].pandaType, pandas[0].ignitionLine = log.PandaState.PandaType.tres, True
      self.send('pandaStates', m)
    m, state = message('selfdriveState')
    state.state, state.enabled, state.active = "enabled", True, True
    if part == 1 and now % 8 > 4:
      state.alertText1, state.alertSize, state.alertType = "Steer Left to Start Lane Change Once Safe", "small", "preLaneChangeLeft/warning"
    self.send('selfdriveState', m)
    m, car = message('carState')
    car.vEgo = car.vEgoCluster = speed
    car.standstill, car.gearShifter, car.vCruiseCluster = speed == 0, 'drive', 72.0
    car.leftBlinker, car.leftBlindspot = part == 1, part == 1
    self.send('carState', m)
    m, control = message('carControl')
    control.latActive = True  # not enabled: the models only change while disengaged
    self.send('carControl', m)
    m, output = message('carOutput')
    output.actuatorsOutput.torque = math.sin(now)
    self.send('carOutput', m)
    m, controls = message('controlsState')
    controls.lateralControlState.init('torqueState')
    self.send('controlsState', m)
    self.send('vehicleParameters', message('vehicleParameters')[0])
    m, radar = message('radarState')
    lead = radar.leadOne
    lead.present, lead.dRel, lead.vRel, lead.radar = part != 3, 30.0 - 2 * (now % 8), -2.0, True
    self.send('radarState', m)
    m, plan = message('longitudinalPlan')
    slowing = -2.5 if part == 2 else 0.0
    plan.speeds, plan.accels, plan.aTarget = [max(0.0, speed + slowing * 0.3 * i) for i in range(17)], [slowing] * 17, slowing
    self.send('longitudinalPlan', m)
    m, info = message('whiskersCarState')
    info.blindSpotsWatched, info.outsideTempValid, info.outsideTemp = True, True, 2.0
    info.tireLow, info.tirePressures, info.dashSpeedLimit = [False, True, False, False], [35 * PSI, 26 * PSI, 34 * PSI, 35 * PSI], 35 * MPH
    self.send('whiskersCarState', m)
    m, limits = message('whiskersMapInfo')
    limits.nextSpeedLimit, limits.nextSpeedLimitDistance = 25 * MPH, 150.0
    self.send('whiskersMapInfo', m)

    if self.frame % 2 == 0:
      m, gps = message('gpsLocationExternal')
      gps.hasFix, gps.speed, gps.horizontalAccuracy, gps.bearingAccuracyDeg = True, speed, 1.0, 1.0
      gps.latitude, gps.longitude = self.place(self.along)
      gps.bearingDeg = 270 + math.degrees(math.atan(0.3 * math.cos(self.along / 200)))
      self.send('gpsLocationExternal', m)
    m, instruction = message('navInstruction')
    m.valid = self.route
    instruction.maneuverType, instruction.maneuverModifier, instruction.maneuverPrimaryText = 'turn', 'left', 'Charles Street'
    instruction.maneuverDistance, instruction.distanceRemaining, instruction.timeRemaining = 240.0 - 15 * (now % 16), 5200.0, 610.0
    self.send('navInstruction', m)
    if self.frame % 20 == 1:
      m, route = message('navRoute')
      m.valid = self.route
      route.coordinates = [{"latitude": lat, "longitude": lon} for lat, lon in (self.place(10.0 * step) for step in range(-10, 400))]
      self.send('navRoute', m)


def summary(name: str, values: list[float], limit: float, unit: str = "ms") -> dict:
  v = np.asarray(values)
  if not len(v):
    return {"what": name, "count": 0}
  return {"what": name, "count": len(v), "median": round(float(np.median(v)), 1), "p99": round(float(np.percentile(v, 99)), 1),
          "max": round(float(v.max()), 1), "over": int((v > limit).sum()), "limit": limit, "unit": unit}


def drive(args) -> dict:
  from openpilot.common.version import terms_version, training_version
  from openpilot.selfdrive.navigation import destinations
  from openpilot.system.manager.process_config import managed_processes
  from opendbc.car.car_helpers import interfaces
  from opendbc.car.hyundai.values import CAR
  params = Params()
  CP = interfaces[CAR.HYUNDAI_SONATA].get_non_essential_params(CAR.HYUNDAI_SONATA)
  CP.openpilotLongitudinalControl = True
  for key, value in (("HasAcceptedTerms", terms_version), ("CompletedTrainingVersion", training_version), ("DongleId", "UnregisteredDevice"),
                     ("CarParams", CP.to_bytes()), ("CarParamsPersistent", CP.to_bytes())):
    params.put(key, value, block=True)
  for key in ("NavigationEnabled", *(() if args.plain else SETTINGS)):
    params.put_bool(key, True, block=True)
  params.put_bool("IsOffroad", False, block=True)
  if not args.stock:
    destinations.set_destination(params, destinations.make_place(args.at[0], args.at[1], "Boston Common", "Boston"))

  car = Car(*args.at, route=not args.stock)
  sm = messaging.SubMaster(['modelV2', 'whiskersModelState', 'uiDebug', 'narrowRoadCameraState', 'narrowRoadEncodeData'])
  ui = multiprocessing.get_context("spawn").Process(target=screen, args=(str(args.pictures) if args.pictures else None,), daemon=True)
  model_times, drops, ui_cpu, ui_frames, following, active, errors = [], [], [], [], [], {}, set()
  heat, seen, before, ended = [hottest()], [], {}, "time"
  power, names = [supply()], ("camerad",) if args.light else PROCESSES
  for name in names:
    managed_processes[name].start()
  ui.start()
  try:
    start = next_step = time.monotonic()
    while (now := time.monotonic() - start) < WARM_UP + args.seconds:
      car.step()
      settled = now > WARM_UP
      if settled and not before:
        before, before_at = used_cpu(), time.monotonic()
      next_step += 0.05
      while (left := next_step - time.monotonic()) > 0:
        sm.update(max(1, int(left * 1000)))
        if sm.updated['modelV2'] and settled:
          model_times.append(sm['modelV2'].modelExecutionTime * 1000)
          drops.append(sm['modelV2'].frameDropPerc)
          seen.append(sm['modelV2'].frameId)
        if sm.updated['uiDebug'] and settled:
          ui_cpu.append(sm['uiDebug'].cpuTimeMillis)
          ui_frames.append(sm['uiDebug'].frameTimeMillis)
        if sm.updated['whiskersModelState']:
          state = sm['whiskersModelState']
          active[str(state.activeModel)] = active.get(str(state.activeModel), 0) + 1
          if settled:
            following.append(state.navMapValid and state.navInstructionValid)
          if state.knavError:
            errors.add(state.knavError)
      power.append(supply())
      if 0 < power[-1][0] < TOO_LOW:
        ended = f"the supply sagged to {power[-1][0]:.2f} V"
        break
      if car.frame % 20 == 0:
        heat.append(hottest())
        if heat[-1] > TOO_HOT:
          ended = "too hot"
          break
        dead = [name for name in names if not managed_processes[name].proc.is_alive()] + ([] if ui.is_alive() else ["ui"])
        if dead:
          ended = f"{', '.join(dead)} stopped"
          break
    after, took = used_cpu(), time.monotonic() - (before_at if before else start)
  finally:
    ui.terminate()
    for name in reversed(names):
      managed_processes[name].stop()
    ui.join(5)
  cpu: dict[str, float] = {}
  for pid, (name, seconds) in after.items():
    if pid in before:
      cpu[name] = cpu.get(name, 0.0) + 100 * (seconds - before[pid][1]) / took
  return {"ended": ended, "frames": [summary("driving model", model_times, 48.0), summary("screen, processor time", ui_cpu, 50.0),
                                     summary("screen, whole frame", ui_frames, 55.0)],
          "camera_frames_missed_by_the_model": int(sum(max(0, b - a - 1) for a, b in itertools.pairwise(seen))),
          "frame_drop_percent_max": round(max(drops, default=0.0), 2), "model_active": active,
          "following_the_route_percent": round(100 * float(np.mean(following)), 1) if following else None, "errors": sorted(errors),
          "video_encoded": sm.recv_frame['narrowRoadEncodeData'] > 0, "hottest_c": round(max(heat), 1), "first_c": round(heat[0], 1),
          "volts_min": round(min(p[0] for p in power), 2), "watts_max": round(max(p[1] for p in power), 1),
          "cpu_percent_of_one_core": {k: round(v, 1) for k, v in sorted(cpu.items(), key=lambda x: -x[1])[:12]}}


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--seconds", type=float, default=60.0)
  p.add_argument("--stock", action="store_true", help="without a route, so with the stock model")
  p.add_argument("--plain", action="store_true", help="only the parts of the screen that are on by default")
  p.add_argument("--light", action="store_true", help="only the cameras and the screen, for a weak power supply")
  p.add_argument("--pictures", type=Path, help="a folder for what the screen showed")
  p.add_argument("--at", type=float, nargs=2, default=(42.3550, -71.0655), metavar=("LAT", "LON"))
  args = p.parse_args()
  if not COMMA_HARDWARE:
    raise SystemExit("this is for the 3X itself")
  if subprocess.run(["systemctl", "is-active", "--quiet", "comma"]).returncode == 0:
    raise SystemExit("WhiskersPilot is running: sudo systemctl stop comma")
  if args.pictures:
    args.pictures.mkdir(parents=True, exist_ok=True)
  for signum in (signal.SIGHUP, signal.SIGTERM):  # a dropped connection still cleans up
    signal.signal(signum, lambda s, _: sys.exit(128 + s))
  HARDWARE.set_power_save(False)
  try:
    with OpenpilotPrefix():
      result = drive(args)
  finally:
    HARDWARE.set_power_save(True)
  print(json.dumps(result, indent=1))
  return 0 if result["ended"] == "time" else 1


if __name__ == "__main__":
  sys.exit(main())
