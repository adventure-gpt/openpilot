"""What a drive didn't send although it should have (WhiskersPilot).

On 2026-12-30 the 3X had no GPS at three starts in a row, and so no route and nothing from the map for 45 minutes on the road. The first two recordings had
been reviewed by then, and the review said nothing: it judges what is in a log, and nothing in there was wrong. So this counts every kind of message in each
minute, and compares with what the drives before had.
"""
from __future__ import annotations

import collections
import json
import os
import struct

from openpilot.tools.whiskers.audit import logs

# message -> (of these in a minute at least, with this true in them, only while driving, what the driver doesn't get without)
NEEDED = {
  "gpsLocation": (30, lambda m: m.gpsLocation.hasFix, False, "no GPS: no route, and no stop signs, bends or limits from the map"),
  "whiskersMapInfo": (30, lambda m: m.valid, True, "nothing from the map: no stop signs, bends or limits"),  # off the road there is nothing
  "whiskersRoadSigns": (120, lambda m: m.valid, False, "the sign camera wasn't looking"),
}
BY_THE_TRIP = {"whiskersNavState"}  # only sent with a route
DRIVES = 7.0   # m/s, reached in a minute that counts as driving: in a parking lot there is no road
SPEEDS = 50    # one of so many carState is enough for that
USUAL = 3    # drives before this one to compare with
RARE = 0.5   # of the usual number: less is a finding
START = 1    # minutes at the start that say little: things begin one by one, and the GPS looks for satellites


def minute(job) -> tuple[int, dict]:
  """How many of each kind are in one minute's log, and how many of the NEEDED were good"""
  number, path = job
  raw = logs.unpacked(path)
  event = logs.schema().Event
  node = event.schema.node.struct
  names = {f.discriminantValue: f.name for f in node.fields if f.discriminantValue != 0xFFFF}
  count: collections.Counter = collections.Counter()
  good = collections.Counter({name: 0 for name in NEEDED if name in names.values()})
  view, at, top = memoryview(raw), 0, 0.0
  while at + 8 <= len(raw):
    pieces = struct.unpack_from("<I", raw, at)[0] + 1
    if pieces > 512:
      break
    head = 4 + 4 * pieces
    head += head % 8
    if at + head > len(raw):
      break
    end = at + head + 8 * sum(struct.unpack_from(f"<{pieces}I", raw, at + 4))
    if end > len(raw):
      break
    root = struct.unpack_from("<Q", raw, at + head)[0]
    if root & 3 == 0:  # a plain pointer to the message's struct, in the same piece. All of ours are
      offset = (root & 0xFFFFFFFF) >> 2
      offset -= (offset & 0x20000000) << 1
      name = names.get(struct.unpack_from("<H", raw, at + head + 8 * (1 + offset) + 2 * node.discriminantOffset)[0], "?")
      count[name] += 1
      if name in good or (name == "carState" and count[name] % SPEEDS == 1):
        with event.from_bytes(bytes(view[at:end]), traversal_limit_in_words=2**62) as m:
          if name in good:
            good[name] += bool(NEEDED[name][1](m))
          else:
            top = max(top, m.carState.vEgo)
    at = end
  return number, {"all": dict(count), "good": dict(good), "top": round(top, 1)}


def census(paths: dict[int, str], file: str, run=map) -> dict[int, dict]:
  """The same for a whole drive, {minute: ...}. Kept in a file"""
  if os.path.exists(file):
    with open(file, encoding="utf8") as f:
      kept = {int(k): v for k, v in json.load(f).items()}
    if kept.keys() >= paths.keys() and all("top" in m for m in kept.values()):
      return kept
  found = dict(run(minute, sorted(paths.items())))
  os.makedirs(os.path.dirname(file), exist_ok=True)
  with open(file, "w", encoding="utf8") as f:
    json.dump(found, f)
  return found


def spans(minutes: list[int]) -> str:
  out: list[list[int]] = []
  for n in sorted(minutes):
    if out and n == out[-1][1] + 1:
      out[-1][1] = n
    else:
      out.append([n, n])
  return ", ".join(f"{a}" if a == b else f"{a} to {b}" for a, b in out)


def missing(drive: dict[int, dict], before: list[dict[int, dict]]) -> list[str]:
  """One line for each thing that this drive lacked. The last minute isn't a whole one, so it counts only when nothing at all came."""
  whole = [n for n in sorted(drive) if n != max(drive)]
  late = [n for n in whole if n >= START] or whole
  out, told = [], set()
  for name, (least, _, driving, what) in NEEDED.items():
    had = any(m["all"].get(name) for d in before for m in d.values())
    if before and not had and not any(m["all"].get(name) for m in drive.values()):
      continue  # not there in the drives before either: another version, or turned off
    counts = [n for n in late if drive[n]["top"] > DRIVES or not driving]
    if (counts or not driving) and not any(m["good"].get(name) for m in drive.values()):
      out.append(f"{what} (no good {name} in {len(drive)} min)")
      told.add(name)
    elif gone := [n for n in counts if drive[n]["good"].get(name, 0) < least]:
      out.append(f"{what}, in minute {spans(gone)} ({name})")
      told.add(name)
  usual: dict[str, list[float]] = {}
  for d in before:
    for name in {name for m in d.values() for name in m["all"]}:
      counts = [d[n]["all"].get(name, 0) for n in sorted(d) if START <= n != max(d)]
      if counts:
        usual.setdefault(name, []).append(sorted(counts)[len(counts) // 2])
  for name, counts in sorted(usual.items()):
    if name in told or name in BY_THE_TRIP or len(counts) < len(before) or min(counts) < 5 or not late:
      continue
    if gone := [n for n in late if drive[n]["all"].get(name, 0) < RARE * min(counts)]:
      least = min(drive[n]["all"].get(name, 0) for n in gone)
      out.append(f"{name}: {least} a minute instead of {min(counts):.0f}, in minute {spans(gone)}")
  return out


def of(name: str, paths: dict[int, str], home: str, others: dict[str, dict[int, str]], run=map) -> list[str]:
  """What this drive lacked, against the USUAL drives before it that lasted some minutes. home: the folder with the reviews"""
  before = [n for n in sorted(others) if n < name and len(others[n]) >= 4][-USUAL:]
  return missing(census(paths, f"{home}/{name}/census.json", run), [census(others[n], f"{home}/{n}/census.json", run) for n in before])


def of_short(paths: list[str]) -> str:
  """For a drive with only the short logs, which have every message of the GPS"""
  fixes = sum(bool(m.gpsLocation.hasFix) for path in paths for _, m in logs.only(path, ("gpsLocation",)))
  return "" if fixes or not paths else ", NO GPS"

