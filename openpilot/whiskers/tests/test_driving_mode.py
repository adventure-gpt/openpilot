"""How the car stops and pulls off in each driving mode, whiskers/driving_mode.py"""
import unittest

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost, get_accel_boost
from openpilot.tools.whiskers.lead_scenarios import Messages, sonata
from openpilot.whiskers.driving_mode import PULLING_OFF, RELAXED, STOPPING, Modes, Personality
from openpilot.whiskers.smooth_stops import SmoothStops


def radar(closing: float) -> log.RadarState:
  msg = log.RadarState.new_message()
  msg.leadOne.present, msg.leadOne.dRel, msg.leadOne.vRel = True, 30.0, -closing
  return msg


class TestModes(OpenpilotTestCase):
  def test_defaults(self):
    modes = Modes(Params())
    self.assertEqual((modes.stopping(Personality.standard), modes.pulling_off(Personality.standard)), (STOPPING[1], PULLING_OFF[1]))
    self.assertEqual((modes.stopping(Personality.aggressive), modes.pulling_off(Personality.aggressive)), (STOPPING[1], PULLING_OFF[2]))
    self.assertEqual((modes.stopping(Personality.relaxed), modes.pulling_off(Personality.relaxed)), RELAXED)

  def test_four_that_dont_touch_each_other(self):
    params = Params()
    for param, of, personality in (("WhiskersStopNormal", "stopping", Personality.standard), ("WhiskersStopAggressive", "stopping", Personality.aggressive),
                                   ("WhiskersGoNormal", "pulling_off", Personality.standard), ("WhiskersGoAggressive", "pulling_off", Personality.aggressive)):
      before = Modes(params).modes
      params.put(param, 0, block=True)
      after = Modes(params)
      self.assertEqual(getattr(after, of)(personality), (STOPPING if of == "stopping" else PULLING_OFF)[0], param)
      self.assertEqual(sum(a != b for mode in before for a, b in zip(before[mode], after.modes[mode], strict=True)), 1, param)

  def test_the_mode_of_a_message(self):
    msg = log.SelfdriveState.new_message(personality="aggressive")
    self.assertEqual(Modes(Params()).pulling_off(msg.personality), PULLING_OFF[2])
    self.assertEqual(Modes(Params()).pulling_off(msg.as_reader().personality), PULLING_OFF[2])

  def test_only_our_car(self):
    CP = sonata()
    self.assertIsNotNone(Modes.create(CP, Params()))
    CP.openpilotLongitudinalControl = False
    self.assertIsNone(Modes.create(CP, Params()))

  def test_smooth_behind_a_car_that_stops(self):
    params = Params()
    modes = Modes(params)
    self.assertEqual(modes.for_lead(Personality.aggressive, radar(3.0)), Personality.standard)
    self.assertEqual(modes.for_lead(Personality.aggressive, radar(-1.0)), Personality.aggressive)
    self.assertEqual(modes.for_lead(Personality.relaxed, radar(3.0)), Personality.relaxed)
    params.put("WhiskersStopAggressive", 2, block=True)
    self.assertEqual(Modes(params).for_lead(Personality.aggressive, radar(3.0)), Personality.aggressive)


class TestPullingOff(unittest.TestCase):
  def test_openpilots_own_are_there(self):
    self.assertEqual(PULLING_OFF[0][:2], get_accel_boost(Personality.standard))
    self.assertEqual(PULLING_OFF[1][:2], get_accel_boost(Personality.aggressive))

  def test_stronger_and_sooner(self):
    pushes, times = [], []
    for way in PULLING_OFF:
      boost, sm = AccelBoost(), Messages()
      model = log.ModelDataV2.new_message()
      model.position.x, model.position.t = [0.0, 60.0], [0.0, 10.0]
      sm.receive(modelV2=model, selfdriveState=log.SelfdriveState(personality="standard"), carState=log.Event.new_message().init('carState'))
      for _ in range(100):
        push = boost.update(sm, 1.0, 0.0, way[:2])
      pushes.append(push)
      smooth, out, frames = SmoothStops(), 0.0, 0
      smooth.update(0.0, -1.0, -1.0, False, False)  # it stood
      while out < 1.0:
        out, frames = smooth.update(0.0, 1.5, 1.5, False, False, way.jerk), frames + 1
      times.append(frames)
    self.assertEqual(pushes, sorted(pushes))
    self.assertEqual(times, sorted(times, reverse=True))
    self.assertGreater(times[0], 2 * times[2])

  def test_never_brakes_less(self):
    for way in PULLING_OFF:
      self.assertEqual(AccelBoostWithoutRoad().update(-1.0, way[:2]), -1.0)


  def pushed(self, wanted: float, v_ego: float, lead_speed: float | None) -> float:
    """What is added to the model's request once the plan drives off"""
    boost, sm = AccelBoost(), Messages()
    model, car = log.ModelDataV2.new_message(), log.Event.new_message().init('carState')
    model.position.x, model.position.t = [0.0, 60.0], [0.0, 10.0]
    car.vEgo = v_ego
    sm.receive(modelV2=model, selfdriveState=log.SelfdriveState(personality="standard"), carState=car)
    lead = log.RadarState.new_message().leadOne
    if lead_speed is not None:
      lead.present, lead.dRel, lead.vLead = True, 8.0, lead_speed
    for _ in range(100):
      out = boost.update(sm, wanted, 0.0, PULLING_OFF[1][:2], lead)
    return float(out) - wanted

  def test_no_creeping_up_to_a_standing_car(self):
    """0x3f 0:36.8: the model braked with 0.32 at 2 mph behind a standing car, and 0.10 was left of it"""
    self.assertAlmostEqual(self.pushed(-0.32, 0.85, 0.0), 0.0, places=3)
    self.assertGreater(self.pushed(-0.32, 0.85, None), 0.25)  # nobody ahead,
    self.assertGreater(self.pushed(-0.32, 0.85, 1.5), 0.25)   # it drives off,
    self.assertGreater(self.pushed(0.1, 0.85, 0.0), 0.25)     # the model wants to go,
    self.assertGreater(self.pushed(-0.32, 5.0, 0.0), 0.25)    # or faster: as before


class AccelBoostWithoutRoad:
  def __init__(self):
    self.boost, self.sm = AccelBoost(), Messages()
    self.sm.receive(modelV2=log.ModelDataV2(), selfdriveState=log.SelfdriveState(), carState=log.Event.new_message().init('carState'))

  def update(self, wanted: float, way) -> float:
    return self.boost.update(self.sm, wanted, 0.0, way)


if __name__ == "__main__":
  unittest.main()
