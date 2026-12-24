"""The "tinygrad" part of tools/whiskers/model_eval.py, in CI. It takes many minutes and downloads public test drives, so it only
runs when it is asked for by name: -f tests="test_model_eval_tinygrad"."""
import os
import subprocess
import sys
import unittest

from openpilot.common.basedir import BASEDIR


@unittest.skipUnless("test_model_eval_tinygrad" in os.environ.get("TESTS", "").split(), "only when asked for by name")
class TestModelEval(unittest.TestCase):
  def test_tinygrad(self):
    script = os.path.join(BASEDIR, "openpilot/tools/whiskers/model_eval.py")
    assert subprocess.run([sys.executable, script, "tinygrad"], cwd=BASEDIR, timeout=890).returncode == 0


if __name__ == "__main__":
  unittest.main()
