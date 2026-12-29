#!/usr/bin/env python3
"""Replay a real drive on the 3X's driving screen, without and with navigation, as videos, stills and a check of what is on them (WhiskersPilot).

  python openpilot/tools/whiskers/replay_demo.py out/                      # both, side by side too
  python openpilot/tools/whiskers/replay_demo.py out/ --navigation         # or --no-navigation
  python openpilot/tools/whiskers/replay_demo.py out/ --drive 00000001--0123456789--3 --destination 32.75,-117.17

The camera, the car and the radar messages are the drive's. The route is planned by navd on the drive's GPS, the map is the one mapsd draws,
and modeld runs on the recorded frames: the stock model without navigation, the route-conditioned k-model with it. What the drive did not
have, the engagement above all, is made up and written above the picture. Without --drive it downloads comma's public test drive.
See docs/whiskerspilot/REPLAY-DEMO.md. Needs a built openpilot (it compiles the models), and never runs on the device.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import faulthandler
import json
import os
import pickle
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("RAYLIB_BACKEND", "headless")
os.environ.update(BIG="1", OFFSCREEN="1", SCALE="1")

import numpy as np

from openpilot.tools.whiskers import demo_checks as checks
from openpilot.tools.whiskers import demo_inputs as inputs

CAPTION_HEIGHT = 112
VIDEO_WIDTH = 1440
TEXT_CHECK_EVERY = 10  # frames
NAV_PERIOD = 1.0  # s, navd's rate
MODEL_STARTS_WITHIN, MODEL_STALLS_AFTER = 900, 300  # s until modeld takes the first frame, and between two frames
MODEL_TRIES = 3
UI_SERVICES = ("carState", "carControl", "carOutput", "controlsState", "longitudinalPlan", "radarState", "extrinsicsCalibration", "carParams",
               "selfdriveState", "onroadEvents", "deviceState", "pandaStates", "narrowRoadCameraState", "wideRoadCameraState",
               "gpsLocationExternal", "gpsLocation", "vehicleParameters")
MODEL_INPUTS = ("initData", "narrowRoadCameraState", "wideRoadCameraState", "narrowRoadEncodeIdx", "wideRoadEncodeIdx", "carParams", "carState",
                "carControl", "controlsState", "can", "lateralDelay", "extrinsicsCalibration", "driverMonitoringState",
                "driverMonitoringStateDEPRECATED", "deviceState")


# ************************** the drive **************************

@dataclasses.dataclass
class Drive:
  folder: Path
  raw: list  # as recorded, for modeld
  messages: list  # migrated, frame ids are the video's
  start: float  # s of logMonoTime at the first frame
  times: list[float]  # of each frame, s from the start


def load_drive(folder: Path) -> Drive:
  from openpilot.selfdrive.test.process_replay.migration import migrate_all
  from openpilot.tools.lib.framereader import FrameReader
  from openpilot.tools.lib.logreader import LogReader
  inputs.check_drive(folder)
  raw = sorted(LogReader(str(folder / "rlog.zst")), key=lambda m: m.logMonoTime)
  messages = sorted(migrate_all(raw, camera_states=True), key=lambda m: m.logMonoTime)
  frames = {}
  for m in messages:
    if m.which() == "narrowRoadCameraState":
      frames[m.narrowRoadCameraState.frameId] = m.logMonoTime / 1e9
  times = inputs.frame_times(frames, FrameReader(str(folder / "fcamera.hevc"), pix_fmt="nv12").frame_count)
  return Drive(folder, raw, messages, times[0], [t - times[0] for t in times])


def read_event(dat: bytes):
  from openpilot.cereal import messaging
  return messaging.log_from_bytes(dat)


def serialize(drive: Drive, m) -> tuple[float, str, bytes]:
  return m.logMonoTime / 1e9 - drive.start, m.which(), m.as_builder().to_bytes()


def ui_messages(drive: Drive, longitudinal: bool, state: str) -> list[tuple[float, str, bytes]]:
  """The drive's messages the screen reads, with what the demo pretends."""
  engagement = inputs.engagement(state)
  out = []
  for m in drive.messages:
    which = m.which()
    if which not in UI_SERVICES or (which == "selfdriveState" and engagement is not None):
      continue
    if which == "carParams":
      event = m.as_builder()
      if longitudinal:
        event.carParams.openpilotLongitudinalControl = True
      out.append((0., which, event.to_bytes()))  # it is logged late in the segment, the screen needs it from the start
    elif which == "carControl" and engagement is not None:
      event = m.as_builder()
      event.carControl.latActive = engagement.enabled
      out.append((m.logMonoTime / 1e9 - drive.start, which, event.to_bytes()))
    elif which in ("deviceState", "pandaStates"):
      event = m.as_builder()
      if which == "deviceState":
        event.deviceState.started = True
      else:
        for panda in event.pandaStates:
          panda.ignitionLine = True
      out.append((m.logMonoTime / 1e9 - drive.start, which, event.to_bytes()))
    else:
      out.append(serialize(drive, m))
  if engagement is not None:
    for at in drive.times:
      out.append((at, "selfdriveState", selfdrive_state(engagement).to_bytes()))
  return inputs.from_the_start(out)


def selfdrive_state(engagement: inputs.Engagement, alert: tuple[str, str] | None = None):
  from openpilot.cereal import log, messaging
  msg = messaging.new_message("selfdriveState", valid=True)
  s = msg.selfdriveState
  s.state, s.enabled, s.active, s.engageable = engagement.state, engagement.enabled, engagement.enabled, True
  if alert is not None:
    s.alertText1, s.alertText2 = alert
    s.alertSize, s.alertStatus = log.SelfdriveState.AlertSize.full, log.SelfdriveState.AlertStatus.critical
  return msg


# ************************** route and map **************************

class FakeSM:
  """What navd and mapsd read of a SubMaster, filled from the drive."""

  def __init__(self, services: tuple[str, ...]):
    self.data = dict.fromkeys(services)
    self.valid = dict.fromkeys(services, False)
    self.updated = dict.fromkeys(services, False)
    self.recv_time = dict.fromkeys(services, 0.0)
    self.logMonoTime = dict.fromkeys(services, 0)
    self.frame = 0

  def update(self, *args):
    pass

  def __getitem__(self, service):
    return self.data[service]

  def put(self, service: str, msg) -> None:
    self.data[service] = getattr(msg, service)
    self.valid[service], self.updated[service] = msg.valid, True
    self.recv_time[service], self.logMonoTime[service] = time.monotonic(), msg.logMonoTime

  def age(self, service: str, seconds: float) -> None:
    """Both of them dead-reckon from how old a fix is: that age is the drive's, not this computer's."""
    self.recv_time[service] -= max(seconds, 0.0)


