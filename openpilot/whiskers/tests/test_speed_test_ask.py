"""The question on the driving screen before the speed test, and how long a yes counts"""
from types import SimpleNamespace
from unittest import mock

import raylib_nb as rl

from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.common.params import ParamKeyFlag, Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.whiskers.overlays import speed_test
from openpilot.whiskers.tests.test_spas_steering import Car, Eps

ZONES = SimpleNamespace(speed_test=rl.Rectangle(700, 650, 640, 160))
ASKS, TODAY = "WhiskersSpasSpeedAsks", "WhiskersSpasSpeedToday"


class TestSpeedTestAsk(OpenpilotTestCase):
  def tearDown(self):
    libsafety_py.libsafety.set_timer(0)
    super().tearDown()

  def frame(self, ask, standstill=True) -> list[str]:
    """One frame of it: the words it draws"""
    words: list[str] = []
    ask.shown = None
    with mock.patch.object(speed_test, "current", lambda service: SimpleNamespace(standstill=standstill)), mock.patch.object(speed_test, "plate"), \
         mock.patch.object(speed_test, "centered", lambda value, *args: words.append(value)):
      ask.render(ZONES)
    return words

  def test_one_tap_says_yes_and_another_no(self):
    params = Params()
    ask = speed_test.SpeedTestAsk(None, params)
    assert not self.frame(ask) and not ask.tap(1000, 700)  # card has nothing to ask
    params.put_bool(ASKS, True, block=True)
    assert self.frame(ask)[0] == "Speed test today?" and not params.get_bool(TODAY)
    assert not ask.tap(100, 100) and not params.get_bool(TODAY)  # beside it: the screen behind
    assert ask.tap(1000, 700) and params.get_bool(TODAY)
    assert self.frame(ask)[0] == "Speed test is on"
    assert ask.tap(1000, 700) and not params.get_bool(TODAY)

  def test_not_while_the_car_moves(self):
    params = Params()
    params.put_bool(ASKS, True, block=True)
    ask = speed_test.SpeedTestAsk(None, params)
    assert not self.frame(ask, standstill=False) and not ask.tap(1000, 700) and not params.get_bool(TODAY)

  def test_the_yes_ends_with_the_drive(self):
    params = Params()
    for flag in (ParamKeyFlag.CLEAR_ON_MANAGER_START, ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION, ParamKeyFlag.CLEAR_ON_IGNITION_ON):
      params.put_bool(TODAY, True, block=True)
      params.clear_all(flag)
      assert not params.get_bool(TODAY), flag

  def test_asking_the_driver_leaves_the_handshake_alone(self):
    """card's thread looks for the yes every 0.1 s. A power steering that never gets ready is still given up after 0.3 s, and torque steers on"""
    params = Params()
    for yes in (False, True):
      params.put_bool("WhiskersSpasSpeedToday", yes, block=True)
      car = Car(Eps(never=True), v=3.4).engage()
      owned = 0
      for i in range(300):
        if i % 10 == 0:
          car.spas.ask_driver(params)
        car.step()
        owned += car.spas.owns
        assert car.spas.said_yes is yes and not car.spas.trial
      assert 0 < owned <= 34 and car.torque > 100 and "refusedAfter" in "".join(car.happened()), (yes, owned, car.happened())
