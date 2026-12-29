#!/usr/bin/env python3
"""Runs the fork's tests, one process for each module, and says at the end which failed. For .github/workflows/whiskers-ci.yml.

  python openpilot/tools/whiskers/run_tests.py                 # all of them
  TESTS="test_features test_ui" python openpilot/tools/whiskers/run_tests.py
  SHARD=1 SHARDS=4 python openpilot/tools/whiskers/run_tests.py  # every fourth one
"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parents[3]
FOLDERS = ("openpilot/whiskers/tests", "openpilot/selfdrive/navigation/tests")
TIMEOUT = 900  # s for one module


def modules() -> list[str]:
  found = [".".join(path.relative_to(ROOT).with_suffix("").parts) for folder in FOLDERS for path in sorted((ROOT / folder).glob("test_*.py"))]
  if wanted := os.environ.get("TESTS", "").split():
    chosen = [module for module in found if module.rsplit(".", maxsplit=1)[1] in wanted]
    missing = set(wanted) - {module.rsplit(".", maxsplit=1)[1] for module in chosen}
    assert not missing, f"no such tests: {sorted(missing)}"
    return chosen
  return found[int(os.environ.get("SHARD", "0"))::int(os.environ.get("SHARDS", "1"))]


def main() -> int:
  failed = []
  for module in modules():
    print(f"::group::{module}", flush=True)
    start = time.monotonic()
    try:
      code = subprocess.run([sys.executable, "-m", "unittest", module], cwd=ROOT, stdin=subprocess.DEVNULL, timeout=TIMEOUT).returncode
    except subprocess.TimeoutExpired:
      code = "timeout"
    print(f"::endgroup::\n{'ok    ' if code == 0 else 'FAILED'} {module} ({time.monotonic() - start:.0f} s)", flush=True)
    if code != 0:
      failed.append(f"{module} ({code})")
  if failed:
    print("Failed: " + ", ".join(failed))
  return bool(failed)


if __name__ == "__main__":
  sys.exit(main())
