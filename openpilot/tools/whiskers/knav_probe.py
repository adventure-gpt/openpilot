#!/usr/bin/env python3
"""Does the k-model actually condition on the route? An off-car probe through the real modeld process.

Runs modeld (process replay harness, real CI camera frames) under several conditions:

  stock          the stock model
  knav-none      the k-model with no route inputs (zeros, as when no destination is set)
  knav-straight  map + instruction: the route continues straight
  knav-right     map + instruction: turn right at a cross street ahead
  knav-left      map + instruction: turn left at a cross street ahead

and compares the planned path. This checks the wiring: the right model runs, the inputs arrive and are valid, and the
plan changes at all. It is NOT a test of route following. The CI drive has no intersection where the synthetic map
puts one, and the k-model (rightly) doesn't turn into a road it can't see, so right and left come out nearly equal.
lab/route_eval.py tests route following at real intersections on the real map.

  python openpilot/tools/whiskers/knav_probe.py [--frames 200] [--distance 30] [--json out.json]
"""
import argparse
import dataclasses
import json
import os
import pickle
import threading
import time

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.navigation.renderer import SIZE
from openpilot.selfdrive.test.process_replay.model_replay import TEST_ROUTE, SEGMENT, trim_logs
from openpilot.selfdrive.test.process_replay.process_replay import get_process_config, replay_process
from openpilot.tools.lib.framereader import FrameReader
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.lib.openpilotci import get_url
from openpilot.tools.whiskers.synthetic_map import intersection_frame, straight_frame

CACHE = '/tmp/whiskers_knav_probe'
T_PROBE = (1.0, 2.0, 3.0)  # seconds ahead to read the plan's lateral offset


def load(frames: int):
  os.makedirs(CACHE, exist_ok=True)
  cache = f'{CACHE}/{TEST_ROUTE.replace("|", "_")}_{SEGMENT}_{frames}.pkl'
  lr = list(LogReader(get_url(TEST_ROUTE, SEGMENT, "rlog.zst")))
  if os.path.isfile(cache):
    with open(cache, 'rb') as f:
      return lr, pickle.load(f)
  frs = {
    'narrowRoadCameraState': FrameReader(get_url(TEST_ROUTE, SEGMENT, "fcamera.hevc"), pix_fmt='nv12', cache_size=frames),
    'wideRoadCameraState': FrameReader(get_url(TEST_ROUTE, SEGMENT, "ecamera.hevc"), pix_fmt='nv12', cache_size=frames),
  }
  for fr in frs.values():
    for i in range(frames):
      fr.get(i)
    fr.it = None
  with open(cache, 'wb') as f:
    pickle.dump(frs, f)
  return lr, frs


def modeld_logs(lr, frames: int):
  logs = trim_logs(lr, 0, frames, {"narrowRoadCameraState", "wideRoadCameraState"},
                   {"narrowRoadEncodeIdx", "wideRoadEncodeIdx", "carParams", "carState", "carControl", "controlsState", "can"})
  for s in ('extrinsicsCalibration', 'deviceState'):
    msg = next(m for m in lr if m.which() == s).as_builder()
    msg.logMonoTime = lr[0].logMonoTime
    logs.insert(1, msg.as_reader())
  return logs


def nav_messages(logs, mtype: str, modifier: str, distance: float):
  out = []
  for m in logs:
    if m.which() == 'narrowRoadCameraState':
      msg = messaging.new_message('navInstruction', valid=True)
      msg.logMonoTime = m.logMonoTime - 1
      ni = msg.navInstruction
      ni.maneuverType, ni.maneuverModifier, ni.maneuverDistance = mtype, modifier, distance
      ni.distanceRemaining, ni.timeRemaining = 2000., 200.
      ni.maneuverPrimaryText = "Probe St"
      out.append(msg.as_reader())
  return out


class MapServer:
  """Stands in for mapsd: serves one map frame on the mapsd VisionIPC stream."""
  def __init__(self, frame: np.ndarray):
    self.frame = frame.astype(np.uint8).tobytes()
    self.stop = threading.Event()

  def __deepcopy__(self, memo):
    return self  # the replay harness deep-copies its config; the server is shared, not state

  def config_callback(self, params, cfg, all_msgs):
    from msgq.visionipc import VisionIpcServer
    self.server = VisionIpcServer('mapsd')
    self.server.create_buffers_with_sizes(VisionStreamType.VISION_STREAM_MAP, 4, SIZE, SIZE, SIZE * SIZE, SIZE, SIZE * SIZE)
    self.server.start_listener()
    threading.Thread(target=self._run, daemon=True).start()

  def _run(self):
    i = 0
    while not self.stop.is_set():
      i += 1
      self.server.send(VisionStreamType.VISION_STREAM_MAP, self.frame, i, i * 50_000_000, time.monotonic_ns())
      time.sleep(0.01)


