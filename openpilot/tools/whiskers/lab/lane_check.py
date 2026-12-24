#!/usr/bin/env python3
"""Check openpilot/whiskers/lane_change.py on real highway video.

* Lanes: when the driver changed lanes, had LaneView seen that lane beforehand? And what does it claim over whole drives?
  --sheet saves pictures with its claims, to judge by eye: a shoulder must not count as a lane.
* Desires: asked for a lane change, do the driving models plan one, and to the right side?

  python -m openpilot.tools.whiskers.lab.lane_check --segments 20 --sheet

comma5k results are for your own machine only; see segments.py.
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np

from openpilot.cereal import log
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.modeld.helpers import MODELS_DIR
from openpilot.tools.whiskers.lab.driver import DEFAULT_ACTION_T, OnnxDriver, at_time, plan_of
from openpilot.tools.whiskers.lab.route_eval import video
from openpilot.tools.whiskers.lab.segments import LAB, comma5k_ids, fetch, load, remote_tensors
from openpilot.whiskers.lane_change import LEFT, RIGHT, LaneView

FAST = 22.0          # m/s, for all of a segment
WARMUP = 100         # frames before anything counts
BEFORE = (0, 60)     # frames before a lane change in which the lane should have been seen
DESIRE_FRAMES = 40   # after asking for a lane change
SHEET_EVERY = 60


def highway_segments(wanted: int, scan: int) -> list[str]:
  cache = LAB / "highway.json"
  if cache.is_file() and len(found := json.loads(cache.read_text())) >= wanted:
    return found[:wanted]
  import requests
  session = requests.Session()
  session.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=12, max_retries=requests.adapters.Retry(
    total=6, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504))))

  def fast(segment):
    try:
      speed = np.linalg.norm(remote_tensors(session, segment, "localizer.safetensors", ["frame_states"])["frame_states"][:, 7:10], axis=1)
      return segment if len(speed) > 1100 and speed.min() > FAST else None
    except Exception:
      return None

  with ThreadPoolExecutor(12) as pool:
    found = [s for s in pool.map(fast, comma5k_ids()[-scan:]) if s]
  cache.write_text(json.dumps(found))
  print(f"{len(found)} of {scan} segments are fast throughout", flush=True)
  return found[:wanted]


def model_view(outputs: dict) -> SimpleNamespace:
  """The parts of modelV2 LaneView reads, as fill_model_msg fills them."""
  lines, edges = outputs["lane_lines"][0], outputs["road_edges"][0]
  return SimpleNamespace(laneLines=[SimpleNamespace(y=lines[i, :, 0]) for i in range(4)], laneLineProbs=outputs["lane_lines_prob"][0, 1::2],
                         roadEdges=[SimpleNamespace(y=edges[i, :, 0]) for i in range(2)], roadEdgeStds=outputs["road_edges_stds"][0, :, 0, 0])


def crossings(inner: np.ndarray, probs: np.ndarray) -> list[tuple[int, str]]:
  """(frame it began, side) of the driver's own lane changes: a line beside the car comes under its middle. The model is unsure of
  its lines from soon after the start until the car is mostly over, so the start is where it was last sure of them."""
  out, i = [], WARMUP
  while i < len(inner):
    if np.abs(inner[i]).min() < 0.5:
      side = LEFT if abs(inner[i][0]) < abs(inner[i][1]) else RIGHT
      sure = np.flatnonzero(probs[:i].min(axis=1) > 0.5)
      if len(sure) and i - sure[-1] < 100 and sure[-1] > WARMUP + BEFORE[1]:
        out.append((int(sure[-1]), side))
      i += 100
    i += 1
  return out


def desire_response(model: OnnxDriver, state: dict, frames: np.ndarray, desire: int) -> float:
  """How far to the right the model plans to be in 5 s, two seconds after being asked."""
  model.state = dict(state)
  ys = []
  for i, frame in enumerate(frames):
    pulse = np.zeros(ModelConstants.DESIRE_LEN, np.float32)
    if i == 0 and desire:
      pulse[desire] = 1.0
    out = model.step(frame, DEFAULT_ACTION_T, desire=pulse)
    ys.append(float(at_time(plan_of(out)["position"], 5.0)[1]))
  return float(np.mean(ys[-10:]))


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--segments", type=int, default=20)
  p.add_argument("--scan", type=int, default=600, help="how many comma5k segments to look through for fast ones")
  p.add_argument("--models", nargs="+", default=[f"{n}={MODELS_DIR / f}" for n, f in (("stock", "driving_supercombo.onnx"), ("knav", "driving_knav.onnx"))])
  p.add_argument("--no-desires", action="store_true", help="only the lanes, much faster")
  p.add_argument("--sheet", action="store_true")
  args = p.parse_args()
  models = {name: OnnxDriver(path) for name, path in (m.split("=", 1) for m in args.models)}
  stock = next(iter(models.values()))
  changes, responses, claims, tiles = [], [], {LEFT: [], RIGHT: []}, []

  ids = highway_segments(args.segments, args.scan)
  with ThreadPoolExecutor(2) as pool:
    for segment, prepared in zip(ids, pool.map(lambda s: (seg := load(fetch(s)), video(seg, 0, len(seg.t))), ids), strict=True):
      _, frames = prepared
      for m in models.values():
        m.reset()
      view, seen, inner, probs = LaneView(), [], [], []
      for i, frame in enumerate(frames):
        out = stock.step(frame, DEFAULT_ACTION_T)
        for m in models.values():
          if m is not stock and not args.no_desires:
            m.step(frame, DEFAULT_ACTION_T)
        mv = model_view(out)
        view.update(mv)
        seen.append((view.count[LEFT], view.count[RIGHT]))
        inner.append((np.mean(mv.laneLines[1].y[5:11]), np.mean(mv.laneLines[2].y[5:11])))
        probs.append(tuple(mv.laneLineProbs[1:3]))
        if not args.no_desires and i % 200 == 150 and i + DESIRE_FRAMES < len(frames):
          for side, desire in ((LEFT, log.Desire.laneChangeLeft), (RIGHT, log.Desire.laneChangeRight)):
            if view.adjacent(side):
              for name, m in models.items():
                state = dict(m.state)
                ahead = frames[i + 1:i + 1 + DESIRE_FRAMES]
                moved = desire_response(m, state, ahead, desire) - desire_response(m, state, ahead, 0)
                m.state = state
                responses.append({"model": name, "side": side, "moved_right_m": moved})
        if args.sheet and i % SHEET_EVERY == 0 and i >= WARMUP:
          tiles.append((segment, i, view.count[LEFT], view.count[RIGHT]))
      seen, inner, probs = np.array(seen), np.array(inner), np.array(probs)
      (LAB / "results" / "lanes").mkdir(parents=True, exist_ok=True)
      np.savez(LAB / "results" / "lanes" / f"{segment}.npz", seen=seen, inner=inner, probs=probs)
      for k, side in enumerate((LEFT, RIGHT)):
        claims[side].append(float((seen[WARMUP:, k] == 1).mean()))
      for i, side in crossings(inner, probs):
        k = (LEFT, RIGHT).index(side)
        window = seen[i - BEFORE[1]:i - BEFORE[0], k]
        changes.append({"segment": segment, "frame": i, "side": side, "seen": float((window == 1).mean())})
      here = sum(c['segment'] == segment for c in changes)
      print(f"{segment}: lane left {claims[LEFT][-1]:.0%} right {claims[RIGHT][-1]:.0%}, {here} lane changes", flush=True)

  results = LAB / "results"
  results.mkdir(parents=True, exist_ok=True)
  (results / "lane_check.json").write_text(json.dumps({"changes": changes, "responses": responses, "claims": claims, "tiles": tiles}, indent=1))
  caught = [c["seen"] > 0.5 for c in changes]
  print(f"lane changes by the driver: {len(changes)}, lane seen beforehand in {np.mean(caught) if caught else float('nan'):.0%}")
  for name in models:
    for side in (LEFT, RIGHT):
      moved = [r["moved_right_m"] * (1 if side == RIGHT else -1) for r in responses if r["model"] == name and r["side"] == side]
      if moved:
        far, wrong = np.mean(np.array(moved) > 1.5), np.mean(np.array(moved) < -0.5)
        print(f"{name} asked to change {side}: plans {np.median(moved):+.1f} m that way in 5 s (median of {len(moved)}), "
              + f"at least 1.5 m in {far:.0%}, the other way in {wrong:.0%}")


if __name__ == "__main__":
  main()
