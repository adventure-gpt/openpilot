#!/usr/bin/env python3
"""Trains the sign network (WhiskersPilot).

  python -m openpilot.tools.whiskers.lab.signs.train --out signs.pt                    # public pictures, comma10k and your drives
  python -m openpilot.tools.whiskers.lab.signs.train --out signs.pt --without 00000007  # a drive kept for testing: nothing of it is seen
  python -m openpilot.tools.whiskers.lab.signs.train --out public.pt --public-only

Some 20 minutes on an RTX 5070 Ti. evaluate.py judges it, --export writes the .onnx that the 3X builds.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from collections import Counter
from pathlib import Path

import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader

from openpilot.tools.whiskers.lab import library
from openpilot.tools.whiskers.lab.signs import data
from openpilot.tools.whiskers.lab.signs.net import SignNet, export, to_planes


def losses(out: tuple[torch.Tensor, torch.Tensor, torch.Tensor], want: dict[str, torch.Tensor]) -> tuple[torch.Tensor, list[float]]:
  heat, lamp, box = out
  p, t, care = heat.float(), want["heat"], want["care"]
  score = p.sigmoid()
  hit = t >= 0.999
  positive = -F.logsigmoid(p) * (1 - score) ** 2 * hit
  negative = -F.logsigmoid(-p) * score ** 2 * (1 - t) ** 4 * ~hit
  count = hit.sum().clamp(min=1)
  l_heat = ((positive + negative) * care).sum() / count
  inside = want["inside"][:, None]
  n = inside.sum().clamp(min=1)
  l, tt, r, b = (box.float() * inside).unbind(1)
  gl, gt, gr, gb = (want["box"] * inside).unbind(1)
  shared = (torch.minimum(l, gl) + torch.minimum(r, gr)) * (torch.minimum(tt, gt) + torch.minimum(b, gb))
  union = (l + r) * (tt + b) + (gl + gr) * (gt + gb) - shared
  around = (torch.maximum(l, gl) + torch.maximum(r, gr)) * (torch.maximum(tt, gt) + torch.maximum(b, gb))
  mask = inside[:, 0] > 0
  giou = shared / union.clamp(min=1e-3) - (around - union) / around.clamp(min=1e-3)
  l_box = (1 - giou)[mask].sum() / n
  known = want["lamp"] >= 0
  l_lamp = F.cross_entropy(lamp.float().permute(0, 2, 3, 1)[known], want["lamp"][known]) if known.any() else lamp.sum() * 0.0
  return l_heat + 1.5 * l_box + 0.5 * l_lamp, [float(x.detach()) for x in (l_heat, l_box, l_lamp)]


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--out", type=Path, required=True)
  p.add_argument("--folder", type=Path, default=library.LAB / "signs")
  p.add_argument("--without", nargs="*", default=[], help="drives, by the start of their name, that must not be seen")
  p.add_argument("--public-only", action="store_true")
  p.add_argument("--steps", type=int, default=9000)
  p.add_argument("--batch", type=int, default=48)
  p.add_argument("--workers", type=int, default=5)
  p.add_argument("--start", type=Path, help="go on from this one instead of ImageNet's weights")
  p.add_argument("--export", type=Path)
  args = p.parse_args()

  public = data.public_items(args.folder / "public")
  review_file = args.folder / "review.json"
  review = json.loads(review_file.read_text()) if review_file.is_file() else None
  drives = [] if args.public_only else data.drive_items(args.folder / "frames", review, args.without)
  count = Counter(item[0].parent.name.split("--")[0] for item in drives)
  print(f"{len(public)} public pictures, {len(drives)} road pictures: {dict(count)}", flush=True)
  # goes on where it was interrupted, such as by a reset of the graphics driver
  state_file = args.out.with_suffix(".state")
  state = torch.load(state_file, map_location="cuda", weights_only=True) if state_file.exists() else None
  first = state["step"] if state else 0
  pictures = data.Pictures(public, drives, (args.steps - first) * args.batch, seed=first)
  loader = DataLoader(pictures, args.batch, num_workers=args.workers, pin_memory=True, drop_last=True, prefetch_factor=2)

  torch.backends.cudnn.benchmark = True
  model = SignNet(pretrained=args.start is None).cuda().to(memory_format=torch.channels_last)
  if args.start:
    model.load_state_dict(torch.load(args.start, weights_only=True))
  average = torch.optim.swa_utils.AveragedModel(model, multi_avg_fn=torch.optim.swa_utils.get_ema_multi_avg_fn(0.999), use_buffers=True)
  body = list(model.body.parameters())
  rest = [q for name, q in model.named_parameters() if not name.startswith("body.")]
  best = 2e-3
  optimizer = torch.optim.AdamW([{"params": body, "lr": best / 3}, {"params": rest, "lr": best}], weight_decay=0.02)
  warm = 300
  schedule = torch.optim.lr_scheduler.LambdaLR(optimizer, lambda s: min((s + 1) / warm, 0.5 * (1 + math.cos(math.pi * s / args.steps)) + 0.005))
  if state:
    model.load_state_dict(state["model"])
    average.load_state_dict(state["average"])
    optimizer.load_state_dict(state["optimizer"])
    schedule.load_state_dict(state["schedule"])
    print(f"on from step {first}", flush=True)
  start, seen = time.monotonic(), []
  for step, batch in enumerate(loader, first):
    batch = {k: v.cuda(non_blocking=True) for k, v in batch.items()}
    with torch.no_grad():
      planes = to_planes(data.to_camera(data.light(batch["picture"].float() / 255)))
    with torch.autocast("cuda", torch.bfloat16):
      out = model.raw(planes.to(memory_format=torch.channels_last))
    loss, parts = losses(out, batch)
    optimizer.zero_grad(set_to_none=True)
    loss.backward()
    torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
    optimizer.step()
    schedule.step()
    average.update_parameters(model)
    seen.append(parts)
    if step % 250 == 249 or step == 20:
      mean = [sum(x) / len(seen) for x in zip(*seen, strict=True)]
      pace = (time.monotonic() - start) / (step + 1 - first) * 1000
      print(f"step {step + 1} heat {mean[0]:.3f} box {mean[1]:.3f} lamp {mean[2]:.3f}, {pace:.0f} ms a step", flush=True)
      seen = []
      if step > 20:
        torch.save(average.module.state_dict(), args.out)
        part = state_file.with_suffix(".part")
        torch.save({"step": step + 1, "model": model.state_dict(), "average": average.state_dict(), "optimizer": optimizer.state_dict(),
                    "schedule": schedule.state_dict()}, part)
        os.replace(part, state_file)
  torch.save(average.module.state_dict(), args.out)
  state_file.unlink(missing_ok=True)
  if args.export:
    export(average.module, str(args.export), f"trained {time.strftime('%Y-%m-%d')} on {len(public)} public pictures and {len(drives)} of drives")
  print("TRAINING DONE", flush=True)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
