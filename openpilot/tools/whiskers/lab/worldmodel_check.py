#!/usr/bin/env python3
"""Can this GPU run comma's public world model, and how fast? Dreams a few seconds of driving from a real segment.

  python -m openpilot.tools.whiskers.lab.worldmodel_check --frames 10

The world model (commaai/worldmodel-4B, MIT) predicts the next camera pictures from recent ones and the car's motion.
It is what a driving model would be trained in after fine-tuning, so its speed decides how practical that is at home.
Loads comma's packaged model code from Hugging Face. Pictures go to $WHISKERS_LAB/results.
"""
import argparse
import io
import json
import time

import cv2
import numpy as np
import torch
from huggingface_hub import hf_hub_download
from torch.package import PackageImporter

from openpilot.common.transformations.model import get_warp_matrix
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.tools.whiskers.lab.segments import LAB, fetch, load

FUTURE, FPS, SKIP = 5, 5, 4  # as in openpilot.distill/rl


def pictures(seg, frames: list[int]) -> np.ndarray:
  import av
  views = []
  for name, camera, wide in (("fcamera", seg.cameras.narrow_road, False), ("ecamera", seg.cameras.wide_road, True)):
    matrix = get_warp_matrix(seg.rpy, camera.intrinsics, wide) @ np.diag([2.0, 2.0, 1.0])
    wanted, out = set(frames), []
    with av.open(str(seg.path / f"{name}.hevc")) as video:
      for i, frame in enumerate(video.decode(video=0)):
        if i in wanted:
          out.append(cv2.warpPerspective(frame.to_ndarray(format="rgb24"), matrix, (256, 128), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                         borderMode=cv2.BORDER_REPLICATE))
        if i >= frames[-1]:
          break
    views.append(np.stack(out))
  return np.concatenate(views, axis=-1)


class WorldModel:
  """comma's world model and its picture coder, on the GPU. Loading takes a few minutes the first time."""

  def __init__(self):
    folder = LAB / "worldmodel"
    path = hf_hub_download("commaai/worldmodel-4B", "model.fp8_nvfp4.torchpackage", local_dir=folder)
    self.coder = {n: torch.export.load(hf_hub_download("commaai/vit-ae-2x-f8c32", f"{n}.pt2", local_dir=folder)).module().to("cuda", torch.bfloat16)
                  for n in ("encoder", "decoder")}
    package = PackageImporter(path)
    spec = package.load_pickle("meta", "meta.pkl")["model_io"]
    self.slots, self.dtype = spec["in_shape"]["latents"][1], spec["in_dtype"]["latents"]
    model = package.load_pickle("model", "model.pkl")
    state = torch.load(io.BytesIO(package.load_binary("assets", "state_dict.pt")), map_location="cuda", weights_only=False)
    model.load_state_dict(state, strict=True, assign=True)
    model.eval()
    del state
    print(f"loaded {sum(x.numel() for x in model.parameters()) / 1e9:.2f}B parameters, {torch.cuda.memory_allocated() / 1e9:.1f} GB")
    model.compile_for_inference()
    self.model = model

  @property
  def history(self) -> int:
    """How many real pictures it continues from."""
    return self.slots - FUTURE - 1

  def dream(self, real: np.ndarray, motions: list[tuple[float, float, float]], steps: int) -> tuple[np.ndarray, float]:
    """Continue a drive. `real` holds history + len(motions) + FUTURE pictures (256x128, both cameras), of which the model sees the first
    `history` and, as where it is heading, the last FUTURE; `motions` are (forward m, right m, yaw rad) per 0.2 s. Returns the dreamed
    pictures and the usual seconds per picture."""
    history, n_frames, slots, context = self.history, len(motions), self.slots, self.slots - FUTURE
    with torch.inference_mode():
      latents = self.coder["encoder"](torch.from_numpy(real).permute(0, 3, 1, 2).to("cuda", torch.bfloat16).div(127.5).sub(1)).to(self.dtype)
      past, future = latents[:history].clone(), latents[history + n_frames:history + n_frames + FUTURE]
      dreamed, times = [], []
      for n, (dx, dy, yaw) in enumerate(motions):
        x = torch.cat((future, past, torch.randn_like(past[:1])))[None]
        position, euler = x.new_zeros((1, slots, 3)), x.new_zeros((1, slots, 3))
        position[0, -1, 0], position[0, -1, 1], euler[0, -1, 2] = float(dx), float(dy), float(yaw)
        mask = torch.ones((1, slots), dtype=torch.int64, device="cuda")
        mask[0, -1] = 0
        index = torch.cat((torch.arange(FUTURE) + history + n_frames - n, torch.arange(context)))[None].cuda()
        torch.cuda.synchronize()
        t = time.perf_counter()
        out = self.model.generate(latents=x.clone(), augments_pos_ref_augment=position, ref_augment_from_augments_euler=euler, pose_mask=mask,
                                  fidxs=index, steps=steps, num_prefill_frames=slots - 1, dtype=self.dtype, inference_schedule="linear", cfg=2.0)
        torch.cuda.synchronize()
        times.append(time.perf_counter() - t)
        past = torch.cat((past[1:], out["latents"][0, :1].to(self.dtype)))
        dreamed.append(past[-1:].clone())
        print(f"picture {n + 1}: {times[-1]:.2f} s", flush=True)
      frames = self.coder["decoder"](torch.cat(dreamed).to(torch.bfloat16)).float().add(1).mul(127.5).clamp(0, 255).byte().cpu().numpy()
    if frames.shape[1] == 6:
      frames = frames.transpose(0, 2, 3, 1)
    return frames, float(np.median(times[1:] or times))


