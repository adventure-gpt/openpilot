"""comma's newer route models next to the standard one: choosing, loading, falling back, and what follows the choice."""
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld import helpers
from openpilot.selfdrive.navigation.route import HEADING_HALF_WINDOW
from openpilot.whiskers.model_guard import MAX_CRASHES, ModelGuard
from openpilot.whiskers.models import (KNAV, KNAV_MEMORY, KNAV_STEER, MODES, ROUTE_MODELS, STOCK, ModelSelector, normalize_mode,
                                       route_model_for)

NEWER = (KNAV_MEMORY, KNAV_STEER)


class TestChoice(unittest.TestCase):
  def test_the_default_is_as_before(self):
    assert normalize_mode(None) == "auto" and route_model_for("auto") == KNAV and route_model_for(KNAV) == KNAV
    assert ModelSelector("auto", True, True).active == KNAV and ModelSelector("auto", True, False).active == STOCK
    assert helpers.knav_path().name == "driving_knav_tinygrad.safetensors"

  def test_a_newer_model_is_used_as_auto_uses_the_standard_one(self):
    for mode in NEWER:
      assert normalize_mode(mode) == mode and route_model_for(mode) == mode
      assert ModelSelector(mode, True, False).active == STOCK, "no route, no experiment"
      assert ModelSelector(mode, True, True).active == KNAV, "the loaded route model, whichever it is"
      assert ModelSelector(mode, False, True).active == STOCK

  def test_each_has_its_own_files(self):
    assert set(MODES) == {"auto", STOCK, *ROUTE_MODELS}
    paths = [helpers.knav_path(name) for name in ROUTE_MODELS]
    assert len(set(paths)) == len(ROUTE_MODELS)
    models = helpers.MODELS_DIR
    for model in ROUTE_MODELS.values():
      assert (models / f"{model.file}.onnx").is_file(), model.file

  def test_heading_window_is_what_the_model_was_trained_with(self):
    for model in ROUTE_MODELS.values():
      data = (helpers.MODELS_DIR / f"{model.file}.onnx").read_bytes()
      if data.startswith(b"version https://git-lfs"):
        self.skipTest("models not downloaded")
      found = re.search(rb"nav_heading_half_window\x12.([0-9.]+)", data, re.DOTALL)
      assert model.heading_window == (float(found.group(1)) if found else HEADING_HALF_WINDOW), model.file


class TestGuard(OpenpilotTestCase):
  def crash(self, name):
    guard = ModelGuard(Params(), "a", name)
    guard.arm()  # and the process dies

  def test_a_newer_model_that_crashes_leaves_the_standard_one_alone(self):
    for _ in range(MAX_CRASHES):
      self.crash(KNAV_STEER)
      assert not ModelGuard(Params(), "a", KNAV).blocked
      assert ModelGuard(Params(), "a", KNAV_STEER).blocked
    assert ModelGuard.gave_up(Params(), KNAV_STEER) and not ModelGuard.gave_up(Params(), KNAV)
    assert not ModelGuard(Params(), "a", KNAV).blocked and not ModelGuard(Params(), "a", KNAV_MEMORY).blocked
    assert not ModelGuard(Params(), "b", KNAV_STEER).blocked, "new software gets a new chance"

  def test_the_standard_models_count_survives_the_others(self):
    for _ in range(MAX_CRASHES):
      self.crash(KNAV)
      ModelGuard(Params(), "a", KNAV)  # the restart notices
    self.crash(KNAV_MEMORY)
    ModelGuard(Params(), "a", KNAV_MEMORY)
    assert ModelGuard.gave_up(Params(), KNAV)

  def test_shutting_down_is_not_a_crash(self):
    for name in ROUTE_MODELS:
      ModelGuard(Params(), "a", name).arm()
    ModelGuard.release(Params())
    for name in ROUTE_MODELS:
      assert not ModelGuard(Params(), "a", name).blocked, name


