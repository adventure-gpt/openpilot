"""After three failed starts, the standard settings (WhiskersPilot, idea 40).

A bad setting can make a good version fail at every start, and device.py's trial only covers new versions. So two things are counted, each in a row:

* starts of WhiskersPilot that didn't run for a while without a process dying (boot)
* drives in whose first minutes a process that driving needs died (drive)

After three of either, the fork's features, the driving model choice and the lane change options go back to their defaults. What they were is kept in
WhiskersSettingsAside, and the home screen says so, with a button to put them back. The approved basics (driver monitoring, longitudinal control,
navigation, braking), tokens and destinations are never touched.

boot() is run by launch_chffrplus.sh before manager, so that nothing that manager imports can be in the way, and Watch() by manager. Nothing here
raises: at worst, nothing happens. With WhiskersSafeStart off nothing is counted or changed. The counts are also kept in a plain file, in case the
settings are what is broken. A restart never happens here, so this can't loop.

Only the standard library and Params are imported at the top, on purpose.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path

from openpilot.common.params import Params

LIMIT = 3  # failures in a row
BOOT_HEALTHY = 90  # seconds of manager without a dead process
DRIVE_HEALTHY = 120  # seconds of a drive without one
ALERT = "Offroad_WhiskersSafeStart"
ASIDE, COUNT, SWITCH = "WhiskersSettingsAside", "WhiskersFailedStarts", "WhiskersSafeStart"
STAYS = "WhiskersIgnoreRadarPoints"  # what the radar was told stays in the radar: with this off, WhiskersPilot would brake on its reports
ALSO = ("WhiskersDrivingModel", "WhiskersAutoLaneChange", "WhiskersRouteLaneChange", "WhiskersTurnSignals")
ALERT_TEXT = ("WhiskersPilot failed to start {} times in a row, so it is using the standard settings for the extra features. Your settings are kept: " +
              "you can put them back with the button below.")


def log(text: str) -> None:
  try:
    from openpilot.common.swaglog import cloudlog
    cloudlog.warning(f"safe start: {text}")
  except Exception:
    print(f"safe start: {text}", file=sys.stderr)


def enabled(params: Params) -> bool:
  """On unless it was turned off. Read as a plain file: nonsense in it mustn't turn this off."""
  try:
    return Path(params.get_param_path(SWITCH)).read_bytes() != b"0"
  except Exception:
    return True


def state_file(params: Params) -> Path:
  folder = Path(params.get_param_path())
  return folder.parent / f"whiskers_safe_start.{folder.name}.json"


def read_counts(params: Params) -> dict[str, int]:
  try:
    saved = json.loads(state_file(params).read_bytes())
    return {kind: max(0, int(saved[kind])) for kind in ("boot", "drive")}
  except Exception:
    pass
  try:  # no file, or one that a power cut spoiled
    count = max(0, int(params.get(COUNT) or 0))
  except Exception:
    count = 0
  return {"boot": count, "drive": 0}


def write_counts(params: Params, counts: dict[str, int]) -> None:
  try:
    path = state_file(params)
    new = path.with_suffix(".new")
    with open(new, "w") as f:
      json.dump(counts, f)
      f.flush()
      os.fsync(f.fileno())
    os.replace(new, path)
  except Exception as e:
    log(f"couldn't write the counts: {e}")
  try:
    params.put(COUNT, max(counts.values()), block=True)
  except Exception as e:
    log(f"couldn't write the count: {e}")


def resettable() -> list[str]:
  try:
    from openpilot.whiskers.features import FEATURES
    return [feature.param for feature in FEATURES if feature.param not in (SWITCH, STAYS)] + list(ALSO)
  except Exception as e:  # the list of features is what is broken
    log(f"no list of features: {e}")
    return list(ALSO)


def aside(params: Params) -> dict:
  """Setting -> its file's content in base64, or None if there was none."""
  try:
    saved = params.get(ASIDE)
  except Exception:
    return {}
  return saved if isinstance(saved, dict) else {}


