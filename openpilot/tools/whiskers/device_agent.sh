#!/usr/bin/env bash
# The half of device.py that runs on the 3X. Development only: device.py copies it to /data/whiskers_dev over SSH, and nothing in WhiskersPilot
# itself installs or runs it.
#
#   /data/openpilot                      the version that runs
#   /data/whiskers_dev/next              a new version, fetched and built while the other one runs
#   /data/whiskers_dev/previous          the version before this one, for a rollback
#   /data/whiskers_dev/failed            the last version that was rolled back by itself, to look into
#   /data/whiskers_dev/previous_params   the settings from before the last change
#   /data/whiskers_dev/trial             there while a new version is on trial. Holds the number of times it was started
#
# A new version is on trial until all of its processes have run steadily for a while. If they don't, or if it keeps restarting the device, the
# previous version comes back without any help from the PC. SSH is a service of the operating system. Wi-Fi is not: since upstream's networkd it is
# part of WhiskersPilot, so a version that loses the Wi-Fi the device had is rolled back too.
set -Eeuo pipefail

ROOT="${WHISKERS_ROOT:-}"  # only the tests set it
DATA="$ROOT/data"
INSTALL="$DATA/openpilot"
PARAMS="$DATA/params"
CONTINUE="$DATA/continue.sh"
DEV="$DATA/whiskers_dev"
AGENT="$DEV/agent"
NEXT="$DEV/next"
PREVIOUS="$DEV/previous"
FAILED="$DEV/failed"
TRIAL="$DEV/trial"
LOG="$DEV/log"

URL="${WHISKERS_URL:-https://github.com/adventure-gpt/openpilot.git}"
MAIN_BRANCH="whiskerspilot"
MAX_STARTS=3
CLOCK_TIMEOUT="${WHISKERS_CLOCK_TIMEOUT:-120}"
NETWORK_TIMEOUT="${WHISKERS_NETWORK_TIMEOUT:-90}"
ACCESS=(SshEnabled GithubSshKeys GithubUsername AdbEnabled)

say() { echo "==> $*"; }
state() { echo "$*" > "$DEV/state.new" && mv "$DEV/state.new" "$DEV/state"; }
get() { cat "$PARAMS/d/$1" 2>/dev/null || true; }
version_of() { git -C "$1" log -1 --format='%h %s' 2>/dev/null || true; }

put() {  # <setting> <value>
  # in one step, so that nothing ever sees a missing or half-written setting. The system stops SSH if it does
  printf %s "$2" > "$PARAMS/.whiskers_dev" && mv -f "$PARAMS/.whiskers_dev" "$PARAMS/d/$1"
}

put_file() {  # <setting> <file with its value>, for settings that aren't text
  cp "$2" "$PARAMS/.whiskers_dev" && mv -f "$PARAMS/.whiskers_dev" "$PARAMS/d/$1"
}

die() {
  say "$*"
  state "failed: $*"
  trap - ERR
  exit 1
}


# *** access: SSH and the account it belongs to ***

save_access() {
  rm -rf "$DEV/access" && mkdir -p "$DEV/access"
  for name in "${ACCESS[@]}"; do
    if [ -s "$PARAMS/d/$name" ]; then cp "$PARAMS/d/$name" "$DEV/access/$name"; fi
  done
  [ -s "$DEV/access/GithubSshKeys" ] || die "no SSH key in this device's settings, so there would be no way back in"
}

restore_access() {
  for name in "${ACCESS[@]}"; do
    if [ -s "$DEV/access/$name" ] && ! cmp -s "$DEV/access/$name" "$PARAMS/d/$name"; then
      say "putting $name back"
      put_file "$name" "$DEV/access/$name"
    fi
  done
}


# *** the network ***

online() { [ -n "$(ip -4 route show default dev wlan0 2>/dev/null)" ]; }

still_online() {  # after a new version starts: the Wi-Fi it had before is back
  [ -e "$DEV/was_online" ] || return 0
  local tries=0
  until online; do
    tries=$(( tries + 1 ))
    if [ "$tries" -gt "$NETWORK_TIMEOUT" ]; then say "the Wi-Fi didn't come back"; return 1; fi
    sleep 1
  done
}

