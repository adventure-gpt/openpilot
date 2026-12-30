#!/usr/bin/env python3
"""Installs and looks after WhiskersCloud on a server of your own, over SSH. docs/whiskerspilot/CLOUD.md

  python openpilot/tools/whiskers/cloud/cloud_deploy.py deploy     install, or update to what is checked out here
  python openpilot/tools/whiskers/cloud/cloud_deploy.py status
  python openpilot/tools/whiskers/cloud/cloud_deploy.py link       the address for a phone or computer, with the viewer's token in it
  python openpilot/tools/whiskers/cloud/cloud_deploy.py pair       give the 3X the address and the device's token
  python openpilot/tools/whiskers/cloud/cloud_deploy.py settings   the backups of the 3X's settings; `settings restore` puts one back
  python openpilot/tools/whiskers/cloud/cloud_deploy.py account    name and password for signing in from the internet; asks for them
  python openpilot/tools/whiskers/cloud/cloud_deploy.py public     whether it is on the internet; `public on` and `public off` change it
  python openpilot/tools/whiskers/cloud/cloud_deploy.py archive    whether it shows the archive on this PC; `archive on` and `archive off` change it
  python openpilot/tools/whiskers/cloud/cloud_deploy.py rollback   the version before this one
  python openpilot/tools/whiskers/cloud/cloud_deploy.py restore-state   after the server was lost: the account, the drive list with its names and
                                                                   notes, the formats and the links, from the newest backup on this PC
  python openpilot/tools/whiskers/cloud/cloud_deploy.py remove     take it off the server again; --data also deletes what it stored

Where the server is comes from ~/.config/whiskerspilot/cloud.json, which is not part of this repository:

  {"ssh": "user@host", "key": "~/.ssh/key", "address": "the server's Tailscale address", "port": 8321, "quota_gb": 25, "floor_gb": 10,
   "public_host": "server.tailnet-name.ts.net"}

public_host is only for reaching it from the internet, through Tailscale Funnel. Needs Python and ssh. It touches its own service, user and
folders, and nothing else on the server.
"""
from __future__ import annotations

import argparse
import getpass
import io
import json
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

CONFIG = Path.home() / ".config" / "whiskerspilot" / "cloud.json"
ARCHIVE = CONFIG.with_name("archive-service.json")  # pipeline/archive_service.py makes it
BACKUPS, SAVER = CONFIG.with_name("cloud-backups"), CONFIG.with_name("cloud-archive.json")  # keep_sync.py's: the server's backups, and its token
HERE = Path(__file__).parent
TEXT = (".py", ".html", ".js", ".css", ".webmanifest", ".txt")
FILES = ("server.py", "store.py", "account.py", "passkey.py", "media.py", "story.py", "desktop.py", "encode.py", "cut.py",
         "formats.py", "shares.py",
         *sorted(p.relative_to(HERE).as_posix() for p in (HERE / "web").rglob("*") if p.is_file() and p.suffix in (*TEXT, ".png", ".webp", ".woff2")))
NAME = "whiskers-cloud"
USER = "whiskerscloud"
CODE, DATA = f"/opt/{NAME}", f"/var/lib/{NAME}"
UNIT = f"/etc/systemd/system/{NAME}.service"
ENCODER = f"{NAME}-encode"  # makes the compressed copies. A service of its own, so that it can't take the pages' time
ENCODER_UNIT = f"/etc/systemd/system/{ENCODER}.service"
NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def unit(config: dict) -> str:
  public = f" \\\n  --public-host {config['public_host']} --public-port {config['public_port']}" if config.get("public_host") else ""
  return f"""[Unit]
Description=WhiskersCloud: private storage for drives
After=network-online.target tailscaled.service
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
User={USER}
Group={USER}
StateDirectory={NAME}
StateDirectoryMode=0700
ExecStart=/usr/bin/python3 -B -E -s {CODE}/server.py --address {config['address']} --port {config['port']} \\
  --quota-gb {config['quota_gb']} --floor-gb {config['floor_gb']}{public}
Restart=always
RestartSec=15
# whatever else this machine does goes first
Nice=15
IOSchedulingClass=idle
CPUQuota=100%
# two hours of drive with all cameras take over 300 MB, and the end of it is the end of every video that somebody watches. Each request is a thread:
# without a limit each of them keeps an area of memory of its own
MemoryMax=1536M
Environment=MALLOC_ARENA_MAX=2
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
RestrictNamespaces=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallFilter=@system-service
# a second wall around the choice of address: only Tailscale's addresses and this machine can connect at all
IPAddressDeny=any
IPAddressAllow=100.64.0.0/10 fd7a:115c:a1e0::/48 localhost

[Install]
WantedBy=multi-user.target
"""


