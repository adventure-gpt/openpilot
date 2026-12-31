#!/usr/bin/env bash
# Where replays run: a server or another computer that has a built checkout of WhiskersPilot and the recordings. replay.py is started here.
#
#   host.sh setup                 keeps a copy of the built checkout, so that others can go on building theirs, and the program that runs the model
#   host.sh run VERSION JOB.json  one job with VERSION's files laid over that copy. "base" is the copy itself
#   host.sh start VERSION JOB     the same in the background, with JOB.log and, when it is over, JOB.code. host.sh stop JOB ends it
#   host.sh begun                 jobs that still run or are done, for somebody who lost the connection
#   host.sh build VERSION TARGETS  the compiled parts of VERSION, made beside the built checkout, which stays as it is
#   host.sh status
#
# Nothing is written into the checkout, the recordings or the system: the pieces are put together in a mount namespace that ends with the job.
# On a server it runs with the lowest priority, and it doesn't start when little memory is free or, on a laptop, when others need the graphics card.
set -euo pipefail
cd "$(dirname "$0")"
# TREE: the built checkout. ROOTFS: the folder it is in as its own system, or nothing. DATA: the recordings (D:\folder is one of Windows). GPU: 1 or 0. SUDO, CPUS, MEMORY, LEAST_MB.
# LIBS: where the graphics card's libraries are. SITE_FROM: packages to copy instead of downloading them
. ./host.env
read -ra AS_ROOT <<< "${SUDO:-}"  # nothing, or sudo with its options
HERE=$PWD
AT=${TREE#"$ROOTFS"}  # where the tree thinks it is

free_mb() { awk '/MemAvailable/ {print int($2 / 1024)}' /proc/meminfo; }

setup() {
  local commit
  commit=$("${AS_ROOT[@]}" cat "$TREE/.built" 2>/dev/null || "${AS_ROOT[@]}" git -c safe.directory='*' -C "$TREE" rev-parse HEAD)
  if [ "$(cat base.commit 2>/dev/null)" != "$commit" ] || [ ! -d base/openpilot ]; then
    "${AS_ROOT[@]}" rm -rf base.new
    [ "$(df -BM --output=avail . | tail -1 | tr -dc 0-9)" -gt "${LEAST_DISK_MB:-14800}" ] || { echo "too little space on the disk" >&2; exit 3; }
    mkdir base.new
    # what a replay needs: no history, no screens, no other programs. The models are the same files, not copies
    "${AS_ROOT[@]}" tar c -C "$TREE" --exclude=./.git --exclude=./.venv --exclude=./docs --exclude='*.safetensors' --exclude='*.onnx' --exclude='*.o' --exclude='*.os' \
      --exclude='*.a' --exclude=__pycache__ --exclude=./openpilot/selfdrive/assets --exclude=./openpilot/selfdrive/ui --exclude=./openpilot/tools/cabana \
      --exclude=./openpilot/tools/jotpluggler --exclude=./openpilot/tools/replay --exclude=./openpilot/tools/sim --exclude=./openpilot/common/hardware/comma/updater \
      --exclude=./tinygrad_repo/extra --exclude=./tinygrad_repo/test --exclude=./panda . | "${AS_ROOT[@]}" tar x -C base.new
    for m in "$TREE"/openpilot/selfdrive/modeld/models/driving_*.onnx; do
      "${AS_ROOT[@]}" cp -l "$m" base.new/openpilot/selfdrive/modeld/models/ 2>/dev/null || "${AS_ROOT[@]}" cp "$m" base.new/openpilot/selfdrive/modeld/models/
    done
    "${AS_ROOT[@]}" mkdir -p base.new/.venv
    "${AS_ROOT[@]}" rm -rf base && mv base.new base
    echo "$commit" > base.commit
  fi
  mkdir -p changes jobs out site empty
  if [ ! -d site/onnxruntime ]; then
    if [ -n "${SITE_FROM:-}" ]; then
      for package in $SITE_FROM; do cp -r "$package" site/; done
    else
      inside base bash -c 'uv pip install -q --no-deps --target /media/site --python "$(command -v python)" "onnxruntime==1.23.2" flatbuffers \
        onnx protobuf ml_dtypes typing_extensions'
    fi
  fi
  if [ "${GPU:-0}" = 0 ] && [ ! base.commit -ot models/driving_supercombo.onnx ]; then
    mkdir -p models
    inside base python /media/float32.py openpilot/selfdrive/modeld/models/driving_supercombo.onnx /media/models/driving_supercombo.onnx
  fi
  echo "base $commit, $(du -sm base | cut -f1) MB"
}

# inside VERSION COMMAND...: in the checkout with that version's files
inside() {
  local version=$1 over=$HERE/empty:$HERE/base  # an overlay needs two
  shift
  if [ "$version" != base ] && [ "$version" != "$(cat base.commit)" ]; then
    [ -f "changes/$version/.complete" ] || { echo "version $version isn't here" >&2; exit 4; }
    over=$HERE/changes/$version/files:$HERE/base
  fi
  local scope=()
  if [ -n "$ROOTFS" ]; then
    scope=(systemd-run --quiet --scope --slice=whiskersci.slice -p "CPUQuota=$CPUS" -p "MemoryMax=$MEMORY" -p CPUShares=2 --)
  fi
  "${AS_ROOT[@]}" "${scope[@]}" nice -n 19 unshare --mount --pid --fork --kill-child --propagation private bash -euc '
    rootfs=$1 tree=$2 over=$3 data=$4 here=$5 at=$6 libs=$7; shift 7
    media=$rootfs/media; keep=$rootfs/srv
    mount --bind "$tree/.venv" "$keep"
    mount -t overlay overlay -o "ro,lowerdir=$over" "$tree"
    mount --bind "$keep" "$tree/.venv"
    mount --bind "$here" "$media"
    case $data in  # a disk of the Windows around this Linux gets a connection of its own: the shared one under /mnt has broken down under load
      [A-Z]:*) mount -t drvfs "$data" "$rootfs/mnt" -o ro ;;
      *) mount --bind -o ro "$data" "$rootfs/mnt" ;;
    esac
    mount -t proc proc "$rootfs/proc"
    [ -z "$rootfs" ] || { mount --rbind /dev "$rootfs/dev"; mount --bind -o ro /sys "$rootfs/sys"; }
    enter=(); [ -z "$rootfs" ] || enter=(chroot "$rootfs")
    exec "${enter[@]}" /usr/bin/env -i HOME=/tmp LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 LD_LIBRARY_PATH="$libs" \
      PYTHONPATH="/media/site:$at" PATH="$at/.venv/bin:/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
      bash -c "cd \"\$1\" && shift && exec \"\$@\"" _ "$at" "$@"' _ "$ROOTFS" "$TREE" "$over" "$DATA" "$HERE" "$AT" "${LIBS:-}" "$@"
}

