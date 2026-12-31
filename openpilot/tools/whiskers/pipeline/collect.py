"""Gets the signals of every drive to this computer, from wherever its logs are.

The logs stay where they are: 12 MB a minute, against 0.2 for the signals. signals.py is sent to the server or the 3X, works there at the lowest priority,
and only what it made comes back. Nothing on either is changed except the pipeline's own folder.

A minute's full log is worth more than its short one. Oracle has both for most drives; what it only has in short is made again on the 3X from the full
one, while the car is off and nobody else is using it.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shlex
import tarfile
import time
from pathlib import Path

from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.hosts import Host, Unreachable

SIGNALS = hosts.HOME / "signals"
RECORDS = hosts.HOME / "records"
VOLTS = "$(cat $(dirname $(grep -lx ina231 /sys/class/hwmon/hwmon*/name))/in1_input)"
# off, and not a car's battery that is getting low. A supply on the desk gives far less, and may be used
PARKED = f"{{ [ \"$(cat /data/params/d/IsOffroad 2>/dev/null)\" = 1 ] && v={VOLTS} && {{ [ \"$v\" -lt 10000 ] || [ \"$v\" -ge 11900 ]; }}; }}"


def watched(command: str) -> str:
  """For the 3X: starts only while parked with enough battery, and is ended within seconds when that changes. Bryan can start the car at any moment."""
  return (
    f"{PARKED} || exit 75; exec 3<&0; {command} <&3 & p=$!; "
    + f"while kill -0 $p 2>/dev/null; do {PARKED} || {{ pkill -P $p; kill $p; }}; sleep 2; done; wait $p"
  )


BUSY_LOAD = 5.0  # on the 3X's eight cores, of which only four run while parked


def put(path: Path, data: bytes) -> None:
  """In one step: on a full disk the old one stays, not half of the new one."""
  partial = path.with_name(f"{path.name}.{os.getpid()}.partial")
  try:
    partial.write_bytes(data)
    os.replace(partial, path)
  except OSError:
    with contextlib.suppress(OSError):
      partial.unlink()
    raise


def install(host: Host) -> None:
  """The extractor, if the one there isn't this one."""
  files = hosts.bundle()
  host.put(files, f"{host.folder}/bundle")


def extract(host: Host, drives: list[str] | None = None, jobs: int = 1, limit: int = 0, timeout: float = 3000, can: bool = True) -> dict:
  """Runs signals.py there and waits. Gives back what it says about itself."""
  out = f"{host.folder}/signals"
  owner = "chmod 777" if host.reader else "chmod 755"  # on the server another user reads the drives, and only that user can
  command = f"mkdir -p {out} && {owner} {out} && {host.reader}nice -n 19 {host.python} {host.folder}/bundle/signals.py {host.drives} {out} --jobs {jobs}"
  command += "".join(f" --drive {shlex.quote(d)}" for d in drives or [])
  command += f" --limit {limit}" if limit else ""
  command += "" if can else " --no-can"
  if host.name == "3x":
    command += f" --stop-if {shlex.quote('! ' + PARKED)}"
    command = watched(command)
  return json.loads(host.run(command, timeout=timeout).strip().splitlines()[-1])


def fetch(host: Host, into: Path = SIGNALS) -> int:
  """The signals that aren't here yet, or are better there. Gives back how many minutes came."""
  there = host.run(f"cd {host.folder}/signals 2>/dev/null && find . -name '*.json' -printf '%s %P\\n' || true")
  wanted = []
  for line in there.splitlines():
    size, _, name = line.partition(" ")
    here = into / name
    if not here.is_file() or here.stat().st_size != int(size):
      wanted.append(name)
  if not wanted:
    return 0
  # the descriptions first: they say whether the rest is worth having
  got = read_tar(host.raw(f"cd {host.folder}/signals && tar cf - -T -", "\n".join(wanted).encode(), timeout=300))
  better = [name for name, data in got.items() if worth(data, into / name)]
  if not better:
    return 0
  arrays = read_tar(host.raw(f"cd {host.folder}/signals && tar cf - -T -", "\n".join(n[:-5] + ".npz" for n in better).encode(), timeout=1800))
  count = 0
  for name in better:
    if (array := arrays.get(name[:-5] + ".npz")) is None:
      continue
    target = into / name
    target.parent.mkdir(parents=True, exist_ok=True)
    put(target.with_suffix(".npz"), array)
    put(target, got[name])
    count += 1
  return count


