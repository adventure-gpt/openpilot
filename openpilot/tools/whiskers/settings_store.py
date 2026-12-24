"""The copies of the 3X's settings on this computer, for device.py and dashcam_sync.py (WhiskersPilot, idea 30).

What a copy holds is decided on the device, by openpilot/whiskers/cloud_settings.py. Here they are only kept, listed, compared and sent back. Favorites
and places are in them, so they stay in the user's own folder. Needs only Python and ssh.
"""
import datetime
import json
import os
import time
from pathlib import Path

FOLDER = Path.home() / ".config" / "whiskerspilot" / "settings"
KEPT = 40
NEW_INSTALL = 3 * 86400  # seconds: for this long after a reset, the copy from before it is the one to restore
REMOTE = "cd /data/openpilot && PYTHONPATH=/data/openpilot /usr/local/venv/bin/python -m openpilot.whiskers.cloud_settings"


def copies(folder: Path | None = None) -> list[Path]:
  """Newest first. The ones with secrets have another name, and are only used when named."""
  return sorted((folder or FOLDER).glob("settings *.json"), reverse=True)


def load(path: Path) -> dict:
  data = json.loads(path.read_bytes())
  if not isinstance(data, dict) or not isinstance(data.get("settings"), dict):
    raise ValueError("not a copy of settings")
  return data


def _readable(path: Path) -> dict | None:
  try:
    return load(path)
  except (OSError, ValueError):
    return None


def save(raw: bytes, folder: Path | None = None, secrets: bool = False, now: datetime.datetime | None = None) -> Path | None:
  """A new file, unless the newest one already says the same. None then, and for what isn't a copy."""
  folder = folder or FOLDER
  try:
    data = json.loads(raw)
    if not isinstance(data.get("settings"), dict):
      return None
  except (ValueError, AttributeError):
    return None
  existing = copies(folder)
  if not secrets and existing and _readable(existing[0]) == data:
    return None
  folder.mkdir(parents=True, exist_ok=True, mode=0o700)
  kind = "secret settings" if secrets else "settings"
  path = folder / f"{kind} {now or datetime.datetime.now():%Y-%m-%d %H.%M.%S}.json"
  new = path.with_suffix(".new")
  new.write_bytes(raw)
  os.chmod(new, 0o600)
  os.replace(new, path)
  # the oldest go, but the newest of every installation stays: it is what a reset is restored from
  seen: set = set()
  for i, old in enumerate(copies(folder)):
    install = (_readable(old) or {}).get("install")
    if i >= KEPT and install in seen:
      old.unlink()
    seen.add(install)
  return path


def choose(install: str | None, folder: Path | None = None, now: float | None = None) -> Path | None:
  """The copy to restore onto a device whose installation began then. Right after a reset the newest copies are of the fresh, empty settings,
  so the newest one from before it is taken."""
  found = [(path, data) for path in copies(folder) if (data := _readable(path)) is not None]
  if not found:
    return None
  if install:
    began = datetime.datetime.fromisoformat(install).replace(tzinfo=datetime.UTC).timestamp()
    if (time.time() if now is None else now) - began < NEW_INSTALL:  # noqa: TID251
      for path, data in found:
        if data.get("install") != install:
          return path
  return found[0][0]


def differences(saved: dict, current: dict) -> list[str]:
  lines = []
  for part in ("settings", "private"):
    a, b = saved.get(part) or {}, current.get(part) or {}
    for name in sorted(a.keys() | b.keys()):
      if a.get(name) != b.get(name):
        if part == "private" or name == "CalibrationParams":  # not for a terminal
          lines.append(f"{name}: differs")
        else:
          lines.append(f"{name}: {a.get(name, 'standard')} in the copy, {b.get(name, 'standard')} on the 3X")
  return lines


def show(folder: Path | None = None) -> None:
  for path in copies(folder):
    data = _readable(path) or {}
    print(f"{path.name}  {len(data.get('settings', {}))} settings, installed {data.get('install') or 'unknown'}")
  print(f"in {folder or FOLDER}")


def current(device, secrets: bool = False) -> bytes:
  command = f"{REMOTE} export" + (" --with-secrets" if secrets else "")
  return device.run("bash", "-c", command).encode()


def run(device, action: str, file: Path | None = None, calibration: bool = False, secrets: bool = False, folder: Path | None = None) -> int:
  folder = folder or FOLDER
  if action == "save":
    path = save(current(device, secrets), folder, secrets)
    print(f"saved to {path}" if path else "nothing has changed since the last copy")
    return 0
  now = json.loads(current(device))
  if file is not None and not file.is_file():
    file = folder / file.name
  file = file or choose(now.get("install"), folder)
  if file is None:
    raise SystemExit("there is no copy of the settings yet. `settings save` makes one")
  saved = load(file)
  if action == "diff":
    print(f"{file.name}:")
    print("\n".join(differences(saved, now)) or "no difference")
    return 0
  command = f"{REMOTE} restore" + (" --calibration" if calibration else "")
  print(f"restoring {file.name}")
  print(device.run("bash", "-c", command, stdin=file.read_bytes()).strip())
  if "CalibrationParams" in saved["settings"] and not calibration:
    print("the camera calibration was left as it is. If the mount hasn't moved, --calibration puts the old one back")
  return 0