def encoder_unit(config: dict) -> str:
  return f"""[Unit]
Description=WhiskersCloud: smaller copies of full-size videos
After={NAME}.service

[Service]
User={USER}
Group={USER}
ExecStart=/usr/bin/python3 -B -E -s {CODE}/encode.py --data {DATA} --floor-gb {config['floor_gb']}
Restart=always
RestartSec=60
# only what nobody else wants of this machine, and never more than half of it
Nice=19
CPUWeight=1
IOSchedulingClass=idle
CPUQuota=200%
MemoryMax=1600M
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ReadWritePaths={DATA}
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
PrivateNetwork=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictNamespaces=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallFilter=@system-service

[Install]
WantedBy=multi-user.target
"""


# runs as root on the server, from the folder the files were unpacked into
INSTALL = f"""set -eu
id {USER} >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin {USER}
chmod -R u=rwX,go=rX "$1/code"
chown -R root:root "$1/code"
if [ -d {CODE} ] && [ ! -f {CODE}/{NAME}.service ]; then cp {UNIT} {CODE}/{NAME}.service; fi  # for going back: a version and its unit belong together
if [ -d {CODE} ] && [ -f {ENCODER_UNIT} ] && [ ! -f {CODE}/{ENCODER}.service ]; then cp {ENCODER_UNIT} {CODE}/{ENCODER}.service; fi
cp "$1/{NAME}.service" "$1/code/{NAME}.service"
cp "$1/{ENCODER}.service" "$1/code/{ENCODER}.service"
systemctl stop {ENCODER} 2>/dev/null || true
if [ -d {CODE} ]; then rm -rf {CODE}.previous && mv {CODE} {CODE}.previous; fi
mv "$1/code" {CODE}
install -m 644 "$1/{NAME}.service" {UNIT}
install -m 644 "$1/{ENCODER}.service" {ENCODER_UNIT}
systemctl daemon-reload
systemctl enable --quiet {NAME} {ENCODER}
systemctl restart {NAME} {ENCODER}
"""

# is it up, with its tokens, and did anything else on the machine notice?
CHECK = """set -u
for i in $(seq 20); do
  token=$(python3 -c 'import json; print(json.load(open("{data}/tokens.json"))["viewer"])' 2>/dev/null) &&
    printf 'header = "Authorization: Bearer %s"\\n' "$token" | curl -fsS -m 5 -K - -o /dev/null http://{address}:{port}/api/drives 2>/dev/null &&
    {{ echo "answers: yes"; exit 0; }}
  sleep 1
done
echo "answers: no"
journalctl -u {name} -n 30 --no-pager
exit 1
"""