def worth(new: bytes, here: Path) -> bool:
  """Whether what came is better than what is here: a full log over a short one, then a newer extractor."""
  try:
    old = json.loads(here.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return True
  fresh = json.loads(new)

  def rank(about: dict) -> tuple:
    return about.get("log") == "full", about.get("whole", False), about.get("version", 0)

  return rank(fresh) >= rank(old)


def read_tar(data: bytes) -> dict[str, bytes]:
  """Its files, by names that can't lead anywhere else."""
  found = {}
  with tarfile.open(fileobj=io.BytesIO(data)) as tar:
    for member in tar:
      parts = Path(member.name).parts
      if member.isfile() and len(parts) == 2 and ".." not in parts and not Path(member.name).is_absolute() and (f := tar.extractfile(member)):
        found["/".join(parts)] = f.read()
  return found


def marks(record: Path) -> int:
  """-1: there is none, or it can't be read, and any other is better."""
  try:
    return len(json.loads(record.read_text(encoding="utf-8")).get("marks", []))
  except (OSError, ValueError, AttributeError):
    return -1


def records(host: Host, into: Path = RECORDS) -> int:
  """What the 3X wrote down about each drive: small, and the only thing left of a drive that was deleted."""
  into.mkdir(parents=True, exist_ok=True)
  if host.name == "3x":
    script = "cd /data/media/0/realdata_records && for f in *--*.json; do echo \"@@ ${f%.json}\"; cat \"$f\"; echo; done"
  else:
    script = f"{host.reader}bash -c 'cd {host.drives} && for f in */files/record.json; do echo \"@@ ${{f%%/*}}\"; cat \"$f\"; echo; done'"
  count = 0
  for part in host.run(script).split("@@ ")[1:]:
    name, _, text = part.partition("\n")
    try:
      record = json.loads(text)
    except ValueError:
      continue
    if "/" not in name and record:
      old = into / f"{name.strip()}.json"
      if marks(old) <= len(record.get("marks", [])):
        put(old, json.dumps(record, indent=1).encode())
        count += 1
  return count


def short_only(into: Path = SIGNALS) -> dict[str, list[int]]:
  """Minutes of which only the short log's signals are here."""
  found: dict[str, list[int]] = {}
  for path in into.glob("*/*.json"):
    try:
      if json.loads(path.read_text(encoding="utf-8")).get("log") != "full":
        found.setdefault(path.parent.name, []).append(int(path.stem))
    except (OSError, ValueError):
      pass
  return {drive: sorted(minutes) for drive, minutes in sorted(found.items())}


def threex_free(host: Host) -> str:
  """Empty when the 3X can work for us. Otherwise why not."""
  state = host.run("cat /data/params/d/IsOffroad; echo; cut -d' ' -f1 /proc/loadavg; df --output=avail -BG /data | tail -1", timeout=30).split()
  if state[0] != "1":
    return "the car is on"
  if host.run(f"{PARKED} && echo yes", check=False).strip() != "yes":
    return "the car's battery is low"
  if float(state[1]) > BUSY_LOAD:
    return f"it is busy (load {state[1]})"
  if int(state[2].rstrip("G")) < 8:
    return "its storage is nearly full"
  return ""


def collect(use_3x: bool = True, jobs: int = 1, minutes_on_3x: int = 0, say=print, server: bool = True) -> dict:
  """Everything that is new, from everywhere that answers. Nothing that fails keeps the rest from being done."""
  result: dict = {"at": time.time(), "hosts": {}}  # noqa: TID251
  if server and (cloud := hosts.oracle()) is not None:
    try:
      install(cloud)
      said = extract(cloud, jobs=jobs)
      said["fetched"], said["records"] = fetch(cloud), records(cloud)
      result["hosts"]["oracle"] = said
      say(f"oracle: {said['made']} minutes read, {said['fetched']} fetched, {len(said['failed'])} unreadable")
    except (Unreachable, RuntimeError, ValueError, OSError) as e:  # OSError: this computer's disk is full
      result["hosts"]["oracle"] = {"error": str(e)}
      say(f"oracle: {e}")
  if use_3x and (device := hosts.threex()) is not None:
    try:
      said = {"records": records(device)}
      listed = device.run(f"ls {device.drives}", timeout=30).split()
      on_device = {tuple(name.rsplit("--", 1)) for name in listed if name.count("--") == 2}
      short = short_only()
      here = {(p.parent.name, p.stem) for p in SIGNALS.glob("*/*.json")}
      missing = {drive for drive, minute in on_device if (drive, minute) not in here or int(minute) in short.get(drive, [])}
      if not missing:
        said["made"] = 0
      elif why := threex_free(device):
        said["waiting"] = why
        say(f"3x: {len(missing)} drives have more to give, but {why}")
      else:
        install(device)
        said |= extract(device, sorted(missing), limit=minutes_on_3x)
        said["fetched"] = fetch(device)
        say(f"3x: {said['made']} minutes read, {said['fetched']} fetched, {len(said['failed'])} unreadable, {said['left']} left")
      result["hosts"]["3x"] = said
    except (Unreachable, RuntimeError, ValueError, OSError) as e:  # OSError: this computer's disk is full
      result["hosts"]["3x"] = {"error": str(e)}
      say(f"3x: {e}")
  try:
    hosts.HOME.mkdir(parents=True, exist_ok=True)
    put(hosts.HOME / f"collected{'' if server else '-3x'}.json", json.dumps(result, indent=1).encode())
  except OSError as e:
    say(f"what was collected couldn't be written down: {e}")
  return result
