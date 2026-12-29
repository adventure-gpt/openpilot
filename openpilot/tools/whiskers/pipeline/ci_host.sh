#!/usr/bin/env bash
# A Linux test host on a server that does other things too: WhiskersPilot built and tested without WSL and without GitHub Actions.
#
#   ci_host.sh setup              Ubuntu 24.04 in a folder of its own, with everything a build needs. Nothing is installed on the server itself
#   ci_host.sh build BRANCH       checks out origin/BRANCH and builds it
#   ci_host.sh run CMD...         a command in the built checkout
#   ci_host.sh status | remove
#
# Every step runs in one systemd scope: lowest priority, at most $CPUS of the processor and $MEMORY of memory, so the server's real work goes first.
# It refuses to start when less than $FLOOR_GB would stay free: WhiskersCloud deletes drives below its own floor.
set -euo pipefail

HOME_DIR=${WHISKERS_CI:-$HOME/whiskers-pipeline/ci}
ROOT=$HOME_DIR/rootfs
CPUS=${CPUS:-200%}
MEMORY=${MEMORY:-8G}
FLOOR_GB=${FLOOR_GB:-14}
IMAGE=https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release
REPOSITORY=${REPOSITORY:-https://github.com/adventure-gpt/openpilot.git}

free_gb() { df -BG --output=avail "$HOME" | tail -1 | tr -dc 0-9; }

room() {
  local free; free=$(free_gb)
  if [ "$free" -lt "$FLOOR_GB" ]; then echo "only $free GB free, $FLOOR_GB wanted: not starting" >&2; exit 3; fi
}

# commands arrive as arguments, never as text that a shell reads again
# /proc and /dev are mounted in a namespace of their own, so nothing stays mounted on the server, whatever happens to this script
inside() {
  sudo cp /etc/resolv.conf "$ROOT/etc/resolv.conf"
  sudo systemd-run --quiet --scope --slice=whiskersci.slice -p CPUQuota="$CPUS" -p MemoryMax="$MEMORY" -p CPUShares=2 -- \
    nice -n 19 ionice -c 3 unshare --mount --pid --fork bash -c '
      root=$1; shift
      mount -t proc proc "$root/proc" && mount --rbind /dev "$root/dev" && exec chroot "$root" "$@"' _ "$ROOT" \
    /usr/bin/env -i HOME=/root TERM=dumb LANG=C.UTF-8 CI=1 RAYLIB_BACKEND=headless WHISKERS_CI=1 \
    PATH=/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin "$@"
}

setup() {
  room
  mkdir -p "$HOME_DIR"
  if [ ! -x "$ROOT/usr/bin/apt-get" ]; then
    local arch name
    case $(uname -m) in aarch64) arch=arm64 ;; x86_64) arch=amd64 ;; esac
    curl -fsS "$IMAGE/SHA256SUMS" -o "$HOME_DIR/SHA256SUMS"
    name=$(grep -o "ubuntu-base-24.04[.0-9]*-base-$arch.tar.gz" "$HOME_DIR/SHA256SUMS" | sort -V | tail -1)
    curl -fsS "$IMAGE/$name" -o "$HOME_DIR/$name"
    (cd "$HOME_DIR" && grep " \*\?$name\$" SHA256SUMS | sha256sum -c -)
    mkdir -p "$ROOT"
    sudo tar xzf "$HOME_DIR/$name" -C "$ROOT"
    rm "$HOME_DIR/$name"
  fi
  inside apt-get update -qq
  inside env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    sudo ca-certificates curl git git-lfs clang make xz-utils ffmpeg jq locales openssh-client libegl1 libgles2 libgl1-mesa-dri libgbm1 python3 >/dev/null
  inside bash -c 'command -v uv >/dev/null || curl -fsSL https://astral.sh/uv/install.sh | sh'
  inside bash -c "test -d /openpilot/.git || git clone -q --filter=blob:none --no-checkout $REPOSITORY /openpilot"
  echo "ready, $(free_gb) GB free"
}

build() {
  room
  local branch=$1
  local commit=${2:-}  # of that branch, which may have moved on since
  [[ $branch =~ ^[A-Za-z0-9._/-]+$ ]] || { echo "not a branch: $branch" >&2; exit 2; }
  [[ $commit =~ ^[0-9a-f]*$ ]] || { echo "not a commit: $commit" >&2; exit 2; }
  inside bash -euo pipefail -c '
    cd /openpilot
    git fetch -q origin "$1"
    git checkout -q -f -B "$1" "${2:-FETCH_HEAD}"  # a branch: some tests ask git for its name
    git submodule sync -q
    git submodule update -q --init --recursive --depth 1
    uv sync --frozen --all-extras -q
    . .venv/bin/activate
    ./tools/lfs.sh pull
    scons -j3
    git rev-parse HEAD > /openpilot/.built' _ "$branch" "$commit"
}

run() {
  inside bash -c 'cd /openpilot && . .venv/bin/activate && export PYTHONPATH=/openpilot && exec "$@"' _ "$@"
}

status() {
  echo "free: $(free_gb) GB"
  if [ -d "$ROOT" ]; then
    echo "size: $(sudo du -shx "$ROOT" | cut -f1)"
    echo "built: $(sudo cat "$ROOT/openpilot/.built" 2>/dev/null || echo nothing)"
  else
    echo "not set up"
  fi
}

remove() {
  if sudo test -e "$ROOT/dev/pts/ptmx" || sudo test -e "$ROOT/proc/1"; then echo "something is mounted there, not deleting" >&2; exit 1; fi
  sudo rm -rf --one-file-system "$ROOT"
}

command=${1:-status}
shift || true
case $command in
  setup|build|run|status|remove) "$command" "$@" ;;
  *) sed -n 2,13p "$0"; exit 2 ;;
esac
