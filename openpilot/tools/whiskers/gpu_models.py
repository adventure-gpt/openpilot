#!/usr/bin/env python3
"""Compile the driving models for an NVIDIA GPU, so modeld runs in real time on a PC (simulation, replay).

  LD_LIBRARY_PATH=<dir with libnvrtc.so>:/usr/lib/wsl/lib python openpilot/tools/whiskers/gpu_models.py ~/whiskers-lab/gpu_models
  WHISKERS_PC_MODELS=~/whiskers-lab/gpu_models openpilot/tools/sim/launch_openpilot.sh

The device always uses its own QCOM build; WHISKERS_PC_MODELS is ignored there.
"""
import os
import subprocess
import sys
from pathlib import Path

from openpilot.common.basedir import BASEDIR
from openpilot.common.transformations.camera import _ar_ox_fisheye, _os_fisheye
from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info


def main():
  out = Path(sys.argv[1]).expanduser().resolve()
  out.mkdir(parents=True, exist_ok=True)
  source = Path(BASEDIR) / "openpilot/selfdrive/modeld/models"
  tinygrad = Path(BASEDIR) / "tinygrad_repo"
  env = os.environ | {"DEV": "CUDA", "JIT": "2", "PYTHONPATH": f"{tinygrad}:{BASEDIR}"}

  def run(script, *args):
    subprocess.run([sys.executable, str(tinygrad / "examples/openpilot" / script), *map(str, args)], env=env, cwd=tinygrad, check=True)

  for onnx, pkl in (("driving_supercombo", "driving_tinygrad"), ("driving_knav", "driving_knav_tinygrad")):
    run("compile_onnx.py", source / f"{onnx}.onnx", out / f"{pkl}.pkl", "--out-of-band", "--benchmark-runs", 5)
  w, h = MEDMODEL_INPUT_SIZE
  for camera in (_ar_ox_fisheye, _os_fisheye):
    stride, y_height, uv_height, _ = get_nv12_info(camera.width, camera.height)
    frame = f"{camera.width},{camera.height},{stride},{y_height},{uv_height},{stride * (y_height + uv_height)}"
    run("compile_warp.py", "--frame", frame, "--warp-to", f"{w}x{h}", "--layout", "yuv420", "--frames", 2,
        "--output", out / f"driving_warp_{camera.width}x{camera.height}_tinygrad.pkl")
  print("done:", *sorted(p.name for p in out.glob("*.pkl")))


if __name__ == "__main__":
  main()