class CapturePM:
  def __init__(self):
    self.at = 0.0
    self.sent: list[tuple[float, str, bytes]] = []

  def send(self, service: str, msg) -> None:
    msg.logMonoTime = int(self.at * 1e9) or 1
    self.sent.append((self.at, service, msg.to_bytes()))


def gps_timeline(drive: Drive) -> tuple[str, list]:
  for service in ("gpsLocationExternal", "gpsLocation"):
    fixes = [(m.logMonoTime / 1e9 - drive.start, m) for m in drive.messages if m.which() == service and getattr(m, service).hasFix]
    if fixes:
      return service, fixes
  raise SystemExit("this drive has no GPS fix: navigation can't be shown on it")


def plan_route(drive: Drive, destination: tuple[float, float], stored: dict | None, provider: str, end: float) -> list[tuple[float, str, bytes]]:
  """navd's own RouteEngine, at its own rate, on the drive's GPS."""
  from openpilot.common.params import Params
  from openpilot.selfdrive.navigation import navd, providers
  params = Params()
  params.put("NavDestination", {"latitude": destination[0], "longitude": destination[1]}, block=True)
  params.put("NavRoutingProvider", provider, block=True)
  service, fixes = gps_timeline(drive)
  sm, pm = FakeSM(("gpsLocationExternal", "gpsLocation")), CapturePM()

  class Stored(providers.RoutingProvider):
    name = stored["provider"] if stored else "stored"

    def route(self, request):
      return providers._check_steps([dict(s) for s in stored["steps"]])

  patches = [mock.patch.object(navd, "make_providers", lambda *a, **k: [Stored()])] if stored else []
  for p in patches:
    p.start()
  try:
    engine = navd.RouteEngine(sm, pm)
    times = [t for t, _ in fixes]
    for tick in range(int(end / NAV_PERIOD) + 1):
      at = tick * NAV_PERIOD
      sm.updated = dict.fromkeys(sm.updated, False)
      fix = inputs.latest(times, at)
      sm.put(service, fixes[fix or 0][1])  # the first fix is a moment after the first picture
      sm.age(service, at - times[fix or 0])
      sm.frame, pm.at = tick, at
      engine.update()
  finally:
    for p in patches:
      p.stop()
  if not any(read_event(dat).valid for _, s, dat in pm.sent if s == "navInstruction"):
    raise SystemExit(f"no route to {destination}: {params.get('NavStatus')}")
  return pm.sent


def default_tiles() -> str:
  from openpilot.tools.whiskers.maps import latest_build
  return latest_build()


def set_tiles(params, tiles: str) -> None:
  if tiles.startswith(("http://", "https://")):
    params.put("NavTilesSource", "http", block=True)
    params.put("NavTilesUrl", tiles, block=True)
  else:
    params.put("NavTilesPath", tiles, block=True)


def render_maps(drive: Drive, nav: list, count: int) -> tuple[np.ndarray, np.ndarray]:
  """The model's map for each frame, by mapsd's own code: (frames of 256 x 256, their timestamps; 0 is no map)."""
  from openpilot.selfdrive.navigation.mapsd import MapsD
  from openpilot.selfdrive.navigation.renderer import SIZE
  service, fixes = gps_timeline(drive)
  fix_times = [t for t, _ in fixes]
  routes = [(t, dat) for t, s, dat in nav if s == "navRoute"]
  route_times = [t for t, _ in routes]
  sm = FakeSM(("navRoute", "gpsLocationExternal", "gpsLocation"))
  maps, stamps = np.zeros((count, SIZE, SIZE), dtype=np.uint8), np.zeros(count, dtype=np.int64)
  mapsd, sent_route = MapsD(), None
  try:
    for i in range(count):
      at = drive.times[i]
      sm.updated = dict.fromkeys(sm.updated, False)
      route = inputs.latest(route_times, at)
      if route is not None and route != sent_route:
        sm.put("navRoute", read_event(routes[route][1]))
        sent_route = route
      fix = inputs.latest(fix_times, at)
      if fix is not None:
        sm.put(service, fixes[fix][1])
        sm.age(service, at - fix_times[fix])
      image, stamp = mapsd.update(sm)
      maps[i], stamps[i] = image, int((drive.start + at) * 1e9) if stamp else 0
  finally:
    mapsd.close()
  return maps, stamps


# ************************** the models **************************

class MapStream:
  """Stands in for mapsd under modeld's replay: the map of a frame is on the stream before the frame is."""

  def __init__(self, maps: np.ndarray, stamps: np.ndarray):
    self.maps, self.stamps, self.server = maps, stamps, None

  def __deepcopy__(self, memo):
    return self  # the replay harness copies its config, the server is one

  def config_callback(self, params, cfg, all_msgs) -> None:
    from msgq.visionipc import VisionIpcServer
    from openpilot.cereal.visionipc import VisionStreamType
    from openpilot.selfdrive.navigation.renderer import SIZE
    self.server = VisionIpcServer("mapsd")
    self.server.create_buffers_with_sizes(VisionStreamType.VISION_STREAM_MAP, 4, SIZE, SIZE, SIZE * SIZE, SIZE, SIZE * SIZE)
    self.server.start_listener()

  def send(self, frame: int) -> None:
    from openpilot.cereal.visionipc import VisionStreamType
    if self.server is not None and frame < len(self.maps):
      self.server.send(VisionStreamType.VISION_STREAM_MAP, self.maps[frame].tobytes(), frame, int(self.stamps[frame]), time.monotonic_ns())


def instruction_for_frames(drive: Drive, nav: list, count: int) -> list:
  """navd's last instruction before each frame, with the maneuver brought closer by the time since, as modeld would do itself."""
  from openpilot.cereal import log
  sent = [(t, dat) for t, s, dat in nav if s == "navInstruction"]
  times = [t for t, _ in sent]
  car = [(m.logMonoTime / 1e9 - drive.start, m.carState.vEgo) for m in drive.messages if m.which() == "carState"]
  car_times = [t for t, _ in car]
  out = []
  for i in range(count):
    at = drive.times[i]
    index = inputs.latest(times, at)
    if index is None:
      continue
    with log.Event.from_bytes(sent[index][1]) as event:
      msg = event.as_builder()
    speed = car[inputs.latest(car_times, at) or 0][1]
    msg.navInstruction.maneuverDistance -= max(speed, 0.0) * min(max(at - times[index], 0.0), 1.5)
    msg.logMonoTime = int((drive.start + at) * 1e9) - 1
    out.append(msg.as_reader())
  return out


