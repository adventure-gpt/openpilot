#!/usr/bin/env python3
"""Make the recorded drive that Settings, Whiskers, Drive Preview plays on the 3X (WhiskersPilot).

  python openpilot/tools/whiskers/drive_preview_build.py                 # into openpilot/selfdrive/assets/whiskers/drive_preview
  python openpilot/tools/whiskers/drive_preview_build.py --work /tmp/x   # keeps the driving models' answers there, for the next run

It is replay_demo.py's sample drive, with everything that takes a computer done here: the route is planned by navd, the stock model and the
route model run on the recorded frames, and the map around the route is cut out of a Protomaps build. What the 3X gets is what its driving
screen would have received, 20 times a second, and the road video. The screen itself isn't in there: the 3X draws that, with its own code and
settings. Needs a built openpilot, internet, and go-pmtiles (see maps.py). Run it again after a change to the driving models, to navd's
messages, or to the sample drive. See docs/whiskerspilot/DRIVE-PREVIEW.md.
"""
from __future__ import annotations

import argparse
import json
import math
import pickle
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import zstandard

from openpilot.tools.whiskers import demo_inputs as inputs
from openpilot.tools.whiskers import replay_demo as demo
from openpilot.whiskers import drive_preview as preview

# what the screen reads of the drive. The rest of the log isn't needed, and some of it says more about the recording car than anyone has to know
EVERY_FRAME = ("carState", "carControl", "carOutput", "controlsState", "longitudinalPlan", "radarState", "vehicleParameters", "wideRoadCameraState",
               "extrinsicsCalibration", "gpsLocationExternal", "gpsLocation")
ONCE = ("carParams", "deviceState", "narrowRoadCameraState", "selfdriveState")
MODEL_FIELDS = ("frameId", "frameIdExtra", "timestampEof", "position", "velocity", "acceleration", "laneLines", "laneLineProbs", "roadEdges",
                "roadEdgeStds", "action", "confidence")
MANTISSA = 11  # bits kept of the model's numbers, 1 part in 4000: far below a pixel, and it halves the file
MAP_MARGIN = 900.0  # m around the route: more than the map shows at once
VIDEO_CRF = 25


def shorter(values) -> list[float]:
  """Floats with fewer bits, which compress."""
  bits = np.asarray(list(values), dtype=np.float32).view(np.uint32)
  drop = 23 - MANTISSA
  rounded = ((bits.astype(np.uint64) + (1 << (drop - 1))) >> drop << drop).astype(np.uint32).view(np.float32)
  return np.where(np.isfinite(rounded), rounded, 0.0).tolist()


def smaller_model(dat: bytes):
  """modelV2 with only what is drawn."""
  from openpilot.cereal import messaging
  full = demo.read_event(dat).modelV2
  msg = messaging.new_message("modelV2", valid=True)
  out = msg.modelV2
  for name in MODEL_FIELDS:
    value = getattr(full, name)
    if name in ("position", "velocity", "acceleration"):
      copy_xyz(value, getattr(out, name))
    elif name in ("laneLines", "roadEdges"):
      lines = out.init(name, len(value))
      for i, line in enumerate(value):
        copy_xyz(line, lines[i])
    elif name in ("laneLineProbs", "roadEdgeStds"):
      setattr(out, name, shorter(value))
    else:
      setattr(out, name, value)
  out.meta.laneChangeState, out.meta.laneChangeDirection = full.meta.laneChangeState, full.meta.laneChangeDirection
  return msg


def copy_xyz(source, target) -> None:
  target.t = shorter(source.t)
  for axis in ("x", "y", "z"):
    setattr(target, axis, shorter(getattr(source, axis)))


def small_once(service: str, dat: bytes):
  """The messages that are the same all along, without what identifies the recording car and device."""
  from openpilot.cereal import messaging
  event = demo.read_event(dat)
  if service == "carParams":
    msg = event.as_builder()
    msg.carParams.carVin = ""
    msg.carParams.init("carFw", 0)
    return msg
  msg = messaging.new_message(service, valid=True)
  if service == "deviceState":
    msg.deviceState.started, msg.deviceState.deviceType = True, event.deviceState.deviceType
  elif service == "narrowRoadCameraState":
    msg.narrowRoadCameraState.sensor = event.narrowRoadCameraState.sensor
  else:
    return event.as_builder()
  return msg


def by_frame(messages: list[tuple[float, str, bytes]], times: list[float], services: tuple[str, ...]) -> list[tuple[int, str, bytes]]:
  """(frame, service, message): the latest there was at each frame, once. As the replay demo sends them."""
  timeline, out = inputs.Timeline(m for m in messages if m[1] in services), []
  for frame, at in enumerate(times):
    for service in timeline.services:
      dat = timeline.at(service, at, only_new=True)
      if dat is not None:
        out.append((frame, service, dat))
  return out


