"""Which version is really on the 3X. Asked of the 3X itself, which is only read, over and over by itself.

The release's log says what somebody meant to install. On 2026-12-30 a test version was put on without such a line, and the Improvements page showed the
version from before for an hour. A 3X that is switched off can't be asked, so its last answer is kept with its time.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time

from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.ops.improvements import FOLDER
from openpilot.tools.whiskers.pipeline.ops.sources import read_json

ANSWER = FOLDER / "threex.json"
DRIVE = 4  # minutes. What is shorter was mostly recorded while parked, to try the cameras
ASK = r"""cd /data/openpilot && echo "head $(git rev-parse HEAD)" && echo "moved $(stat -c %Y .git/HEAD)"
echo "running $(head -c 40 /data/params/d/GitCommit)"; echo "parked $(head -c 1 /data/params/d/IsOffroad)"
for p in SETTINGS; do echo "set $p $(head -c 5 /data/params/d/$p 2>/dev/null)"; done
cd /data/media/0/realdata && stat -c '%Y %n' *--*--* 2>/dev/null | sed -E 's/^([0-9]+) (.*)--[0-9]+$/drive \2 \1/'"""


def understood(said: str) -> dict:
  got: dict = {"set": {}, "drives": {}}
  minutes: dict[str, list[int]] = {}
  for line in said.splitlines():
    match line.split():
      case ["head" | "running" as key, commit] if re.fullmatch(r"[0-9a-f]{40}", commit):
        got[key] = commit
      case ["moved", at] if at.isdigit():
        got["moved"] = int(at)
      case ["parked", yes]:
        got["parked"] = yes == "1"
      case ["set", name, "0" | "1" as value]:
        got["set"][name] = "on" if value == "1" else "off"
      case ["drive", name, at] if at.isdigit():
        minutes.setdefault(name, []).append(int(at))
  got["drives"] = {name: min(at) for name, at in minutes.items() if len(at) >= DRIVE}
  return got


def ask(settings: list[str]) -> dict | None:
  """None when it doesn't answer: it switches itself off some hours after a drive."""
  if (threex := hosts.threex()) is None:
    return None
  names = " ".join(n for n in settings if re.fullmatch(r"\w+", n)) or "GitCommit"
  try:
    got = understood(threex.run(ASK.replace("SETTINGS", names), timeout=25, check=False))
  except (hosts.Unreachable, OSError, subprocess.SubprocessError):
    return None
  return got if "head" in got else None


def look(settings: list[str]) -> dict:
  """Its answer, or the last one. had: every version that was seen on it, the oldest first, with the time when it came."""
  before, now = read_json(ANSWER), time.time()  # noqa: TID251 - the calendar's time
  if (got := ask(settings)) is None:
    value = before | {"silent": before.get("silent") or now} if before else {}
  else:
    had = before.get("had", [])
    if not had or had[-1]["commit"] != got["head"]:
      moved = got.get("moved", 0)  # its clock can be wrong after a start without a network
      came = moved if before.get("at", 0) - 600 <= moved <= now + 60 and moved > now - 30 * 86400 else now
      had = [*had, {"commit": got["head"], "at": came}][-60:]
    value = got | {"at": now, "had": had, "drives": before.get("drives", {}) | got["drives"]}
  if value and FOLDER.is_dir():
    new = ANSWER.with_suffix(".new")
    new.write_text(json.dumps(value), encoding="utf-8")
    try:
      os.replace(new, ANSWER)
    except PermissionError:  # somebody reads it this moment. The next answer comes soon
      pass
  return value
