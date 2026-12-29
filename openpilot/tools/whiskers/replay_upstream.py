#!/usr/bin/env python3
"""Upstream's process replay with WhiskersPilot's driving settings off. All recorded cars then have to drive exactly as with upstream.

  python openpilot/tools/whiskers/replay_upstream.py -j8     (the options are those of test_processes.py)
  python openpilot/tools/whiskers/replay_check.py

test_processes.py by itself replays with the settings as they come, of which some are supposed to drive differently: replay_check.py --settings
says on which cars, and how.
"""
import runpy
import sys
from pathlib import Path

from openpilot.selfdrive.test.process_replay import process_replay
from openpilot.whiskers import features

TEST = Path(process_replay.__file__).with_name("test_processes.py")


def off() -> dict[str, bool | int]:
  """Every setting that changes the driving and is on by default, with its value for off."""
  return {feature.param: type(feature.default)(0) for feature in features.of(features.Place.DRIVING) if feature.default}


def main() -> None:
  settings, generate = off(), process_replay.generate_params_config
  print(f"off for this replay: {', '.join(sorted(settings))}", flush=True)
  # the replay runs in forked processes, which have this as well
  process_replay.generate_params_config = lambda *args, **kwargs: {**generate(*args, **kwargs), **settings}
  sys.argv[0] = str(TEST)
  runpy.run_path(str(TEST), run_name="__main__")


if __name__ == "__main__":
  main()
