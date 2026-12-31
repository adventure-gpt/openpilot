"""Slow Down for Cars Far Ahead (setting WhiskersCameraSlowdown): the rule, plannerd's side of it, and that radard keeps its own lead."""
import unittest
from collections.abc import Callable

from opendbc.car.hyundai.values import use_camera_objects
from opendbc.car.structs import car
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers.lead_scenarios import Messages, sonata
from openpilot.whiskers import camera_objects, slowdowns
from openpilot.whiskers.camera_slowdown import AGREED, FAR, GENTLE, STALE, CameraSlowdown

V = 17.5       # m/s, 39 mph
STEADY = 13.0  # and the car ahead at 29


def model(d: float, v: float, prob: float = 0.9, y: float = 0.0) -> log.ModelDataV2:
  msg = log.ModelDataV2()
  lead = msg.init('leadsV3', 1)[0]
  lead.prob, lead.x, lead.y, lead.v = prob, [d + 1.52], [y], [v]
  lead.xStd, lead.yStd, lead.vStd = [5.0], [0.5], [2.0]
  return msg


def camera_car() -> car.CarParams:
  CP = sonata()
  assert use_camera_objects(CP)
  return CP


class Follow:
  """Behind a car that the car's own camera sees at a speed that speed() gives, while the driving model has it at a steady one"""

  def __init__(self, CP=None):
    self.source, self.sm, self.t = CameraSlowdown(CP if CP is not None else camera_car(), DT_MDL), Messages(), 0.0

  def run(self, seconds: float, gap: float, speed: Callable[[float], float], seen: float = STEADY + 2.0, prob: float = 0.9, age: float = 0.0,
          noise: Callable[[float], float] = lambda t: 0.0, errors: bool = False) -> list[float | None]:
    out = []
    for k in range(round(seconds / DT_MDL)):
      t = k * DT_MDL
      v_lead = speed(t)
      gap += (v_lead - V) * DT_MDL
      points = [car.RadarData.RadarPoint(trackId=3, dRel=gap, yRel=0.0, vRel=v_lead + noise(t) - V)]
      self.t += DT_MDL
      self.sm.receive(modelV2=model(gap * 0.9, seen, prob), selfdriveState=log.SelfdriveState(personality="standard"),
                      radarTracks=car.RadarData(points=points, errors=car.RadarData.Error(canError=errors)))
      self.sm.logMonoTime['modelV2'], self.sm.logMonoTime['radarTracks'] = int((self.t + 1.0) * 1e9), int((self.t + 1.0 - age) * 1e9)
      out.append(self.source.update(self.sm, V, 0.0, 0.0))
    self.gap = gap
    return out


def slowing(t: float) -> float:
  return max(STEADY - 1.5 * t, 0.0)


class TestRule(unittest.TestCase):
  def test_a_car_that_slows_down(self):
    follow = Follow()
    out = follow.run(5.0, 130.0, slowing)
    asked = [a for a in out if a is not None]
    self.assertTrue(asked, "the car's camera sees it slow down")
    self.assertEqual(set(out[:round(AGREED / DT_MDL) - 1]), {None}, "not before it has seen it for long enough")
    self.assertGreaterEqual(min(asked), GENTLE)
    wish = custom.WhiskersSpeedPlan.Wish.new_message()
    follow.source.fill(wish)
    self.assertTrue(wish.active)
    self.assertAlmostEqual(wish.accel, out[-1], 5)
    self.assertAlmostEqual(wish.distance, follow.gap, delta=0.1)

  def test_light_also_for_a_car_that_stops_hard(self):
    asked = [a for a in Follow().run(5.0, 110.0, lambda t: max(STEADY - 5.0 * t, 0.0)) if a is not None]
    self.assertAlmostEqual(min(asked), GENTLE, 5)

  def test_a_steady_car(self):
    self.assertEqual(set(Follow().run(3.0, 120.0, lambda t: V)), {None})

  def test_moments_of_a_wrong_speed(self):
    """What made it useless as the lead: 7 mph less for a moment, behind a steady car"""
    self.assertEqual(set(Follow().run(8.0, 70.0, lambda t: V, seen=V, noise=lambda t: -3.2 if t % 2.0 > 1.6 else 0.0)), {None})

  def test_near_cars_are_left_to_our_camera(self):
    self.assertEqual(set(Follow().run(3.0, FAR, slowing)), {None})

  def test_not_without_our_camera(self):
    self.assertEqual(set(Follow().run(5.0, 130.0, slowing, prob=0.2)), {None})

  def test_another_car(self):
    """The time starts again when the distance jumps"""
    follow = Follow()
    follow.run(1.4, 130.0, slowing)
    out = follow.run(1.0, follow.gap - 20.0, lambda t: slowing(t + 1.4))
    self.assertEqual(set(out), {None})


