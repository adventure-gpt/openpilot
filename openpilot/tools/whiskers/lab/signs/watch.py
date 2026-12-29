#!/usr/bin/env python3
"""Runs the sign network over recorded road video, as signsd does on the 3X, and keeps what it found (WhiskersPilot).

  python -m openpilot.tools.whiskers.lab.signs.watch road_signs.onnx looks/ /path/to/<drive>/files/7/fcamera.hevc ...

Writes looks/<drive>--7.npz for each video: every fifth picture's things with their score, lamps and box, down to a low score, so that evaluate.py can
try other thresholds without watching again. Needs only onnxruntime, av and numpy, so it runs on any computer that has the video.
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import numpy as np

from openpilot.whiskers.road_signs import INPUT_H, INPUT_W, PICTURE_H, PICTURE_W, read

EVERY = 5
LOWEST = 0.08


def planes_of(frame) -> np.ndarray:
  """The network's input out of a decoded picture, the same pixels that compile_warp.py takes on the 3X"""
  if frame.format.name not in ("yuv420p", "yuvj420p") or (frame.width, frame.height) != (PICTURE_W + 8, 1208):
    raise ValueError(f"{frame.width}x{frame.height} {frame.format.name}: only the usual sensor's road video")

  def plane(i: int, height: int) -> np.ndarray:
    return np.frombuffer(frame.planes[i], np.uint8).reshape(-1, frame.planes[i].line_size)[:height]
  y = plane(0, PICTURE_H)[:, 4:4 + PICTURE_W]
  u, v = (plane(i, INPUT_H)[:, 2:2 + INPUT_W] for i in (1, 2))
  return np.stack([y[0::2, 0::2], y[1::2, 0::2], y[0::2, 1::2], y[1::2, 1::2], u, v])[None].astype(np.float32)


def rows_of(output: np.ndarray, frame: int, low: float = LOWEST) -> list[list[float]]:
  return [[frame, 0 if s.kind == "stopSign" else 1, s.score, *s.lamps, *s.box] for s in read(output, low)]


def main() -> int:
  import av
  import onnxruntime as ort
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("network", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("videos", nargs="+", type=Path)
  p.add_argument("--threads", type=int, default=2)
  args = p.parse_args()
  options = ort.SessionOptions()
  options.intra_op_num_threads = args.threads
  options.add_session_config_entry("session.intra_op.allow_spinning", "0")
  session = ort.InferenceSession(str(args.network), options, providers=["CPUExecutionProvider"])
  args.out.mkdir(parents=True, exist_ok=True)
  for video in args.videos:
    target = args.out / f"{video.parents[2].name}--{video.parent.name}.npz"
    if target.exists():
      continue
    start, rows, frames = time.monotonic(), [], []
    with av.open(str(video), format="hevc" if video.suffix == ".hevc" else None) as container:
      stream = container.streams.video[0]
      stream.codec_context.thread_type, stream.codec_context.thread_count = "AUTO", args.threads
      for i, frame in enumerate(container.decode(stream)):
        if i % EVERY == 0:
          frames.append(i)
          rows += rows_of(session.run(None, {"planes": planes_of(frame)})[0][0], i)
    part = target.with_suffix(".part.npz")
    np.savez_compressed(part, rows=np.array(rows, np.float32).reshape(-1, 11), frames=np.array(frames))
    os.replace(part, target)
    print(f"{target.stem}: {len(frames)} pictures, {len(rows)} things, {time.monotonic() - start:.0f} s", flush=True)
  print("WATCHED ALL")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