def sheet(truth: np.ndarray, dreamed: np.ndarray) -> np.ndarray:
  """Every third picture: what should be there on the left, what the model dreamed on the right; narrow above wide."""
  stack = lambda x: np.vstack((x[..., :3], x[..., 3:]))  # noqa: E731
  return np.vstack([np.hstack((stack(a), stack(b))) for a, b in zip(truth[::3], dreamed[::3], strict=True)])


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--segment", help="default: the first segment with a real turn")
  p.add_argument("--start", type=int, default=0, help="camera frame to start dreaming at (default: just before the turn)")
  p.add_argument("--frames", type=int, default=10, help="how many 0.2 s steps to dream")
  p.add_argument("--steps", type=int, default=15, help="denoising steps per picture")
  args = p.parse_args()
  turn = json.loads((LAB / "turns.json").read_text())[0]
  segment, start = args.segment or turn["segment"], args.start or turn["frame"] // SKIP * SKIP

  torch.cuda.reset_peak_memory_stats()
  world = WorldModel()
  seg = load(fetch(segment))
  history = world.history
  first = start - history * SKIP
  real = pictures(seg, list(range(first, start + (args.frames + FUTURE) * SKIP, SKIP)))
  motions = []
  for n in range(args.frames):
    f = start + n * SKIP
    dx, dy, _ = seg.future(f - SKIP, np.array([SKIP / 20]))[0]  # the motion the car really made
    calib = rot_from_euler(seg.rpy)
    turned = calib.T @ seg.ecef_from_device[f - SKIP].T @ seg.ecef_from_device[f] @ calib
    motions.append((dx, dy, np.arctan2(turned[1, 0], turned[0, 0])))
  frames, usual = world.dream(real, motions, args.steps)
  truth = real[history:history + args.frames]
  error = float(np.abs(frames.astype(float) - truth).mean())
  still = float(np.abs(real[history - 1].astype(float) - truth).mean())
  results = LAB / "results"
  results.mkdir(parents=True, exist_ok=True)
  cv2.imwrite(str(results / "worldmodel.png"), sheet(truth, frames)[..., ::-1])
  print(f"{usual:.2f} s per 0.2 s of driving ({usual * FPS:.0f}x slower than real time), peak {torch.cuda.max_memory_allocated() / 1e9:.1f} GB")
  print(f"pixel error {error:.1f} vs {still:.1f} for assuming nothing moves (0-255)")


if __name__ == "__main__":
  main()
