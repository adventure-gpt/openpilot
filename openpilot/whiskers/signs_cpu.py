#!/usr/bin/env python3
"""The network for stop signs and lights on a processor core, for signsd (WhiskersPilot). signs_cpu.c does the work.

While a route is on, the driving model needs the graphics unit for 41 to 46 of 50 ms, and one look would need it for about 14 of every 50. The two big cores
with the planner, the cameras and modeld have most of their time free (20 % busy on 0x23, 2026-12-30). On the parked 3X a look takes 80 ms on both of them, 97
beside the route model, which gets 0.1 to 0.3 ms slower. The network is the same, from the same .onnx files, so what it finds is too.

  signs_cpu.py ROAD_SIGNS_1.onnx ... --output road_signs_cpu.bin     the plan, made with the driving model (modeld/SConscript)
"""
from __future__ import annotations

import argparse
import ctypes
import math
from pathlib import Path

import numpy as np

FOLDER = Path(__file__).resolve().parent
LIBRARY = FOLDER / "libsigns_cpu.so"
PLAN = FOLDER.parent / "selfdrive/modeld/models/road_signs_cpu.bin"
MAGIC, HEADER, OP = 0x57534731, 5, 13  # numbers in the plan's first part, and for each operation
CONV, DEPTHWISE, ADDITION, DOUBLE, FINISH = range(5)
MULTIPLE = 16


def available() -> bool:
  """Whether both parts were built. A build that failed leaves a short note instead"""
  return all(path.is_file() and path.stat().st_size > 1024 for path in (LIBRARY, PLAN))


# *** the plan ***

class Arena:
  """Where each result is kept until its last use. The places are used again, so that fewer of them have to go through the caches"""
  def __init__(self):
    self.used: dict[int, int] = {}  # offset: size
    self.size = 0

  def take(self, numbers: int) -> int:
    numbers = math.ceil(numbers / 64) * 64
    at = 0
    for start in sorted(self.used):
      if start - at >= numbers:
        break
      at = max(at, start + self.used[start])
    self.used[at] = numbers
    self.size = max(self.size, at + numbers)
    return at

  def give(self, at: int) -> None:
    del self.used[at]