# networkd keeps NetworkManager off until the next boot, and a version from before it needs NetworkManager
needs_reboot_for_network() { [ -e "$ROOT/run/networkd/lock" ] && [ ! -f "$INSTALL/openpilot/system/networkd.py" ]; }


# *** jobs: they go on if the connection drops ***

start_job() {  # <unit> <command> [arguments]
  local unit="whiskers-dev-$1"; shift
  # AGNOS limits every service but the app's to 128 MB, and lifts it for the app in this way
  sudo mkdir -p "$ROOT/run/systemd/system/$unit.service.d"
  sudo touch "$ROOT/run/systemd/system/$unit.service.d/background.conf"
  sudo systemctl reset-failed "$unit" 2>/dev/null || true
  sudo systemd-run -q --collect --unit="$unit" --uid=comma --slice=app.slice --setenv=WHISKERS_URL="$URL" \
    "$ROOT/usr/comma/run_in_app_group.sh" "$AGENT" "$@"
}

only_one() {  # [seconds to wait for the other one]
  exec 9> "$DEV/lock"
  flock -w "${1:-0}" 9 || { echo "another job is still running on the device"; exit 1; }
}

begin() {  # <command> [arguments], called over SSH
  only_one
  mkdir -p "$LOG"
  find "$LOG" -name '*.log' -mtime +30 -delete
  local log; log="$LOG/$(date -u +%Y%m%d-%H%M%S)-$1.log"
  : > "$log"
  ln -sfn "$log" "$DEV/current.log"
  state "working"
  flock -u 9
  start_job job "$@"
}


# *** WhiskersPilot itself ***

parked() { [ "$(get IsOffroad)" != 0 ]; }

radar_safe() {  # <version>. With its object reports on, the radar must not meet a version that can't ignore them: it would follow and brake on them
  [ "$(get WhiskersIgnoreRadarPoints)" != 1 ] || grep -qs WhiskersIgnoreRadarPoints "$1/openpilot/common/params_keys.h" ||
    die "$(version_of "$1") can't ignore the radar's object reports, and would brake on them. Take a newer version, or first turn them off with radar_points.py restore"
}

# Lane changes for the route wait for the driver's nudge only in versions that have them on by default. Older ones do them without, once the setting is on
route_lanes_safe() {  # for the version in $INSTALL, before it starts
  [ "$(get WhiskersRouteLaneChange)" = 1 ] || return 0
  ! grep -qsE '"WhiskersRouteLaneChange", *\{PERSISTENT, BOOL, "1"\}' "$INSTALL/openpilot/common/params_keys.h" || return 0
  put WhiskersRouteLaneChange 0
  say "lane changes for the route are off now: this version does them without the driver's nudge"
}

# the car is on and WhiskersPilot may be driving it. Without its manager nothing drives, and IsOffroad only says how it was when that ended
in_use() { ! parked && pgrep -f 'manager\.py' > /dev/null; }

