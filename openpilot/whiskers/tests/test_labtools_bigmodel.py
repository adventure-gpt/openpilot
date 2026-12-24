"""comma's big driving model (766 MB, from GitHub) really running next to the stock one, on a few seconds of upstream's public test recording.

It only runs when named, because of the download:
  gh workflow run whiskers-ci.yml -R adventure-gpt/openpilot --ref <branch> -f tests="test_labtools_bigmodel"
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from openpilot.whiskers.tests.test_labtools_heavy import DRIVE, fetch, install, tool

WANTED = "test_labtools_bigmodel" in os.environ.get("TESTS", "").split()


@unittest.skipUnless(WANTED, "name this module in TESTS: it downloads a 766 MB model")
class TestBigModelRuns(unittest.TestCase):
  def test_both_models_over_a_few_seconds(self):
    install("onnxruntime")
    folder = Path(tempfile.mkdtemp())
    self.addCleanup(shutil.rmtree, folder, True)
    fetch(folder / "drives")
    env = os.environ | {"WHISKERS_LAB": str(folder / "lab")}
    start = time.monotonic()
    done = subprocess.run([sys.executable, "-m", "openpilot.tools.whiskers.lab.big_model_check", str(folder / "drives"), "--yes", "--seconds", "4"],
                          env=env, capture_output=True, text=True, cwd=Path(__file__).parents[3])
    print(done.stdout, done.stderr[-3000:], f"{time.monotonic() - start:.0f} s", sep="\n", flush=True)
    assert done.returncode == 0
    report = json.loads((folder / "drives" / DRIVE / "big_model.json").read_text())
    assert report["big_model"].startswith("6fee5937"), "it is the model the tool names"
    assert report["stock_model"] != report["big_model"] and isinstance(report["moments"], list)
    assert "nothing new" in tool("big_model_check", folder / "drives"), "done drives aren't done again"
    # and the two really say something about the same road
    sys.stdout.flush()
    from openpilot.tools.whiskers.lab import big_model_check, library
    from openpilot.tools.whiskers.lab.modelrun import Replay, load_model
    minute = library.drives(folder / "drives")[DRIVE][0]
    for path in (big_model_check.STOCK_PATH, folder / "lab" / "models" / "big_driving_supercombo.onnx"):
      steps = []
      for step in Replay(load_model(path)).run(minute):
        steps.append(step)
        if len(steps) == 60:
          break
      last = big_model_check.view(steps[-1])
      print(path.name, f"v_ego {steps[-1].v_ego:.1f}", last, flush=True)
      assert abs(steps[-1].outputs["plan"][0, 0, 3] - steps[-1].v_ego) < 0.25 * steps[-1].v_ego + 2, "the plan starts at the car's speed"


if __name__ == "__main__":
  unittest.main()
