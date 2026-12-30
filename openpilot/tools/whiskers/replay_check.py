#!/usr/bin/env python3
"""Whether process replay found only the differences that WhiskersPilot makes on purpose.

  python openpilot/tools/whiskers/replay_check.py [--settings] [openpilot/selfdrive/test/process_replay/diff.txt]

Upstream's test_processes.py only fails when a process crashes. A difference from upstream is written to diff.txt, for somebody to read.
Here two things are supposed to differ: driver monitoring, which is off, and the startup alert, which says what this is.
That holds after replay_upstream.py, which replays with the settings off that change the driving.

--settings is for a replay with the settings as they come. It says on which of the recorded cars they change what, for somebody to read, and fails
only if something wasn't replayed.
"""
import re
import sys
from collections import Counter
from pathlib import Path

DIFF = Path(__file__).parents[2] / "selfdrive/test/process_replay/diff.txt"
STARTUP = r"\('(WARNING: This branch is not tested|replay)', '(Be ready to take over|WhiskersPilot)"
ON_PURPOSE = {"dmonitoringd": re.compile(r"\('change', '(driverMonitoringState\..+|valid)', "),
              "selfdrived": re.compile(r"\('change', 'selfdriveState\.alertText[12]', " + STARTUP)}
MUST_RUN = {"controlsd", "card", "plannerd", "selfdrived"}


def check(text: str) -> tuple[list[str], int, int]:
  """What nobody asked for, one line each, how many differences are on purpose, and on how many recorded drives."""
  segment = process = ""
  drives, ran, expected, wrong = set(), set(), 0, Counter()
  for line in text.splitlines():
    if found := re.match(r"\*{5} differences for segment (\S+)", line):
      segment = found[1]
      drives.add(segment)
    elif found := re.match(r"\*{3} process: (\S+) ", line):
      process = found[1]
      ran.add(process)
    elif not process or not line.strip() or line.startswith(("\tref: ", "\tnew: ")):
      continue
    elif process in ON_PURPOSE and ON_PURPOSE[process].match(line.strip()):
      expected += 1
    else:
      field = re.match(r"\s*\('(?:change|add|remove)', '([^']*)'", line)
      wrong[process, re.sub(r"\d+", "N", field[1]) if field else line.strip()[:160]] += 1
  problems = [f"{process}: {what} ({n} times)" for (process, what), n in sorted(wrong.items())]
  if missing := MUST_RUN - ran:
    problems.append(f"not compared at all: {', '.join(sorted(missing))}")
  return problems, expected, len(drives)


def by_car(text: str) -> list[str]:
  """The same differences for each car, one line for each process."""
  from openpilot.selfdrive.test.process_replay.test_processes import segments
  cars = {segment: car for car, segment in segments}
  found = []
  for part in re.split(r"^(?=\*{5} differences for segment )", text, flags=re.M)[1:]:
    segment = part.split()[4]
    changes: dict[str, list[str]] = {}
    for problem in check(part)[0]:
      process, _, what = problem.partition(": ")
      if process != "not compared at all":
        changes.setdefault(process, []).append(what)
    found += [f"{cars.get(segment, segment)}, {process}: {', '.join(what)}" for process, what in changes.items()]
  return found


def main() -> int:
  args = [arg for arg in sys.argv[1:] if arg != "--settings"]
  text = Path(args[0] if args else DIFF).read_text(encoding="utf-8")
  problems, expected, drives = check(text)
  if len(args) < len(sys.argv) - 1:
    changes = by_car(text)
    print(f"{drives} recorded drives. With the settings as they come, these drive differently from upstream:")
    print("\n".join(changes) or "none")
    missing = [problem for problem in problems if problem.startswith("not compared at all")]
    print("\n".join(missing), end="\n" if missing else "")
    return bool(missing or not drives)
  print(f"{drives} recorded drives, {expected} differences on purpose (driver monitoring off, the startup alert)")
  for problem in problems:
    print("DIFFERENT FROM UPSTREAM", problem)
  if not problems:
    print("everything else is identical to upstream")
  return bool(problems)


if __name__ == "__main__":
  sys.exit(main())
