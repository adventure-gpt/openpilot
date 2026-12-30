"""Real Distance on the Dash: what controlsd puts into hudControl. The CAN frames are tested in opendbc's car/hyundai/tests."""
import unittest

from opendbc.car.structs import car
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers.lead_scenarios import Messages, sonata
from openpilot.whiskers.long_extras import LongExtras


def radar(present: bool = True, d: float = 31.0, v_rel: float = -2.0) -> Messages:
  sm = Messages()
  state = log.RadarState()
  state.leadOne.present, state.leadOne.dRel, state.leadOne.vRel = present, d, v_rel
  sm.receive(radarState=state)
  return sm


class TestDashDistance(OpenpilotTestCase):
  def on(self) -> LongExtras:
    Params().put_bool("WhiskersDashDistance", True, block=True)
    return LongExtras(sonata(), Params())

  def hud(self, extras: LongExtras, sm) -> car.CarControl.HUDControl:
    hud = car.CarControl.HUDControl.new_message(leadVisible=True)
    extras.hud(sm, hud)
    return hud

  def test_off_leaves_the_message_alone(self):
    Params().put_bool("WhiskersDashDistance", False, block=True)
    hud = self.hud(LongExtras(sonata(), Params()), radar())
    self.assertEqual((hud.realLeadData, hud.leadDistance, hud.leadRelSpeed), (False, 0.0, 0.0))

  def test_real_lead(self):
    extras = self.on()
    self.assertEqual(extras.services, ["radarState"])
    hud = self.hud(extras, radar())
    self.assertEqual((hud.realLeadData, hud.leadDistance, hud.leadRelSpeed), (True, 31.0, -2.0))

  def test_nothing_ahead(self):
    hud = self.hud(self.on(), radar(present=False))
    self.assertEqual((hud.realLeadData, hud.leadDistance), (True, 0.0))

  def test_stale_radar_means_the_usual_values(self):
    for key in ("alive", "valid"):
      sm = radar()
      getattr(sm, key)['radarState'] = False
      self.assertFalse(self.hud(self.on(), sm).realLeadData, key)

  def test_other_cars(self):
    Params().put_bool("WhiskersDashDistance", True, block=True)
    CP = sonata()
    CP.brand = "toyota"
    self.assertFalse(LongExtras(CP, Params()).dash)


if __name__ == "__main__":
  unittest.main()
