#!/usr/bin/env python3
"""Work on the 3X from the PC, without touching its screen. For development; a normal install neither needs nor contains any of what it sets up.

  python openpilot/tools/whiskers/device.py --host 10.0.0.5 status    the address is remembered
  python openpilot/tools/whiskers/device.py deploy --ref <commit>     put that version from GitHub on it, and hold automatic updates
  python openpilot/tools/whiskers/device.py deploy --ref my-branch    or another branch or commit that is on GitHub
  python openpilot/tools/whiskers/device.py rollback                  back to the version before
  python openpilot/tools/whiskers/device.py logs --problems
  python openpilot/tools/whiskers/device.py settings save     a copy of its settings, favorites and calibration to this computer
  python openpilot/tools/whiskers/device.py settings restore  put the newest copy back, after a reset
  python openpilot/tools/whiskers/device.py reset                     clean reinstall with fresh settings, keeping Wi-Fi and SSH
  python openpilot/tools/whiskers/device.py provision                 install on a device that is still in setup, once it is on Wi-Fi

The car has to be off, or stand in Park; the engine may run. A new version is built while the installed one keeps running, and goes back by itself if it doesn't run. docs/whiskerspilot/UNATTENDED.md has
the details. Works from Windows and Linux and needs only Python and ssh.
"""
import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
  from openpilot.tools.whiskers import settings_store
except ImportError:  # run as a file, or installed without the rest
  sys.path.append(str(Path(__file__).parent))  # python -I leaves it out
  import settings_store  # ty: ignore[import-not-found]

AGENT = Path(__file__).with_name("device_agent.sh")
REPO = AGENT.parents[3]
REMOTE = "/data/whiskers_dev"

CONFIG = Path.home() / ".config" / "whiskerspilot"
ADDRESS = CONFIG / "3x"  # its address, and its name on the network for when the address has changed
HOMES = [Path.home(), *(sorted(Path("/mnt/c/Users").glob("*")) if os.name == "posix" else [])]  # in WSL, Windows' too
KEYS = [home / ".ssh" / "whiskerspilot_3x" for home in HOMES]
SETUP_KEY = REPO / "openpilot/common/hardware/comma/id_rsa"  # no secret: comma publishes it, and it works only during the setup
ALIAS = "whiskerspilot-3x"

AFTER_ROLLBACK = CONFIG / "after_rollback"  # one command line, see after_rollback()
DONE = ("ok", "failed", "rolled back")
JOB_TIMEOUT = 60 * 60
CONNECTION_TIMEOUT = 6 * 60  # a reboot takes about one minute
NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # or Windows opens a console for each ssh of a program without one


class Unreachable(Exception):
  pass


def find_key(given: str | None) -> Path:
  key = Path(given).expanduser() if given else next((k for k in KEYS if os.path.isfile(k)), None)
  if key is None or not key.is_file():
    raise SystemExit(f"there is no SSH key at {key or KEYS[0]}, give it with --key")
  return key


class Device:
  def __init__(self, host: str, key: Path, port: int = 22, user: str = "comma"):
    self.host, self.port, self.user = host, port, user
    self.private = None
    if os.name == "posix" and key.stat().st_mode & 0o077:
      # Windows files look readable by everyone from WSL, and ssh refuses such a key
      self.private = tempfile.TemporaryDirectory()
      private_key = Path(self.private.name) / "key"
      private_key.touch(mode=0o600)
      private_key.write_bytes(key.read_bytes())
      key = private_key
    self.key = key

  def command(self, remote: str) -> list[str]:
    # ssh fills in the ~ itself: a path with spaces would need quotes, and ssh on Windows refuses those
    options = {"BatchMode": "yes", "IdentitiesOnly": "yes", "ConnectTimeout": "8", "ServerAliveInterval": "5", "ServerAliveCountMax": "3",
               "StrictHostKeyChecking": "accept-new", "HostKeyAlias": ALIAS, "UserKnownHostsFile": "~/.config/whiskerspilot/known_hosts",
               "LogLevel": "ERROR"}
    return ["ssh", "-i", str(self.key), "-p", str(self.port), *(f"-o{k}={v}" for k, v in options.items()), f"{self.user}@{self.host}", remote]

  def run(self, *remote: str, stdin: bytes = b"") -> str:
    p = subprocess.run(self.command(shlex.join(remote)), input=stdin, capture_output=True, creationflags=NO_WINDOW)
    out, err = p.stdout.decode(errors="replace"), p.stderr.decode(errors="replace").strip()
    if p.returncode == 255:  # ssh's own errors
      raise Unreachable(err or f"no connection to {self.host}")
    if p.returncode != 0:
      raise SystemExit((out.strip() + "\n" + err).strip() or f"{remote[0]} failed with {p.returncode}")
    return out

  def agent(self, *args: str) -> str:
    return self.run(f"{REMOTE}/agent", *args)

  def install_agent(self) -> None:
    code = AGENT.read_bytes().replace(b"\r\n", b"\n")
    self.run("bash", "-c", f"mkdir -p {REMOTE} && chmod 700 {REMOTE} && cat > {REMOTE}/agent.new && chmod 755 {REMOTE}/agent.new && " +
             f"mv {REMOTE}/agent.new {REMOTE}/agent", stdin=code)


