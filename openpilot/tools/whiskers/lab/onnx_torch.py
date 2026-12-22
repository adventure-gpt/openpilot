"""Run and train openpilot's driving model ONNX files in PyTorch, then write the weights back into the same graph.

The graph is interpreted node by node with its float weights as torch parameters, so what gets trained is exactly the
model the device runs, not a lookalike. export() replaces only the initializer values: the exported file has the same
inputs, state, operators and shapes, and builds on the 3X like the original.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import onnx
import torch
import torch.nn.functional as F
from onnx import numpy_helper
from torch import nn

FLOATS = (onnx.TensorProto.FLOAT, onnx.TensorProto.FLOAT16, onnx.TensorProto.DOUBLE)
INTS = {onnx.TensorProto.INT64: torch.int64, onnx.TensorProto.INT32: torch.int32, onnx.TensorProto.UINT8: torch.uint8, onnx.TensorProto.BOOL: torch.bool}


def _ints(x) -> list[int]:
  """Shapes, axes and the like. Constants carry their values, so reading them doesn't wait for the GPU."""
  return x.ints if hasattr(x, "ints") else [int(v) for v in x.reshape(-1).tolist()]


class OnnxModule(nn.Module):
  """An ONNX graph as a torch module. Half-precision parts are computed in float32."""

  def __init__(self, path: str | Path):
    super().__init__()
    self.path = Path(path)
    model = onnx.load(str(path))
    self.nodes = []
    self.weights = nn.ParameterDict()
    self.names: dict[str, str] = {}
    for init in model.graph.initializer:
      array = torch.from_numpy(np.array(numpy_helper.to_array(init)))
      key = f"w{len(self.names)}"
      self.names[init.name] = key
      if init.data_type in FLOATS and array.numel() > 1:
        self.weights[key] = nn.Parameter(array.float())
      else:
        self.register_buffer(key, array.float() if init.data_type in FLOATS else array, persistent=False)
    for n in model.graph.node:
      attributes = {a.name: onnx.helper.get_attribute_value(a) for a in n.attribute}
      attributes = {k: v.decode() if isinstance(v, bytes) else v for k, v in attributes.items()}
      if n.op_type == "Constant":
        value = numpy_helper.to_array(attributes["value"])
        key = f"c{len(self.names)}"
        self.names[n.output[0]] = key
        tensor = torch.from_numpy(np.array(value))
        self.register_buffer(key, tensor.float() if tensor.is_floating_point() else tensor, persistent=False)
        continue
      if not hasattr(self, f"_{n.op_type}"):
        raise NotImplementedError(f"ONNX operator {n.op_type}")
      self.nodes.append((n.op_type, list(n.input), list(n.output), attributes))
    self.inputs = [i.name for i in model.graph.input if i.name not in self.names]
    self.outputs = [o.name for o in model.graph.output]
    last_use = {}
    for i, (_, inputs, _, _) in enumerate(self.nodes):
      last_use.update(dict.fromkeys(inputs, i))
    keep = set(self.outputs) | set(self.names)
    self.release = [[x for x in set(inputs) if last_use[x] == i and x not in keep] for i, (_, inputs, _, _) in enumerate(self.nodes)]

  def _value(self, name: str):
    key = self.names[name]
    return self.weights[key] if key in self.weights else getattr(self, key)

  def _apply(self, fn, recurse=True):
    super()._apply(fn, recurse)
    for _, buffer in self.named_buffers():  # .cuda() makes new tensors
      if not buffer.is_floating_point() and buffer.numel() <= 64:
        buffer.ints = [int(v) for v in buffer.reshape(-1).tolist()]
    return self

  def forward(self, **inputs) -> dict[str, torch.Tensor]:
    env = {k: v.float() if v.is_floating_point() else v for k, v in inputs.items()}
    for (op, ins, outs, attributes), release in zip(self.nodes, self.release, strict=True):
      args = [None if not n else env[n] if n in env else self._value(n) for n in ins]
      result = getattr(self, f"_{op}")(*args, _n=len(outs), **attributes)
      for name, value in zip(outs, result if isinstance(result, (tuple, list)) else (result,), strict=False):
        env[name] = value
      for name in release:
        env.pop(name, None)
    return {n: env[n] for n in self.outputs}

  def upstream_weights(self, *outputs: str) -> set[str]:
    """Names of the weights that influence the given graph outputs."""
    needed, found = set(outputs), set()
    for _, ins, outs, _ in reversed(self.nodes):
      if needed & set(outs):
        needed |= set(ins)
    for name in needed:
      if self.names.get(name) in self.weights:
        found.add(self.names[name])
    return found

  def export(self, path: str | Path, metadata: dict[str, str] | None = None) -> None:
    model = onnx.load(str(self.path))
    for init in model.graph.initializer:
      key = self.names[init.name]
      if key in self.weights:
        old = numpy_helper.to_array(init)
        new = self.weights[key].detach().cpu().numpy().astype(old.dtype)
        if not np.isfinite(new).all():
          raise ValueError(f"weight {init.name} is not finite in {old.dtype}")
        init.CopyFrom(numpy_helper.from_array(new, init.name))
    for k, v in (metadata or {}).items():
      for entry in model.metadata_props:
        if entry.key == k:
          entry.value = v
          break
      else:
        model.metadata_props.add(key=k, value=v)
    onnx.save(model, str(path))

  # operators, as specified by ONNX opset 20 for the attributes these graphs use

  def _Slice(self, x, starts, ends, axes=None, steps=None, _n=1):
    axes = _ints(axes) if axes is not None else list(range(len(starts)))
    steps = _ints(steps) if steps is not None else [1] * len(axes)
    index = [slice(None)] * x.dim()
    for start, end, axis, step in zip(_ints(starts), _ints(ends), axes, steps, strict=True):
      if step < 1:
        raise NotImplementedError("negative slice steps")
      index[axis] = slice(start, end, step)
    return x[tuple(index)]

  def _Unsqueeze(self, x, axes, _n=1):
    axes = _ints(axes)
    for a in sorted(a % (x.dim() + len(axes)) for a in axes):
      x = x.unsqueeze(a)
    return x

  def _Squeeze(self, x, axes=None, _n=1):
    return x.squeeze() if axes is None else x.squeeze(tuple(_ints(axes)))

  def _Concat(self, *xs, axis=0, _n=1):
    return torch.cat(xs, dim=axis)

  def _Reshape(self, x, shape, allowzero=0, _n=1):
    sizes = [x.shape[i] if s == 0 and not allowzero else s for i, s in enumerate(_ints(shape))]
    return x.reshape(sizes)

  def _Gather(self, x, index, axis=0, _n=1):
    index = torch.where(index < 0, index + x.shape[axis], index)
    return x.index_select(axis, index.reshape(-1)).reshape(x.shape[:axis % x.dim()] + index.shape + x.shape[axis % x.dim() + 1:])

  def _GatherND(self, x, index, batch_dims=0, _n=1):
    if batch_dims:
      raise NotImplementedError("GatherND batch_dims")
    return x[tuple(index.unbind(-1))]

  def _Transpose(self, x, perm=None, _n=1):
    return x.permute(perm if perm is not None else tuple(reversed(range(x.dim()))))

  def _Cast(self, x, to, saturate=1, _n=1):
    return x.float() if to in FLOATS else x.to(INTS[to])

  def _Contiguous(self, x, _n=1, **_):
    return x

  def _Expand(self, x, shape, _n=1):
    return x.expand(torch.broadcast_shapes(tuple(x.shape), tuple(_ints(shape))))

  def _Split(self, x, split=None, axis=0, num_outputs=None, _n=1):
    if split is not None:
      return x.split(_ints(split), dim=axis)
    size = -(-x.shape[axis] // (num_outputs or _n))
    return x.split(size, dim=axis)

  def _Where(self, c, a, b, _n=1):
    return torch.where(c, a, b)

  def _Pad(self, x, pads, value=None, axes=None, mode="constant", _n=1):
    pads = _ints(pads)
    axes = _ints(axes) if axes is not None else list(range(x.dim()))
    amounts = [[0, 0] for _ in range(x.dim())]
    for i, a in enumerate(axes):
      amounts[a] = [pads[i], pads[i + len(axes)]]
    return F.pad(x, [p for pair in reversed(amounts) for p in pair], mode=mode, value=0.0 if value is None else float(value))

  def _Conv(self, x, w, b=None, strides=(1, 1), pads=(0, 0, 0, 0), dilations=(1, 1), group=1, auto_pad="NOTSET", kernel_shape=None, _n=1):
    n = len(pads) // 2
    if list(pads[:n]) != list(pads[n:]):
      raise NotImplementedError("asymmetric convolution padding")
    return F.conv2d(x, w, b, stride=tuple(strides), padding=tuple(pads[:n]), dilation=tuple(dilations), groups=group)

  def _AveragePool(self, x, kernel_shape, strides=None, pads=(0, 0, 0, 0), count_include_pad=0, ceil_mode=0, auto_pad="NOTSET", dilations=None, _n=1):
    return F.avg_pool2d(x, tuple(kernel_shape), tuple(strides or kernel_shape), tuple(pads[:2]), bool(ceil_mode), bool(count_include_pad))

  def _LayerNormalization(self, x, scale, bias=None, axis=-1, epsilon=1e-5, stash_type=1, _n=1):
    return F.layer_norm(x, x.shape[axis % x.dim():], scale, bias, epsilon)

  def _InstanceNormalization(self, x, scale, bias, epsilon=1e-5, _n=1):
    return F.instance_norm(x, weight=scale, bias=bias, eps=epsilon)

  def _Gemm(self, a, b, c=None, alpha=1.0, beta=1.0, transA=0, transB=0, _n=1):
    a, b = a.t() if transA else a, b.t() if transB else b
    y = alpha * (a @ b)
    return y if c is None else y + beta * c

  def _reduce(self, fn, x, axes, keepdims, noop):
    if axes is None or axes.numel() == 0:
      if noop:
        return x
      axes = range(x.dim())
    else:
      axes = _ints(axes)
    return fn(x, dim=tuple(axes), keepdim=bool(keepdims))

  def _ReduceMean(self, x, axes=None, keepdims=1, noop_with_empty_axes=0, _n=1):
    return self._reduce(torch.mean, x, axes, keepdims, noop_with_empty_axes)

  def _ReduceSum(self, x, axes=None, keepdims=1, noop_with_empty_axes=0, _n=1):
    return self._reduce(torch.sum, x, axes, keepdims, noop_with_empty_axes)

  def _ReduceMax(self, x, axes=None, keepdims=1, noop_with_empty_axes=0, _n=1):
    return self._reduce(torch.amax, x, axes, keepdims, noop_with_empty_axes)

  def _Clip(self, x, low=None, high=None, _n=1):
    return x.clamp(None if low is None else float(low), None if high is None else float(high))

  def _Gelu(self, x, approximate="none", _n=1):
    return F.gelu(x, approximate=approximate)

  def _Softmax(self, x, axis=-1, _n=1):
    return F.softmax(x, dim=axis)

  def _Div(self, a, b, _n=1):
    return a / b if a.is_floating_point() or b.is_floating_point() else torch.div(a, b, rounding_mode="trunc")

  def _MatMul(self, a, b, _n=1):
    return a @ b

  def _Add(self, a, b, _n=1):
    return a + b

  def _Sub(self, a, b, _n=1):
    return a - b

  def _Mul(self, a, b, _n=1):
    return a * b

  def _Pow(self, a, b, _n=1):
    return a ** b

  def _Greater(self, a, b, _n=1):
    return a > b

  def _Relu(self, x, _n=1):
    return F.relu(x)

  def _Sigmoid(self, x, _n=1):
    return torch.sigmoid(x)

  def _Sqrt(self, x, _n=1):
    return torch.sqrt(x)

  def _Reciprocal(self, x, _n=1):
    return 1.0 / x

  def _Sin(self, x, _n=1):
    return torch.sin(x)

  def _Cos(self, x, _n=1):
    return torch.cos(x)
