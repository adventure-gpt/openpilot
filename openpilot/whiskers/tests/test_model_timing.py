"""model_timing.py, which is run over SSH on the parked 3X: it restores what it changes, refuses while the car is on, and here times
every model built by CI through modeld's own ModelState."""
import os
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers import model_timing
from openpilot.whiskers.models import KNAV, STOCK


class TestPieces(OpenpilotTestCase):
  def test_summary(self):
    s = model_timing.summarize([0.03] * 98 + [0.05, 0.06])
    assert s["frames"] == 100 and s["median_ms"] == 30.0 and s["max_ms"] == 60.0 and s["over_48ms"] == 2

  def test_a_note_instead_of_a_model_is_not_a_model(self):
    with tempfile.TemporaryDirectory() as folder:
      note, real = Path(folder) / "note", Path(folder) / "real"
      note.write_text("compile failed (1)")
      real.write_bytes(b"x" * 4096)
      for signs, names in ((note, [STOCK]), (Path(folder) / "none", [STOCK]), (real, [STOCK, model_timing.SIGNS, model_timing.BESIDE])):
        with mock.patch.object(model_timing, "model_path", lambda name, signs=signs: signs if name.startswith('road_signs') else
                               note if 'camera_warp' in name else real), \
             mock.patch.object(model_timing, "knav_path", lambda _: note):
          assert list(model_timing.installed_models()) == names

  def clocks(self, before: str, car_comes_on=False) -> list[bool]:
    calls: list[bool] = []
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(model_timing.HARDWARE, "set_power_save", calls.append):
      core = Path(folder) / "online"
      core.write_text(before)
      with self.assertRaises(KeyboardInterrupt), model_timing.Clocks(Params(), core):
        Params().put_bool("IsOffroad", not car_comes_on, block=True)
        raise KeyboardInterrupt  # restored however the run ends
    Params().put_bool("IsOffroad", True, block=True)
    return calls

  def test_clocks_are_put_back(self):
    assert self.clocks("0") == [False, True]
    assert self.clocks("1") == [], "already as while driving: nothing to change"
    assert self.clocks("0", car_comes_on=True) == [False], "while driving they stay on"

  def test_not_while_the_car_is_on(self):
    Params().put_bool("IsOffroad", False, block=True)
    with mock.patch("sys.argv", ["model_timing.py"]), self.assertRaises(SystemExit) as stop:
      model_timing.main()
    assert "park" in str(stop.exception)


class TestBeside(unittest.TestCase):
  def test_a_network_that_does_not_start(self):
    """says how it ended, so that a computer without its instructions is told from a mistake, and nothing waits for it"""
    with self.assertRaises(ChildProcessError) as error:
      model_timing.beside([sys.executable, "-c", "import sys; sys.exit(3)"], dict(os.environ))
    assert str(error.exception) == "exit 3"


class TestEveryBuiltModel(OpenpilotTestCase):
  def test_loads_and_runs_in_modelds_own_code(self):
    models = model_timing.installed_models()
    if not {STOCK, KNAV} <= set(models) or model_timing.camera_size() is None:
      self.skipTest("models not built here")
    Params().put_bool("IsOffroad", True, block=True)
    results = model_timing.run(Params(), 5)
    print(model_timing.report(results))
    if any(r.get("error") == f"exit {-signal.SIGILL}" for r in results):  # a small network may do without the instruction that is missing
      self.skipTest("built for the processor of another computer")  # GitHub's differ, and the build is shared
    assert [r["model"] for r in results] == list(models) and not [r for r in results if "error" in r], results
    assert all(r["median_ms"] > 0 and r["peak_ram_mb"] > 0 for r in results)


if __name__ == "__main__":
  unittest.main()