def find_again(name: str) -> str | None:
  """The address the router gives the device now. Windows can look up names on the local network, WSL only through Windows."""
  ping = shutil.which("ping.exe")
  if not name or ping is None:
    return None
  command = [ping, "-4", "-n", "1", "-w", "2000", f"{name}.local"]
  out = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout
  found = re.search(rb"\[(\d+\.\d+\.\d+\.\d+)\]", out)
  return found[1].decode() if found else None


def connect(args) -> Device:
  CONFIG.mkdir(parents=True, exist_ok=True)
  saved = ADDRESS.read_text().split() if ADDRESS.is_file() else []
  host = args.host or os.getenv("WHISKERS_3X") or (saved[0] if saved else None)
  if host is None:
    raise SystemExit("which address does the 3X have? It is in Settings, Network, Advanced. Give it once with --host")
  key = find_key(args.key)
  device = Device(host, key, args.port)
  try:
    name = device.run("hostname").strip()
  except Unreachable as e:
    new = find_again(saved[1]) if len(saved) > 1 and not args.host else None
    if new is None or new == host:
      raise SystemExit(f"can't reach the 3X at {host}: {e}") from e
    print(f"the 3X has moved from {host} to {new}")
    device = Device(new, key, args.port)
    name = device.run("hostname").strip()
  if args.port == 22:
    ADDRESS.write_text(f"{device.host} {name}\n")
  return device


def follow(device: Device, verbose: bool) -> bool:
  """Show a job until it ends. It runs on the device, so a lost connection or a reboot doesn't matter to it."""
  seen, partial, start, last = 0, b"", time.monotonic(), time.monotonic()
  log: list[str] = []
  while True:
    now = time.monotonic()
    p = subprocess.run(device.command(f"{REMOTE}/agent follow {seen}"), stdin=subprocess.DEVNULL, capture_output=True)
    if p.returncode == 0:
      last = now
      state, _, new = p.stdout.partition(b"\n")
      seen += len(new)
      *lines, partial = (partial + new).split(b"\n")
      for line in (raw.decode(errors="replace") for raw in lines):
        log.append(line)
        if verbose or line.startswith("==>") or re.fullmatch(r" +\d+%", line):
          print(f"{now - start:5.0f} s  {line.removeprefix('==> ')}", flush=True)
      result = state.decode(errors="replace").strip()
      if result.startswith(DONE):
        if not result.startswith("ok"):
          if not verbose:
            print("\n".join(["", *log[-60:], ""]))
        print(f"{now - start:5.0f} s  {result}")
        return result.startswith("ok")
    elif p.returncode != 255:
      raise SystemExit(p.stderr.decode(errors="replace"))
    elif now - last > CONNECTION_TIMEOUT:
      raise SystemExit(f"no connection to the 3X for {CONNECTION_TIMEOUT // 60} minutes. What it was doing goes on without us; try `status` later")
    if now - start > JOB_TIMEOUT:
      raise SystemExit("still not done after an hour, giving up on waiting. See `logs`")
    time.sleep(2)