class Server:
  def __init__(self, config: dict):
    self.config = config

  def run(self, command: str, stdin: bytes = b"") -> str:
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR"]
    if self.config.get("key"):
      ssh += ["-i", str(Path(self.config["key"]).expanduser())]
    done = subprocess.run([*ssh, self.config["ssh"], command], input=stdin, capture_output=True, creationflags=NO_WINDOW)
    out = done.stdout.decode(errors="replace")
    if done.returncode != 0:
      raise SystemExit(f"{out}{done.stderr.decode(errors='replace')}\nthe server said {done.returncode}".strip())
    return out

  def neighbors(self) -> str:
    """What else runs there: only asked whether it is active, never for details."""
    return self.run("echo \"stream: $(systemctl is-active whiskers-stream)\"; echo \"load: $(cut -d' ' -f1-3 /proc/loadavg)\"").strip()

  def tokens(self) -> dict:
    return json.loads(self.run(f"sudo -n cat {DATA}/tokens.json"))

  def check(self) -> str:
    script = CHECK.format(data=DATA, name=NAME, address=self.config["address"], port=self.config["port"])
    return self.run("sudo -n bash -s", script.encode()).strip()


def load_config() -> dict:
  try:
    config = json.loads(CONFIG.read_text())
  except (OSError, ValueError) as e:
    raise SystemExit(f"{CONFIG} is needed, see this file's description ({e})") from e
  missing = [key for key in ("ssh", "address") if not config.get(key)]
  if missing:
    raise SystemExit(f"{CONFIG} lacks {', '.join(missing)}")
  return {"port": 8321, "public_port": 8322, "quota_gb": 25, "floor_gb": 10, **config}


def version() -> str:
  try:
    out = subprocess.check_output(["git", "-C", str(HERE), "log", "-1", "--format=%h %s"], creationflags=NO_WINDOW, timeout=20)
    changed = subprocess.check_output(["git", "-C", str(HERE), "status", "--porcelain", "."], creationflags=NO_WINDOW, timeout=60)
    return out.decode().strip() + (" (with local changes)" if changed.strip() else "")
  except (OSError, subprocess.SubprocessError):
    return "unknown"


def bundle(config: dict) -> bytes:
  data = io.BytesIO()
  with tarfile.open(fileobj=data, mode="w:gz") as tar:
    def add(name: str, content: bytes):
      info = tarfile.TarInfo(name)
      info.size, info.mode = len(content), 0o644
      tar.addfile(info, io.BytesIO(content))
    for name in FILES:
      content = (HERE / name).read_bytes()
      add(f"code/{name}", content.replace(b"\r\n", b"\n") if name.endswith(TEXT) else content)
    add("code/VERSION", (version() + "\n").encode())
    add(f"{NAME}.service", unit(config).encode())
    add(f"{ENCODER}.service", encoder_unit(config).encode())
    add("install.sh", INSTALL.encode())
  return data.getvalue()


def goes_back(running: str) -> bool:
  """Is the version that runs there one that this checkout doesn't have? On 2026-12-25 an old checkout replaced the new viewer, unnoticed for days."""
  commit = running.split(" ", maxsplit=1)[0]
  if not commit or commit == "unknown":
    return False
  done = subprocess.run(["git", "-C", str(HERE), "merge-base", "--is-ancestor", commit, "HEAD"], capture_output=True, creationflags=NO_WINDOW)
  return done.returncode != 0


def deploy(server: Server, anyway: bool = False) -> None:
  running = server.run(f"cat {CODE}/VERSION 2>/dev/null || true").strip()
  if goes_back(running) and not anyway:
    raise SystemExit(f"This would take something away: the server runs {running!r}, which this checkout doesn't have. Update it first, or add --anyway.")
  print("before:", server.neighbors(), sep="\n")
  server.run('d=$(mktemp -d) && tar xzf - -C "$d" && sudo -n bash "$d/install.sh" "$d"; status=$?; rm -rf "$d"; exit $status', bundle(server.config))
  try:
    print(server.check())
  except SystemExit:
    if server.run(f"test -d {CODE}.previous && echo yes || true").strip() == "yes":
      print("it doesn't answer, putting the version before back")
      rollback(server)
    raise
  print("after:", server.neighbors(), sep="\n")


