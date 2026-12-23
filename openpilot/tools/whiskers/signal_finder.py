#!/usr/bin/env python3
"""Look in a drive's CAN traffic for how the car's turn signals work. Only reads logs; sends nothing.

  python openpilot/tools/whiskers/signal_finder.py <rlog or route> [more logs]

For every time a turn signal lamp came on, it lists the CAN bits that changed around then and not otherwise, and how long
before (-) or after (+) the lamp. A bit that changes first is the stalk or a command; one that changes with the lamp is a
report. Whether anything answers to a message WhiskersPilot could send is a separate question, one for a parked car, and needs a
change to panda's whitelist, which this fork does not make. See docs/whiskerspilot/LANE-CHANGES.md.
"""
import argparse
from collections import defaultdict

import numpy as np

from openpilot.tools.lib.logreader import LogReader

WINDOW = 0.6     # seconds around a lamp coming on
QUIET = 1.5      # the lamp must have been off this long: the first flash of a signal
MIN_SHARE = 0.7  # of the signals a bit has to change with
MAX_RATE = 4.0   # how many times more often it may change in all than there are signals: flashing lamps change a lot


def bit_changes(logs) -> tuple[dict, dict, float]:
  """{(bus, address, bit): times it changed}, {side: times its lamp came on}, seconds of CAN traffic."""
  last: dict = {}
  changes, lamps = defaultdict(list), {"left": [], "right": []}
  lamp_seen = {"left": -1e9, "right": -1e9}
  start = end = None
  for msg in logs:
    t = msg.logMonoTime * 1e-9
    which = msg.which()
    if which == "carState":
      # the car's own report, without WhiskersPilot's hold time: it goes on the moment the lamp does
      for side, on in (("left", msg.carState.leftBlinker), ("right", msg.carState.rightBlinker)):
        if on:
          if t - lamp_seen[side] > QUIET:
            lamps[side].append(t)
          lamp_seen[side] = t
    elif which == "can":
      start, end = start or t, t
      for m in msg.can:
        if m.src > 2:
          continue  # what WhiskersPilot sent
        key, dat = (m.src, m.address), m.dat
        old = last.get(key)
        if old is not None and old != dat and len(old) == len(dat):
          for i, (a, b) in enumerate(zip(old, dat, strict=True)):
            if a != b:
              for bit in range(8):
                if (a ^ b) >> bit & 1:
                  changes[(*key, i * 8 + bit)].append(t)
        last[key] = dat
  return changes, lamps, (end or 0) - (start or 0)


def near(times: np.ndarray, moments: list[float]) -> list[float]:
  """For each moment with a change within WINDOW of it, how long after it the nearest one was."""
  offsets = [times[np.abs(times - t).argmin()] - t for t in moments]
  return [d for d in offsets if abs(d) < WINDOW]


def related(changes: dict, onsets: list[float]) -> list[tuple[float, float, tuple]]:
  """(share of the signals it changed with, median seconds from the lamp, bit), best first."""
  out = []
  expected = len(onsets) * 12  # a signal flashes a few times, and each flash is two changes
  for bit, times in changes.items():
    if len(times) > MAX_RATE * expected or len(times) < len(onsets) * MIN_SHARE:
      continue
    times = np.array(times)
    hits, before = near(times, onsets), near(times, [t - 4 * WINDOW for t in onsets])  # just before a signal nothing should have changed
    share, chance = len(hits) / len(onsets), len(before) / len(onsets)
    if share >= MIN_SHARE and share - chance > 0.5:
      out.append((share, float(np.median(hits)), bit))
  return sorted(out, key=lambda r: (-r[0], r[1]))


def name(bus: int, address: int, bit: int, dbc) -> str:
  message = dbc.addr_to_msg.get(address) if dbc is not None else None
  if message is None:
    return ""
  signal = next((s for s in message.sigs.values() if s.is_little_endian and s.lsb <= bit < s.lsb + s.size), None)
  return f"{message.name}{'.' + signal.name if signal else ''}"


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("logs", nargs="+")
  p.add_argument("--dbc", default="hyundai_can_generated", help="names for known messages")
  args = p.parse_args()
  from opendbc.can.dbc import DBC
  dbc = DBC(args.dbc)
  changes, lamps, seconds = defaultdict(list), {"left": [], "right": []}, 0.0
  for log in args.logs:
    c, l, s = bit_changes(LogReader(log, sort_by_time=True))
    for bit, times in c.items():
      changes[bit] += times
    for side in lamps:
      lamps[side] += l[side]
    seconds += s
  for side, onsets in lamps.items():
    print(f"\n{side}: {len(onsets)} signals in {seconds:.0f} s")
    if len(onsets) < 2:
      print("  too few to tell; signal at least five times each way, parked, with ten seconds between")
      continue
    for share, lead, (bus, address, bit) in related(changes, onsets)[:25]:
      print(f"  {share:4.0%} {lead * 1000:+5.0f} ms  bus {bus}  {address:#05x} bit {bit:<3} {name(bus, address, bit, dbc)}")


if __name__ == "__main__":
  main()
