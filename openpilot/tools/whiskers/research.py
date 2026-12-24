#!/usr/bin/env python3
"""Research drives: choose a mode, keep drives, and see what each was driven with. docs/whiskerspilot/RESEARCH-LOGGING.md explains the modes.

On the 3X, for example with "device.py run" in front:
  python openpilot/tools/whiskers/research.py show                    the mode it is in
  python openpilot/tools/whiskers/research.py list                    the presets
  python openpilot/tools/whiskers/research.py set aeb                 use one from the next drive on. "set everyday" puts everything back
  python openpilot/tools/whiskers/research.py drives                  every drive, its mode, its marks and what is missing
  python openpilot/tools/whiskers/research.py keep last               don't delete it to make room
  python openpilot/tools/whiskers/research.py release all             delete them when their turn comes, once they are copied. Or one drive
  python openpilot/tools/whiskers/research.py withhold last           comma never gets it, even if it was driven with comma's servers on
  python openpilot/tools/whiskers/research.py payload last            what comma gets of it by itself, could ask for, and got

There or on a computer, with what lab/pull_drives.py copied:
  python openpilot/tools/whiskers/research.py --folder DRIVES export --csv drives.csv
  python openpilot/tools/whiskers/research.py --folder DRIVES check DRIVE
  python openpilot/tools/whiskers/research.py --folder DRIVES compare DRIVE --route "DONGLE|DRIVE"     with comma's copy, or --copy FOLDER

A drive is its name, such as 0000002b--1a2b3c4d5e, or "last".
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.whiskers import comma_ledger, drive_records, research_modes
from openpilot.whiskers.policy import comma_use_names, comma_uses_allowed, comma_uses_chosen, driver_monitoring_enabled, shadow_dm_enabled
from openpilot.whiskers.researchd import FILES

AUTOMATIC = ("qlog.zst", "qcamera.ts")  # what uploader sends by itself; the rest only goes when comma's servers ask for it


def drives() -> list[str]:
  """Every drive that is known, oldest first, also the ones without a record and the ones whose recordings are gone."""
  root = Path(Paths.log_root())
  found = {part[0] for name in (os.listdir(root) if root.is_dir() else []) if (part := drive_records.split(name))}
  return sorted(found | set(drive_records.recorded()))


def pick(name: str) -> str:
  known = drives()
  if name == "last" and known:
    return known[-1]
  if name not in known:
    raise SystemExit(f"there is no drive {name}")
  return name


def size(paths) -> int:
  return sum(path.stat().st_size for path in paths if path.is_file())


def missing(drive: str) -> dict[int, list[str]]:
  """Which files of the drive aren't there, by minute. The minutes of a drive count up from 0."""
  folders = drive_records.segments(drive)
  cabin = drive_records.read(drive).get("mode", {}).get("recordCabin") or any((folder / "dcamera.hevc").is_file() for folder in folders.values())
  expected = (*FILES, "dcamera.hevc") if cabin else FILES
  found = {}
  for minute in range(max(folders, default=-1) + 1):
    folder = folders.get(minute)
    gone = [name for name in expected if folder is None or not (folder / name).is_file() or not (folder / name).stat().st_size]
    if gone:
      found[minute] = gone
  return found


def flat(drive: str) -> dict:
  """A drive's record as one row of a table."""
  record = drive_records.read(drive)
  folders = drive_records.segments(drive)
  marks = Counter(mark.get("kind") for mark in record.get("marks", []))
  return {"drive": drive, "started": record.get("started"), "seconds": record.get("seconds"), "minutes_here": len(folders),
          "kept": drive in drive_records.kept(), "comma": drive_records.may_go_to_comma(f"{drive}--0"), "mode_changes": record.get("modeChanges"),
          **{f"mode.{key}": value for key, value in record.get("mode", {}).items()},
          **{f"state.{key}": value for key, value in record.get("state", {}).items()},
          **{f"marks.{kind}": count for kind, count in sorted(marks.items())},
          "missing": "; ".join(f"{minute}: {', '.join(files)}" for minute, files in missing(drive).items())}


def describe(mode: dict) -> str:
  if not mode:
    return "no record"
  words = [mode.get("preset") or "", "WhiskersPilot's gas and brake" if mode.get("openpilotLongitudinal") else "the car's gas and brake",
           "DM on" if mode.get("driverMonitoring") else "shadow DM" if mode.get("shadowDriverMonitoring") else "DM off",
           "comma on" if mode.get("commaServers") else "comma off", f"model {mode.get('drivingModel', '?')}",
           "strong braking" if mode.get("strongBraking") else "", "navigation" if mode.get("navigation") else ""]
  return ", ".join(word for word in words if word)


# *** commands ***

