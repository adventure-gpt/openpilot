"""The simulated Sonata's two cars (sonata_model.py): the simple one stays what it was, the fitted one is within what was measured."""
import math
import unittest
from types import SimpleNamespace

from openpilot.tools.sim.lib.common import SimulatorState, vec3
from openpilot.tools.whiskers.lead_scenarios import MPH, Plant, Scenario, simulate, sonata
from openpilot.tools.whiskers.sonata_model import MEASURED_BRAKING, Brakes, fitted
from openpilot.tools.whiskers.sonata_car import LAT_ACCEL_FACTOR, SonataCar, decode

EMS16, CGW1 = 0x260, 0x541


class TestSimCar(unittest.TestCase):
  def test_simple_is_the_default_and_unchanged(self):
    """The committed scorecard depends on it: 0.1 s delay, then a 0.4 s lag, in 10 ms steps"""
    plant = Plant(sonata(), 0.4, None)
    a, expected = 0.0, 0.0
    for i in range(100):
      a = plant.step(-2.0, a, 10.0)
      expected += ((-2.0 if i >= 10 else 0.0) - expected) * 0.01 / 0.4
      self.assertAlmostEqual(a, expected)

  def test_fitted_brakes_and_accelerates(self):
    longitudinal, _ = fitted()
    for request in (-2.0, 1.0):
      brakes, a = Brakes(longitudinal, 0.01), 0.0
      for _ in range(300):
        target, lag = brakes.step(request, 15.0)
        a += (target - a) * 0.01 / lag
      self.assertAlmostEqual(a / request, 1.0, delta=0.25)
      self.assertFalse(brakes.beyond_measured)

  def test_harder_than_measured_is_flagged(self):
    brakes = Brakes(fitted()[0], 0.01)
    for _ in range(100):
      brakes.step(-(MEASURED_BRAKING + 1), 15.0)
    self.assertTrue(brakes.beyond_measured)

  def test_seeds(self):
    self.assertEqual(fitted(3), fitted(3))
    self.assertNotEqual(fitted(3), fitted(4))
    middle = fitted()[0]
    for seed in range(20):
      longitudinal, steering = fitted(seed)
      for r, m in ((longitudinal.brake, middle.brake), (longitudinal.accel, middle.accel)):
        self.assertTrue(0.0 <= r.delay <= 0.8 and 0.0 < r.tau <= 1.5)
        for gain, usual in zip(r.gain, m.gain, strict=True):
          self.assertAlmostEqual(gain / usual, 1.0, delta=0.3)
      self.assertTrue(all(1.0 < f < 6.0 for f in steering.factor))

  def test_steering_keeps_the_old_gain_where_logs_show_none(self):
    self.assertEqual(fitted()[1].lat_accel(1.0, 3.0), LAT_ACCEL_FACTOR)

  def test_fitted_car_stops_for_a_stopped_car(self):
    r = simulate(Scenario("", 45 * MPH, 200., [(0, 0)], detect=110.), car_model=fitted()[0])
    self.assertFalse(r.collided)

  def test_a_foot_stays_down_and_a_signal_stays_on(self):
    """The bridge clears both at the start of every round and the world sets them again at its end. The car reads them in between, a hundred times a
    second: the pedal came and went, and WhiskersPilot pulled off under the driver's foot (one_stop, blocked_by_gas)"""
    world = SimpleNamespace(v=0.0, visible_gap=math.inf, lead_v=0.0, radar_clutter=[], gas_pressed=True, side="left")
    car, state = SonataCar(world), SimulatorState()
    state.velocity, state.steering_angle = vec3(0.0, 0.0, 0.0), 0.0
    for foot, side in ((True, "left"), (False, "")):
      world.gas_pressed, world.side = foot, side
      state.user_gas, state.left_blinker, state.right_blinker = 0.0, False, False  # as the bridge leaves them for a moment
      car.frame = 0
      sent = {addr: dat for addr, dat, bus in car._messages(state, 0.0) if bus == 0}
      self.assertEqual(decode(EMS16, sent[EMS16], "CF_Ems_AclAct")[0] > 0, foot)
      self.assertEqual(decode(CGW1, sent[CGW1], "CF_Gway_TurnSigLh", "CF_Gway_TurnSigRh"), [side == "left", 0])


if __name__ == "__main__":
  unittest.main()
