#!/usr/bin/env python3
"""Find real intersection turns in comma5k from its localization alone (a few hundred KB per segment, no video).

  python -m openpilot.tools.whiskers.lab.find_turns --segments 1500
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from openpilot.common.transformations.coordinates import ecef2geodetic
from openpilot.tools.whiskers.lab.segments import LAB, comma5k_ids, headings, remote_tensors

CONTEXT = 8.0      # seconds of approach needed before a turn
APPROACH = 3.0     # seconds of steady heading right before it
WINDOW = 9.0       # seconds a turn may take
MAX_SPEED = 13.0   # m/s when it starts


def find(t: np.ndarray, lonlat: np.ndarray, speed: np.ndarray) -> list[dict]:
  heading = headings(lonlat, speed, t)
  turns, i = [], int(np.searchsorted(t, t[0] + CONTEXT))
  while i < len(t) and t[i] + WINDOW + 1 < t[-1]:
    before = slice(int(np.searchsorted(t, t[i] - APPROACH)), i + 1)
    after = int(np.searchsorted(t, t[i] + WINDOW))
    change = heading[after] - heading[i]
    starts = abs(heading[min(i + 10, len(t) - 1)] - heading[i]) > 4
    if (starts and 65 < abs(change) < 115 and np.ptp(heading[before]) < 6 and 1.5 < speed[i] < MAX_SPEED and
        np.ptp(heading[after - 10:after + 1]) < 8 and np.ptp(heading[i:after]) < abs(change) + 10):
      turns.append({"frame": i, "change": float(change), "speed": float(speed[i])})
      i = after
    i += 2
  return turns


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--segments", type=int, default=1500)
  p.add_argument("--workers", type=int, default=12)
  args = p.parse_args()
  import requests
  session = requests.Session()
  session.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=args.workers, max_retries=requests.adapters.Retry(
    total=6, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504))))
  ids = comma5k_ids()[:args.segments]

  def scan(segment):
    try:
      loc = remote_tensors(session, segment, "localizer.safetensors", ["frame_t", "frame_states"])
      states = loc["frame_states"]
      lonlat = np.array([ecef2geodetic(x) for x in states[:, :3]])[:, [1, 0]]
      return [t | {"segment": segment} for t in find(loc["frame_t"], lonlat, np.linalg.norm(states[:, 7:10], axis=1))]
    except Exception as e:
      return e

  turns, failed = [], 0
  with ThreadPoolExecutor(args.workers) as pool:
    for i, result in enumerate(pool.map(scan, ids)):
      if isinstance(result, Exception):
        failed += 1
        if failed <= 3:
          print("failed:", type(result).__name__, str(result)[:150], flush=True)
      else:
        turns += result
      if i % 200 == 199:
        print(f"{i + 1} segments, {len(turns)} turns, {failed} failed", flush=True)
  LAB.mkdir(parents=True, exist_ok=True)
  (LAB / "turns.json").write_text(json.dumps(turns, indent=1))
  left = sum(t["change"] < 0 for t in turns)
  print(f"{len(ids)} segments: {len(turns)} turns ({left} left, {len(turns) - left} right), {failed} failed -> {LAB / 'turns.json'}")


if __name__ == "__main__":
  main()
