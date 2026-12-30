"""The small network that finds stop signs and traffic lights on the 3X (WhiskersPilot).

MobileNetV4-Conv-Small from timm (Apache-2.0, trained on ImageNet) without its last stage, a small feature pyramid, and one output for every 8 x 8
pixels of the road camera's picture. It takes what the driving model's own warp makes of a camera picture: 6 x 544 x 960, the four brightness
values of each 2 x 2 pixels and their two color values, so nothing of the full size is lost and nothing new has to be compiled for the camera.
Its height is free: signsd leaves out the lowest rows (INPUT_H in road_signs.py).
Only convolutions, batch norm, ReLU, one kind of resize and a max pool: tinygrad runs them all on the 3X.

Output, 1 x 10 x 68 x 120 x 2 x 2 folded to 1 x 10 x 136 x 240:
  0-1   how sure: a stop sign, a traffic light. Already only at the peaks, 0 elsewhere
  2-5   for a light: red, yellow, green, other (off, turned away, can't be told). Add up to 1
  6-9   left, top, right, bottom of it from the middle of the cell, in pixels of the full picture
"""
from __future__ import annotations

from itertools import pairwise

import torch
import torch.nn.functional as F
from torch import nn

from openpilot.whiskers.road_signs import CELL, INPUT_H, INPUT_W, KINDS, LAMPS, PARTS

BACKBONE = "mobilenetv4_conv_small.e2400_r224_in1k"
MEAN, STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)  # of ImageNet
WIDTH = 64