def job(device: Device, args, *command: str) -> bool:
  device.install_agent()
  device.agent("begin", *command)
  return follow(device, args.verbose)


def after_rollback() -> bool:
  """Settings of a newer version can mean something else in an older one. AFTER_ROLLBACK holds one command line that sets them again."""
  try:
    command = AFTER_ROLLBACK.read_text(encoding="utf-8").strip()
  except FileNotFoundError:
    print(f"The settings are still the newer version's. Check them before driving, or put a command that sets them into {AFTER_ROLLBACK}")
    return True
  print(f"setting the settings: {command}", flush=True)
  if subprocess.run(command, shell=True, stdin=subprocess.DEVNULL).returncode == 0:
    return True
  print("THE SETTINGS WEREN'T ALL SET. Check them before driving")
  return False


def git(*args: str) -> str | None:
  p = subprocess.run(["git", "-C", str(REPO), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
  return p.stdout.strip() if p.returncode == 0 else None


def resolve(ref: str) -> str:
  """A branch goes to the device by name, it then stays on it. A commit has to be given in full to GitHub."""
  if git("rev-parse", "-q", "--verify", f"refs/remotes/origin/{ref}") or not re.fullmatch(r"[0-9a-f]{7,40}", ref):
    ahead = git("rev-list", "--count", f"refs/remotes/origin/{ref}..refs/heads/{ref}")
    if ahead not in (None, "0"):
      print(f"note: {ahead} commits on your {ref} aren't on GitHub. The 3X gets what is on GitHub.")
    return ref
  return git("rev-parse", "-q", "--verify", f"{ref}^{{commit}}") or ref


def flags(*values: bool) -> list[str]:
  return [str(int(v)) for v in values]


def main() -> int:
  common = argparse.ArgumentParser(add_help=False)
  common.add_argument("--host", default=argparse.SUPPRESS, help="address of the 3X, remembered for the next time")
  common.add_argument("--port", type=int, default=argparse.SUPPRESS)
  common.add_argument("--key", default=argparse.SUPPRESS, help="private SSH key, normally ~/.ssh/whiskerspilot_3x")
  common.add_argument("--verbose", action="store_true", default=argparse.SUPPRESS, help="show everything the device prints")
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, parents=[common])
  commands = parser.add_subparsers(dest="command", required=True)

  def add(name: str, text: str) -> argparse.ArgumentParser:
    return commands.add_parser(name, help=text, description=text, parents=[common])

  add("status", "version, settings, processes and health")
  deploy = add("deploy", "fetch, build and start a version from GitHub")
  deploy.add_argument("--clean", action="store_true", help="download and build everything from nothing")
  rollback = add("rollback", "go back to the version before, and hold automatic updates until the next deploy")
  rollback.add_argument("--settings", action="store_true", help="also bring back the settings from before the last change")
  reset = add("reset", "clean reinstall: new download, new build, fresh settings. Keeps Wi-Fi, SSH, accepted terms, recordings and maps")
  reset.add_argument("--keep-settings", action="store_true")
  reset.add_argument("--erase-media", action="store_true", help="also erase the recorded drives and the offline maps")
  provision = add("provision", "install on a device that is still in setup and on Wi-Fi")
  provision.add_argument("--setup-key", default=str(SETUP_KEY), help="the key that every device takes while it is in setup")
  provision.add_argument("--github-user", default="adventure-gpt", help="whose SSH keys Settings, Developer shows")
  provision.add_argument("--accept-terms", action="store_true", help="you have read the terms (comma.ai/terms) and accept them, so the device doesn't ask")
  for p in (deploy, reset, provision):
    if p is provision:
      p.add_argument("--ref", default="whiskerspilot", help="branch or commit on GitHub")
    else:  # no default: whiskerspilot can be older than what is on the device
      p.add_argument("--ref", required=True, help="branch or commit on GitHub")
  deploy.add_argument("--reboot", action="store_true", help="restart the whole device, not only WhiskersPilot")
  add("restart", "restart WhiskersPilot")
  add("reboot", "restart the device")
  logs = add("logs", "what the last job, WhiskersPilot's screen and WhiskersPilot's log say")
  logs.add_argument("-n", type=int, default=60, help="lines of each")
  logs.add_argument("--problems", action="store_true", help="only warnings and errors from WhiskersPilot's log")
  settings = add("settings", "copy the settings to this computer, put them back, or compare")
  settings.add_argument("action", choices=("save", "restore", "diff", "list"))
  settings.add_argument("file", nargs="?", type=Path, help="a copy, as `list` names it. Without one, the one that fits")
  settings.add_argument("--calibration", action="store_true", help="also restore the camera calibration. Only if the mount hasn't moved")
  settings.add_argument("--with-secrets", action="store_true", help="save: keys and tokens too, into a file that stays on this computer")
  run = add("run", "run a command on the 3X, or open a shell without one")
  run.add_argument("remote", nargs=argparse.REMAINDER)

  args = parser.parse_args()
  for name, default in (("host", None), ("port", 22), ("key", None), ("verbose", False)):
    setattr(args, name, getattr(args, name, default))
  if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

  if args.command == "provision":
    return provision_device(args)
  if args.command == "settings" and args.action == "list":
    settings_store.show()
    return 0

  device = connect(args)
  match args.command:
    case "deploy":
      return not job(device, args, "deploy", resolve(args.ref), *flags(args.clean, False, True, False, args.reboot))
    case "reset":
      return not job(device, args, "deploy", resolve(args.ref), *flags(True, True, args.keep_settings, args.erase_media, True))
    case "rollback":
      done = job(device, args, "rollback", *flags(args.settings))
      return not (done and (args.settings or after_rollback()))  # with --settings they are those from before
    case "restart":
      return not job(device, args, "restart")
    case "reboot":
      device.install_agent()
      device.run("sudo", "systemd-run", "-q", "--on-active=1", "systemctl", "reboot")
      print("rebooting")
      time.sleep(15)
      deadline = time.monotonic() + CONNECTION_TIMEOUT
      while time.monotonic() < deadline:
        try:
          print("back:", device.run("uptime", "-p").strip())
          return 0
        except Unreachable:
          time.sleep(3)
      raise SystemExit("it isn't back")
    case "status":
      device.install_agent()
      print(device.agent("status"), end="")
    case "logs":
      device.install_agent()
      print(device.agent("logs", str(args.n), str(int(args.problems))), end="")
    case "settings":
      return settings_store.run(device, args.action, args.file, args.calibration, args.with_secrets)
    case "run":
      if args.remote:  # without input, or it would take the rest of a script that calls this
        return subprocess.run(device.command(" ".join(args.remote)), stdin=subprocess.DEVNULL).returncode
      return subprocess.run(device.command("")[:-1]).returncode
  return 0


def provision_device(args) -> int:
  if args.host is None:
    raise SystemExit("which address does the 3X have? On the Wi-Fi page of the setup, or in your router. Give it with --host")
  key = find_key(args.key)
  public = key.with_name(key.name + ".pub")
  if not public.is_file():
    raise SystemExit(f"there is no public key at {public}")
  terms = ""
  if args.accept_terms:
    found = re.search(r'^terms_version: str = "(.+)"', (REPO / "openpilot" / "common" / "version.py").read_text(), re.M)
    assert found is not None, "version.py doesn't say which terms these are"
    terms = found[1]

  CONFIG.mkdir(parents=True, exist_ok=True)
  if (CONFIG / "known_hosts").is_file():  # a device makes itself a new identity when it is erased
    subprocess.run(["ssh-keygen", "-q", "-R", ALIAS, "-f", str(CONFIG / "known_hosts")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

  setup = Device(args.host, find_key(args.setup_key), args.port)
  try:
    setup.install_agent()
    setup.agent("give_access", " ".join(public.read_text().split()[:2]), args.github_user, terms)
    print("the 3X now has your SSH key")
  except Unreachable as e:  # an earlier try got this far
    print(f"it doesn't take comma's setup key ({e}), trying yours")
  return not job(connect(args), args, "deploy", resolve(args.ref), *flags(True, False, True, False, False))


if __name__ == "__main__":
  sys.exit(main())
