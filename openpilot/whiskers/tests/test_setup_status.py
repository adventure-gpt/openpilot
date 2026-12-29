"""The setup card: what it shows for what openpilot knows, and when it makes room for navigation."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from opendbc.car.structs import car
from openpilot.cereal import log, messaging
from openpilot.common.params import ParamKeyFlag, Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.whiskers import setup_status as s
from openpilot.whiskers.setup_status import State, model_built


def pandas(harness: str = "normal", panda: str = "tres"):
  msg = messaging.new_message("pandaStates", 1)
  msg.pandaStates[0].harnessStatus, msg.pandaStates[0].pandaType = harness, panda
  return msg.as_reader().pandaStates


def calibration(status: str, percent: int = 0) -> bytes:
  msg = messaging.new_message("extrinsicsCalibration")
  msg.extrinsicsCalibration.calStatus, msg.extrinsicsCalibration.calPerc = status, percent
  return msg.to_bytes()


class TestSetupStatus(unittest.TestCase):
  def setUp(self):
    self.enterContext(OpenpilotPrefix())
    self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    self.enterContext(patch("openpilot.selfdrive.navigation.tile_sources.media_dir", lambda: self.folder))
    self.model = self.enterContext(patch.object(s, "model_built", return_value=True))
    self.params = Params()
    self.params.put_bool("NavigationEnabled", True, block=True)

  def status(self, panda_states=None):
    return s.setup_status(self.params, panda_states)

  def save_car(self, **fields):
    self.params.put("CarParamsPersistent", car.CarParams(**fields).to_bytes(), block=True)

  def recognize(self):
    self.save_car(brand="hyundai", carFingerprint="HYUNDAI_SONATA")

  def calibrate(self, *args):
    self.params.put("CalibrationParams", calibration(*args), block=True)

  def check(self, step, state, reason):
    assert (step.state, step.reason) == (state, reason), step

  def test_new_device(self):
    status = self.status(pandas("notConnected"))
    self.check(status.car, State.TODO, "no_harness")
    self.check(status.calibration, State.TODO, "not_started")
    self.check(status.route_model, State.READY, "not_tried")
    self.check(status.map, State.TODO, "no_map")
    assert status.shown and not status.can_drive and not status.complete

  def test_car(self):
    self.check(self.status(None).car, State.PROBLEM, "no_panda")
    self.check(self.status(pandas("notConnected", "unknown")).car, State.PROBLEM, "no_panda")
    self.check(self.status(pandas()).car, State.ACTIVE, "harness_only")
    self.check(self.status(pandas("flipped")).car, State.ACTIVE, "harness_only")
    self.save_car(brand="mock", carFingerprint="MOCK")
    self.check(self.status(pandas()).car, State.PROBLEM, "not_recognized")
    self.check(self.status(pandas("notConnected")).car, State.TODO, "no_harness")
    self.recognize()
    self.check(self.status(pandas()).car, State.DONE, "recognized")
    assert self.status(pandas()).car.data == {"car": "Hyundai Sonata"}
    for unplugged in (None, pandas("notConnected")):  # known, but it doesn't claim to be connected
      self.check(self.status(unplugged).car, State.DONE, "recognized_unplugged")
    self.save_car()
    self.check(self.status(pandas()).car, State.ACTIVE, "harness_only")
    self.params.put("CarParamsPersistent", b"junk", block=True)
    self.check(self.status(pandas()).car, State.ACTIVE, "harness_only")

  def test_every_calibration_status(self):
    expected = {"uncalibrated": (State.ACTIVE, "calibrating"), "calibrated": (State.DONE, "calibrated"), "invalid": (State.PROBLEM, "bad_mount"),
                "recalibrating": (State.ACTIVE, "recalibrating")}
    assert set(expected) == set(log.ExtrinsicsCalibration.Status.schema.enumerants), "upstream has a new status"
    for name, (state, reason) in expected.items():
      self.calibrate(name, 40)
      self.check(self.status().calibration, state, reason)
    self.calibrate("uncalibrated", 0)
    self.check(self.status().calibration, State.TODO, "not_started")
    self.params.put("CalibrationParams", b"junk", block=True)
    self.check(self.status().calibration, State.TODO, "not_started")

  def test_route_model(self):
    def run(available, error="", mode="auto"):
      self.params.put("WhiskersModelStatus", {"mode": mode, "knav_available": available, "knav_error": error, "initial_model": "stock"}, block=True)
    run(True)
    self.check(self.status().route_model, State.DONE, "works")
    run(False, "too slow on this device")
    self.check(self.status().route_model, State.PROBLEM, "failed")
    assert self.status().route_model.data == {"error": "too slow on this device"}
    run(False, "disabled (driving model set to stock)", "stock")  # and then switched back to auto
    self.check(self.status().route_model, State.READY, "not_tried")
    self.params.put("WhiskersRouteModelGuard", {"commit": "x", "crashes": s.MAX_CRASHES, "armed": False}, block=True)
    self.check(self.status().route_model, State.PROBLEM, "crashed")
    self.model.return_value = False
    self.check(self.status().route_model, State.PROBLEM, "not_built")
    self.params.put("WhiskersDrivingModel", "stock", block=True)
    self.check(self.status().route_model, State.OFF, "stock_only")

  def test_model_file(self):
    path = self.folder / "model.safetensors"
    with patch("openpilot.selfdrive.modeld.helpers.knav_path", lambda: path):
      assert not model_built()
      path.write_text("not compiled: no GPU")  # the note the build leaves in its place
      assert not model_built()
      path.write_bytes(bytes(4096))
      assert model_built()

  def test_map(self):
    (self.folder / "san-diego.pmtiles").touch()
    self.check(self.status().map, State.DONE, "offline_map")
    assert self.status().map.data == {"name": "san-diego"}
    (self.folder / "san-diego.pmtiles").unlink()
    self.params.put("NavTilesUrl", "https://example.com/map.pmtiles", block=True)
    self.check(self.status().map, State.DONE, "map_server")
    self.params.remove("NavTilesUrl")
    self.params.put("MapboxToken", "tok", block=True)
    self.check(self.status().map, State.DONE, "mapbox_map")
    self.params.put_bool("NavigationEnabled", False, block=True)
    self.check(self.status().map, State.OFF, "navigation_off")

  def test_when_navigation_takes_over(self):
    self.params.put_bool(s.LATER_PARAM, True, block=True)
    assert self.status().shown, "only the optional part can be put off"
    self.recognize()
    assert self.status().shown, "the camera isn't calibrated"
    self.calibrate("calibrated", 100)
    assert self.status().can_drive and not self.status().shown and not self.status().complete
    self.params.put_bool(s.LATER_PARAM, False, block=True)
    assert self.status().shown, "no map yet"
    (self.folder / "a.pmtiles").touch()
    assert self.status().complete and not self.status().shown
    for status in ("recalibrating", "invalid"):  # the mount moved
      self.calibrate(status, 20)
      assert self.status().shown
    self.params.remove("CalibrationParams")  # reset in the settings
    assert self.status().shown

  def test_a_restart_does_not_bring_it_back(self):
    self.recognize()
    self.calibrate("calibrated", 100)
    (self.folder / "a.pmtiles").touch()
    self.params.put("WhiskersModelStatus", {"mode": "auto", "knav_available": True, "knav_error": "", "initial_model": "stock"}, block=True)
    assert not self.status(pandas()).shown
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_MANAGER_START)
    assert self.params.get("WhiskersModelStatus") is None
    assert not self.status(None).shown


class TestText(unittest.TestCase):
  def test_every_reason_has_text(self):
    from openpilot.selfdrive.ui.whiskers import setup_card
    source = Path(s.__file__).read_text()
    reasons = set(re.findall(r'State\.\w+, "(\w+)"', source)) | {"recognized", "recognized_unplugged"}
    assert reasons == set(setup_card.DETAILS)
    assert set(State) == set(setup_card.COLORS)
    data = {"car": "A", "percent": 5, "error": "E", "name": "N"}
    for reason in reasons:
      text = setup_card.step_detail(s.Step("car", State.DONE, reason, data))
      assert text and "{" not in text, text


if __name__ == "__main__":
  unittest.main()
