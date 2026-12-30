"""Compiles the driving model's warp for the camera's own two buffers, see whiskers/camera_warp.py (WhiskersPilot).

The kernels are those of tinygrad's compile_warp.py with --frames 2, which wants both pictures copied into one buffer first. Here that one is run too, on
the device that compiles this one, and both have to make the same picture, to the last bit. Otherwise nothing is written.
"""
import argparse

import numpy as np

from examples.openpilot.compile_warp import make_frame_prepare, parse_frame, parse_size
from examples.openpilot.helpers import benchmark, load_artifact, save_artifact
from tinygrad import Device, Tensor, TinyJit

PICTURES = 4  # pairs of them. The jit is captured with the second call, and the others show that it takes any buffer


def matrices(rng: np.random.Generator, width: int, height: int, to_width: int, to_height: int) -> np.ndarray:
  """Two like modeld's: from the model's pixels to the camera's, a little turned and tilted, one of them past the picture's edges"""
  zoom = np.array([width / to_width * 0.5, width / to_width * 1.2])
  out = np.zeros((2, 3, 3), np.float32)
  for m, z in zip(out, zoom, strict=True):
    m[:] = [[z, 0, (width - z * to_width) / 2], [0, z, (height - z * to_height) / 2], [0, 0, 1]]
    m += rng.normal(0, [[0.02, 0.02, 20], [0.02, 0.02, 20], [1e-5, 1e-5, 0]])
  return out


def main() -> None:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument('--frame', type=parse_frame, required=True, help='width,height,stride,y_height,uv_height,buffer_size')
  p.add_argument('--warp-to', type=parse_size, required=True)
  p.add_argument('--output', required=True)
  args = p.parse_args()
  device, size, warp = Device.DEFAULT, args.frame.size, make_frame_prepare(args.frame, *args.warp_to)

  @TinyJit(prune=True)
  def run(img, big_img, M_inv):
    return Tensor.stack(warp(img, M_inv[0]), warp(big_img, M_inv[1]))

  def with_copies(input_frame, M_inv):
    return Tensor.stack(*(warp(input_frame[i], M_inv[i]) for i in range(2)))

  rng = np.random.default_rng(42)
  pictures = rng.integers(0, 256, (PICTURES, 2, size), dtype=np.uint8)
  transforms = np.stack([matrices(rng, args.frame.width, args.frame.height, *args.warp_to) for _ in range(PICTURES)])
  M_inv = [Tensor(m, device='NPY').to(device).realize() for m in transforms]
  wanted = [benchmark(with_copies, input_frame=Tensor(both, device='NPY').to(device).realize(), M_inv=m)[0]
            for both, m in zip(pictures, M_inv, strict=True)]
  blobs = [[Tensor.from_blob(one.ctypes.data, (size,), dtype='uint8', device=device) for one in both] for both in pictures]

  def check(jit) -> None:
    for (img, big_img), m, want in zip(blobs, M_inv, wanted, strict=True):
      np.testing.assert_array_equal(benchmark(jit, img=img, big_img=big_img, M_inv=m)[0], want)

  assert not np.array_equal(wanted[0], wanted[1])
  check(run)
  save_artifact(args.output, run, metadata={}, input_specs={'img': ((size,), '|u1', device), 'big_img': ((size,), '|u1', device),
                                                           'M_inv': ((2, 3, 3), '<f4', device)})
  check(load_artifact(args.output)['run'])


if __name__ == '__main__':
  main()