def conv(a: int, b: int, k: int = 3, groups: int = 1) -> nn.Sequential:
  return nn.Sequential(nn.Conv2d(a, b, k, padding=k // 2, groups=groups, bias=False), nn.BatchNorm2d(b), nn.ReLU(inplace=True))


def light(a: int, b: int, k: int = 5) -> nn.Sequential:
  """A wide depthwise convolution and a pointwise one: cheap, and sees far."""
  return nn.Sequential(conv(a, a, k, groups=a), conv(a, b, 1))


def camera_stem(rgb: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
  """The weights of a first layer for normalized RGB, for the camera's six planes (0 to 255) instead: exactly the same for the picture at half
  size. Returns the weights and what has to be added to the output."""
  mean, std = torch.tensor(MEAN) * 255, torch.tensor(STD) * 255
  r, g, b = (rgb[:, i:i + 1] / std[i] for i in range(3))
  luma = (r + g + b) / 4
  u, v = 1.772 * b - 0.344136 * g, 1.402 * r - 0.714136 * g
  weights = torch.cat([luma] * 4 + [u, v], 1)
  offset = -(rgb * (mean / std)[None, :, None, None]).sum((1, 2, 3)) - 128 * (u + v).sum((1, 2, 3))
  return weights, offset


class SignNet(nn.Module):
  def __init__(self, pretrained: bool = True):
    super().__init__()
    import timm
    body = timm.create_model(BACKBONE, pretrained=pretrained, features_only=True, out_indices=(1, 2, 3))
    old = body.conv_stem
    stem = nn.Conv2d(6, old.out_channels, old.kernel_size, old.stride, old.padding, bias=True)
    with torch.no_grad():
      stem.weight[:], stem.bias[:] = camera_stem(old.weight)
    body.conv_stem = stem
    self.body = body
    c8, c16, c32 = body.feature_info.channels()
    self.deep = light(c32, WIDTH)
    self.side16, self.side8 = conv(c16, WIDTH, 1), conv(c8, WIDTH, 1)
    self.mix16, self.mix8 = light(WIDTH, WIDTH), light(WIDTH, WIDTH)
    self.tower = nn.Sequential(light(WIDTH, WIDTH), light(WIDTH, WIDTH))
    self.heat, self.lamp, self.box = (nn.Conv2d(WIDTH, n, 1) for n in (len(KINDS), len(LAMPS), 4))
    nn.init.constant_(self.heat.bias, -4.6)
    nn.init.constant_(self.box.bias, 1.0)

  def raw(self, planes: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    f8, f16, f32 = self.body(planes)
    x = self.mix16(self.side16(f16) + F.interpolate(self.deep(f32), scale_factor=2.0, mode="nearest"))
    x = self.tower(self.mix8(self.side8(f8) + F.interpolate(x, scale_factor=2.0, mode="nearest")))
    return self.heat(x), self.lamp(x), F.softplus(self.box(x)) * CELL

  def forward(self, planes: torch.Tensor) -> torch.Tensor:
    heat, lamp, box = self.raw(planes)
    heat = heat.sigmoid()
    peak = heat * (heat == F.max_pool2d(heat, 3, 1, 1)).to(heat.dtype)
    return torch.cat([peak, lamp.softmax(1), box], 1)


def to_planes(yuv420: torch.Tensor) -> torch.Tensor:
  """N x 3H/2 x W, as OpenCV's I420, to the six planes that compile_warp.py makes"""
  h = yuv420.shape[1] * 2 // 3
  y, u, v = yuv420[:, :h], yuv420[:, h:h + h // 4], yuv420[:, h + h // 4:]
  n, _, w = yuv420.shape
  return torch.stack([y[:, 0::2, 0::2], y[:, 1::2, 0::2], y[:, 0::2, 1::2], y[:, 1::2, 1::2],
                      u.reshape(n, h // 2, w // 2), v.reshape(n, h // 2, w // 2)], 1).float()


def export(model: SignNet, path: str, note: str) -> None:
  """The whole network, for this PC, and next to it in PARTS pieces, <name>_1.onnx and so on, for the 3X"""
  import onnx
  model = model.eval().cpu().float()
  torch.onnx.export(model, torch.zeros(1, 6, INPUT_H, INPUT_W), path, input_names=["planes"], output_names=["signs"], opset_version=17, dynamo=False)
  saved = onnx.load(path)
  saved.metadata_props.add(key="whiskers", value=note)
  onnx.save(saved, path)
  for i, part in enumerate(split(saved, PARTS)):
    part.metadata_props.add(key="whiskers", value=note)
    onnx.save(part, f"{path.removesuffix('.onnx')}_{i + 1}.onnx")


def split(network, parts: int) -> list:
  """Pieces that take about as long as each other, cut where little has to be handed on. Each takes and gives the numbers by their names in the whole."""
  from onnx import shape_inference
  from onnx.utils import Extractor
  network = shape_inference.infer_shapes(network)
  graph = network.graph
  shapes = {v.name: [d.dim_value for d in v.type.tensor_type.shape.dim] for v in [*graph.input, *graph.value_info, *graph.output]}
  weights = {w.name: list(w.dims) for w in graph.initializer}
  constant = set(weights) | {node.output[0] for node in graph.node if node.op_type == "Constant"}

  def size(shape: list[int]) -> int:
    return int(torch.tensor(shape).prod())
  # multiplications up to and with each node, and what the nodes after it still need of what was there by then
  done = torch.tensor([size(shapes[n.output[0]]) * size(weights[n.input[1]][1:]) if n.op_type == "Conv" else 0 for n in graph.node]).cumsum(0)
  made = [{graph.input[0].name} | {o for n in graph.node[:i + 1] for o in n.output} for i in range(len(graph.node))]
  needed = [sorted({x for n in graph.node[i + 1:] for x in n.input} & made[i] - constant) for i in range(len(graph.node))]
  cuts = []
  for part in range(1, parts):
    share = done / done[-1] - part / parts
    cuts.append(min((i for i in range(len(graph.node)) if abs(share[i]) < 0.04),
                    key=lambda i: (sum(size(shapes[x]) for x in needed[i]), abs(share[i]), -i)))
  extractor = Extractor(network)
  ends = [[graph.input[0].name], *(needed[i] for i in cuts), [graph.output[0].name]]
  out = []
  for first, last in pairwise(ends):
    out.append(extractor.extract_model(first, [x for x in last if x not in first]))
  return out
