"""Early Slowdown for Stopped Cars in plannerd, with real messages and CarParams. The rule itself is tested in test_radar_points.py."""
import dataclasses
import unittest

from opendbc.car.structs import car
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers.lead_scenarios import TYPICAL, Messages, Scenario, simulate, sonata
from openpilot.whiskers import slowdowns
from openpilot.whiskers.early_slowdown import FAST, FRAMES, GENTLE, HARDEST, STALE, WAITED, EarlySlowdownSource

SPEED = 20.0


def model(prob: float, d: float, v: float = 3.0) -> log.ModelDataV2:
  msg = log.ModelDataV2()
  lead = msg.init('leadsV3', 1)[0]
  lead.prob, lead.x, lead.v = prob, [d + 1.52], [v]
  return msg


def radar(d: float, v_rel: float = -SPEED, y: float = 0.0, track: int = 7) -> car.RadarData:
  return car.RadarData(points=[car.RadarData.RadarPoint(trackId=track, dRel=d, yRel=y, vRel=v_rel)])


def feed(source: EarlySlowdownSource, frames: int, prob: float = 0.4, gap: float = 100.0, **messages) -> tuple[Messages, list]:
  sm, out = Messages(), []
  for k in range(frames):
    d = gap - SPEED * k * DT_MDL
    sm.receive(modelV2=model(prob, d), radarTracks=radar(d, **messages))
    sm.logMonoTime['modelV2'] = sm.logMonoTime['radarTracks'] = int(k * DT_MDL * 1e9)
    out.append(source.update(sm, SPEED, 0.0, 0.0))
  return sm, out


class TestSource(unittest.TestCase):
  def test_slows_gently(self):
    source = EarlySlowdownSource(sonata(), DT_MDL)
    _, out = feed(source, 40)
    self.assertEqual(out[:19], [None] * 19)
    self.assertIsNotNone(out[-1])
    self.assertGreaterEqual(min(a for a in out if a is not None), GENTLE)
    wish = custom.WhiskersSpeedPlan.Wish.new_message()
    source.fill(wish)
    self.assertTrue(wish.active)
    self.assertAlmostEqual(wish.accel, out[-1], 5)
    self.assertEqual(wish.why, "radar and camera")

  def test_radar_alone_never_brakes(self):
    _, out = feed(EarlySlowdownSource(sonata(), DT_MDL), 90, prob=0.1)
    self.assertEqual(set(out), {None})

  def test_moving_objects(self):
    _, out = feed(EarlySlowdownSource(sonata(), DT_MDL), 90, v_rel=-5.0)
    self.assertEqual(set(out), {None})

  def test_stale_missing_and_invalid_radar(self):
    for change in ("stale", "unseen", "invalid"):
      source = EarlySlowdownSource(sonata(), DT_MDL)
      sm, _ = feed(source, 40)
      if change == "stale":
        sm.logMonoTime['modelV2'] += int((STALE + 0.1) * 1e9)
      else:
        (sm.seen if change == "unseen" else sm.valid)['radarTracks'] = False
      self.assertIsNone(source.update(sm, SPEED, 0.0, 0.0), change)

  def test_empty_model(self):
    sm = Messages()
    sm.receive(modelV2=log.ModelDataV2(), radarTracks=radar(50.0))
    self.assertIsNone(EarlySlowdownSource(sonata(), DT_MDL).update(sm, SPEED, 0.0, 0.0))

  def test_the_driver_takes_over(self):
    source = EarlySlowdownSource(sonata(), DT_MDL)
    sm, _ = feed(source, 40)
    source.reset()
    self.assertIsNone(source.update(sm, SPEED, 0.0, 0.0))  # the object has to stand a second again
    wish = custom.WhiskersSpeedPlan.Wish.new_message()
    source.fill(wish)
    self.assertFalse(wish.active)