def write_events(path: Path, events: list) -> None:
  """[(frame, message builder)], as a log is written."""
  parts = []
  for frame, msg in events:
    msg.logMonoTime = preview.stamp(frame)
    parts.append(msg.to_bytes())
  data = b"".join(parts)
  path.write_bytes(zstandard.ZstdCompressor(level=19).compress(data))
  print(f"  {path.name}: {len(events)} messages, {len(data) / 1e6:.1f} MB, {path.stat().st_size / 1e6:.2f} MB compressed", flush=True)


def shown_cameras(speeds: list[float]) -> list[bool]:
  """Whether the screen shows the wide camera at each frame, by the screen's own rule: below 11 mph, and back above 22."""
  from openpilot.selfdrive.ui.onroad.augmented_road_view import ROAD_CAM_MIN_SPEED, WIDE_CAM_MAX_SPEED
  wide, out = False, []
  for speed in speeds:
    wide = speed < WIDE_CAM_MAX_SPEED or (wide and speed <= ROAD_CAM_MIN_SPEED)
    out.append(wide)
  return out


def write_video(folder: Path, wide: list[bool], path: Path) -> tuple[int, int]:
  """One video of what the screen shows, going over to the wide camera where the screen does. If it is there already, it stays."""
  from openpilot.tools.lib.framereader import FrameReader
  road, other = (FrameReader(str(folder / name), pix_fmt="nv12") for name in ("fcamera.hevc", "ecamera.hevc"))
  assert (road.w, road.h) == (other.w, other.h), "the two cameras' pictures differ in size"
  if path.is_file():
    return road.w, road.h
  unfinished = path.with_suffix(".part.mp4")
  command = [demo.ffmpeg_path(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "nv12", "-s", f"{road.w}x{road.h}", "-r", str(inputs.FPS), "-i", "pipe:0",
             "-c:v", "libx264", "-preset", "veryslow", "-crf", str(VIDEO_CRF), "-pix_fmt", "yuv420p", "-g", str(inputs.FPS), "-bf", "2",
             "-an", "-movflags", "+faststart", "-y", str(unfinished)]
  encoder = subprocess.Popen(command, stdin=subprocess.PIPE)
  assert encoder.stdin is not None
  for frame, use_wide in enumerate(wide):
    encoder.stdin.write(np.ascontiguousarray((other if use_wide else road).get(frame)).tobytes())
  encoder.stdin.close()
  assert encoder.wait(600) == 0, "ffmpeg failed"
  unfinished.replace(path)
  print(f"  {path.name}: {len(wide)} pictures, {path.stat().st_size / 1e6:.2f} MB", flush=True)
  return road.w, road.h


def write_map(route: np.ndarray, source: str, cli: str, path: Path) -> None:
  """The map tiles around (longitude, latitude) rows."""
  from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE
  latitude = MAP_MARGIN / METERS_PER_DEGREE
  longitude = latitude / math.cos(math.radians(float(route[:, 1].mean())))
  west, south = route.min(axis=0) - (longitude, latitude)
  east, north = route.max(axis=0) + (longitude, latitude)
  subprocess.run([cli, "extract", source, str(path), f"--bbox={west:.6f},{south:.6f},{east:.6f},{north:.6f}", "--minzoom=15", "--maxzoom=15"], check=True)
  print(f"  {path.name}: {path.stat().st_size / 1e6:.2f} MB", flush=True)


def models(drive, nav: list, tiles: str, work: Path) -> dict[str, tuple[dict[int, bytes], list]]:
  """What the stock model said without a route, and the route model with it. Each takes about half an hour on one core, so they run at the
  same time, and their answers are kept in the work folder."""
  count, kept = len(drive.times), {variant: work / f"model_{variant}.pkl" for variant in ("off", "on")}
  jobs = {}
  for variant in (v for v, path in kept.items() if not path.is_file()):
    jobs[variant] = {"folder": drive.folder, "count": count, "nav": None, "maps": None, "destination": inputs.SAMPLE_DESTINATION}
    if variant == "on":
      print("drawing the model's map with mapsd ...", flush=True)
      maps = demo.render_maps(drive, nav, count)
      jobs[variant] |= {"nav": nav, "maps": maps}
      valid = np.count_nonzero(maps[1])
      if valid < 0.5 * count:
        raise SystemExit(f"mapsd could not draw the map from {tiles}: {valid} of {count} frames")

  def run(variant: str) -> None:
    folder = work / f"job_{variant}"
    folder.mkdir(exist_ok=True)
    kept[variant].write_bytes(pickle.dumps(demo.model_in_child(jobs[variant], folder)))
    shutil.rmtree(folder)

  with ThreadPoolExecutor() as pool:
    list(pool.map(run, jobs))
  return {variant: pickle.loads(path.read_bytes()) for variant, path in kept.items()}


def build(out: Path, work: Path, cache: Path, source: str, cli: str) -> None:
  from openpilot.common.params import Params
  from openpilot.common.prefix import OpenpilotPrefix
  drive = demo.load_drive(inputs.fetch(cache / "sample").resolve())
  times = drive.times
  stored = inputs.stored_route()
  route = np.array([(p[0], p[1]) for step in stored["steps"] for p in step["geometry"]["coordinates"]])

  work.mkdir(parents=True, exist_ok=True)
  out.mkdir(parents=True, exist_ok=True)
  if not (work / "map.pmtiles").is_file():
    write_map(route, source, cli, work / "map.pmtiles")
  with OpenpilotPrefix():
    demo.set_tiles(Params(), str(work / "map.pmtiles"))
    print("planning the route with navd ...", flush=True)
    nav = demo.plan_route(drive, inputs.SAMPLE_DESTINATION, stored, "valhalla", times[-1])
    messages = demo.ui_messages(drive, longitudinal=True, state="engaged")
    speeds = [demo.read_event(dat).carState.vEgo for _, s, dat in by_frame(messages, times, ("carState",))]
    assert len(speeds) == len(times)
    wide = shown_cameras(speeds)
    with ThreadPoolExecutor() as pool:  # the video takes minutes too
      video = pool.submit(write_video, drive.folder, wide, work / preview.VIDEO)
      answers = models(drive, nav, str(work / "map.pmtiles"), work)
      width, height = video.result()

  print(f"writing {out}", flush=True)
  once = [(0, small_once(service, dat)) for service in ONCE for dat in [next(d for _, s, d in messages if s == service)]]
  every = [(frame, demo.read_event(dat).as_builder()) for frame, _, dat in by_frame(messages, times, EVERY_FRAME)]
  write_events(out / preview.COMMON, once + every)
  for variant, name in (("off", preview.WITHOUT), ("on", preview.WITH)):
    by_picture, states = answers[variant]
    events = [(frame, smaller_model(by_picture[frame])) for frame in range(len(times)) if frame in by_picture]
    others = states + (nav if variant == "on" else [])
    services = tuple({s for _, s, _ in others})
    events += [(frame, demo.read_event(dat).as_builder()) for frame, _, dat in by_frame(inputs.from_the_start(others), times, services)]
    write_events(out / name, sorted(events, key=lambda e: e[0]))

  shutil.copyfile(work / preview.VIDEO, out / preview.VIDEO)
  shutil.copyfile(work / "map.pmtiles", out / preview.MAP)
  changes = [frame for frame in range(len(wide)) if wide[frame] != (wide[frame - 1] if frame else False)]
  (out / preview.MANIFEST).write_text(json.dumps({
    "version": preview.VERSION, "frames": len(times), "width": width, "height": height, "camera_changes": changes,
    "drive": inputs.SAMPLE_URL, "map": f"{source}, OpenStreetMap contributors, ODbL", "route": "Valhalla (FOSSGIS), OpenStreetMap contributors, ODbL",
    "models": {v: sorted({str(demo.read_event(d).whiskersModelState.activeModel) for _, _, d in answers[v][1]}) for v in answers}}, indent=1) + "\n")
  total = sum(p.stat().st_size for p in out.iterdir())
  print(f"{total / 1e6:.1f} MB in all")
  preview.Recording(out).load()  # it has to be readable by what plays it


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--out", type=Path, default=preview.FOLDER)
  p.add_argument("--work", type=Path, help="keep the models' answers and the map here, and use them if they are there")
  p.add_argument("--cache", type=Path, default=Path.home() / ".cache" / "whiskers_replay_demo", help="where the sample drive is kept")
  p.add_argument("--source", help="a Protomaps build (default: the latest)")
  p.add_argument("--pmtiles", help="path to the go-pmtiles program")
  args = p.parse_args()
  from openpilot.common.hardware import PC
  if not PC:
    raise SystemExit("this is a computer's tool: the 3X only plays what it makes")
  cli = args.pmtiles or shutil.which("pmtiles")
  if not cli:
    raise SystemExit("go-pmtiles not found: install it from https://github.com/protomaps/go-pmtiles/releases or pass --pmtiles")
  with tempfile.TemporaryDirectory() as temporary:
    build(args.out, (args.work or Path(temporary)).resolve(), args.cache, args.source or demo.default_tiles(), cli)
  return 0


if __name__ == "__main__":
  sys.exit(main())
