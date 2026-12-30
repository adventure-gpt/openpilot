#!/usr/bin/env python3
"""What the driver is told when modeld loses pictures: replays a recorded minute through the real processes, with pictures taken out (WhiskersPilot).

  python openpilot/tools/whiskers/lost_pictures.py rlog.zst

One or two in a row are a hiccup and must not be heard, see whiskers/lost_poses.py. From three on (0.15 s), and when it goes on, it is a fault as before.
Take a minute of steady driving with WhiskersPilot on, without a loss of its own. About a minute of work per case.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from collections.abc import Iterable

PROCESSES = ["calibrationd", "locationd", "paramsd", "torqued", "lagd", "selfdrived"]
FAULTS = {"commIssue", "commIssueAvgFreq", "locationdTemporaryError", "paramsdTemporaryError", "posenetInvalid", "modeldLagging"}
FROM_MODELD = ("cameraOdometry", "modelV2", "drivingModelData")
SETTLED = 15.0  # s
WHERE = 600     # the picture in the minute, 30 s into it
# name: (how many in a row, how often, every so many pictures, whether it is a fault). Every picture of five, because calibrationd speaks at every fifth
CASES = {
  "nothing lost": (0, 0, 0, False),
  **{f"one lost, {i + 1} of 5": (1, 1, 0, False) for i in range(5)},
  "two in a row": (2, 1, 0, False),
  "three in a row": (3, 1, 0, True),
  "six in a row": (6, 1, 0, True),
  "every third for 3 s": (1, 20, 3, True),
  "every second for 2 s": (1, 20, 2, True),
}


def lose(log: Iterable, at: int, row: int, times: int, every: int) -> list:
  """As modeld does it: no messages for the lost pictures, the next pose isn't valid, and the count of lost ones goes up"""
  log = list(log)
  frames = [m.cameraOdometry.frameId for m in log if m.which() == "cameraOdometry"]
  gone, bad = set(), set()
  for k in range(times):
    a = at + k * every
    gone |= set(frames[a:a + row])
    bad.add(frames[a + row])
  out, share, lost = [], 0.0, 0
  alpha = (1 / 20) / (10 + 1 / 20)  # modeld's frame_dropped_filter
  for m in log:
    which = m.which()
    if which in FROM_MODELD:
      frame = getattr(m, which).frameId
      if frame in gone:
        lost += which == "modelV2"
        continue
      if which == "modelV2":
        share, lost = (1 - alpha) * share + alpha * min(lost, 10), 0
        m = m.as_builder()
        m.modelV2.frameDropPerc = 100 * share / (1 + share)
        m = m.as_reader()
      elif which == "cameraOdometry" and frame in bad:
        m = m.as_builder()
        m.valid = False
        m = m.as_reader()
    out.append(m)
  return out


def faults(log: list) -> Counter:
  from openpilot.selfdrive.test.process_replay.process_replay import replay_process_with_name

  began, found = log[0].logMonoTime, Counter()
  for m in replay_process_with_name(PROCESSES, log, disable_progress=True):
    if m.which() == "onroadEvents" and (m.logMonoTime - began) * 1e-9 > SETTLED:
      found.update(str(e.name) for e in m.onroadEvents if str(e.name) in FAULTS)
  return found


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("rlog")
  parser.add_argument("--only", help="cases whose name has this in it")
  args = parser.parse_args()
  os.environ.setdefault("REPLAY", "1")
  from openpilot.tools.lib.logreader import LogReader

  log, wrong = list(LogReader(args.rlog)), 0
  for name, (row, times, every, fault) in CASES.items():
    if args.only and args.only not in name:
      continue
    phase = int(name.split()[2]) - 1 if name.startswith("one lost") else 0
    found = faults(lose(log, WHERE + phase, row, times, every) if row else log)
    good = bool(found) == fault
    wrong += not good
    print(f"{'ok   ' if good else 'WRONG'} {name:24s} {dict(found) or 'nothing said'}", flush=True)
  return 1 if wrong else 0


if __name__ == "__main__":
  sys.exit(main())
