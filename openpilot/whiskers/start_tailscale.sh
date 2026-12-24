#!/usr/bin/env bash
# Starts the operator's own Tailscale again after a restart, if there is one in /data/tailscale (WhiskersPilot). AGNOS has none, and its system
# partition is read-only, so there is no service for it. Your Own Cloud and Phone Page Away from Home need it. On every other device this does nothing.
# launch_chffrplus.sh runs it in the background: whatever happens here, WhiskersPilot starts.
DIR="${WHISKERS_TAILSCALE:-/data/tailscale}"

[ -x "$DIR/tailscaled" ] && [ -s "$DIR/tailscaled.state" ] || exit 0  # the state: it was signed in on this device
pgrep -x tailscaled > /dev/null && exit 0

# a unit of its own, so that it outlives a restart of WhiskersPilot and comes back when it fails
exec sudo systemd-run --quiet --collect --unit=whiskers-tailscaled --property=Restart=on-failure --property=RestartSec=10 \
  --property=RuntimeDirectory=tailscale --property="ExecStopPost=$DIR/tailscaled --cleanup" \
  "$DIR/tailscaled" "--state=$DIR/tailscaled.state" --socket=/run/tailscale/tailscaled.sock --port=41641
