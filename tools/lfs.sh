#!/usr/bin/env bash
set -e

# Runs this checkout's LFS client. Setup, updates, and branch switches run the
# copy in the checkout they switch to.
cd "$(dirname "$0")/.."

# WhiskersPilot: the 760 MB big model only runs on comma's external GPU (chestnut). Skip it on the device unless
# /data/whiskers_big_model exists; the pointer stays in place and modeld treats the big model as not installed.
if [[ "$*" == "pull" && ! -e /data/whiskers_big_model && ( -f /AGNOS || -n "$WHISKERS_INSTALL_REHEARSAL" ) ]]; then
  exec ./lfs.py pull --exclude "openpilot/selfdrive/modeld/models/big_*"
fi
exec ./lfs.py "$@"