class TestLoading(OpenpilotTestCase):
  """modeld's own choice of what to load, with the loading itself replaced."""

  def load(self, mode, built):
    from openpilot.selfdrive.modeld import modeld
    tried = []

    def fake(cam_w, cam_h, mode, route_model=KNAV):
      tried.append(route_model)
      if mode == STOCK:
        return None, "disabled"
      return (SimpleNamespace(name=KNAV), "") if route_model in built else (None, "not built")

    with mock.patch.object(modeld, "load_knav", fake):
      model, error, guard, name, choice_error = modeld.load_route_model(1928, 1208, mode, Params())
    return model is not None, error, guard.model, name, choice_error, tried

  def test_the_chosen_ones_own_file_is_loaded(self):
    """Down to the file: a newer model that quietly loads the standard one would look the same from outside."""
    from openpilot.selfdrive.modeld import modeld
    for name, route_model in ROUTE_MODELS.items():
      asked: list[str] = []

      def load(file, chestnut=False, asked=asked):
        asked.append(file)
        raise RuntimeError("far enough")

      with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "model").write_bytes(b"x" * 2000)
        with mock.patch.object(modeld, "knav_path", lambda _, folder=folder: Path(folder) / "model"), mock.patch.object(modeld, "load_model", load):
          assert modeld.load_knav(1928, 1208, name, name)[1] == "load failed: far enough"
      assert asked == [route_model.file], name

  def test_the_chosen_one(self):
    assert self.load("auto", {KNAV}) == (True, "", KNAV, KNAV, "", [KNAV])
    assert self.load(KNAV_STEER, set(ROUTE_MODELS)) == (True, "", KNAV_STEER, KNAV_STEER, "", [KNAV_STEER])

  def test_one_that_is_not_there_leaves_everything_as_it_was(self):
    for mode in NEWER:
      assert self.load(mode, {KNAV}) == (True, "", KNAV, KNAV, "not built", [mode, KNAV])
    assert self.load(KNAV_MEMORY, set())[:2] == (False, "not built")

  def test_one_that_crashed_gives_way(self):
    ModelGuard(Params(), "a", KNAV_STEER).arm()
    from openpilot.selfdrive.modeld import modeld
    with mock.patch.object(modeld, "get_commit", lambda: "a"):
      loaded, _, guard, name, why, tried = self.load(KNAV_STEER, set(ROUTE_MODELS))
    assert loaded and name == guard == KNAV and "crashed" in why and tried == [KNAV]

  def test_stock_loads_nothing(self):
    loaded, error, _, _, why, tried = self.load(STOCK, set(ROUTE_MODELS))
    assert not loaded and error == "disabled" and not why and tried == [KNAV]


class TestMapHeading(OpenpilotTestCase):
  def window(self, status):
    from openpilot.selfdrive.navigation.mapsd import MapsD
    params = Params()
    if status is not None:
      params.put("WhiskersModelStatus", status, block=True)
    mapsd = MapsD()
    mapsd._follow_model()
    return mapsd.heading_half_window

  def test_follows_the_loaded_model(self):
    assert self.window({"heading_window": 20.0}) == 20.0

  def test_without_a_report_or_with_a_bad_one_it_is_as_before(self):
    for status in (None, {}, {"heading_window": "x"}, {"heading_window": 0}):
      assert self.window(status) == HEADING_HALF_WINDOW, status

  def test_an_explicit_window_wins(self):
    from openpilot.selfdrive.navigation.mapsd import MapsD
    assert not MapsD(30.0).follow_model and MapsD(30.0).heading_half_window == 30.0


class TestSettingsChoices(OpenpilotTestCase):
  def offered(self, built, mode="auto"):
    from openpilot.selfdrive.ui.whiskers import settings
    layout = SimpleNamespace(_params=Params(), _mode=lambda: mode, NEWER_MODELS=settings.DrivingLayout.NEWER_MODELS)
    with tempfile.TemporaryDirectory() as folder:
      for name in ROUTE_MODELS:
        (Path(folder) / name).write_bytes(b"x" * 2000 if name in built else b"compile failed (1)")
      with mock.patch.object(settings, "knav_path", lambda name: Path(folder) / name):
        return settings.DrivingLayout._offered(layout)

  def test_only_what_was_built_here(self):
    assert self.offered(set()) == ["auto", STOCK, KNAV]
    assert self.offered({KNAV_STEER}) == ["auto", STOCK, KNAV, KNAV_STEER]
    assert self.offered(set(ROUTE_MODELS)) == list(MODES)
    assert KNAV_MEMORY in self.offered(set(), mode=KNAV_MEMORY), "the current choice stays in the list"

  def test_not_one_that_keeps_crashing(self):
    for _ in range(MAX_CRASHES):
      ModelGuard(Params(), "a", KNAV_STEER).arm()
      ModelGuard(Params(), "a", KNAV_STEER)
    assert self.offered(set(ROUTE_MODELS)) == ["auto", STOCK, KNAV, KNAV_MEMORY]


if __name__ == "__main__":
  unittest.main()
