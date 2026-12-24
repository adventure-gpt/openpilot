#!/usr/bin/env bash
# Rehearse a device install on a PC: the installer's own git and LFS commands against GitHub, then a clean build.
# Usage: openpilot/tools/whiskers/install_rehearsal.sh <empty dir> [branch]
set -euo pipefail
DEST="${1:?usage: install_rehearsal.sh <empty dir> [branch]}"
BRANCH="${2:-whiskerspilot}"
URL="https://github.com/adventure-gpt/openpilot.git"
[ -e "$DEST" ] && { echo "$DEST exists"; exit 1; }
MODELS=openpilot/selfdrive/modeld/models

echo "== installer: the file from GitHub, as the 3X's setup screen fetches it"
curl -sfL -A "AGNOSSetup-rehearsal" "https://github.com/adventure-gpt/openpilot/raw/installer/w" -o /tmp/whiskers_installer
[ "$(head -c 4 /tmp/whiskers_installer | tail -c 3)" = ELF ] || { echo "not a program"; exit 1; }
grep -aq "$URL?" /tmp/whiskers_installer && grep -aq "whiskerspilot?" /tmp/whiskers_installer && echo "yes: $URL whiskerspilot"

echo "== clone, as installer.cc does"
export GIT_LFS_SKIP_SMUDGE=1 WHISKERS_INSTALL_REHEARSAL=1
SECONDS=0
git clone --quiet "$URL" -b "$BRANCH" --depth=1 --recurse-submodules "$DEST"
cd "$DEST"
git checkout -q "$BRANCH"; git reset -q --hard "origin/$BRANCH"; git submodule update --init
./tools/lfs.sh pull
echo "cloned in ${SECONDS}s, $(du -sh . | cut -f1): $(git log -1 --format='%h %s')"
for f in driving_supercombo.onnx driving_knav.onnx dmonitoring_model.onnx ../../../common/hardware/comma/updater; do
  [ "$(stat -c %s "$MODELS/$f")" -gt 100000 ] || { echo "missing LFS file $f"; exit 1; }
done
[ "$(stat -c %s "$MODELS/big_driving_tinygrad.safetensors")" -lt 1024 ] && echo "big model skipped"
[ -z "$(git status --porcelain)" ] || { echo "checkout is dirty:"; git status --short; exit 1; }

echo "== build, without the compile cache a new device would not have"
unset GIT_LFS_SKIP_SMUDGE
uv venv -q .venv; source .venv/bin/activate
UV_PROJECT_ENVIRONMENT=.venv uv sync --frozen --all-extras -q
SECONDS=0
scons --cache-disable -j"$(nproc)" > build.log 2>&1 || { tail -40 build.log; exit 1; }
echo "built in ${SECONDS}s"
ls -la "$MODELS"/driving_tinygrad.safetensors "$MODELS"/driving_knav_tinygrad.safetensors
echo "== test"
RAYLIB_BACKEND=headless python tools/test_runner.py openpilot/whiskers openpilot/selfdrive/navigation openpilot/selfdrive/selfdrived openpilot/system/manager 2>&1 | tail -1
echo "REHEARSAL OK"