def show(params: Params) -> None:
  name = research_modes.current(params)
  print(f"{name}: {research_modes.PRESETS[name].summary}")
  if changed := research_modes.changed_since(params):
    print(f"  changed by hand since: {', '.join(changed)}")
  allowed = comma_uses_allowed(params)
  waiting = comma_uses_chosen(params) - allowed
  print("  gas and brake: " + ("WhiskersPilot, where the car allows it" if params.get_bool("AlphaLongitudinalEnabled") else "the car's own cruise control"))
  print("  driver monitoring: " + ("on" if driver_monitoring_enabled(params) else "off, logged only" if shadow_dm_enabled(params) else "off"))
  states = [f"on for {comma_use_names(allowed)}"] * bool(allowed) + [f"after a restart for {comma_use_names(waiting)}"] * bool(waiting)
  idle = "on, but nothing is chosen or driver monitoring is off" if params.get_bool("WhiskersCommaServers") else "off"
  print("  comma's servers: " + (", ".join(states) or idle))
  if params.get_bool("WhiskersShadowDm") and not shadow_dm_enabled(params):
    print("  shadow driver monitoring is chosen, but only works with driver monitoring off and the driving model on stock")


def list_presets() -> None:
  for name, preset in research_modes.PRESETS.items():
    print(f"{name:17s} {preset.summary}")
    for key, value in preset.settings.items():
      print(f"{'':19s}{key} = {value}")
    if preset.risk:
      print(f"{'':19s}Risk: {preset.risk}")


def list_drives(as_json: bool) -> None:
  known = drives()
  if as_json:
    print(json.dumps([flat(drive) | {"lost": drive_records.lost(drive)} for drive in known], indent=1))
    return
  kept = drive_records.kept()
  for drive in known:
    record, folders = drive_records.read(drive), drive_records.segments(drive)
    space = size(file for folder in folders.values() for file in folder.iterdir())
    print(f"{drive}  {record.get('started') or 'no date':25s} {len(folders):3d} min {space / 1e6:7.0f} MB  " +
          f"{'kept' if drive in kept else '    '}  {describe(record.get('mode', {}))}")
    marks = Counter(mark.get("kind") for mark in record.get("marks", []))
    notes = [f"{count} x {kind}" for kind, count in sorted(marks.items())]
    if record.get("modeChanges"):
      notes.append("the mode changed on the way")
    if lost := drive_records.lost(drive):
      notes.append(f"made room: {len(lost)} minutes lost something")
    elif gone := missing(drive):
      notes.append(f"incomplete: minutes {', '.join(map(str, gone))}")
    if notes:
      print(f"{'':22s}{'; '.join(notes)}")


def check(drive: str) -> int:
  folders, gone = drive_records.segments(drive), missing(drive)
  print(f"{drive}: {len(folders)} minutes here, {describe(drive_records.read(drive).get('mode', {}))}")
  for minute, files in gone.items():
    print(f"  minute {minute}: missing {', '.join(files)}")
  for line in drive_records.lost(drive):
    print(f"  deleted to make room, minute {line}")
  if not gone:
    print("  complete")
  return 1 if gone else 0


def export(as_csv: str | None) -> None:
  rows = [flat(drive) for drive in drives()]
  if as_csv is None:
    print(json.dumps(rows, indent=1))
    return
  columns = list(dict.fromkeys(key for row in rows for key in row))
  with open(as_csv, "w", newline="") as f:
    writer = csv.DictWriter(f, columns)
    writer.writeheader()
    writer.writerows(rows)
  print(f"{len(rows)} drives -> {as_csv}")


def payload(drive: str) -> None:
  """What of this drive is for comma's servers, and what went there."""
  eligible = drive_records.may_go_to_comma(f"{drive}--0")
  sent: dict[str, list[dict]] = {}
  for entry in comma_ledger.entries():
    if entry.get("event") == "file" and str(entry.get("file", "")).startswith(drive + "--"):
      sent.setdefault(entry["file"], []).append(entry)
  print(f"{drive}: " + ("comma may get it" if eligible else "comma doesn't get it"))
  total = Counter()
  for folder in drive_records.segments(drive).values():
    for file in sorted(path for path in folder.iterdir() if path.suffix != ".lock"):
      key = f"{folder.name}/{file.name}"
      way = "by itself" if file.name in AUTOMATIC else "if they ask"
      answers = ", ".join(f"{e['time']} {e['how']}: {e['status']}{'' if e['sha256'] == comma_ledger.digest(file) else ', another version'}"
                          for e in sent.pop(key, []))
      total[way] += file.stat().st_size
      print(f"  {file.stat().st_size / 1e6:8.2f} MB  {way if eligible else 'stays here':11s} {key}{'  sent ' + answers if answers else ''}")
  for key, entries in sorted(sent.items()):
    print(f"  not here anymore, but sent: {key} {entries[-1]['time']} {entries[-1]['status']} sha256 {entries[-1]['sha256'][:16]}")
  if eligible:
    print(f"  {total['by itself'] / 1e6:.1f} MB go by themselves, {total['if they ask'] / 1e6:.1f} MB more if their servers ask")


