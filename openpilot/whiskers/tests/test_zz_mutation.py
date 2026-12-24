"""Temporary, removed after one run: opendbc's safety mutation tests, run the way its own workflow runs them."""
import os
import subprocess
import unittest
from pathlib import Path


class TestMutation(unittest.TestCase):
  def test_mutants(self):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    command = "source setup.sh && timeout 780 python opendbc/safety/tests/mutation.py"
    subprocess.run(["bash", "-c", command], cwd=Path(__file__).parents[3] / "opendbc_repo", env=env, check=True)


if __name__ == "__main__":
  unittest.main()