def run_condition(name, lr, frs, frames, model, nav=None, map_frame=None):
  base = get_process_config("modeld")
  server = MapServer(map_frame) if map_frame is not None else None
  cfg = dataclasses.replace(base, pubs=base.pubs + ["navInstruction"], subs=base.subs + ["whiskersModelState"],
                            config_callback=server.config_callback if server else None)
  logs = modeld_logs(lr, frames)
  if nav is not None:
    logs = sorted(logs + nav_messages(logs, *nav), key=lambda m: m.logMonoTime)
  try:
    out = replay_process(cfg, logs, frs, custom_params={"WhiskersDrivingModel": model}, disable_progress=True)
  finally:
    if server:
      server.stop.set()
  models = [m.modelV2 for m in out if m.which() == 'modelV2']
  states = [m.whiskersModelState for m in out if m.which() == 'whiskersModelState']
  tail = models[len(models) // 2:]
  idx = [int(np.argmin(np.abs(np.array(ModelConstants.T_IDXS) - t))) for t in T_PROBE]
  ys = np.array([[mv.position.y[i] for i in idx] for mv in tail])
  curv = np.array([mv.action.desiredCurvature for mv in tail])
  last = states[-1] if states else None
  return {
    "condition": name,
    "frames": len(models),
    "active_model": last.activeModel if last else None,
    "route_conditioned": bool(last.routeConditioned) if last else False,
    "map_valid": bool(last.navMapValid) if last else False,
    "instruction_valid": bool(last.navInstructionValid) if last else False,
    "odin": int(last.navOdinType) if last else -1,
    "plan_y_m": {f"{t:.0f}s": float(v) for t, v in zip(T_PROBE, ys.mean(axis=0), strict=True)},
    "desired_curvature": float(curv.mean()),
  }


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument('--frames', type=int, default=200)
  ap.add_argument('--distance', type=float, default=30.0, help='meters to the instructed turn')
  ap.add_argument('--json')
  args = ap.parse_args()

  lr, frs = load(args.frames)
  d = args.distance
  results = [
    run_condition("stock", lr, frs, args.frames, "stock"),
    run_condition("knav-none", lr, frs, args.frames, "knav"),
    run_condition("knav-straight", lr, frs, args.frames, "knav", ('continue', 'straight', 500.), straight_frame()),
    run_condition("knav-right", lr, frs, args.frames, "knav", ('turn', 'right', d), intersection_frame('right', d)),
    run_condition("knav-left", lr, frs, args.frames, "knav", ('turn', 'left', d), intersection_frame('left', d)),
  ]
  header = " ".join(f"y@{t:.0f}s".rjust(8) for t in T_PROBE)
  print(f"{'condition':15s} {'model':6s} {'cond':5s} {'map':5s} {'instr':5s} {'odin':>4s} {header}   curvature")
  for r in results:
    flags = " ".join(f"{str(r[k])[:5]:5s}" for k in ('route_conditioned', 'map_valid', 'instruction_valid'))
    offsets = " ".join(f"{v:8.3f}" for v in r['plan_y_m'].values())
    print(f"{r['condition']:15s} {r['active_model']!s:6s} {flags} {r['odin']:4d} {offsets}   {r['desired_curvature']:+.5f}")
  by = {r['condition']: r for r in results}
  # device frame (common/transformations/README.md): x forward, y right, z down
  navigated = [by[f'knav-{k}'] for k in ('straight', 'right', 'left')]
  plans = [tuple(r['plan_y_m'].values()) for r in (by['knav-none'], *navigated)]
  verdict = {
    "right_minus_left_y3s_m": by['knav-right']['plan_y_m']['3s'] - by['knav-left']['plan_y_m']['3s'],
    "inputs_reach_the_model": bool(all(r['route_conditioned'] for r in navigated) and len(set(plans)) == len(plans) and
                                   [r['odin'] for r in navigated] == [8, 10, 15]),
  }
  print(json.dumps(verdict))
  if args.json:
    with open(args.json, 'w') as f:
      json.dump({"route": TEST_ROUTE, "segment": SEGMENT, "results": results, "verdict": verdict}, f, indent=2)


if __name__ == "__main__":
  main()
