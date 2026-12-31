"""What had never been driven: the audit says of each new function whether it came up and how it went"""
import unittest

from openpilot.tools.whiskers.audit import firsts


def drive(seconds, **said):
  """Rows of a drive at 40 mph; said: name=(from s, to s, value)"""
  usual = {"v": 18.0, "gas": False, "brake": False, "hand": False, "angle": 0.0, "fault": False, "lat": True, "long": True, "on": True, "torque": 0.2,
           "says": "", "looking": True, "look": 0.12, "why": "", "finish": False, "push": 0.0, "nav": True, "dash": 40.0, "set": 40.0, "stop": None}
  rows = [{"t": k / 10, **usual} for k in range(seconds * 10)]
  for name, times in said.items():
    for a, b, value in times:
      for r in rows[int(a * 10):int(b * 10)]:
        r[name] = value
  return rows


class TestFirsts(unittest.TestCase):
  def test_parked_says_nothing_good(self):
    rows = drive(60, v=[(0, 60, 0.0)], lat=[(0, 60, False)], nav=[(0, 60, False)])
    self.assertNotIn("GOOD", "\n".join(firsts.report(rows, {})))

  def test_steering_stays_after_braking(self):
    rows = drive(60, brake=[(10, 13, True)], lat=[(10, 13, False)], long=[(10, 30, False)])
    self.assertEqual(firsts.steering_on(rows), ["0:13.0: steered on for 17 s from 40 mph"])
    for r in rows[200:203]:
      r["hand"] = r["fault"] = True
    self.assertIn("his hand after 7.0 s, **A STEERING FAULT**", firsts.steering_on(rows)[0])

  def test_gas_over_the_speed_control_is_not_that(self):
    self.assertEqual(firsts.steering_on(drive(60, gas=[(10, 13, True)], long=[(10, 13, False)])), ["never came up"])

  def test_a_turn_that_it_finishes(self):
    turn = {"finish": [(20, 24, True)], "angle": [(20, 24, -180.0)], "v": [(18, 24, 4.0)]}
    self.assertIn("he left it alone", firsts.turns(drive(40, **turn))[0])
    self.assertIn("he took the wheel", firsts.turns(drive(40, hand=[(22, 24, True)], **turn))[0])
    self.assertIn("he braked", firsts.turns(drive(40, brake=[(22, 24, True)], **turn))[0])

  def test_sign_camera_off_with_a_route(self):
    said = firsts.signs(drive(60, looking=[(30, 45, False)], why=[(30, 45, "a look took too long")]))
    self.assertTrue(said[0].startswith("looking 75 %"))
    self.assertEqual(said[1], "off at 0:30.0 for 15 s: a look took too long")

  def test_the_steering_near_its_limit(self):
    self.assertIn("for 3.9 s at 40 mph", firsts.bends(drive(60, torque=[(10, 14, 0.95)]))[0])
    self.assertIn("GOOD", firsts.bends(drive(60))[0])

  def test_a_tap_before_a_red_light(self):
    light = {"gas": [(10, 10.5, True)], "stop": [(8, 14, ("signal", "red", 48))]}
    self.assertIn("48 m before a light (red); **it did not stop**", firsts.taps(drive(40, **light))[0])
    self.assertIn("still stopped by itself", firsts.taps(drive(40, v=[(15, 40, 0.0)], **light))[0])
    self.assertIn("he had to brake", firsts.taps(drive(40, v=[(15, 40, 0.0)], brake=[(13, 16, True)], **light))[0])
    self.assertEqual(firsts.taps(drive(40, gas=[(10, 13, True)], stop=light["stop"])), ["never came up"])

  def test_the_dash_and_the_set_speed(self):
    self.assertIn("NOT YET", firsts.dash(drive(60, dash=[(0, 60, 71.6)], set=[(0, 60, 70.0)]))[0])
    self.assertIn("GOOD", firsts.dash(drive(60, dash=[(0, 60, 70.2)], set=[(0, 60, 70.0)]))[0])

  def test_stops(self):
    score = lambda jumps: {"quality": {"stops": [{"ours": True, "jump": x} for x in jumps]}}  # noqa: E731
    self.assertTrue(firsts.stops(score([0.5, 0.6, 0.6, 0.7, 0.9])).startswith("GOOD:"))
    self.assertTrue(firsts.stops(score([0.5, 0.6, 0.6, 1.1, 1.2])).startswith("NOT YET:"))
    self.assertIn("too few", firsts.stops(score([0.5])))


if __name__ == "__main__":
  unittest.main()