# In an overlay of the checkout, so scons only makes what this version changes. What it makes and a replay loads goes to the version's files
build() {
  local v=$HERE/changes/$1
  shift
  rm -rf "$v/up" "$v/work"
  mkdir -p "$v/up" "$v/work"
  unshare --mount --propagation private bash -euo pipefail -c '
    v=$1 tree=$2; shift 2
    mount -t overlay overlay -o "lowerdir=$v/files:$tree,upperdir=$v/up,workdir=$v/work" "$tree"
    cd "$tree"
    PATH=$tree/.venv/bin:$PATH PYTHONPATH=$tree timeout 600 nice -n 19 scons -j6 "$@"' _ "$v" "$TREE" "$@" > "$v/build.log" 2>&1 \
    || { grep -i "error" "$v/build.log" | tail -4 >&2; tail -3 "$v/build.log" >&2; return 5; }
  (cd "$v/up" && find . -type f -name "*.so" -print0 | tar c --null -T -) | tar x -C "$v/files"
  rm -rf "$v/up" "$v/work"
}

run() {
  [ "$(free_mb)" -ge "${LEAST_MB:-2500}" ] || { echo "busy: only $(free_mb) MB of memory free" >&2; exit 75; }
  # a computer that people and others work on: not on top of what is too much already
  if [ "${GPU:-0}" = 1 ] && awk -v cores="$(nproc)" '{ exit !($1 > 1.2 * cores) }' /proc/loadavg; then
    echo "busy: others keep every processor working" >&2
    exit 75
  fi
  inside "$1" python /media/replay.py "/media/jobs/$2"
}

start() {
  rm -f "jobs/$2.code" "jobs/$2.log"
  setsid nohup bash -c 'timeout --kill-after=20 ${3:-7200} ./host.sh run "$1" "$2.json" > "jobs/$2.log" 2>&1; echo $? > "jobs/$2.code"' _ "$1" "$2" > /dev/null 2>&1 < /dev/null &
  echo $! > "jobs/$2.pid"
  for _ in $(seq 100); do [ -f "jobs/$2.log" ] && return; sleep 0.1; done  # not before it is on its own: this shell's end would take it along
  echo "it didn't start" >&2
  return 1
}

# begun: the jobs that still run, or are done, after the other side lost its connection
begun() {
  local key
  for key in $(cd jobs 2>/dev/null && ls *.json 2>/dev/null | sed 's/[.]json$//'); do
    if [ -f "jobs/$key.code" ]; then
      [ "$(cat "jobs/$key.code")" != 0 ] || [ ! -f "out/$key.npz" ] || echo "$key"
    elif [ -f "jobs/$key.pid" ] && "${AS_ROOT[@]}" kill -0 "$(cat "jobs/$key.pid")" 2>/dev/null; then
      echo "$key"
    fi
  done
}

stop() {
  # by session, because timeout makes a process group of its own. KILL, because unshare and the first process of a namespace don't hear TERM
  [ -f "jobs/$1.pid" ] && "${AS_ROOT[@]}" pkill -KILL -s "$(cat "jobs/$1.pid")" || true
}

status() {
  echo "{\"base\": \"$(cat base.commit 2>/dev/null)\", \"free_mb\": $(free_mb), \"free_disk_mb\": $(df -BM --output=avail . | tail -1 | tr -dc 0-9)," \
    "\"versions\": [$(ls changes 2>/dev/null | sed 's/.*/"&"/' | paste -sd,)], \"gpu\": ${GPU:-0}}"
}

command=${1:-status}
shift || true
case $command in setup | build | run | start | begun | stop | status | inside) "$command" "$@" ;; *) sed -n 2,11p "$0"; exit 2 ;; esac
