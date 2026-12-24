"""The learned steering correction: nothing while off, bounded while on, nothing when anything is wrong."""
import json
import math
import tempfile
import unittest
from pathlib import Path

from opendbc.car.honda.values import CAR as HONDA
from opendbc.car.car_helpers import interfaces
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.latcontrol_torque import LatControlTorque
from openpilot.whiskers import learned_steering
from openpilot.whiskers.learned_steering import BOUND, MODEL, PARAM, LearnedSteering
from openpilot.whiskers.tests.test_dm_off import sonata_cp
from opendbc.car.structs import car


class TestLearnedSteering(OpenpilotTestCase):
  def controller(self, on: bool | None):
    CP = sonata_cp().as_reader()
    if on is not None:
      Params().put_bool(PARAM, on, block=True)
    return LatControlTorque(CP, interfaces[CP.carFingerprint](CP), DT_CTRL), VehicleModel(CP)

  def drive(self, controller, VM, without_hook: bool = False) -> list:
    if without_hook:
      controller.learned_steering.add = lambda ff, *args: ff
    params = log.VehicleParameters.new_message()
    params.roll = 0.02
    out = []
    for i in range(300):
      CS = car.CarState.new_message(vEgo=3.0 + i / 20, steeringAngleDeg=20 * math.sin(i / 30))
      torque, _, pid_log = controller.update(True, CS, VM, params, False, 0.02 * math.sin(i / 40), False, 0.2)
      out.append((torque, pid_log.f))
    return out

  def test_off_by_default_and_bit_identical(self):
    self.assertFalse(Params().get_bool(PARAM))
    for on in (None, False):
      controller, VM = self.controller(on)
      self.assertIsNone(controller.learned_steering.net)
      self.assertEqual(self.drive(controller, VM), self.drive(*self.controller(on), without_hook=True))

  def test_on_changes_the_feedforward_within_the_bound(self):
    on = self.drive(*self.controller(True))
    off = self.drive(*self.controller(False))
    differences = [abs(a[1] - b[1]) for a, b in zip(on, off, strict=True)]
    self.assertGreater(max(differences), 0.01)
    self.assertLessEqual(max(differences), BOUND + 1e-4)

  def test_straight_flat_road_adds_nothing_and_mirrors(self):
    Params().put_bool(PARAM, True, block=True)
    CP = sonata_cp()
    hook, torque = LearnedSteering(CP), CP.lateralTuning.torque
    self.assertAlmostEqual(hook.add(0.0, 8.0, 0.0, 0.0, 0.0, torque), 0.0, places=5)
    left, right = hook.add(0.0, 8.0, 1.0, 0.3, 0.01, torque), hook.add(0.0, 8.0, -1.0, -0.3, -0.01, torque)
    self.assertAlmostEqual(left, -right, places=5)

  def test_bad_input(self):
    Params().put_bool(PARAM, True, block=True)
    CP = sonata_cp()
    hook, torque = LearnedSteering(CP), CP.lateralTuning.torque
    for bad in (float("nan"), float("inf")):
      for at in range(4):
        values = [8.0, 1.0, 0.1, 0.0]
        values[at] = bad
        self.assertEqual(hook.add(0.5, *values, torque), 0.5)
    self.assertEqual(hook.add(0.5, 8.0, 1.0, 0.1, 0.0, None), 0.5)

  def test_bad_model_or_another_car(self):
    Params().put_bool(PARAM, True, block=True)
    good = json.loads(MODEL.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as folder:
      for i, data in enumerate(("not json", "{}", json.dumps(good | {"input_mean": [[0.0]]}), json.dumps(good | {"layers": good["layers"][:-1]}))):
        path = Path(folder) / f"{i}.json"
        path.write_text(data, encoding="utf-8")
        self.assertIsNone(LearnedSteering(sonata_cp(), path=path).net, data[:40])
      self.assertIsNone(LearnedSteering(sonata_cp(), path=Path(folder) / "absent.json").net)
    honda = interfaces[HONDA.HONDA_CIVIC_2022].get_non_essential_params(HONDA.HONDA_CIVIC_2022)
    self.assertIsNone(LearnedSteering(honda).net)
    self.assertEqual(learned_steering.CAR, sonata_cp().carFingerprint)


if __name__ == "__main__":
  unittest.main()