def standard_settings(params: Params, failures: int) -> list[str]:
  """Puts the defaults back. Safe to interrupt at any point and run again: first what is kept, then the changes."""
  kept, changed = aside(params), {}
  for key in resettable():
    try:
      if key == "WhiskersCloud" and params.get_bool("WhiskersCommaServers"):
        continue  # off because comma gets the drives, and comma's servers stay as they are
      default = params.get_default_value(key)
      path = Path(params.get_param_path(key))
      raw = path.read_bytes() if path.is_file() else None
      if not raw or params.get(key) == default:  # manager writes empty defaults as empty files
        continue
      changed[key] = default
      kept.setdefault(key, base64.b64encode(raw).decode())  # what was kept first stays
    except Exception as e:
      log(f"{key}: {e}")
  if changed:
    params.put(ASIDE, kept, block=True)
    for key, default in changed.items():
      try:
        params.remove(key) if default is None else params.put(key, default, block=True)
      except Exception as e:
        log(f"{key}: {e}")
  if kept:
    show_alert(params, failures)
  log(f"standard settings after {failures} failed starts: {sorted(changed)}")
  return sorted(changed)


def show_alert(params: Params, failures: int) -> None:
  """Written by hand: alertmanager would import the alerts and messaging, and either may be what fails."""
  try:
    params.put(ALERT, {"text": ALERT_TEXT.format(failures), "severity": 0, "extra": ""}, block=True)
  except Exception as e:
    log(f"no alert: {e}")


def restore(params: Params) -> list[str]:
  """The button on the home screen: what was set before. A value that can't be read any more is left at its default."""
  restored = []
  for key, saved in aside(params).items():
    try:
      value = None if saved is None else params.cpp2python(key, base64.b64decode(saved))
      if value is not None:
        params.put(key, value, block=True)
        restored.append(key)
    except Exception as e:
      log(f"{key}: {e}")
  keep(params)
  write_counts(params, {"boot": 0, "drive": 0})
  return sorted(restored)


def keep(params: Params) -> None:
  """Stay with the standard settings."""
  for key in (ASIDE, ALERT):
    try:
      params.remove(key)
    except Exception as e:
      log(f"{key}: {e}")


def _start(params: Params, counts: dict[str, int], kind: str) -> None:
  if counts[kind] >= LIMIT:
    standard_settings(params, counts[kind])
    counts.update(boot=0, drive=0)
  counts[kind] += 1  # until this one has shown that it works
  write_counts(params, counts)


def boot(params: Params | None = None) -> None:
  try:
    params = params or Params()
    if enabled(params):
      _start(params, read_counts(params), "boot")
  except Exception as e:
    log(f"couldn't: {e}")


def dead(processes, not_needed) -> list[str]:
  """The processes that driving needs and that ended with an error on their own."""
  return [p.name for p in processes if p.name not in not_needed and p.proc is not None and p.proc.exitcode not in (None, 0) and not p.shutting_down]


class Watch:
  """In manager's loop. It never raises."""

  def __init__(self, params: Params, now=time.monotonic):
    self.params, self.now = params, now
    self.began = now()
    self.boot_open = True
    self.drive_began: float | None = None
    self.was_started = False
    self.died = False
    try:
      from openpilot.whiskers.processes import NOT_NEEDED_TO_DRIVE
      self.not_needed = NOT_NEEDED_TO_DRIVE
    except Exception:
      self.not_needed = frozenset()

  def step(self, started: bool, processes) -> None:
    """Before the processes of this round are started."""
    try:
      if not enabled(self.params):
        return
      now = self.now()
      failed = dead(processes, self.not_needed)
      if failed and not self.died:
        self.died = True
        log(f"died: {failed}")

      if started and not self.was_started:
        self.drive_began, self.died = now, False
        counts = read_counts(self.params)
        _start(self.params, counts, "drive")
      elif not started and self.was_started and self.drive_began is not None:
        if not failed and not self.died:  # too short to say anything
          self._count("drive", -1)
        self.drive_began = None
      self.was_started = started

      if self.drive_began is not None and not self.died and now - self.drive_began >= DRIVE_HEALTHY:
        self._count("drive", None)
        self.drive_began = None
      if self.boot_open and not self.died and now - self.began >= BOOT_HEALTHY:
        self._count("boot", None)
        self.boot_open = False
    except Exception as e:
      log(f"couldn't: {e}")

  def stopping(self) -> None:
    """A shutdown or restart that was asked for says nothing about whether it worked."""
    try:
      if enabled(self.params) and not self.died:
        if self.boot_open:
          self._count("boot", -1)
        if self.drive_began is not None:
          self._count("drive", -1)
        self.boot_open, self.drive_began = False, None
    except Exception as e:
      log(f"couldn't: {e}")

  def _count(self, kind: str, change: int | None) -> None:
    """None: it works, so no failures in a row."""
    counts = read_counts(self.params)
    counts[kind] = 0 if change is None else max(0, counts[kind] + change)
    write_counts(self.params, counts)


if __name__ == "__main__":
  boot()