def rollback(server: Server) -> None:
  server.run("sudo -n bash -s", f"""set -eu
test -d {CODE}.previous || {{ echo "there is no version before this one"; exit 1; }}
mv {CODE} {CODE}.undone && mv {CODE}.previous {CODE} && mv {CODE}.undone {CODE}.previous
if [ -f {CODE}/{NAME}.service ]; then install -m 644 {CODE}/{NAME}.service {UNIT}; fi
systemctl disable --now --quiet {ENCODER} 2>/dev/null || true
if [ -f {CODE}/{ENCODER}.service ]; then
  install -m 644 {CODE}/{ENCODER}.service {ENCODER_UNIT}; systemctl daemon-reload; systemctl enable --now --quiet {ENCODER}
else  # that version had none
  rm -f {ENCODER_UNIT}; systemctl daemon-reload
fi
systemctl restart {NAME}
""".encode())
  print(server.check())
  print("running:", server.run(f"cat {CODE}/VERSION").strip())


def status(server: Server) -> None:
  print(server.run(f"""echo "service: $(systemctl is-active {NAME})"
echo "copies: $(systemctl is-active {ENCODER})"
echo "version: $(cat {CODE}/VERSION 2>/dev/null || echo not installed)"
echo "stored: $(sudo -n du -sh {DATA} 2>/dev/null | cut -f1)"
df -h --output=avail / | tail -1 | sed 's/^ */free: /'""").strip())
  print(server.neighbors())
  try:
    print(server.check())
  except SystemExit as e:
    print(e)


def remove(server: Server, data: bool) -> None:
  server.run("sudo -n bash -s", f"""set -u
tailscale funnel --https=443 off >/dev/null 2>&1 || true
systemctl disable --now --quiet {NAME} {ENCODER} 2>/dev/null || true
rm -rf {UNIT} {ENCODER_UNIT} {CODE} {CODE}.previous
systemctl daemon-reload
{f'rm -rf {DATA}; userdel {USER} 2>/dev/null || true' if data else 'true'}
""".encode())
  print("removed" + ("" if data else f"; what it stored is still in {DATA}"))


# the services hold some of it in memory, and would write that over what was put back
RESTORE = f"""set -u
d=$(mktemp -d) && chmod 700 "$d" && cat > "$d/backup"
sudo -n systemctl stop {ENCODER} {NAME}
cd / && sudo -n -u {USER} sh -c 'umask 077; exec python3 -B -E -s {CODE}/store.py restore-state --data {DATA} OPTIONS' < "$d/backup"
status=$?
rm -rf "$d"
sudo -n systemctl start {NAME} {ENCODER}
exit $status
"""


def restore_state(server: Server, chosen: Path | None, over: bool) -> None:
  """What was there already stays, unless over."""
  found = [chosen] if chosen else sorted(BACKUPS.glob("state-*.tar.gz"))[-1:]
  if not found or not found[0].is_file():
    raise SystemExit(f"there is no backup in {BACKUPS}, where keep_sync.py saves them")
  print("from:", found[0])
  said = server.run(RESTORE.replace("OPTIONS", "--over" if over else ""), found[0].read_bytes()).strip().splitlines()
  try:
    told = json.loads(said[-1])
  except (IndexError, ValueError) as e:
    raise SystemExit("the server's version can't do that yet: deploy first") from e
  print(*said[:-1], server.check(), sep="\n")
  print(f"put back: {told['drives']} drives, {told['links']} links" + (", the account with its password and passkeys" if told["account"] else ""))
  if told["kept"]:
    print("already there, and left as it was:", ", ".join(told["kept"]) + ". Add --over to replace it")
  SAVER.unlink(missing_ok=True)
  print("A new server has new tokens. If this is one, also run: pair (the 3X), archive on (this PC's archive), public on, and keep_sync.py install.")


# *** from the internet ***

def account(server: Server, action: str) -> None:
  """The password goes over the input: a command line can be read by everyone on the machine."""
  command, given = {"list": "set"}.get(action, action), {}
  if command == "set":
    if sys.stdin.isatty():
      given = {"name": input("Email: ").strip(), "password": getpass.getpass("New password: ")}
      if getpass.getpass("Again: ") != given["password"]:
        raise SystemExit("these aren't the same")
    else:
      given = json.load(sys.stdin)
  print(server.run(f"cd / && sudo -n -u {USER} python3 -B -E -s {CODE}/account.py {command} --data {DATA}", json.dumps(given).encode()).strip())


