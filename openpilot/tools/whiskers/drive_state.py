#!/usr/bin/env python3
"""Is the car being driven? Asked of your own WhiskersCloud, never of the 3X (WhiskersPilot). docs/whiskerspilot/DRIVE-GUARD.md

  python openpilot/tools/whiskers/drive_state.py            the last change
  python openpilot/tools/whiskers/drive_state.py --follow   a line for every change, as it arrives

Uses the access of the PC that saves your kept drives (~/.config/whiskerspilot/cloud-archive.json). The 3X tells the server when it has a network,
so an old "parked" doesn't promise that the car still is: while it is driven, the 3X takes no SSH connection. Needs only Python.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.append(str(Path(__file__).parents[3]))
from openpilot.tools.whiskers.keep_sync import ACCESS, Cloud, read_json  # noqa: E402


def line(event: dict) -> str:
  return f"{event['state']:<8} since {datetime.fromtimestamp(event['at']):%m-%d %H:%M:%S}  ({event['why']})"


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--follow", action="store_true")
  parser.add_argument("--every", type=float, default=30.0, help="seconds between looks with --follow")
  args = parser.parse_args()
  access = read_json(ACCESS, {})
  if not access.get("url") or not access.get("token"):
    print(f"no access to the cloud in {ACCESS}")
    return 2
  cloud, seen = Cloud(access["url"], access["token"]), 0.0
  while True:
    try:
      events = cloud.ask("/api/archive/car")["events"]
      new = [e for e in events if e["at"] > seen] if seen else events[-1:]
      for event in new:
        print(line(event), flush=True)
        seen = event["at"]
      if not events and not args.follow:
        print("the 3X hasn't told the server yet")
    except (OSError, ValueError, KeyError) as e:
      if not args.follow:
        print(f"can't ask the cloud: {e}")
        return 2
    if not args.follow:
      return 0
    time.sleep(args.every)


if __name__ == "__main__":
  raise SystemExit(main())