def simplified(nodes: list[dict], values: dict[str, np.ndarray]) -> list[dict]:
  """The .onnx files' operations as signs_cpu.c has them. Everything it can't do is an error here, when it is built"""
  readers: dict[str, list[dict]] = {}
  for node in nodes:
    for name in node["in"]:
      readers.setdefault(name, []).append(node)
  out, renamed, skip = [], {}, set()
  heads: dict[str, dict] = {}

  def only_reader(name: str) -> dict:
    assert len(readers.get(name, [])) == 1, name
    return readers[name][0]

  for i, node in enumerate(nodes):
    if i in skip or node["op"] == "Constant":
      continue
    ins = [renamed.get(x, x) for x in node["in"]]
    if node["op"] == "Conv":
      a, w, b = ins[0], values[ins[1]], values[ins[2]]
      opts, k, result = node["opts"], w.shape[2], node["out"]
      strides, group = list(opts.get("strides", (1, 1))), opts.get("group", 1)
      assert w.shape[3] == k and k % 2 == 1 and strides[0] == strides[1] and set(opts.get("dilations", (1, 1))) == {1}
      assert list(opts.get("pads", (0,) * 4)) == [k // 2] * 4 and group in (1, w.shape[0]) and (group == 1 or w.shape[1] == 1)
      after = readers.get(result, [])
      relu = len(after) == 1 and after[0]["op"] == "Relu"
      if relu:
        skip.add(nodes.index(after[0]))
        result = after[0]["out"]
      if {n["op"] for n in after} <= {"Sigmoid", "Softmax", "Softplus"}:
        heads[after[0]["op"]] = {"a": a, "w": w, "b": b, "node": after[0]}
        skip.add(nodes.index(after[0]))
        continue
      out.append({"kind": CONV if group == 1 else DEPTHWISE, "a": a, "out": result, "w": w, "bias": b, "stride": strides[0], "relu": relu})
    elif node["op"] == "Add":
      out.append({"kind": ADDITION, "a": ins[0], "b": ins[1], "out": node["out"]})
    elif node["op"] == "Resize":
      add = only_reader(node["out"])
      assert add["op"] == "Add" and list(values[node["in"][2]]) == [1, 1, 2, 2]
      assert node["opts"]["mode"] == "nearest" and node["opts"]["coordinate_transformation_mode"] == "asymmetric" and node["opts"]["nearest_mode"] == "floor"
      other = next(x for x in add["in"] if x != node["out"])
      skip.add(nodes.index(add))
      out.append({"kind": DOUBLE, "a": ins[0], "b": other, "out": add["out"]})
    else:  # the output's last steps, all in FINISH
      assert node["op"] in ("Mul", "MaxPool", "Equal", "Cast", "Concat"), node["op"]
  assert set(heads) == {"Sigmoid", "Softmax", "Softplus"} and len({h["a"] for h in heads.values()}) == 1
  parts = [heads[x] for x in ("Sigmoid", "Softmax", "Softplus")]
  assert [len(p["b"]) for p in parts] == [2, 4, 4] and nodes[-1]["op"] == "Concat"
  times = only_reader(parts[2]["node"]["out"])
  cell = float(next(values[x] for x in times["in"] if x in values))
  out.append({"kind": CONV, "a": parts[0]["a"], "out": "heads", "w": np.concatenate([p["w"] for p in parts]), "bias": np.concatenate([p["b"] for p in parts]),
              "stride": 1, "relu": False})
  out.append({"kind": FINISH, "a": "heads", "out": "signs", "cell": int(cell)})
  return out


def plan(steps: list[dict], planes: tuple[int, int, int]) -> bytes:
  shapes: dict = {"planes": planes}  # channels, height, width
  last = {name: i for i, s in enumerate(steps) for name in (s["a"], s.get("b")) if name}
  arena, places, numbers, ops, count = Arena(), {}, [], [], 0

  def place(name: str) -> int:
    c, h, w = shapes[name]
    places[name] = arena.take(math.ceil(c / MULTIPLE) * MULTIPLE * h * w)
    return places[name]
  first = place("planes")
  for i, s in enumerate(steps):
    c, h, w = shapes[s["a"]]
    out_c, k, stride, weights, bias = c, 1, 1, 0, 0
    if s["kind"] in (CONV, DEPTHWISE):
      out_c, k, stride = s["w"].shape[0], s["w"].shape[2], s["stride"]
      assert s["w"].shape[1] == (c if s["kind"] == CONV else 1)
      weights, bias = count, count + s["w"].size
      numbers += [s["w"].ravel(), s["bias"].ravel()]
      count += s["w"].size + s["bias"].size
    shapes[s["out"]] = (out_c, 2 * h, 2 * w) if s["kind"] == DOUBLE else (out_c, math.ceil(h / stride), math.ceil(w / stride))
    if "b" in s:
      assert shapes[s["b"]] == shapes[s["out"]]
    out = 0 if s["kind"] == FINISH else place(s["out"])
    ops.append([s["kind"], places[s["a"]], places.get(s.get("b"), 0), out, h, w, c, s.get("cell", out_c), k, stride, int(s.get("relu", False)), weights, bias])
    for name in {s["a"], s.get("b")} - {None}:
      if last[name] == i:
        arena.give(places[name])
  head = [len(ops), arena.size, first, planes[1], planes[2]]
  whole = [MAGIC, count, *shapes["signs"], *head, *(number for op in ops for number in op)]
  return np.array(whole, "<i4").tobytes() + np.concatenate(numbers).astype("<f4").tobytes()


def read_onnx(paths: list[str]) -> tuple[list[dict], dict[str, np.ndarray], tuple[int, ...]]:
  """All pieces as one network. With tinygrad's reader, because the 3X has no other one"""
  from tinygrad import Tensor
  from tinygrad.nn.onnx import OnnxRunner
  nodes, values, shape = [], {}, None
  for path in paths:
    runner = OnnxRunner(path)
    shape = shape or tuple(int(x) for x in runner.graph_inputs["planes"].shape)
    values |= {name: v.numpy() for name, v in runner.graph_values.items() if isinstance(v, Tensor)}
    for n in runner.graph_nodes:
      node = {"op": n.op, "in": list(n.inputs), "out": n.outputs[0], "opts": dict(n.opts)}
      if n.op == "Constant":
        value = n.opts["value"]
        values[node["out"]] = value.numpy() if isinstance(value, Tensor) else np.asarray(value)
      nodes.append(node)
  assert shape is not None
  return nodes, values, shape[1:]


# *** running it ***

class Look:
  """One network with its memory. cores: for a second thread, that shares the work of the one that calls run. Not for two callers at once, but the one
  that runs it lets Python's other threads go on"""
  def __init__(self, path: Path | None = None, library: Path | None = None, cores: tuple[int, ...] = ()):
    path, library = path or PLAN, library or LIBRARY
    raw = path.read_bytes()
    magic, count, *shape = np.frombuffer(raw, "<i4", 5)
    ops = np.frombuffer(raw, "<i4", 1, 20)[0]
    if magic != MAGIC or len(raw) != 20 + 4 * (HEADER + OP * ops + count):
      raise ValueError(f"{path} isn't a plan for signs_cpu.c")
    self.shape = tuple(int(x) for x in shape)  # of the output
    self.lib = ctypes.CDLL(str(library))
    self.lib.signs_load.restype = ctypes.c_void_p
    head = np.frombuffer(raw, "<i4", HEADER + OP * ops, 20).copy()
    numbers = np.frombuffer(raw, "<f4", count, 20 + head.nbytes).copy()
    self.planes = 6, int(head[3]), int(head[4])
    self.net = self.lib.signs_load(pointer(head), pointer(numbers), ctypes.c_uint32(sum(1 << c for c in cores)))
    if not self.net:
      raise MemoryError("signs_cpu")
    self.maps: tuple | None = None

  def camera(self, matrix: np.ndarray, width: int, height: int, stride: int, uv_offset: int) -> None:
    """matrix: Eye.of_camera's, which only shifts and scales. The nearest pixel for each, as compile_warp.py does it"""
    assert matrix[0, 1] == matrix[1, 0] == matrix[2, 0] == matrix[2, 1] == 0 and matrix[2, 2] == 1
    _, h, w = self.planes

    def nearest(count: int, scale: float, shift: float, size: int) -> np.ndarray:
      at = np.float32(scale) * np.arange(count, dtype=np.float32) + np.float32(shift)
      return np.clip(np.round(at), 0, size - 1).astype(np.int32)
    self.maps = stride, uv_offset, (nearest(2 * h, matrix[1, 1], matrix[1, 2], height), nearest(2 * w, matrix[0, 0], matrix[0, 2], width),
                                    nearest(h, matrix[1, 1], matrix[1, 2] / 2, height // 2), nearest(w, matrix[0, 0], matrix[0, 2] / 2, width // 2))

  def picture(self, data) -> None:
    """The camera's buffer. After this the camera can have it back"""
    assert self.maps is not None
    stride, uv_offset, maps = self.maps
    pixels = np.frombuffer(data, np.uint8)
    assert pixels.size >= uv_offset + (int(maps[2][-1]) + 1) * stride
    address = pixels.ctypes.data
    self.lib.signs_picture(ctypes.c_void_p(self.net), ctypes.c_void_p(address), ctypes.c_void_p(address + uv_offset), stride, *map(pointer, maps))

  def set_planes(self, planes: np.ndarray) -> None:
    planes = np.ascontiguousarray(planes, np.float32)
    assert planes.shape == self.planes
    self.lib.signs_planes(ctypes.c_void_p(self.net), pointer(planes))

  def run(self) -> np.ndarray:
    """10 x height x width, as the .onnx gives it, but 0 for all of a cell that is no peak: nobody reads it"""
    out = np.empty(self.shape, np.float32)
    self.lib.signs_run(ctypes.c_void_p(self.net), pointer(out))
    return out

  def __del__(self):
    if getattr(self, "net", None):
      self.lib.signs_free(ctypes.c_void_p(self.net))
      self.net = None


def pointer(array: np.ndarray) -> ctypes.c_void_p:
  return ctypes.c_void_p(array.ctypes.data)


def main() -> None:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("onnx", nargs="+")
  p.add_argument("--output", type=Path, required=True)
  args = p.parse_args()
  nodes, values, shape = read_onnx(args.onnx)
  args.output.write_bytes(plan(simplified(nodes, values), shape))


if __name__ == "__main__":
  main()