def public(server: Server, action: str) -> None:
  if action == "on":
    if not server.config.get("public_host"):
      raise SystemExit(f"{CONFIG} lacks public_host")
    if not json.loads(server.run(f"cd / && sudo -n -u {USER} python3 -B -E -s {CODE}/account.py show --data {DATA}"))["password"]:
      raise SystemExit("set the name and password first: account")
    server.run(f"sudo -n timeout 60 tailscale funnel --bg --https=443 http://127.0.0.1:{server.config['public_port']}")
  elif action == "off":
    server.run("sudo -n tailscale funnel --https=443 off")
  print(server.run("tailscale funnel status").strip())


# asks the PC as the server does, from where it does. Says nothing but how that went
ARCHIVE_CHECK = f"""import sys
sys.path.insert(0, "{CODE}")
from pathlib import Path
from desktop import Desktop
found = Desktop(Path("{DATA}")).drives()
if not found["set"]:
  print("no archive is set up")
elif found["available"]:
  print(len(found["drives"]), "drives in the archive on the PC,", round(found.get("free", 0) / 1e9), "GB free there")
else:
  print("the archive is set up, but:", found["says"])
"""


def archive(server: Server, action: str) -> None:
  """Where this PC's archive is, and its token. Over the input, and into a file that only the service can read."""
  place = f"{DATA}/desktop.json"
  if action == "on":
    try:
      known = json.loads(ARCHIVE.read_text(encoding="utf-8"))
      given = {key: known[key] for key in ("address", "port", "token")}
    except (OSError, ValueError, KeyError) as e:
      raise SystemExit("start the archive's service first: python -m openpilot.tools.whiskers.pipeline archive start-with-windows") from e
    server.run(f"cd / && sudo -n -u {USER} sh -c 'umask 077; cat > {place}.new && mv {place}.new {place}'", json.dumps(given).encode())
  elif action == "off":
    server.run(f"sudo -n rm -f {place}")
  print(server.run(f"cd / && sudo -n -u {USER} python3 -B -E -s -", ARCHIVE_CHECK.encode()).strip())


# *** the 3X ***

def connect_3x(args):
  sys.path.insert(0, str(HERE.parent))
  from device import connect  # ty: ignore[import-not-found]
  return connect(args)


DEVICE_PYTHON = "cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python"  # the one that a command over SSH finds has no numpy


def pair(server: Server, device, enable: bool) -> None:
  url = f"http://{server.config['address']}:{server.config['port']}"
  # over the input, so that the token isn't in any list of processes
  code = "import json,sys; from openpilot.common.params import Params; p=Params(); [p.put(k, x, block=True) for k, x in json.load(sys.stdin).items()]"
  values = {"WhiskersCloudUrl": url, "WhiskersCloudToken": server.tokens()["device"], **({"WhiskersCloud": True} if enable else {})}
  device.run("bash", "-c", f"{DEVICE_PYTHON} -c '{code}'", stdin=json.dumps(values).encode())
  print("the 3X has the address and its token" + (", and WhiskersCloud is on" if enable else ". Turn on Your Own Cloud in Settings, Whiskers, Drives"))


def api(server: Server, path: str, token: str) -> dict:
  request = urllib.request.Request(f"http://{server.config['address']}:{server.config['port']}{path}", headers={"Authorization": f"Bearer {token}"})
  try:
    with urllib.request.urlopen(request, timeout=20) as response:
      return json.load(response)
  except (OSError, urllib.error.URLError, ValueError) as e:
    raise SystemExit(f"can't read from WhiskersCloud (is Tailscale on here?): {e}") from e


def when(version: str) -> str:
  return datetime.fromtimestamp(int(version) / 1000).strftime("%Y-%m-%d %H:%M:%S")


