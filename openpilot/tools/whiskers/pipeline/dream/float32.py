#!/usr/bin/env python3
"""A driving model with 32-bit numbers instead of 16, for a computer without a graphics card: python float32.py MODEL.onnx OUT.onnx

onnxruntime's 16-bit arithmetic on a processor gives other answers than the 3X (measured on ARM: what the model wants for the speed was unrelated to the
drive's log). With 32 bits the same pictures give the drive's own numbers back, and it is faster. The weights are the same.
"""

import os
import sys

import numpy as np
import onnx
from onnx import TensorProto, numpy_helper


def widen(tensor) -> None:
  if tensor.data_type == TensorProto.FLOAT16:
    tensor.CopyFrom(numpy_helper.from_array(numpy_helper.to_array(tensor).astype(np.float32), tensor.name))


def convert(graph) -> None:
  for tensor in graph.initializer:
    widen(tensor)
  for value in (*graph.input, *graph.output, *graph.value_info):
    if value.type.tensor_type.elem_type == TensorProto.FLOAT16:
      value.type.tensor_type.elem_type = TensorProto.FLOAT
  for node in graph.node:
    for a in node.attribute:
      if a.name in ("to", "dtype") and a.i == TensorProto.FLOAT16:
        a.i = TensorProto.FLOAT
      if a.HasField("t"):
        widen(a.t)
      if a.HasField("g"):
        convert(a.g)


if __name__ == "__main__":
  model = onnx.load(sys.argv[1])
  convert(model.graph)
  onnx.save(model, sys.argv[2] + ".partial")
  os.replace(sys.argv[2] + ".partial", sys.argv[2])