class TestSource(unittest.TestCase):
  def test_only_the_cars_own_camera(self):
    self.assertEqual(set(Follow(sonata()).run(5.0, 130.0, slowing)), {None}, "a radar's objects are not for this")

  def test_old_or_broken_reports(self):
    self.assertEqual(set(Follow().run(5.0, 130.0, slowing, age=STALE + 0.1)), {None})
    self.assertEqual(set(Follow().run(5.0, 130.0, slowing, errors=True)), {None})

  def test_the_driver_takes_over(self):
    follow = Follow()
    self.assertIsNotNone(follow.run(5.0, 130.0, slowing)[-1])
    follow.source.reset()
    self.assertEqual(set(follow.run(AGREED - 0.1, follow.gap, lambda t: slowing(t + 5.0))), {None})

  def test_empty_model(self):
    follow = Follow()
    follow.sm.receive(modelV2=log.ModelDataV2(), radarTracks=car.RadarData(), selfdriveState=log.SelfdriveState())
    self.assertIsNone(follow.source.update(follow.sm, V, 0.0, 0.0))


class TestSetting(OpenpilotTestCase):
  def test_off(self):
    params = Params()
    for param in ("WhiskersCameraSlowdown", "WhiskersSecondWitness", "WhiskersRadarLead"):
      params.put_bool(param, False, block=True)
    self.assertNotIn("cameraSlowdown", slowdowns.Slowdowns(camera_car(), DT_MDL, params).sources)
    self.assertFalse(camera_objects.only_for_slowdown(params))

  def test_who_gets_the_cars(self):
    """radard gets them only with a setting that takes the lead from them. WhiskersSecondWitness alone changes nothing, as before"""
    params = Params()
    params.put_bool("WhiskersRadarLead", False, block=True)
    params.put_bool("WhiskersCameraSlowdown", True, block=True)
    params.put_bool("WhiskersSecondWitness", True, block=True)
    self.assertTrue(camera_objects.only_for_slowdown(params))
    for other in ("WhiskersFactoryCameraLead", "WhiskersRadarLead"):
      params.put_bool(other, True, block=True)
      self.assertFalse(camera_objects.only_for_slowdown(params), other)
      params.put_bool(other, False, block=True)

  def test_through_plannerd(self):
    params = Params()
    params.put_bool("WhiskersCameraSlowdown", True, block=True)
    plan, follow = slowdowns.Slowdowns(camera_car(), DT_MDL, params), Follow()
    follow.source = plan.sources["cameraSlowdown"]
    self.assertIsNotNone(follow.run(5.0, 130.0, slowing)[-1])
    follow.sm.receive(whiskersMapInfo=None, whiskersAttention=None)
    self.assertLess(plan.update(follow.sm, V, 0.0, 0.0), 0.0)
    self.assertEqual(plan.slowed_by, "cameraSlowdown")
    self.assertEqual(plan.update(follow.sm, V, 0.0, -3.0), -3.0, "harder braking of the planner stays")
    message = custom.WhiskersSpeedPlan.new_message()
    plan.fill(message)
    self.assertEqual(str(message.slowedBy), "nothing")
    self.assertTrue(message.cameraSlowdown.active)


if __name__ == "__main__":
  unittest.main()