def run_model(drive: Drive, count: int, navigation: list | None, maps, destination) -> tuple[dict[int, bytes], list]:
  """The real modeld process on the recorded frames. (modelV2 by frame, [(s, 'whiskersModelState', bytes)])."""
  from msgq.visionipc import VisionIpcServer
  from openpilot.cereal.visionipc import VisionStreamType
  from openpilot.selfdrive.test.process_replay import process_replay as pr
  from openpilot.tools.lib.framereader import FrameReader
  base = pr.get_process_config("modeld")
  stream = MapStream(*maps) if navigation is not None else None

  class CameraServer:
    def __init__(self, name):
      self.server = VisionIpcServer(name)

    def __getattr__(self, attribute):
      return getattr(self.server, attribute)

    def send(self, kind, data, frame, sof, eof):
      if stream is not None and kind == VisionStreamType.VISION_STREAM_NARROW_ROAD:
        stream.send(frame)
      return self.server.send(kind, data, frame, sof, eof)

  end = int((drive.start + drive.times[count - 1]) * 1e9) + 10_000_000
  whole = ("carParams", "initData", "narrowRoadEncodeIdx", "wideRoadEncodeIdx")  # a frame's index entry can come after it
  logs = [m for m in drive.raw if m.which() in MODEL_INPUTS and (m.which() in whole or m.logMonoTime <= end)]
  first = logs[0].logMonoTime
  for service in ("deviceState", "extrinsicsCalibration"):  # modeld needs them before the first frame
    msg = next(m for m in drive.raw if m.which() == service).as_builder()
    msg.logMonoTime = first
    logs.insert(1, msg.as_reader())
  if navigation is not None:
    logs = sorted(logs + navigation, key=lambda m: m.logMonoTime)
  cfg = dataclasses.replace(base, pubs=base.pubs + ["navInstruction"], subs=base.subs + ["whiskersModelState"], timeout=300,
                            config_callback=stream.config_callback if stream else None)
  params = {"WhiskersDrivingModel": "auto"}
  if navigation is not None:
    params["NavDestination"] = {"latitude": destination[0], "longitude": destination[1]}
  frs = {"narrowRoadCameraState": FrameReader(str(drive.folder / "fcamera.hevc"), pix_fmt="nv12"),
         "wideRoadCameraState": FrameReader(str(drive.folder / "ecamera.hevc"), pix_fmt="nv12")}
  watch_frames(frs["narrowRoadCameraState"], count)
  print(f"running modeld on {count} frames {'with' if navigation is not None else 'without'} a route ...", flush=True)
  started = time.monotonic()
  faulthandler.dump_traceback_later(MODEL_STARTS_WITHIN, exit=True)
  try:
    with mock.patch.object(pr, "VisionIpcServer", CameraServer):
      out = pr.replay_process(cfg, logs, frs, custom_params=params, disable_progress=True)
  finally:
    faulthandler.cancel_dump_traceback_later()
  print(f"  {len(out)} messages in {time.monotonic() - started:.0f} s", flush=True)
  models, states = {}, []
  for m in out:
    if m.which() == "modelV2":
      models[m.modelV2.frameId] = m.as_builder().to_bytes()
    elif m.which() == "whiskersModelState":
      states.append(serialize(drive, m))
  assert len(models) > 0.9 * count, f"modeld answered {len(models)} of {count} frames"
  return models, states


def watch_frames(reader, count: int) -> None:
  """The replay harness can deadlock in a way its own alarm never interrupts. Each frame it takes puts off a watchdog on
  another thread, which otherwise writes where everything stands and ends this process."""
  get, started = reader.get, time.monotonic()

  def watched(frame: int):
    faulthandler.dump_traceback_later(MODEL_STALLS_AFTER, exit=True)
    if frame % 100 == 0:
      print(f"  frame {frame} of {count} after {time.monotonic() - started:.0f} s", flush=True)
    return get(frame)

  reader.get = watched


def run_apart(command: list[str], timeout: float, tries: int = MODEL_TRIES) -> None:
  """Run a command in a process group of its own, again if it fails or stalls; nothing it started is left behind."""
  for attempt in range(1, tries + 1):
    child = subprocess.Popen(command, env=child_environment(), start_new_session=True)
    try:
      code = child.wait(timeout)
    except subprocess.TimeoutExpired:
      code = None
    finally:
      if hasattr(os, "killpg"):
        try:
          os.killpg(child.pid, signal.SIGKILL)  # modeld, started by the harness, outlives a killed parent
        except ProcessLookupError:
          pass
      child.kill()
      child.wait()
    if code == 0:
      return
    print(f"try {attempt} of {tries} " + ("took too long" if code is None else f"ended with {code}"), flush=True)
  raise SystemExit(f"failed {tries} times: {' '.join(command)}")


def child_environment() -> dict[str, str]:
  from openpilot.common.basedir import BASEDIR
  return os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, (BASEDIR, os.environ.get("PYTHONPATH"))))}


def child_command(option: str, job: Path, result: Path) -> list[str]:
  return [sys.executable, "-m", "openpilot.tools.whiskers.replay_demo", option, str(job), str(result)]


def model_in_child(job: dict, work: Path) -> tuple[dict[int, bytes], list]:
  path, result = work / "model_job.pkl", work / "model.pkl"
  path.write_bytes(pickle.dumps(job))
  result.unlink(missing_ok=True)
  run_apart(child_command("--model-job", path, result), timeout=3 * 3600)
  return pickle.loads(result.read_bytes())


def model_job(job: dict) -> tuple[dict[int, bytes], list]:
  drive, count = load_drive(job["folder"]), job["count"]
  navigation = None if job["nav"] is None else instruction_for_frames(drive, job["nav"], count)
  return run_model(drive, count, navigation, job["maps"], job["destination"])


