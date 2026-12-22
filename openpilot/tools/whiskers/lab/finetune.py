#!/usr/bin/env python3
"""Fine-tune the route model that runs on the 3X, and write it back as the same ONNX graph.

  python -m openpilot.tools.whiskers.lab.finetune --epochs 2 --out tuned.onnx
  python -m openpilot.tools.whiskers.lab.route_eval --models knav=... tuned=$WHISKERS_LAB/models/tuned.onnx --out compare

Each example is a moment before or during a real turn, with its route: the student's plan is pulled toward the path
the car really took, while distillation from the original model holds everything else (lanes, leads, pose, and the plan
whenever there is no route) where it was. Only the policy is trained; the vision encoder stays frozen.

What this is not: a way to make a model you should drive. Learning to copy recorded driving gives a model that has
never had to recover from its own mistakes, and better numbers here do not show it is safe. comma closes that gap with
reinforcement learning in a simulator. Treat the result as an experiment until it has been through one.
"""
import argparse
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from openpilot.selfdrive.modeld.constants import Plan
from openpilot.selfdrive.navigation.pmtiles import PMTiles
from openpilot.selfdrive.navigation.renderer import MapRenderer
from openpilot.selfdrive.navigation.tiles import RemoteTiles
from openpilot.tools.whiskers.lab.driver import DEFAULT_ACTION_T, T_IDXS, OnnxDriver
from openpilot.tools.whiskers.lab.onnx_torch import OnnxModule
from openpilot.tools.whiskers.lab.route_eval import CONTEXT, MODELS, nav_frames, routes_for, video
from openpilot.tools.whiskers.lab.segments import LAB, fetch, load

HORIZON = 6.0                       # seconds of the driven path to learn from
FRAMES = tuple(range(-60, 21, 5))   # training moments around the start of a turn
MAP_LOCK = threading.Lock()
NO_ROUTE = 0.25                     # share of turns shown without their route, where only distillation applies


def prepare(turn: dict, metadata: dict, renderer: MapRenderer, routed: bool):
  """The pictures and route inputs of one turn. No GPU, so several are prepared ahead on threads."""
  seg = load(fetch(turn["segment"]))
  first, last = turn["frame"] + FRAMES[0] - CONTEXT, turn["frame"] + FRAMES[-1] + 1
  if first < 0 or last + int(HORIZON * 20) >= len(seg.t):
    return None
  mode, destination = metadata.get("nav_distance_mode", "linear"), metadata.get("nav_include_destination") == "1"
  frames, nav = video(seg, first, last), None
  for attempt in range(4):
    try:
      with MAP_LOCK:  # the tile reader has one connection and one cache
        found = routes_for(seg, turn, renderer)
        if found is None:
          return None
        if routed:
          nav = [(m, v.copy()) for m, v in nav_frames(renderer, *_correct(found), range(first, last), mode, destination)]
      break
    except OSError:  # tiles come over the network
      if attempt == 3:
        raise
      time.sleep(3 * (attempt + 1))
  return seg, first, frames, nav


def _correct(found: tuple) -> tuple[dict, str, float]:
  info, change = found
  return info, "correct", change


