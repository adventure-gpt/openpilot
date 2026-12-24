"""The "tinygrad" part of tools/whiskers/model_eval.py, in CI. It takes many minutes and downloads public test drives, so it only
runs when it is asked for by name: -f tests="test_model_eval_tinygrad"."""
import importlib.util
import os
import subprocess
import sys
import unittest

from openpilot.common.basedir import BASEDIR


@unittest.skipUnless("test_model_eval_tinygrad" in os.environ.get("TESTS", "").split(), "only when asked for by name")
class TestModelEval(unittest.TestCase):
  def test_tinygrad(self):
    if importlib.util.find_spec("onnxruntime") is None:  # not part of openpilot's own environment, as for the simulated drives
      subprocess.run(["uv", "pip", "install", "onnxruntime"], cwd=BASEDIR, check=True, timeout=300)
    script = os.path.join(BASEDIR, "openpilot/tools/whiskers/model_eval.py")
    assert subprocess.run([sys.executable, script, "tinygrad"], cwd=BASEDIR, timeout=890).returncode == 0


if __name__ == "__main__":
  unittest.main()