def recorded_model(drive: Drive) -> tuple[dict[int, bytes], list]:
  """Without --infer: the model output the car logged, and a model state that says what it was: not given the route."""
  from openpilot.cereal import log
  # the log has the camera's frame ids, everything here the video's frame numbers
  number = {m.narrowRoadEncodeIdx.frameId: m.narrowRoadEncodeIdx.segmentId for m in drive.raw if m.which() == "narrowRoadEncodeIdx"}
  models = {}
  for m in drive.raw:
    if m.which() == "modelV2" and m.modelV2.frameId in number:
      model = m.as_builder()
      model.modelV2.frameId = number[m.modelV2.frameId]
      models[model.modelV2.frameId] = model.to_bytes()
  msg = log.Event.new_message(valid=True)
  msg.init("whiskersModelState")
  msg.whiskersModelState.activeModel, msg.whiskersModelState.requestedMode = "stock", "stock"
  return models, [(0., "whiskersModelState", msg.to_bytes())]


def model_stats(models: dict[str, tuple[dict[int, bytes], list]], count: int, moments: list[tuple[int, str]] = (),
                car_acceleration: dict[int, float] | None = None) -> dict:
  from openpilot.cereal import log
  from openpilot.selfdrive.modeld.constants import ModelConstants
  stats = {}
  ys, accelerations = {}, {}
  for variant, (by_frame, states) in models.items():
    values, planned = {}, {}
    for frame, dat in by_frame.items():
      with log.Event.from_bytes(dat) as event:
        position = event.modelV2.position
        values[frame] = float(np.interp(3.0, ModelConstants.T_IDXS[:len(position.y)], list(position.y)))
        planned[frame] = event.modelV2.action.desiredAcceleration
    ys[variant], accelerations[variant] = values, planned
    seen = []
    for _, _, dat in states:
      with log.Event.from_bytes(dat) as event:
        s = event.whiskersModelState
        seen.append((s.activeModel, s.routeConditioned))
    conditioned = sum(1 for _, c in seen if c)
    stats[f"{variant}: models reported"] = ", ".join(sorted({m for m, _ in seen}))
    stats[f"{variant}: reports with the route fed to the model"] = f"{conditioned} of {len(seen)}"
    stats[f"{variant}: frames with model output"] = f"{len([f for f in by_frame if f < count])} of {count}"
  if "off" in ys and "on" in ys:
    both = sorted(set(ys["off"]) & set(ys["on"]))
    difference = np.abs([ys["on"][f] - ys["off"][f] for f in both])
    stats["plan's lateral difference at 3 s, with vs. without route (m)"] = f"mean {difference.mean():.2f}, max {difference.max():.2f}"
    difference = np.abs([accelerations["on"][f] - accelerations["off"][f] for f in both])
    stats["planned acceleration difference, with vs. without route (m/s²)"] = f"mean {difference.mean():.2f}, max {difference.max():.2f}"
  for frame, name in moments:
    said = [f"planned {'with' if v == 'on' else 'without'} route {by_frame[frame]:+.2f}" for v, by_frame in accelerations.items() if frame in by_frame]
    if car_acceleration and frame in car_acceleration:
      said.append(f"the car did {car_acceleration[frame]:+.2f}")
    if said:
      stats[f"acceleration at {frame / inputs.FPS:g} s, {name} (m/s²)"] = ", ".join(said)
  return stats


# ************************** the screen **************************

class Recorder:
  """Every text the UI draws, with its box, color and clip region."""

  def __init__(self):
    import raylib_nb as rl
    from openpilot.system.ui.lib.text_measure import measure_text_cached
    self.boxes: list[checks.TextBox] = []
    self.clip = None
    self.hide = False  # leave all text out, to see what is behind it
    draw, begin, end = rl.draw_text_ex, rl.begin_scissor_mode, rl.end_scissor_mode

    def draw_text_ex(font, text, position, size, spacing, tint):
      if self.hide:
        return None
      box = measure_text_cached(font, text, size, spacing)  # scaled and with the fallback font, as drawn
      self.boxes.append(checks.TextBox(str(text), position.x, position.y, box.x, box.y, (tint.r, tint.g, tint.b, tint.a), self.clip))
      return draw(font, text, position, size, spacing, tint)

    def begin_scissor_mode(x, y, width, height):
      self.clip = (x, y, width, height)
      return begin(x, y, width, height)

    def end_scissor_mode():
      self.clip = None
      return end()

    rl.draw_text_ex, rl.begin_scissor_mode, rl.end_scissor_mode = draw_text_ex, begin_scissor_mode, end_scissor_mode


def caption_strip(width: int, lines: tuple[str, str]) -> np.ndarray:
  from PIL import Image, ImageDraw, ImageFont
  from openpilot.common.basedir import BASEDIR
  image = Image.new("RGB", (width, CAPTION_HEIGHT), (0, 0, 0))
  draw = ImageDraw.Draw(image)
  fonts = Path(BASEDIR) / "openpilot/selfdrive/assets/fonts"
  for i, (line, name, size) in enumerate(zip(lines, ("Inter-Bold.ttf", "Inter-Regular.ttf"), (46, 34), strict=True)):
    try:
      font = ImageFont.truetype(str(fonts / name), size)
    except OSError:
      font = ImageFont.load_default(size=size)
    while font.getlength(line) > width - 40 and size > 20:  # never cut off what says what is made up
      size -= 2
      font = font.font_variant(size=size)
    draw.text((20, 8 + i * 58), line, font=font, fill=(255, 210, 90) if i == 0 else (225, 225, 225))
  return np.asarray(image)


def shrink(frame: np.ndarray, resample: str = "BILINEAR"):
  """The screen with its caption at the videos' width, as an image of even height (H.264 wants that)."""
  from PIL import Image
  image = Image.fromarray(frame)
  height = 2 * round(image.height * VIDEO_WIDTH / image.width / 2)
  return image.resize((VIDEO_WIDTH, height), getattr(Image, resample))


def save_still(frame: np.ndarray, path: Path) -> None:
  shrink(frame, "LANCZOS").save(path, quality=86)


def ffmpeg_path() -> str:
  import ffmpeg
  return os.path.join(ffmpeg.BIN_DIR, "ffmpeg")