def examples(turn: dict, prepared: tuple, teacher: OnnxDriver):
  """(model inputs including recurrent state, teacher output, driven path or None) at each training moment of a turn."""
  seg, first, frames, nav = prepared
  routed = nav is not None
  wanted = {turn["frame"] + f for f in FRAMES}
  times = T_IDXS[T_IDXS <= HORIZON]
  teacher.reset()
  for k, image in enumerate(frames):
    nav_map, vector = nav[k] if nav is not None else (np.zeros((256, 256), np.float32), np.zeros((1, 47), np.float32))
    state = dict(teacher.state)
    feed = {"new_img": image, "desire": np.zeros(8, np.float32), "traffic_convention": np.array([[1, 0]], np.float32),
            "action_t": np.array([DEFAULT_ACTION_T], np.float32), "nav_map": nav_map[None, None], "navigation": vector}
    out = dict(zip(teacher.output_names, teacher.session.run(None, state | feed), strict=True))
    teacher.state = {n: out[f"next_{n}"] for n in state}
    if first + k in wanted:
      path = seg.future(first + k, times)[:, :2].astype(np.float32) if routed else None
      yield state | feed, out["outputs"][0], path


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--model", default=str(MODELS / "driving_knav.onnx"))
  p.add_argument("--turns", type=int, default=100)
  p.add_argument("--epochs", type=int, default=1)
  p.add_argument("--lr", type=float, default=2e-5)
  p.add_argument("--accumulate", type=int, default=8)
  p.add_argument("--exclude", default="turns60", help="a route_eval result whose segments must stay unseen")
  p.add_argument("--out", default="tuned.onnx")
  args = p.parse_args()
  torch.manual_seed(0)
  rng = random.Random(0)

  held_out = {r["segment"] for r in json.loads((LAB / "results" / f"{args.exclude}.json").read_text())["rows"]}
  turns = [t for t in json.loads((LAB / "turns.json").read_text()) if t["segment"] not in held_out]
  rng.shuffle(turns)
  turns = turns[:args.turns]
  print(f"{len(turns)} training turns, {len(held_out)} segments held out")

  teacher = OnnxDriver(args.model)
  student = OnnxModule(args.model).cuda()
  frozen = student.upstream_weights("next_state_feat_q")
  for name, w in student.weights.items():
    w.requires_grad_(name not in frozen)
  trained = [w for w in student.weights.values() if w.requires_grad]
  print(f"training {sum(w.numel() for w in trained) / 1e6:.1f}M weights, {sum(student.weights[k].numel() for k in frozen) / 1e6:.1f}M frozen")
  optimizer = torch.optim.AdamW(trained, lr=args.lr, weight_decay=0.0)
  renderer = MapRenderer(PMTiles(RemoteTiles((LAB / "tiles_source.txt").read_text())))

  plan = teacher.slices["plan"]
  used = [s for n, s in teacher.slices.items() if n != "pad"]
  mask = torch.zeros(teacher.slices["pad"].stop, dtype=torch.bool, device="cuda")
  for s in used:
    mask[s] = True
  steps_ahead = int((T_IDXS <= HORIZON).sum())
  scale = torch.tensor(0.3 + 0.5 * T_IDXS[:steps_ahead], dtype=torch.float32, device="cuda")[:, None]
  spread, count, step, start = None, 0, 0, time.monotonic()
  log = []
  pool = ThreadPoolExecutor(4)
  for epoch in range(args.epochs):
    rng.shuffle(turns)
    jobs = [(turn, rng.random() > NO_ROUTE) for turn in turns]
    queue = []
    while jobs or queue:
      while jobs and len(queue) < 5:
        turn, routed = jobs.pop(0)
        queue.append((turn, pool.submit(prepare, turn, teacher.metadata, renderer, routed)))
      turn, future = queue.pop(0)
      try:
        prepared = future.result()
      except (OSError, RuntimeError, ValueError) as e:
        print("skipping", turn["segment"][:8], e, flush=True)
        continue
      if prepared is None:
        continue
      batch = list(examples(turn, prepared, teacher))
      rng.shuffle(batch)
      for feed, reference, path in batch:
        reference = torch.from_numpy(reference.astype(np.float32)).cuda()
        spread = reference.square() if spread is None else 0.99 * spread + 0.01 * reference.square()
        out = student(**{k: torch.from_numpy(np.asarray(v)).cuda() for k, v in feed.items()})["outputs"][0]
        weight = mask.clone()
        if path is not None:  # with a route, the plan itself is free to move toward the driven path
          weight[plan] = False
          weight[teacher.slices["action"]] = False
        distill = ((out - reference).square() / (spread + 0.05))[weight].mean()
        follow = torch.zeros((), device="cuda")
        if path is not None:
          predicted = out[plan][:33 * 15].reshape(33, 15)[:steps_ahead, Plan.POSITION][:, :2]
          follow = F.smooth_l1_loss(predicted / scale, torch.from_numpy(path).cuda() / scale)
        ((follow + 5.0 * distill) / args.accumulate).backward()
        log.append((follow.item() if path is not None else np.nan, distill.item()))
        count += 1
        if count % args.accumulate == 0:
          torch.nn.utils.clip_grad_norm_(trained, 1.0)
          for group in optimizer.param_groups:
            group["lr"] = args.lr * min(1.0, (step + 1) / 20)
          optimizer.step()
          optimizer.zero_grad(set_to_none=True)
          step += 1
          if step % 20 == 0:
            recent = np.array(log[-160:])
            losses = f"path {np.nanmean(recent[:, 0]):.4f} distill {recent[:, 1].mean():.5f}"
            print(f"epoch {epoch} step {step} {losses} {time.monotonic() - start:.0f}s", flush=True)
  target = LAB / "models" / args.out
  target.parent.mkdir(parents=True, exist_ok=True)
  student.export(target, {"model_checkpoint": f"whiskers-{Path(args.out).stem}"})
  check = OnnxDriver(str(target))
  print(f"exported {target} ({step} steps), inputs unchanged: {check.inputs == teacher.inputs}")


if __name__ == "__main__":
  main()
