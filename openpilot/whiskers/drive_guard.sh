#!/usr/bin/env bash
# Starts drive_guard.py as a service of its own (WhiskersPilot), so that it outlives a restart of WhiskersPilot and comes back when it fails.
# docs/whiskerspilot/DRIVE-GUARD.md. launch_chffrplus.sh runs it in the background: whatever happens here, WhiskersPilot starts.
# Everything it writes is under /run, so a restart of the device undoes it.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${WHISKERS_ROOT:-}"  # only the tests set it
RUN="$ROOT/run/whiskers-guard"
UNITS="$ROOT/run/systemd/system"
UNIT=whiskers-drive-guard

[ -x /usr/bin/python3 ] || exit 0
sudo mkdir -p "$RUN" "$UNITS/ssh.service.d" "$UNITS/adbd.service.d"

# a copy of the code that is running, so that a new version in place doesn't pull it away
if cmp -s "$HERE/drive_guard.py" "$RUN/drive_guard.py" && sudo systemctl is-active --quiet "$UNIT"; then exit 0; fi

# The way back, in a few lines of shell: also what systemd runs when the guard ends for any reason
sudo tee "$RUN/restore.sh" > /dev/null <<'EOF'
#!/usr/bin/env bash
ROOT="${WHISKERS_ROOT:-}"
rm -f "$ROOT/run/whiskers-guard/closed"
is_on() { [ "$(cat "$ROOT/data/params/d/$1" 2>/dev/null)" = 1 ]; }
if is_on SshEnabled; then
  systemctl reset-failed ssh.service 2>/dev/null
  timeout 10 systemctl start ssh.service
fi
if is_on AdbEnabled; then timeout 10 systemctl start adbd.service; fi
exit 0
EOF

# neither starts while the guard's mark is there, also when the operating system's watchers of the settings ask for it
for name in ssh adbd; do
  printf '[Unit]\nConditionPathExists=!/run/whiskers-guard/closed\n' | sudo tee "$UNITS/$name.service.d/whiskers-guard.conf" > /dev/null
done

sudo systemctl daemon-reload
sudo systemctl stop "$UNIT" 2>/dev/null || true
sudo systemctl reset-failed "$UNIT" 2>/dev/null || true
sudo cp "$HERE/drive_guard.py" "$RUN/drive_guard.py"
exec sudo systemd-run --quiet --collect --unit="$UNIT" \
  --property=Type=notify --property=Restart=always --property=RestartSec=2 --property=WatchdogSec=30 --property=StartLimitIntervalSec=0 \
  --property="ExecStopPost=/bin/bash $RUN/restore.sh" --property=Nice=5 --property="CPUAffinity=0 1 2 3" \
  /usr/bin/python3 -I -u "$RUN/drive_guard.py"