def encoder(path: Path, width: int, height: int, fps: int, out_width: int = VIDEO_WIDTH) -> subprocess.Popen:
  scale = ["-vf", f"scale={out_width}:-2"] if out_width != width else []
  command = [ffmpeg_path(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "pipe:0",
             *scale, "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-y", str(path)]
  return subprocess.Popen(command, stdin=subprocess.PIPE)


class Stacked:
  """The side by side video. comma's ffmpeg has no filter that stacks, so the first variant keeps its frames on disk and the
  second puts its own under them as it draws."""

  def __init__(self, keep: str | None, above: str | None, out: Path):
    self.keep, self.above, self.out = Path(keep) if keep else None, Path(above) if above else None, out
    self.video: subprocess.Popen | None = None
    if self.keep:
      self.keep.mkdir(parents=True, exist_ok=True)

  def add(self, frame: int, screen: np.ndarray) -> None:
    from PIL import Image
    if not (self.keep or self.above):
      return
    small = shrink(screen)
    if self.keep:
      small.save(self.keep / f"{frame}.jpg", quality=95)
    if self.above:
      both = np.concatenate([np.asarray(Image.open(self.above / f"{frame}.jpg")), np.asarray(small)])
      if self.video is None:
        self.video = encoder(self.out, both.shape[1], both.shape[0], inputs.FPS, out_width=both.shape[1])
      self.video.stdin.write(both.tobytes())

  def close(self) -> None:
    if self.video is not None:
      self.video.stdin.close()
      assert self.video.wait(300) == 0, "ffmpeg failed on the side by side"
      self.video = None


def render(job: dict) -> dict:
  """One variant on the real screen. Returns the checks and findings."""
  import raylib_nb as rl
  from msgq.visionipc import VisionIpcServer
  from openpilot.cereal import log, messaging
  from openpilot.cereal.visionipc import VisionStreamType
  from openpilot.common.params import Params, UnknownKeyName
  from openpilot.common.version import terms_version, training_version
  from openpilot.selfdrive.navigation import destinations
  from openpilot.selfdrive.ui.whiskers import nav_text
  from openpilot.tools.lib.framereader import FrameReader

  variant, navigating = job["variant"], job["variant"] == "on"
  folder, out = Path(job["drive"]), Path(job["out"])
  timeline = inputs.Timeline(job["messages"])
  models = job["models"]
  times, frames_wanted = job["times"], range(*job["frames"])
  longitudinal, engagement = job["longitudinal"], inputs.engagement(job["state"])

  params = Params()
  for key, value in (("HasAcceptedTerms", terms_version), ("CompletedTrainingVersion", training_version), ("DongleId", "UnregisteredDevice")):
    params.put(key, value, block=True)
  params.put_bool("NavigationEnabled", True, block=True)
  params.put_bool("WhiskersDriveStarted", True, block=True)  # it is in the middle of a drive, wherever the car is standing
  for name, value in job["settings"].items():
    try:
      params.put_bool(name, value, block=True)
    except UnknownKeyName:
      print(f"  this version has no setting {name}", flush=True)
  CP = next(read_event(dat) for _, s, dat in job["messages"] if s == "carParams").carParams.as_builder()
  CP.alphaLongitudinalAvailable = False
  params.put("CarParamsPersistent", CP.to_bytes(), block=True)
  if job["tiles"]:
    set_tiles(params, job["tiles"])
  if navigating:
    latitude, longitude = job["destination"]
    destinations.set_destination(params, destinations.make_place(latitude, longitude, job["destination_name"], ""))

  from openpilot.selfdrive.ui import UI_BORDER_SIZE
  from openpilot.selfdrive.ui.layouts.main import MainLayout, MainState
  from openpilot.selfdrive.ui.onroad.augmented_road_view import BORDER_COLORS, ENGAGED_LINE_WIDTH
  from openpilot.selfdrive.ui.ui_state import UIStatus, device, ui_state
  from openpilot.selfdrive.ui.whiskers import map_view, nav_panel
  from openpilot.selfdrive.ui.whiskers.overlays import stopped_timer
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.whiskers import theme

  # the map and the arrival time go by the drive's clock, not by how fast this computer draws
  clock = [0.0]
  wall = job["drive_unix"]
  zone = datetime.timezone(datetime.timedelta(hours=job["utc_offset"]))
  ahead = [0.0]  # the map only redraws when its clock moves on: this moves it while the picture stands still, and keeps it from going back
  # on the 3X a redraw of the map is spread over frames by perf_counter; standing still, it is done at once, however slow this computer is
  nav_panel.time = map_view.time = SimpleNamespace(monotonic=lambda: clock[0] + ahead[0], perf_counter=lambda: 0.0)
  format_arrival = nav_panel.format_arrival
  nav_panel.format_arrival = lambda seconds, metric: format_arrival(seconds, metric, datetime.datetime.fromtimestamp(wall + clock[0], zone))

  road, wide = FrameReader(str(folder / "fcamera.hevc"), pix_fmt="nv12"), FrameReader(str(folder / "ecamera.hevc"), pix_fmt="nv12")
  camera = VisionIpcServer("camerad")
  for stream, reader in ((VisionStreamType.VISION_STREAM_NARROW_ROAD, road), (VisionStreamType.VISION_STREAM_WIDE_ROAD, wide)):
    camera.create_buffers(stream, 4, reader.w, reader.h)
  camera.start_listener()
  rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("replay demo", fps=inputs.FPS)
  recorder = Recorder()
  layout = MainLayout()
  device.set_override_interactive_timeout(99999)
  frames = gui_app.render()
  services = sorted(set(timeline.services) | {"selfdriveState", "modelV2", "whiskersModelState"} |
                    ({"navInstruction", "navRoute", "whiskersNavState"} if navigating else set()))
  pm = messaging.PubMaster(services)
  onroad = layout._layouts[MainState.ONROAD]
  # so does the time at a stop; the sample is the second minute of its drive, and the first shows none
  onroad.clock = lambda: ui_state.started_time + stopped_timer.NOT_BEFORE + clock[0]

  def publish(service: str, dat: bytes, steering: bool | None = None) -> None:
    with log.Event.from_bytes(dat) as event:
      msg = event.as_builder()
    if steering is not None:
      msg.carControl.latActive = steering
    msg.logMonoTime = time.monotonic_ns()
    pm.send(service, msg)

  def send(frame: int, override_state=None, still: bool = False) -> None:
    at = times[frame]
    clock[0] = at
    for stream, reader in ((VisionStreamType.VISION_STREAM_NARROW_ROAD, road), (VisionStreamType.VISION_STREAM_WIDE_ROAD, wide)):
      stamp = int((1 + at) * 1e9)
      camera.send(stream, np.ascontiguousarray(reader.get(frame)).tobytes(), frame, stamp, stamp)
    if frame in models:
      publish("modelV2", models[frame])
    for service in timeline.services:
      only_new = service in ("gpsLocationExternal", "gpsLocation") and not still  # a picture standing still: or the fix goes stale
      if service == "selfdriveState" and override_state is not None:
        continue
      dat = timeline.at(service, at, only_new=only_new)
      if dat is not None:
        publish(service, dat, override_state.selfdriveState.active if service == "carControl" and override_state is not None else None)
    if override_state is not None:
      publish("selfdriveState", override_state.to_bytes())

  def step(frame: int, override_state=None, still: bool = False) -> np.ndarray:
    if still:
      ahead[0] += 0.5
    send(frame, override_state, still)
    ui_state.update()
    recorder.boxes.clear()
    next(frames)
    return np.asarray(rl.cpu.screen())[::-1, :, :3]

  # to the driving screen, with the map's tiles loaded, before the first recorded frame
  first = frames_wanted[0]
  for _ in range(20):
    step(first, still=True)
    time.sleep(0.02)
  if navigating:
    deadline = time.monotonic() + 90
    while not onroad.navigation.map_view.has_roads and time.monotonic() < deadline:
      step(first, still=True)
      time.sleep(0.05)
    for _ in range(20):
      step(first, still=True)
      time.sleep(0.05)

  assert ui_state.started, "the screen never went to driving"
  lines = inputs.caption(variant, engagement_choice=job["state"], inferred=job["inferred"], longitudinal=longitudinal, sample=job["sample"])
  banner = caption_strip(gui_app.width, lines)
  findings: list[checks.Finding] = []
  results: list[dict] = [{"variant": variant, **inputs.model_coverage(frames_wanted, models)}]
  stills = dict(job["moments"])
  video = encoder(out / f"{inputs.VARIANTS[variant]}.mp4", gui_app.width, gui_app.height + CAPTION_HEIGHT, inputs.FPS)
  assert video.stdin is not None
  stacked = Stacked(job.get("keep"), job.get("above"), out / "side_by_side.mp4")
  seen_cluster = False
  tally = {name: [0, 0] for name in ("speed", "border", "path", "lead", "panel", "banner", "status", "map", "map place", "route drawn")}

  def expect(name: str, ok: bool) -> None:
    tally[name][0] += 1
    tally[name][1] += not ok

  def map_in_place() -> bool:
    source = nav_panel.latest_gps_source(ui_state.sm)
    fix = ui_state.sm[source] if source is not None else None
    return fix is None or checks.map_in_place(onroad.navigation.pose.tracker, fix.longitude, fix.latitude)

  def without_text(frame: int, override_state=None, still: bool = False) -> np.ndarray:
    recorder.hide = True
    try:
      return step(frame, override_state, still).copy()
    finally:
      recorder.hide = False

  def inspect(screen: np.ndarray, background: np.ndarray, where: str, state: inputs.Engagement | None, check_layout: bool = True) -> None:
    nonlocal seen_cluster
    texts = [b.text for b in recorder.boxes]
    car = ui_state.sm["carState"]
    seen_cluster = seen_cluster or car.vEgoCluster != 0
    speed = inputs.speed_text(car.vEgoCluster if seen_cluster else car.vEgo)
    status = ui_state.status
    found = checks.check_texts(recorder.boxes, (gui_app.width, gui_app.height), where, background)
    findings.extend(found if check_layout else [f for f in found if f.kind in ("clipped", "shortened")])
    for text in texts:
      if text in ("Waiting for GPS", "Loading map", "No map tiles") or text.startswith("Directions only: waiting"):
        findings.append(checks.Finding("missing", "fail", f"{where}: the screen says '{text}'"))
    alert = ui_state.sm["selfdriveState"].alertSize != log.SelfdriveState.AlertSize.none
    if alert:
      return
    expect("speed", speed in texts)
    if state is not None:
      expect("border", (status == UIStatus.ENGAGED and state.state == "enabled") or
             (status == UIStatus.OVERRIDE and state.state == "overriding") or (status == UIStatus.DISENGAGED and not state.enabled))
    camera_width = onroad._content_rect.width + 2 * UI_BORDER_SIZE
    middle = gui_app.height // 2
    if status == UIStatus.ENGAGED:
      left = theme.ENGAGED_LINE[0]
      expect("border", checks.near(screen[middle, UI_BORDER_SIZE - ENGAGED_LINE_WIDTH // 2], (left.r, left.g, left.b)))
    else:
      color = BORDER_COLORS[status]
      expect("border", checks.near(screen[middle, 5], (color.r, color.g, color.b)))
    modeled = ui_state.sm.recv_frame["modelV2"] > 0  # nothing of the model can be drawn before its first message
    if modeled and car.vEgo > 2:  # a standing car plans no way, and none is drawn
      expect("path", onroad.model_renderer._path.projected_points.size > 0)
    lead = ui_state.sm["radarState"].leadOne
    if modeled and longitudinal and lead.present and lead.dRel < 80:
      expect("lead", any(len(v.glow) for v in onroad.model_renderer._lead_vehicles))
    if not navigating:
      expect("panel", onroad._panel_rect is None and onroad._button_rect is None)
      return
    showing = onroad._panel_rect is not None
    expect("panel", showing != onroad.hidden)
    if not showing:
      return
    panel = onroad._panel_rect
    expect("panel", abs(camera_width + panel.width - gui_app.width) <= 2)
    instruction = ui_state.sm["navInstruction"]
    expect("banner", nav_text.format_distance(instruction.maneuverDistance, False) in texts)
    sm = ui_state.sm
    expected, _ = nav_text.route_use_status(sm["whiskersModelState"], sm.alive["whiskersModelState"], nav_text.steers(sm))
    expect("status", expected in texts)
    expect("map", onroad.navigation.map_view.has_roads)
    expect("map place", map_in_place())
    area = screen[int(panel.y):int(panel.y + panel.height), int(panel.x):int(panel.x + panel.width)]
    expect("route drawn", checks.count_color(area, map_view.ROUTE_COLOR) > 400)

  try:
    for frame in frames_wanted:
      inspected = frame in stills or (frame - first) % TEXT_CHECK_EVERY == 0
      background = without_text(frame) if inspected else None
      screen = step(frame)
      full = np.concatenate([banner, screen])
      video.stdin.write(full.tobytes())
      stacked.add(frame, full)
      if background is not None:
        inspect(screen, background, f"{variant} at {times[frame]:.1f} s", engagement)
      if frame in stills:
        save_still(full, out / f"{inputs.VARIANTS[variant]}_{stills[frame]}.jpg")
    video.stdin.close()
    assert video.wait(300) == 0, "ffmpeg failed"
    stacked.close()

    # the other states and what the panel does, on one moment's picture
    frame = next(iter(stills)) if stills else first
    variations = [("disengaged", "disengaged", None, False), ("override", "override", None, False),
                  ("alert", "engaged", ("TAKE CONTROL IMMEDIATELY", "Demo alert, not from this drive"), False)]
    if navigating:
      variations.append(("panel_hidden", "engaged", None, True))
    ahead[0] += times[frames_wanted[-1]] - times[frame]  # the picture goes back in time, the map's clock must not
    if navigating:  # nor does the panel's progress along the route go back: it gets a fresh one, which finds the car anywhere on it
      onroad.navigation.pose = nav_panel.Pose()
      onroad.navigation.pose.set_route(onroad.navigation._route)
    for name, choice, alert, hidden in variations:
      onroad.hidden = hidden
      state = inputs.engagement(choice)
      message = selfdrive_state(state, alert)
      for _ in range(20):
        step(frame, message, still=True)
      background = without_text(frame, message, still=True)
      screen = step(frame, message, still=True)
      inspect(screen, background, f"{variant}, {name}", state, check_layout=alert is None)
      if alert is not None and navigating:
        results.append({"variant": variant, "check": "a critical alert takes the whole screen", "ok": onroad._panel_rect is None,
                        "detail": "panel gone" if onroad._panel_rect is None else "the panel is still there"})
      elif navigating and not hidden:
        results.append({"variant": variant, "check": f"the map in the {name} still is where the car is", "ok": map_in_place(),
                        "detail": "at the car" if map_in_place() else "somewhere else along the route"})
      if hidden:
        results.append({"variant": variant, "check": "a tap hides the panel and leaves the button",
                        "ok": onroad._panel_rect is None and onroad._button_rect is not None,
                        "detail": "button shown" if onroad._button_rect is not None else "no button"})
      note = inputs.caption(variant, engagement_choice=choice, inferred=job["inferred"], longitudinal=longitudinal, sample=job["sample"])
      second = f"Made up for this still: {name.replace('_', ' ')}. {note[1]}"
      save_still(np.concatenate([caption_strip(gui_app.width, (note[0], second)), screen]), out / f"{inputs.VARIANTS[variant]}_state_{name}.jpg")
    onroad.hidden = False
  finally:
    for process in (video, stacked.video):
      if process is not None and process.poll() is None:
        process.kill()
    layout._layouts.clear()
    gui_app.close()

  labels = {"speed": "the speed shown is the car's", "border": "the border's color says the state", "path": "the model's path is drawn",
            "lead": "the lead marker is on the lead car", "panel": "the panel is there only with navigation, beside the camera",
            "banner": "the banner counts down navd's distance", "status": "the footer says what the model really does with the route",
            "route drawn": "the route is drawn on the map", "map": "the map has roads",
            "map place": "the map is where the car is"}
  for name, (count, bad) in tally.items():
    if count:
      results.append({"variant": variant, "check": labels[name], "ok": bad == 0, "detail": f"{count - bad} of {count} samples"})
      if bad:
        findings.append(checks.Finding("wrong-state", "fail", f"{variant}: '{labels[name]}' failed in {bad} of {count} samples"))
  return {"checks": results, "findings": [f.as_dict() for f in findings]}


# ************************** putting it together **************************

def drive_clock(drive: Drive) -> tuple[float, int]:
  """The drive's start as Unix time, and the hours of its time zone from the GPS longitude (close enough for an arrival time)."""
  for m in drive.messages:
    if m.which() in ("gpsLocationExternal", "gpsLocation"):
      g = getattr(m, m.which())
      if g.hasFix and g.unixTimestampMillis:
        return g.unixTimestampMillis / 1000 - (m.logMonoTime / 1e9 - drive.start), round(g.longitude / 15)
  return time.time(), 0  # noqa: TID251 - only for the arrival time shown


def car_acceleration(drive: Drive, moments: list[tuple[int, str]]) -> dict[int, float]:
  """What the car really did at each moment."""
  car = [(m.logMonoTime / 1e9 - drive.start, m.carState.aEgo) for m in drive.messages if m.which() == "carState"]
  times = [t for t, _ in car]
  return {frame: car[inputs.latest(times, drive.times[frame]) or 0][1] for frame, _ in moments}


def render_in_child(job: dict, work: Path) -> dict:
  """Each variant in its own process: the UI keeps its state in module singletons."""
  path, result = work / f"{job['variant']}.pkl", work / f"{job['variant']}.json"
  path.write_bytes(pickle.dumps(job))
  subprocess.run(child_command("--render-job", path, result), check=True, timeout=1800, env=child_environment())
  return json.loads(result.read_text())


def coordinates(text: str) -> tuple[float, float]:
  latitude, longitude = (float(v) for v in text.split(","))
  return latitude, longitude


def parse(argv: list[str] | None = None) -> argparse.Namespace:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("out", type=Path, nargs="?", default=Path("replay_demo_out"))
  p.add_argument("--navigation", action=argparse.BooleanOptionalAction, default=None, help="only with, or only without (default: both)")
  p.add_argument("--state", choices=inputs.STATES, default="engaged", help="what selfdriveState says; 'recorded' keeps the drive's own")
  p.add_argument("--setting", action="append", default=[], metavar="NAME=on|off", help="switch a setting, such as WhiskersNightScreen=on")
  p.add_argument("--longitudinal", action=argparse.BooleanOptionalAction, default=True, help="show the screen as with WhiskersPilot longitudinal")
  p.add_argument("--infer", action=argparse.BooleanOptionalAction, default=True,
                 help="run modeld on the frames; --no-infer shows the recorded model output, which never saw a route")
  p.add_argument("--drive", type=Path, help="a segment folder with rlog.zst, fcamera.hevc and ecamera.hevc (default: the public sample)")
  p.add_argument("--destination", type=coordinates, help="latitude,longitude (default for the sample: Dove Street)")
  p.add_argument("--destination-name", default="Destination")
  p.add_argument("--live-routing", action="store_true", help="ask the routing server rather than use the stored route of the sample")
  p.add_argument("--provider", default="valhalla", choices=("valhalla", "mapbox", "auto"), help="with --live-routing or --drive")
  p.add_argument("--tiles", help="a .pmtiles file or URL (default: the latest Protomaps build)")
  p.add_argument("--start", type=float, default=0.0, help="seconds into the drive")
  p.add_argument("--seconds", type=float, help="how long (default: to the end)")
  p.add_argument("--moments", nargs="+", help="stills, such as 8 42:stopped (seconds, or seconds:name)")
  p.add_argument("--cache", type=Path, default=Path.home() / ".cache" / "whiskers_replay_demo", help="where the sample drive is kept")
  p.add_argument("--render-job", nargs=2, type=Path, help=argparse.SUPPRESS)
  p.add_argument("--model-job", nargs=2, type=Path, help=argparse.SUPPRESS)
  return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
  args = parse(argv)
  from openpilot.common.hardware import PC
  if not PC:
    raise SystemExit("replay_demo.py is a computer's tool: it downloads and replays drives, which the device must not do")
  from openpilot.common.prefix import OpenpilotPrefix
  if args.model_job:
    job_path, result_path = args.model_job
    result_path.write_bytes(pickle.dumps(model_job(pickle.loads(job_path.read_bytes()))))
    return 0
  if args.render_job:
    job_path, result_path = args.render_job
    with OpenpilotPrefix():
      result_path.write_text(json.dumps(render(pickle.loads(job_path.read_bytes()))))
    return 0

  wanted = inputs.variants(args.navigation)
  settings = inputs.settings(args.setting)
  sample = inputs.is_sample(args.drive)
  folder = args.drive or inputs.fetch(args.cache / "sample")
  args.out.mkdir(parents=True, exist_ok=True)
  drive = load_drive(folder.resolve())
  frames = inputs.frame_range(len(drive.times), args.start, args.seconds)
  moments = inputs.moments(args.moments if args.moments or sample else [], frames)

  destination = args.destination or (inputs.SAMPLE_DESTINATION if sample else None)
  stored = inputs.stored_route() if sample and args.destination is None and not args.live_routing else None
  nav, maps, tiles = [], None, None
  if "on" in wanted:
    if destination is None:
      raise SystemExit("navigation needs a destination: --destination latitude,longitude (or --no-navigation)")
    tiles = args.tiles or default_tiles()
    if not tiles.startswith(("http://", "https://")):
      tiles = str(Path(tiles).resolve())
    with OpenpilotPrefix():
      from openpilot.common.params import Params
      set_tiles(Params(), tiles)
      print("planning the route with navd ...", flush=True)
      nav = plan_route(drive, destination, stored, args.provider, drive.times[frames[-1]])
      if args.infer:
        print("drawing the model's map with mapsd ...", flush=True)
        maps = render_maps(drive, nav, frames.stop)
        valid = int((maps[1] != 0).sum())
        print(f"  {valid} of {frames.stop} frames have a map", flush=True)
        if valid < 0.5 * frames.stop:
          raise SystemExit(f"mapsd could not draw the map from {tiles}")

  models = {}
  with tempfile.TemporaryDirectory() as temporary:
    for variant in wanted:
      if not args.infer:
        models[variant] = recorded_model(drive)
        continue
      job = {"folder": drive.folder, "count": frames.stop, "nav": nav if variant == "on" else None,
             "maps": maps if variant == "on" else None, "destination": destination}
      models[variant] = model_in_child(job, Path(temporary))

  messages = ui_messages(drive, args.longitudinal, args.state)
  unix, offset = drive_clock(drive)
  result: dict[str, list] = {"checks": [], "findings": []}
  with tempfile.TemporaryDirectory() as temporary:
    for variant in wanted:
      pair = {}
      if len(wanted) == 2:
        pair = {"keep": str(Path(temporary) / "frames")} if variant == wanted[0] else {"above": str(Path(temporary) / "frames")}
      job = {**pair, "variant": variant, "drive": str(drive.folder), "out": str(args.out.resolve()), "times": drive.times, "moments": moments,
             "frames": (frames.start, frames.stop), "state": args.state, "longitudinal": args.longitudinal, "inferred": args.infer,
             "sample": sample, "tiles": tiles if variant == "on" else None, "destination": destination,
             "destination_name": "Dove Street" if sample and args.destination is None else args.destination_name,
             "drive_unix": unix, "utc_offset": offset, "settings": settings,
             "messages": messages + models[variant][1] + (nav if variant == "on" else []), "models": models[variant][0]}
      print(f"rendering the screen, {inputs.VARIANTS[variant].replace('_', ' ')} ...", flush=True)
      started = time.monotonic()
      one = render_in_child(job, Path(temporary))
      print(f"  {len(frames)} frames in {time.monotonic() - started:.0f} s", flush=True)
      result["checks"] += one["checks"]
      result["findings"] += one["findings"]

  if len(wanted) == 2:
    from PIL import Image
    for _, name in moments:
      pair = [Image.open(args.out / f"{inputs.VARIANTS[v]}_{name}.jpg") for v in wanted]
      both = Image.new("RGB", (pair[0].width, sum(i.height for i in pair) + 8), (255, 210, 90))
      y = 0
      for image in pair:
        both.paste(image, (0, y))
        y += image.height + 8
      both.save(args.out / f"compare_{name}.jpg", quality=86)

  findings = checks.dedupe([checks.Finding(**f) for f in result["findings"]])
  route_source = "none" if "on" not in wanted else "stored Valhalla answer" if stored else f"live {args.provider}"
  report = {"verdict": "FAIL" if any(not c["ok"] for c in result["checks"]) else checks.verdict(findings),
            "inputs": {"drive": inputs.SAMPLE_URL if sample else str(folder), "frames shown": f"{frames.start} to {frames.stop} at {inputs.FPS} fps",
                       "destination": str(destination) if "on" in wanted else "none", "route": route_source, "map": tiles or "none",
                       "selfdriveState": args.state, "WhiskersPilot longitudinal": args.longitudinal,
                       "settings changed": ", ".join(f"{name} {'on' if value else 'off'}" for name, value in settings.items()),
                       "model output": "modeld run on the frames" if args.infer else "recorded"},
            "checks": result["checks"], "findings": [dict(f.as_dict(), frames=n) for f, n in findings],
            "model": model_stats(models, frames.stop, moments, car_acceleration(drive, moments))}
  (args.out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
  (args.out / "report.md").write_text(checks.report_markdown(report), encoding="utf-8")
  print(checks.report_markdown(report))
  print(f"written to {args.out}")
  return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
  sys.exit(main())
