#!/usr/bin/env bash
# Set up the evaluation and training lab next to this checkout (Linux or WSL, NVIDIA GPU).
#   openpilot/tools/whiskers/lab/setup.sh [lab dir, default ~/whiskers-lab]
set -euo pipefail
ROOT="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
LAB="$(realpath -m "${1:-$HOME/whiskers-lab}")"
mkdir -p "$LAB"
[ -d "$LAB/venv" ] || uv venv -q --python 3.12 "$LAB/venv"
source "$LAB/venv/bin/activate"
uv pip install -q torch torchvision --index-url https://download.pytorch.org/whl/cu130
uv pip install -q onnx onnxruntime-gpu safetensors huggingface_hub av opencv-python-headless scipy pillow tqdm \
  "pycapnp==2.1.0" zstandard requests setproctitle sympy pycryptodome "pyjwt[crypto]" einops torchao dill "spmd-types==0.2.1" transformers sentencepiece protobuf
SITE="$(python -c 'import site; print(site.getsitepackages()[0])')"
printf '%s\n' "$ROOT" "$ROOT/opendbc_repo" "$ROOT/msgq_repo" "$ROOT/rednose_repo" "$ROOT/tinygrad_repo" > "$SITE/openpilot_src.pth"
cat > "$LAB/gpu.env" <<ENV
# . this file to run WhiskersPilot's own processes on the GPU with ONNX Runtime
export WHISKERS_LAB="$LAB"
export LD_LIBRARY_PATH="$SITE/nvidia/cu13/lib:$SITE/nvidia/cudnn/lib:/usr/lib/wsl/lib:\${LD_LIBRARY_PATH:-}"
ENV
python - <<'PY'
import onnxruntime as ort
import torch
ort.preload_dlls()
assert torch.cuda.is_available(), "torch can't see the GPU"
assert "CUDAExecutionProvider" in ort.get_available_providers(), "ONNX Runtime has no CUDA"
print("GPU:", torch.cuda.get_device_name(0), "| torch", torch.__version__, "| onnxruntime", ort.__version__)
PY
command -v ffmpeg >/dev/null || echo "the drive tools also need ffmpeg: sudo apt install ffmpeg"
echo "ready: export WHISKERS_LAB=$LAB; source $LAB/venv/bin/activate"