# The car is on, but it stands in Park with openpilot controlling nothing. Reads the installed version's messages, and any doubt counts as no:
# no messages, old ones, invalid ones. With 0 seconds to hold it watches instead, until that ends (1) or the process does (0)
still() {  # <seconds to hold> [process to watch along]
  ( environment; python - "$@" ) <<'EOF'
import os
import sys
import time

import openpilot.cereal.messaging as messaging

IDLE, WAIT, OLD = "idle in Park", 4.0, 1.0  # IDLE only marks this script. s to get the first messages, s after which one is too old
hold, watched = float(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else None
services = ["carState", "selfdriveState", "carControl"]
sm = messaging.SubMaster(services)
start, since, why = time.monotonic(), None, "no messages from WhiskersPilot"
while True:
  sm.update(100)
  now = time.monotonic()
  if watched is not None:
    try:
      os.kill(watched, 0)
    except ProcessLookupError:
      sys.exit()
  if all(sm.seen[s] and sm.valid[s] and now - sm.recv_time[s] < OLD for s in services):
    car, state, control = sm["carState"], sm["selfdriveState"], sm["carControl"]
    gear = str(car.gearShifter)
    if gear == "unknown" and since is None:  # the first messages can be from before the gear was read
      why = "the gear isn't known"
    elif gear != "park":
      why = f"the gear is {gear}"
      break
    elif not car.standstill or abs(car.vEgo) > 0.1:
      why = "the car is moving"
      break
    elif state.enabled or state.active or control.enabled or control.latActive or control.longActive:
      why = "openpilot is engaged"
      break
    else:
      since = now if since is None else since
      if hold and now - since >= hold:
        sys.exit()
      continue
  elif since is not None:
    why = "the messages from WhiskersPilot stopped"
    break
  if since is None and now - start > WAIT:
    break
print(f"==> not {IDLE}: {why}", flush=True)
sys.exit(1)
EOF
}

# before anything that stops WhiskersPilot: the car is off, or it has stood in Park for 2 s with the engine running and nothing engaged
standing() { parked || still 2 || die "the car is on, and not standing still in Park"; }

stop_openpilot() {
  say "stopping WhiskersPilot"
  sudo systemctl stop comma
  # the updater's copy belongs to the version that is about to move. It makes a new one
  sudo umount -l "$DATA/safe_staging/merged" 2>/dev/null || true
  sudo rm -rf "$DATA/safe_staging"
}

start_openpilot() { sudo systemctl start comma; }

hold_updates() {
  if [ "$(get DisableUpdates)" != 1 ]; then
    put DisableUpdates 1
    touch "$DEV/updates_held"
  fi
}

release_updates() {
  if [ -e "$DEV/updates_held" ]; then rm -f "$PARAMS/d/DisableUpdates" "$DEV/updates_held"; fi
}

write_continue() {
  # what the installer writes, plus one line. It does nothing once whiskers_dev is gone
  cat > "$CONTINUE.new" <<EOF
#!/usr/bin/env bash

[ -x $AGENT ] && timeout 60 $AGENT boot
cd $INSTALL
exec ./launch_openpilot.sh
EOF
  chmod +x "$CONTINUE.new"
  mv "$CONTINUE.new" "$CONTINUE"
}


# *** fetch and build ***

wait_for_clock() {
  # after a start without power the date is months old until the network has set it, and no secure connection works
  local tries=0
  until [ -e "$ROOT/run/systemd/timesync/synchronized" ]; do
    if [ "$tries" = 0 ]; then say "waiting for the right time"; fi
    tries=$(( tries + 1 ))
    if [ "$tries" -gt "$CLOCK_TIMEOUT" ]; then say "still no time from the network, trying anyway"; return; fi
    sleep 1
  done
}

fetch() {  # <ref> <fresh>
  local ref=$1 fresh=$2 source nolfs=(-c filter.lfs.process= -c filter.lfs.required=false -c core.hooksPath=/dev/null)
  export GIT_LFS_SKIP_SMUDGE=1 GIT_TERMINAL_PROMPT=0

  if [ -n "$(git ls-remote "$URL" "refs/heads/$ref")" ]; then
    BRANCH=$ref source="+refs/heads/$ref:refs/remotes/origin/$ref" PINNED=0
  elif [[ $ref =~ ^[0-9a-f]{40}$ ]]; then
    BRANCH=$MAIN_BRANCH source=$ref PINNED=1
  else
    die "there is no branch $ref on $URL"
  fi

  rm -rf "$NEXT"
  if [ "$fresh" = 0 ] && [ -d "$INSTALL/.git" ]; then
    say "copying the installed version"
    cp -a "$INSTALL" "$NEXT"
  else
    say "starting from an empty folder"
    git init -q -b "$BRANCH" "$NEXT"
  fi
  cd "$NEXT"
  rm -f .overlay_init .overlay_consistent .git/index.lock
  git remote get-url origin > /dev/null 2>&1 || git remote add origin "$URL"
  git remote set-url origin "$URL"
  git config --replace-all remote.origin.fetch "+refs/heads/*:refs/remotes/origin/*"

  say "fetching $ref"
  git fetch -q --depth=1 origin "$source"
  git "${nolfs[@]}" checkout -q --force --no-recurse-submodules -B "$BRANCH" FETCH_HEAD
  git config "branch.$BRANCH.remote" origin
  git config "branch.$BRANCH.merge" "refs/heads/$BRANCH"
  git "${nolfs[@]}" reset -q --hard
  git clean -qffd
  git submodule -q sync --recursive
  git submodule -q update --init --recursive --force --depth=1
  git submodule -q foreach --recursive git reset -q --hard
  if [ -n "$(git ls-files ':(attr:filter=lfs)')" ]; then
    if [ -f tools/lfs.sh ]; then ./tools/lfs.sh pull; else git lfs pull; fi
  fi
  COMMIT=$(git rev-parse HEAD)
  say "got $(version_of .)"

  local os; os=$(sed -n 's/.*AGNOS_VERSION="\([^"]*\)".*/\1/p' launch_env.sh)
  if [ "$os" != "$(< "$ROOT/VERSION")" ]; then
    die "this version needs AGNOS $os and the device has $(< "$ROOT/VERSION"). That download is only on comma's server, so it takes the operator: NO-COMMA-SERVERS.md"
  fi
  radar_safe "$NEXT"
  cd "$DEV"
}

environment() {  # as comma.sh and launch_chffrplus.sh set it up
  set +eu
  trap - ERR
  source "$ROOT/etc/profile"
  cd "$INSTALL" || exit 1
  source ./launch_env.sh
  export PYTHONPATH="$INSTALL"
  set -eu
}

build() {  # <fresh>
  say "building"
  # For these processes only, the new version is mounted in the place it will have. SCons and the driving models then find everything unchanged
  # after the swap, while the installed version keeps running.
  mkdir -p "$INSTALL"  # nothing is installed during the setup
  sudo unshare --mount --propagation private bash -c 'mount --bind "$1" "$2" && exec runuser -u comma -- "$3" build_inside "$4"' \
    _ "$NEXT" "$INSTALL" "$AGENT" "$1"
}

build_inside() {  # <fresh>
  environment
  # shellcheck disable=SC1090  # the package links that the launch script makes before it builds
  source <(grep -E '^ *ln -sfn [a-z]+_repo/' launch_chffrplus.sh)
  python -c "from openpilot.common.hardware import HARDWARE; HARDWARE.set_power_save(False)"

  local built=0
  if [ "$1" = 1 ]; then rm -rf "$DATA/scons_cache"; fi  # this build fills it again
  local -a options=()  # as build.py: all cores can take too much memory
  for jobs in default -j4 -j1; do
    if [ "$jobs" != default ]; then options=("$jobs"); fi
    if scons "${options[@]}" 2>&1 | progress; then built=1; break; fi
    say "the build failed ($jobs), trying with fewer jobs"
  done
  [ "$built" = 1 ] || { say "the build failed"; exit 1; }

  say "loading every process once"
  python - <<'EOF'
import importlib
from openpilot.system.manager.process import PythonProcess
from openpilot.system.manager.process_config import managed_processes
modules = [p.module for p in managed_processes.values() if isinstance(p, PythonProcess) and p.enabled]  # the others are for a PC
for module in modules:
  importlib.import_module(module)
print(f"{len(modules)} load")
EOF
  sync
}

progress() {
  local line last=-1 now
  while IFS= read -r line; do
    if [[ $line =~ ^progress:\ ([0-9]+) ]]; then
      now=$(( BASH_REMATCH[1] / 10 ))
      if [ "$now" != "$last" ]; then echo "    $(( now * 10 ))%"; last=$now; fi
    else
      echo "$line"
    fi
  done
}


# *** swap, trial and rollback ***

# With the car on, fetching and building end as soon as the car is no longer idle in Park: they would take processor, memory and storage from driving
end_unless_standing() {  # <process group> <what it does>
  if ! still 0 "$1"; then
    sleep 2  # turning the car off ends the messages first
    if ! parked; then
      sudo kill -TERM -- "-$1" 2>/dev/null || true
      wait "$1" || true
      die "the car didn't stay idle in Park, so the $2 was stopped. The installed version keeps running"
    fi
  fi
}

fetch_while_standing() {  # <ref> <fresh>
  if parked; then fetch "$@"; return; fi
  set -m  # a process group of its own, to end all of it
  ( fetch "$@"; printf 'BRANCH=%q PINNED=%q COMMIT=%q\n' "$BRANCH" "$PINNED" "$COMMIT" > "$DEV/fetched" ) &
  local job=$! failed=0
  set +m
  end_unless_standing "$job" download
  wait "$job" || failed=1
  [ "$failed" = 0 ] || exit 1  # it said why
  # shellcheck disable=SC1091
  source "$DEV/fetched"
}

build_while_standing() {  # <fresh>
  if parked; then build "$1"; return; fi
  set -m
  ( trap - ERR; build "$1" ) &
  local job=$!
  set +m
  end_unless_standing "$job" build
  wait "$job"
}

ACTIVATING=0

place() {  # <version>
  mv "$1" "$INSTALL"
  rm -f "$INSTALL/.overlay_init"  # without it, WhiskersPilot's start doesn't replace this version with one that the updater staged before
  route_lanes_safe
}

activate() {  # <reset> <keep settings> <erase recordings and maps> <reboot>
  standing
  save_access
  rm -rf "$DEV/previous_params.new"
  cp -aL "$PARAMS/d" "$DEV/previous_params.new"
  if [ -e "$DEV/updates_held" ]; then rm -f "$DEV/previous_params.new/DisableUpdates"; fi  # held by this script, not one of the operator's settings
  write_continue
  if online; then touch "$DEV/was_online"; else rm -f "$DEV/was_online"; fi
  sync

  standing  # again, right before it is stopped. Nothing of the way back is gone before this
  ACTIVATING=1
  stop_openpilot
  rm -rf "$PREVIOUS" "$DEV/previous_params" "$FAILED"
  mv "$DEV/previous_params.new" "$DEV/previous_params"
  echo 0 > "$TRIAL"
  echo "$COMMIT" > "$DEV/version"
  if [ -f "$INSTALL/launch_openpilot.sh" ]; then mv "$INSTALL" "$PREVIOUS"; else rm -rf "$INSTALL"; fi
  place "$NEXT"
  if [ "$1" = 1 ]; then reset_data "$2" "$3"; fi
  if [ "$PINNED" = 1 ]; then hold_updates; else release_updates; fi
  sync
  ACTIVATING=0

  state "trial"
  if [ "$4" = 1 ]; then
    say "rebooting into $(version_of "$INSTALL")"
    sudo reboot
  else
    say "starting $(version_of "$INSTALL")"
    start_openpilot
  fi
}

reset_data() {  # <keep settings> <erase recordings and maps>
  say "erasing everything but Wi-Fi, SSH access and the way back"
  # etc: Wi-Fi profiles and this device's SSH identity. data, misc, persist and ssh are the operating system's own, and it is using them
  find "$DATA" -mindepth 1 -maxdepth 1 ! -name "$(basename "$DEV")" ! -name openpilot ! -name "$(basename "$CONTINUE")" ! -name params ! -name media \
    ! -name etc ! -name data ! -name misc ! -name persist ! -name ssh ! -name tmp ! -name lost+found ! -name 'radar_settings*.json' \
    ! -name scons_cache -exec sudo rm -rf {} +
  sudo find "$DATA/tmp" -mindepth 1 -delete 2>/dev/null || true
  if [ "$2" = 1 ]; then sudo rm -rf "$DATA/media/0"; fi
  if [ "$1" = 1 ]; then return; fi

  # The new settings take the place of the old in one step, SSH access included
  local fresh; fresh=$(mktemp -d "$PARAMS/d_XXXXXX")
  chmod 755 "$fresh"
  for name in "${ACCESS[@]}" HasAcceptedTerms; do  # the terms stay accepted if they were
    if [ -s "$PARAMS/d/$name" ]; then cp "$PARAMS/d/$name" "$fresh/$name"; fi
  done
  # what the radar was told stays in the radar, so this has to stay too
  if [ "$(get WhiskersIgnoreRadarPoints)" = 1 ]; then cp "$PARAMS/d/WhiskersIgnoreRadarPoints" "$fresh/"; fi
  # Drives are numbered, and the lowest numbers are deleted first when space runs low. Starting over would make the new drives the oldest
  if [ "$2" != 1 ] && [ -s "$PARAMS/d/RouteCount" ]; then cp "$PARAMS/d/RouteCount" "$fresh/RouteCount"; fi
  ln -s "$fresh" "$PARAMS/d.new"
  if [ -d "$PARAMS/d" ] && [ ! -L "$PARAMS/d" ]; then mv "$PARAMS/d" "$PARAMS/d.old"; fi
  mv -fT "$PARAMS/d.new" "$PARAMS/d"
  find "$PARAMS" -mindepth 1 -maxdepth 1 ! -name d ! -name "$(basename "$fresh")" -exec rm -rf {} +
}

swap_back() {  # <where the current version goes>
  rm -rf "$1"
  if [ -d "$INSTALL" ]; then mv "$INSTALL" "$1"; fi
  place "$PREVIOUS"
  rm -f "$TRIAL"
  git -C "$INSTALL" rev-parse HEAD > "$DEV/version"
  hold_updates  # or the updater would bring the version we just left right back
}

restore_params() {
  local file name ignored; ignored=$(get WhiskersIgnoreRadarPoints)
  for file in "$DEV/previous_params"/*; do
    name=$(basename "$file")
    if [ "$name" = WhiskersIgnoreRadarPoints ] && [ "$ignored" = 1 ]; then continue; fi  # saved before the radar was told to report
    if [ -f "$file" ]; then put_file "$name" "$file"; fi
  done
}

boot() {  # at every start, from continue.sh, before WhiskersPilot
  if [ ! -f "$INSTALL/launch_openpilot.sh" ] && [ -d "$PREVIOUS" ]; then
    say "the swap was interrupted, going back"
    swap_back "$FAILED"
    state "rolled back: the swap was interrupted"
  fi
  [ -f "$TRIAL" ] || return 0

  local starts=$(( $(< "$TRIAL") + 1 ))
  echo "$starts" > "$TRIAL"
  sync
  if [ "$starts" -gt "$MAX_STARTS" ] && [ -d "$PREVIOUS" ]; then
    say "the new version was started $starts times without ever running steadily, going back"
    restore_params
    swap_back "$FAILED"
    state "rolled back: it kept restarting"
  else
    start_job watch watch
  fi
}

healthy() {  # waits until every process has run without a restart for a while
  ( environment; timeout 1800 python - "$(< "$DEV/version")" ) <<'EOF'
import subprocess
import sys
import time

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params

STEADY, GRACE, DEAD = 30, 90, 20
params = Params()
sm = messaging.SubMaster(["managerState"])
pids, since, problem, waiting, started = {}, None, None, time.monotonic(), False
dead, dead_since = [], 0.
while True:
  sm.update(1000)
  now = time.monotonic()
  if sm.updated["managerState"]:
    if not started:
      started, waiting = True, now
    # updated ends by itself while updates are held
    wanted = [p for p in sm["managerState"].processes if p.shouldBeRunning and not (p.name == "updated" and params.get_bool("DisableUpdates"))]
    stopped = [p.name for p in wanted if not p.running]
    current = {p.name: p.pid for p in wanted}
    if stopped != dead:
      dead, dead_since = stopped, now
    if stopped:
      problem, since = f"not running: {', '.join(stopped)}", None
      if now - dead_since > DEAD:  # manager doesn't start it again
        sys.exit(problem)
    elif not current or params.get("GitCommit") != sys.argv[1]:
      problem, since = f"commit {params.get('GitCommit')} is running", None
    elif current != pids:
      problem, since = f"restarted: {', '.join(n for n in current if current[n] != pids.get(n))}", now
    pids = current
    if since is not None and now - since > STEADY:
      print(f"{len(pids)} processes, steady for {STEADY} s: {' '.join(sorted(pids))}")
      sys.exit()
  elif not sm.alive["managerState"]:
    problem, since = problem if sm.seen["managerState"] else "WhiskersPilot doesn't start", None
    if subprocess.run(["pgrep", "-f", "bin/scons"], stdout=subprocess.DEVNULL).returncode == 0:  # it builds first
      waiting = now
  if now - waiting > GRACE + STEADY:
    sys.exit(problem)
EOF
}

busy() { in_use && ! still 2; }

watch() {
  say "start $(< "$TRIAL"): waiting until it runs steadily"
  local drove=0
  while true; do
    # away from home there is no Wi-Fi to come back
    if healthy && { [ "$drove" = 1 ] || still_online; }; then
      restore_access
      rm -f "$TRIAL"
      say "$(version_of "$INSTALL") runs"
      state "ok"
      return
    fi
    if [ ! -d "$PREVIOUS" ]; then
      rm -f "$TRIAL"
      die "it doesn't run, and there is no earlier version to go back to"
    fi
    { screen 25; openpilot_log 5 1; } || true
    busy || break  # right before it is stopped: never while the car is driving
    drove=1
    say "something is wrong, but the car is on: deciding once it is off or idle in Park"
    state "trial: something is wrong, deciding once the car is off or idle in Park"
    while busy; do sleep "${WHISKERS_CAR_POLL:-5}"; done
  done
  say "it doesn't run, going back to the version before"
  stop_openpilot
  restore_params
  swap_back "$FAILED"
  sync
  if needs_reboot_for_network; then
    restore_access
    state "rolled back: the new version didn't run. Restarting the device, so the version before gets its Wi-Fi back"
    sudo reboot
    return
  fi
  start_openpilot
  if healthy; then
    restore_access
    state "rolled back: the new version didn't run. $(version_of "$INSTALL") is back and runs"
  else
    state "rolled back: neither version runs"
  fi
}


# *** commands ***

deploy() {  # <ref> <fresh> <reset> <keep settings> <erase recordings and maps> <reboot>
  standing
  [ "$(df --output=avail -k "$DATA" | tail -n 1)" -gt $(( 5 * 1024 * 1024 )) ] || die "less than 5 GB free"
  wait_for_clock
  fetch_while_standing "$1" "$2"
  build_while_standing "$2" || die "it doesn't build or doesn't load. The installed version keeps running"
  activate "$3" "$4" "$5" "$6"
}

rollback() {  # <with the settings from before>
  standing
  [ -d "$PREVIOUS" ] || die "there is no previous version"
  radar_safe "$PREVIOUS"
  save_access
  write_continue
  standing
  ACTIVATING=1
  stop_openpilot
  if [ "$1" = 1 ]; then restore_params; fi
  rm -rf "$DEV/back"  # from an interrupted one
  mv "$PREVIOUS" "$DEV/back"
  mv "$INSTALL" "$PREVIOUS"
  place "$DEV/back"
  ACTIVATING=0
  rm -f "$TRIAL"
  git -C "$INSTALL" rev-parse HEAD > "$DEV/version"
  hold_updates
  sync
  if needs_reboot_for_network; then
    restore_access
    say "restarting the device into $(version_of "$INSTALL"), so it gets its Wi-Fi back"
    state "ok"
    sudo reboot
    return
  fi
  say "starting $(version_of "$INSTALL")"
  start_openpilot
  healthy || die "the previous version doesn't run steadily either"
  restore_access
  say "$(version_of "$INSTALL") runs"
  state "ok"
}

restart() {
  standing
  say "restarting WhiskersPilot"
  git -C "$INSTALL" rev-parse HEAD > "$DEV/version"
  sudo systemctl stop comma
  start_openpilot
  healthy || die "it doesn't run steadily"
  say "$(version_of "$INSTALL") runs"
  state "ok"
}

give_access() {  # <public key> <GitHub username> <accepted terms version or empty>, on a device that is still in setup
  [ ! -e "$CONTINUE" ] || { echo "this device already has software installed, use deploy or reset"; exit 1; }
  if [ ! -e "$PARAMS/d" ]; then mkdir -p "$PARAMS/d_tmp"; ln -s "$PARAMS/d_tmp" "$PARAMS/d"; fi
  put GithubUsername "$2"
  if [ -n "$3" ]; then put HasAcceptedTerms "$3"; fi
  put GithubSshKeys "$1"  # last: from here on only this key gets in
  sync
}

follow() {  # <bytes already seen>: the state, then what is new in the log
  cat "$DEV/state"
  [ ! -e "$DEV/current.log" ] || tail -c "+$(( $1 + 1 ))" "$DEV/current.log"
}

status() {
  echo "version:   $(version_of "$INSTALL") ($(git -C "$INSTALL" rev-parse --abbrev-ref HEAD))"
  echo "previous:  $([ -d "$PREVIOUS" ] && version_of "$PREVIOUS" || echo "none")"
  echo "last job:  $(cat "$DEV/state" 2>/dev/null || echo "none")$([ -e "$TRIAL" ] && echo ", on trial")"
  echo "updates:   $([ "$(get DisableUpdates)" = 1 ] && echo "held" || echo "automatic, from $(git -C "$INSTALL" rev-parse --abbrev-ref HEAD)")"
  echo "system:    AGNOS $(< "$ROOT/VERSION"), $(uptime -p), $(df -h --output=avail "$DATA" | tail -n 1 | tr -d ' ') free, $(hostname) at $(hostname -I | cut -d' ' -f1)"
  ( environment; python - ) <<'EOF'
import time
import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.whiskers import policy
params = Params()
# the version on the device can be older than this script
uses = " for " + policy.comma_use_names(policy.comma_uses_allowed(params)) if hasattr(policy, "comma_uses_allowed") else ""
print("settings:  driver monitoring", "ON" if policy.driver_monitoring_enabled(params) else "off", "| comma's servers",
      ("ON" + uses) if policy.comma_servers_allowed(params) else "off", "| SSH", "on" if params.get_bool("SshEnabled") else "OFF")
alerts = [k for k in (k.decode() if isinstance(k, bytes) else k for k in params.all_keys()) if k.startswith("Offroad_") and params.get(k) is not None]
print("alerts:   ", ", ".join(alerts) or "none")
sm = messaging.SubMaster(["managerState", "deviceState"])
deadline = time.monotonic() + 5
while time.monotonic() < deadline and not all(sm.seen.values()):
  sm.update(200)
if not sm.seen["managerState"]:
  print("processes: WhiskersPilot isn't running")
else:
  held = params.get_bool("DisableUpdates")
  processes = [p for p in sm["managerState"].processes if p.shouldBeRunning and not (p.name == "updated" and held)]
  print("processes:", " ".join(p.name + ("" if p.running else f"(STOPPED, exit {p.exitCode})") for p in processes))
if sm.seen["deviceState"]:
  d = sm["deviceState"]
  print(f"device:    {'driving' if d.started else 'parked'}, {max(d.cpuTempC):.0f} C, memory {d.memoryUsagePercent}%, network {d.networkType}")
EOF
}

logs() {  # <lines> <only warnings and errors>
  if [ -e "$DEV/current.log" ]; then
    echo "--- last job: $(cat "$DEV/state")"
    tail -n "$1" "$DEV/current.log"
  fi
  screen "$1"
  openpilot_log "$1" "$2"
}

screen() {  # <lines>: the terminal that WhiskersPilot runs in. The list of processes is in there twice a second
  echo "--- WhiskersPilot's output"
  tmux capture-pane -t comma -pq -S-2000 | grep -v '^$' | uniq | tail -n "$1" || true
}

openpilot_log() {  # <lines> <only warnings and errors>
  echo "--- WhiskersPilot's log"
  ( environment; python - "$1" "$2" ) <<'EOF'
import json
import sys
from datetime import datetime
from pathlib import Path
lines, only_problems = int(sys.argv[1]), sys.argv[2] == "1"
out = []
for path in sorted(Path("/data/log").glob("swaglog.*"), reverse=True):
  entries = []
  for line in path.read_text(errors="replace").splitlines():
    try:
      e = json.loads(line)
    except ValueError:
      continue
    if only_problems and e.get("levelnum", 0) < 30:
      continue
    msg = e.get("msg", e.get("msg$s", ""))
    entries.append(f"{datetime.fromtimestamp(e.get('created', 0)):%m-%d %H:%M:%S} {e.get('level', '?'):<8}{e.get('ctx', {}).get('daemon', '?')}: " +
                   (msg if isinstance(msg, str) else json.dumps(msg)) + ("\n" + e["exc_info"] if e.get("exc_info") else ""))
  out = entries + out
  if len(out) >= lines:
    break
print("\n".join(out[-lines:]))
EOF
}

on_error() {
  local line=$1
  trap - ERR
  if [ "$ACTIVATING" = 1 ]; then  # half-way through the swap: put everything back as it was
    if [ ! -f "$INSTALL/launch_openpilot.sh" ] && [ -d "$PREVIOUS" ]; then rm -rf "$INSTALL"; mv "$PREVIOUS" "$INSTALL"; fi
    rm -f "$TRIAL"
    restore_access
    start_openpilot
  fi
  state "failed: line $line of the agent, see the log. The installed version wasn't changed"
  exit 1
}

command=${1:?}; shift
case "$command" in
  deploy|rollback|restart)  # as a job, see begin
    exec >> "$DEV/current.log" 2>&1
    only_one 10
    trap 'on_error $LINENO' ERR
    "$command" "$@" ;;
  watch)
    exec >> "$DEV/current.log" 2>&1
    only_one 60
    watch ;;
  boot) boot >> "$DEV/current.log" 2>&1 ;;
  begin|build_inside|give_access|follow|status|logs) "$command" "$@" ;;
  *) echo "unknown command $command"; exit 1 ;;
esac