class TestByDistance(unittest.TestCase):
  """The end of a queue at 65 mph: the model is sure of the car, 120 m away, and says that it does 45 mph. Its distance shrinks as if it stood"""
  V = 29.0

  @staticmethod
  def receive(sm: Messages, k: int, seen: log.ModelDataV2) -> None:
    sm.receive(modelV2=seen, radarTracks=car.RadarData())
    sm.logMonoTime['modelV2'] = sm.logMonoTime['radarTracks'] = int(k * DT_MDL * 1e9)

  def approach(self, share: float = 0.8, says: float = 20.0, prob: float = 0.9, v: float = V, first: float = 125.0, frames: int = 50, jump: float = 0.0):
    """share: how much of our speed the distance shrinks with. says: the speed that the model gives the car. No radar at all"""
    source, sm, out = EarlySlowdownSource(sonata(), DT_MDL), Messages(), []
    for k in range(frames):
      self.receive(sm, k, model(prob, first - share * v * k * DT_MDL + jump * (k % 8 == 7), says))
      out.append(source.update(sm, v, 0.0, 0.0))
    return source, out

  def test_brakes_before_it_is_late(self):
    source, out = self.approach()
    first = next(k for k, a in enumerate(out) if a is not None)
    self.assertGreaterEqual(first, FRAMES)
    self.assertLess(first, 26)
    self.assertGreater(out[first], -0.3)  # it begins softly
    self.assertLess(min(out[first:]), -WAITED)
    self.assertGreaterEqual(min(out[first:]), HARDEST)
    self.assertNotIn(None, out[first:])
    wish = custom.WhiskersSpeedPlan.Wish.new_message()
    source.fill(wish)
    self.assertTrue(wish.active)
    self.assertEqual(wish.why, "distance")
    self.assertAlmostEqual(wish.accel, out[-1], 5)

  def test_silent(self):
    for name, how in (("a car that drives", {"share": 0.3}), ("the model says it is as fast as we are", {"says": 27.0}), ("not sure", {"prob": 0.4}),
                      ("far enough away", {"first": 300.0}), ("in town", {"v": FAST - 1.0, "says": 6.0, "first": 60.0}), ("the distance jumps", {"jump": 40.0}),
                      ("the model knows it already", {"says": 1.0, "share": 1.0})):
      with self.subTest(name):
        self.assertEqual(set(self.approach(**how)[1]), {None})

  def test_ends(self):
    source, _ = self.approach()
    sm = Messages()
    for k in range(3):  # the car is gone
      self.receive(sm, k, model(0.1, 60.0, 20.0))
      self.assertIsNone(source.update(sm, self.V, 0.0, 0.0))
    source, _ = self.approach()
    source.reset()
    self.assertFalse(source.by_distance.active)


class TestSetting(OpenpilotTestCase):
  def test_off_by_default_and_only_with_openpilot_longitudinal(self):
    params = Params()
    self.assertNotIn("earlySlowdown", slowdowns.Slowdowns(sonata(), DT_MDL, params).sources)
    params.put_bool("WhiskersEarlySlowdown", True, block=True)
    self.assertIsInstance(slowdowns.Slowdowns(sonata(), DT_MDL, params).sources["earlySlowdown"], EarlySlowdownSource)
    CP = sonata()
    CP.openpilotLongitudinalControl = False
    self.assertEqual(slowdowns.Slowdowns(CP, DT_MDL, params).sources, {})

  def test_through_plannerd(self):
    params = Params()
    params.put_bool("WhiskersEarlySlowdown", True, block=True)
    plan = slowdowns.Slowdowns(sonata(), DT_MDL, params)
    sm = Messages()
    for k in range(40):
      d = 100.0 - SPEED * k * DT_MDL
      sm.receive(modelV2=model(0.4, d), radarTracks=radar(d), whiskersMapInfo=None, whiskersAttention=None)
      accel = plan.update(sm, SPEED, 0.0, 0.0)
    self.assertLess(accel, 0.0)
    self.assertEqual(plan.slowed_by, "earlySlowdown")
    message = custom.WhiskersSpeedPlan.new_message()
    plan.fill(message)
    self.assertEqual(str(message.slowedBy), "earlySlowdown")
    self.assertTrue(message.earlySlowdown.active)


class TestSimulated(unittest.TestCase):
  def test_it_helps_when_the_camera_is_slow(self):
    """A stopped car the radar reports from 150 m, with a camera that takes 3.5 s to become sure"""
    for kph, gap in ((80, 170.0), (60, 130.0)):
      v = kph / 3.6
      s = Scenario("", v, gap, [(0, 0)], detect=v * 5, radar_detect=150.0)
      camera = dataclasses.replace(TYPICAL, ramp=3.5)
      without, with_it = (simulate(s, sonata(), camera=camera, early=e) for e in (None, EarlySlowdownSource(sonata(), DT_MDL)))
      print(f"{kph} km/h: impact {without.impact_mph:.1f} mph without, {with_it.impact_mph:.1f} with")
      self.assertLessEqual(with_it.impact_mph, without.impact_mph + 0.2)
    self.assertLess(with_it.impact_mph, without.impact_mph)


if __name__ == "__main__":
  unittest.main()