def comma_copy(route: str) -> Iterator[tuple[str, str]]:
  """The files of a drive on comma's servers, as "minute/file" and SHA-256. Needs tools/lib/auth.py's sign-in."""
  import requests
  from urllib.parse import urlparse
  from openpilot.tools.lib.route import Route
  for url in Route(route).files or []:
    minute, name = urlparse(url).path.split("/")[-2:]
    sha256 = hashlib.sha256()
    with requests.get(url, stream=True, timeout=30) as response:
      response.raise_for_status()
      for chunk in response.iter_content(1 << 20):
        sha256.update(chunk)
    yield f"{minute}/{name}", sha256.hexdigest()


def compare(drive: str, copy: Iterator[tuple[str, str]]) -> int:
  """The ledger and the files here against comma's copy."""
  there = dict(copy)
  here = {f"{minute}/{file.name}": comma_ledger.digest(file) for minute, folder in drive_records.segments(drive).items()
          for file in folder.iterdir() if file.is_file()}
  sent = {}
  for entry in comma_ledger.entries():
    if entry.get("event") == "file" and entry.get("status") in comma_ledger.SENT and str(entry.get("file", "")).startswith(drive + "--"):
      folder, _, name = entry["file"].partition("/")
      if part := drive_records.split(folder):
        sent[f"{part[1]}/{name}"] = entry["sha256"]
  different = 0
  for key in sorted(there.keys() | sent.keys()):
    mine = sent.get(key) or here.get(key)
    if key not in there:
      text = "sent, but comma doesn't have it"
    elif mine is None:
      text = "comma has it, and nothing here says how"
    elif there[key] != mine:
      text = "comma's copy is different"
    else:
      text = "the same" if key in sent else "the same, but its upload isn't in the ledger"
    different += text != "the same"
    print(f"  {key:20s} {text}")
  print(f"{len(there)} files at comma, {len(sent)} sent according to the ledger, {len(here)} here")
  return 1 if different else 0


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--folder", help="the recordings, if not this device's: the drives folder of lab/pull_drives.py")
  commands = p.add_subparsers(dest="command", required=True)
  commands.add_parser("show")
  commands.add_parser("list")
  choose = commands.add_parser("set")
  choose.add_argument("preset", choices=list(research_modes.PRESETS))
  choose.add_argument("--accept-risk", action="store_true")
  commands.add_parser("drives").add_argument("--json", action="store_true")
  commands.add_parser("export").add_argument("--csv")
  for name in ("keep", "release", "withhold", "check", "payload"):
    commands.add_parser(name).add_argument("drive")
  comparison = commands.add_parser("compare")
  comparison.add_argument("drive")
  source = comparison.add_mutually_exclusive_group(required=True)
  source.add_argument("--route", help="comma's name of the drive, with the device's ID")
  source.add_argument("--copy", type=Path, help="a folder with comma's files, as minute/file")
  args = p.parse_args()

  if args.folder:
    os.environ["LOG_ROOT"] = str(Path(args.folder).resolve())
  params = Params()
  if args.command == "release" and args.drive == "all":
    for drive in sorted(kept := drive_records.kept()):
      drive_records.keep(drive, False)
    print(f"{len(kept)} drives are deleted when their turn comes")
    return 0
  drive = pick(args.drive) if hasattr(args, "drive") else ""
  match args.command:
    case "show":
      show(params)
    case "list":
      list_presets()
    case "set":
      try:
        research_modes.choose(params, args.preset, args.accept_risk)
      except research_modes.RiskNotAccepted as e:
        raise SystemExit(f"{e}\nTo do it anyway: --accept-risk") from None
      except research_modes.NotNow as e:
        raise SystemExit(str(e)) from None
      show(params)
      if research_modes.needs_restart(params):
        print("Restart the device to connect to comma. It drives before that too, without being connected.")
    case "drives":
      list_drives(args.json)
    case "export":
      export(args.csv)
    case "keep" | "release":
      drive_records.keep(drive, args.command == "keep")
      print(f"{drive} is {'kept' if args.command == 'keep' else 'deleted when its turn comes'}")
    case "withhold":
      drive_records.allow_comma(drive, False)
      print(f"comma doesn't get {drive}. What it already has, it keeps")
    case "check":
      return check(drive)
    case "payload":
      payload(drive)
    case "compare":
      files = comma_copy(args.route) if args.route else ((path.relative_to(args.copy).as_posix(), comma_ledger.digest(path))
                                                         for path in args.copy.glob("*/*") if path.is_file())
      return compare(drive, files)
  return 0


if __name__ == "__main__":
  sys.exit(main())
