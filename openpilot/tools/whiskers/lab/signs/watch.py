#!/usr/bin/env python3
"""Runs the sign network over recorded road video, as signsd does on the 3X, and keeps what it found (WhiskersPilot).

  python -m openpilot.tools.whiskers.lab.signs.watch road_signs.onnx looks/ /path/to/<drive>/files/7/fcamera.hevc ...
  python -m openpilot.tools.whiskers.lab.signs.watch road_signs.onnx looks/ $WHISKERS_LAB/signs/frames/comma10k*t--*/      # label.py's pictures

Writes looks/<drive>--7.npz for each video: every fifth picture's things with their score, lamps and box, down to a low score, so that evaluate.py can
try other thresholds without watching again. Needs only onnxruntime, av and numpy, so it runs on any computer that has the video. Given train.py's .pt
instead, it runs on the graphics card, some 30 times as fast, and its scores are the same to 0.003.
"""
from __future__ import annotations

import argparse
import math
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np

from openpilot.whiskers.road_signs import INPUT_H, INPUT_W, PICTURE_H, PICTURE_W, look_for_bars, read

EVERY = 5
LOWEST = 0.08
COLUMNS = 12  # picture, kind, score, 4 lamps, left, top, right, bottom, and white_bar's answer, which files from before 2026-12-30 don't have


def planes_of(frame) -> np.ndarray:
  """The network's input out of a decoded picture, the same pixels that compile_warp.py takes on the 3X"""
  if frame.format.name not in ("yuv420p", "yuvj420p") or (frame.width, frame.height) != (PICTURE_W + 8, 1208):
    raise ValueError(f"{frame.width}x{frame.height} {frame.format.name}: only the usual sensor's road video")

  def plane(i: int, height: int) -> np.ndarray:
    return np.frombuffer(frame.planes[i], np.uint8).reshape(-1, frame.planes[i].line_size)[:height]
  y = plane(0, PICTURE_H)[:, 4:4 + PICTURE_W]
  u, v = (plane(i, INPUT_H)[:, 2:2 + INPUT_W] for i in (1, 2))
  return np.stack([y[0::2, 0::2], y[1::2, 0::2], y[0::2, 1::2], y[1::2, 1::2], u, v])[None].astype(np.float32)


def planes_of_picture(picture: np.ndarray) -> np.ndarray:
  """The same out of one of label.py's saved pictures. A smaller one is put in a gray picture of the right size."""
  import cv2
  if picture.shape[:2] != (PICTURE_H, PICTURE_W):
    part = picture[:PICTURE_H, :PICTURE_W]
    picture = np.full((PICTURE_H, PICTURE_W, 3), 114, np.uint8)
    picture[:part.shape[0], :part.shape[1]] = part
  flat = cv2.cvtColor(picture, cv2.COLOR_BGR2YUV_I420)
  y, u, v = flat[:PICTURE_H], *flat[PICTURE_H:].reshape(2, INPUT_H, INPUT_W)
  return np.stack([y[0::2, 0::2], y[1::2, 0::2], y[0::2, 1::2], y[1::2, 1::2], u, v])[None].astype(np.float32)


def inputs(source: Path, threads: int) -> Iterator[tuple[int, np.ndarray]]:
  """The number of each picture that signsd would look at, and the network's input"""
  if source.is_dir():
    import cv2
    for file in sorted(source.glob("*.jpg")):
      picture = cv2.imread(str(file), cv2.IMREAD_COLOR)
      if picture is not None:
        yield int(file.stem), planes_of_picture(picture)
    return
  import av
  with av.open(str(source), format="hevc" if source.suffix == ".hevc" else None) as container:
    stream = container.streams.video[0]
    stream.codec_context.thread_type, stream.codec_context.thread_count = "AUTO", threads
    for i, frame in enumerate(container.decode(stream)):
      if i % EVERY == 0:
        yield i, planes_of(frame)


def brightness(planes: np.ndarray) -> np.ndarray:
  """The picture again, out of the network's input"""
  picture = np.empty((PICTURE_H, PICTURE_W), np.uint8)
  for i, (down, right) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
    picture[down::2, right::2] = planes[0, i]
  return picture


def rows_of(output: np.ndarray, planes: np.ndarray, frame: int, low: float = LOWEST) -> list[list[float]]:
  seen = look_for_bars(read(output, low), brightness(planes), np.eye(3))
  return [[frame, 0 if s.kind == "stopSign" else 1, s.score, *s.lamps, *s.box, math.nan if s.bar is None else s.bar] for s in seen]


def runner(network: Path, threads: int) -> Callable[[np.ndarray], np.ndarray]:
  """From the six planes to the 10 numbers for every cell. network: a .pt, a whole .onnx, or the first of the pieces that the 3X has"""
  if network.suffix == ".pt":
    import torch

    from openpilot.tools.whiskers.lab.signs.net import SignNet
    model = SignNet(pretrained=False).cuda().eval()
    model.load_state_dict(torch.load(network, weights_only=True))

    def on_card(planes: np.ndarray) -> np.ndarray:
      with torch.inference_mode():
        return model(torch.from_numpy(planes).cuda())[0].cpu().numpy()
    return on_card
  import onnxruntime as ort
  options = ort.SessionOptions()
  options.intra_op_num_threads = threads
  options.add_session_config_entry("session.intra_op.allow_spinning", "0")
  files = sorted(network.parent.glob(network.name.replace("_1.onnx", "_?.onnx"))) if network.name.endswith("_1.onnx") else [network]
  parts = [ort.InferenceSession(str(file), options, providers=["CPUExecutionProvider"]) for file in files]

  def on_cpu(planes: np.ndarray) -> np.ndarray:
    have = {"planes": planes}
    for part in parts:
      have |= zip([o.name for o in part.get_outputs()], part.run(None, {i.name: have[i.name] for i in part.get_inputs()}), strict=True)
    return have["signs"][0]
  return on_cpu


def name_of(video: Path) -> str:
  """<drive>--<minute>, from <drive>/files/<minute>/fcamera.hevc or, as on the 3X, <drive>--<minute>/fcamera.hevc, or a folder of that name"""
  if video.is_dir():
    return video.name
  return video.parent.name if "--" in video.parent.name else f"{video.parents[2].name}--{video.parent.name}"


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("network", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("videos", nargs="+", type=Path)
  p.add_argument("--threads", type=int, default=2)
  args = p.parse_args()
  run = runner(args.network, args.threads)
  args.out.mkdir(parents=True, exist_ok=True)
  for video in args.videos:
    target = args.out / f"{name_of(video)}.npz"
    if target.exists():
      continue
    start, rows, frames = time.monotonic(), [], []
    for i, planes in inputs(video, args.threads):
      frames.append(i)
      rows += rows_of(run(planes), planes, i)
    part = target.with_suffix(".part.npz")
    np.savez_compressed(part, rows=np.array(rows, np.float32).reshape(-1, COLUMNS), frames=np.array(frames))
    os.replace(part, target)
    print(f"{target.stem}: {len(frames)} pictures, {len(rows)} things, {time.monotonic() - start:.0f} s", flush=True)
  print("WATCHED ALL")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