def restore(server: Server, args) -> None:
  token = server.tokens()["viewer"]
  versions = api(server, "/api/settings", token)["versions"]
  if not versions or not 0 <= args.back < len(versions):
    raise SystemExit("there is no such backup")
  backup = api(server, f"/api/settings/{versions[args.back]}", token)
  print(f"backup of {when(versions[args.back])}: {len(backup['settings'])} settings")
  calibration = args.calibration
  if calibration is None and "CalibrationParams" in backup["settings"]:
    print("It has a camera calibration. Restoring one is only right if the 3X still hangs where it did then: otherwise let it calibrate again.")
    calibration = input("Restore the calibration too? [y/N] ").strip().lower() in ("y", "yes")
  device = connect_3x(args)
  flag = " --calibration" if calibration else ""
  result = json.loads(device.run("bash", "-c", f"{DEVICE_PYTHON} -m openpilot.whiskers.cloud_settings restore{flag}",
                                 stdin=json.dumps(backup).encode()).strip().splitlines()[-1])
  print("changed:", ", ".join(result["changed"]) or "nothing, it was all as in the backup")
  if result["failed"]:
    print("couldn't restore:", ", ".join(result["failed"]))


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("command", choices=("deploy", "status", "link", "pair", "settings", "account", "public", "archive", "rollback", "restore-state",
                                          "remove"))
  parser.add_argument("action", nargs="?", default="list", help="settings: restore. account: show, sign-out, remove-passkeys. public, archive: on, off")
  parser.add_argument("--data", action="store_true", help="remove: also delete the stored drives, settings and tokens")
  parser.add_argument("--anyway", action="store_true", help="deploy: also over a version that this checkout doesn't have")
  parser.add_argument("--from", dest="backup", type=Path, help="restore-state: another backup than the newest")
  parser.add_argument("--over", action="store_true", help="restore-state: also replace what the server has now")
  parser.add_argument("--enable", action="store_true", help="pair: also turn WhiskersCloud on")
  parser.add_argument("--back", type=int, default=0, help="settings restore: how many backups before the newest")
  calibration = parser.add_mutually_exclusive_group()
  calibration.add_argument("--calibration", action="store_true", default=None, help="settings restore: the camera calibration too, without asking")
  calibration.add_argument("--no-calibration", dest="calibration", action="store_false")
  parser.add_argument("--host", help="the 3X's address, as for device.py")
  parser.add_argument("--key", help="the 3X's SSH key, as for device.py")
  parser.add_argument("--port", type=int, default=22, help="the 3X's SSH port")
  args = parser.parse_args()
  actions = {"settings": ("list", "restore"), "account": ("list", "show", "sign-out", "remove-passkeys"), "public": ("list", "on", "off"),
             "archive": ("list", "on", "off")}
  if args.action not in actions.get(args.command, ("list",)):
    parser.error(f"{args.command} has no {args.action}")
  server = Server(load_config())

  if args.command == "deploy":
    deploy(server, args.anyway)
  elif args.command == "status":
    status(server)
  elif args.command == "rollback":
    rollback(server)
  elif args.command == "restore-state":
    restore_state(server, args.backup, args.over)
  elif args.command == "account":
    account(server, args.action)
  elif args.command == "public":
    public(server, args.action)
  elif args.command == "archive":
    archive(server, args.action)
  elif args.command == "remove":
    remove(server, args.data)
  elif args.command == "link":
    print(f"http://{server.config['address']}:{server.config['port']}/?token={server.tokens()['viewer']}")
    print("Open it once on each phone or computer that is on your Tailscale network. It lets whoever has it see and delete the drives.")
  elif args.command == "pair":
    pair(server, connect_3x(args), args.enable)
  elif args.action == "restore":
    restore(server, args)
  else:
    token = server.tokens()["viewer"]
    for i, saved in enumerate(api(server, "/api/settings", token)["versions"]):
      print(f"--back {i}: {when(saved)}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
