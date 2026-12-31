"""The chime and the words when WhiskersPilot takes over the rest of the driver's turn, from the real SignalPause's decision on."""
from opendbc.car.structs import car
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.selfdrived.events import AudibleAlert
from openpilot.whiskers.notices import SOURCES
from openpilot.whiskers.signal_pause import SignalPause
from openpilot.whiskers.tests.test_ports_drive import SM
from openpilot.whiskers.turn_taken import SHOW_SECONDS, SOUND_SECONDS, TurnTaken


class Turn:
  """controlsd's part of it and selfdrived's, with real messages"""

  def __init__(self):
    Params().put("WhiskersSignalPause", 10, block=True)
    self.pause, self.source, self.seen = SignalPause(Params()), TurnTaken(), []
    self.sm = SM(carState=car.CarState.new_message(), modelV2=log.ModelDataV2.new_message(), whiskersAttention=custom.WhiskersAttention.new_message(),
                 whiskersLaneChange=custom.WhiskersLaneChange.new_message(), carControl=car.CarControl.new_message())

  def step(self, seconds, finish=True, on=True, signal=True, **CS):
    """The alerts of these seconds, one for each step, None without one"""
    state = car.CarState.new_message(**{"leftBlinker": signal, "vEgo": 3.0} | CS)
    self.sm['carState'], self.sm['whiskersLaneChange'].turnFinish = state, finish
    out = []
    for _ in range(round(seconds / DT_CTRL)):
      paused = self.pause.update(self.sm)
      self.sm['carControl'] = car.CarControl.new_message(enabled=on, latActive=on and not paused and not state.standstill)
      out.append(self.source.update(self.sm, state, on, "", False))
    return out


class TestTurnTaken(OpenpilotTestCase):
  def test_once_when_he_lets_go(self):
    turn = Turn()
    assert not any(turn.step(2.0, steeringPressed=True))
    said = turn.step(6.0)
    shown = [alert for alert in said if alert is not None]
    assert said.index(shown[0]) * DT_CTRL < 0.25 and abs(len(shown) * DT_CTRL - SHOW_SECONDS) < 0.05
    sound = [alert for alert in shown if alert.audible_alert == AudibleAlert.engage]
    assert abs(len(sound) * DT_CTRL - SOUND_SECONDS) < 0.05 and shown[:len(sound)] == sound

  def test_his_hand_ends_it(self):
    turn = Turn()
    turn.step(2.0, steeringPressed=True)
    assert any(turn.step(0.5)) and not any(turn.step(1.0, steeringPressed=True))

  def test_again_after_a_stop(self):
    turn = Turn()
    turn.step(1.0, steeringPressed=True)
    assert any(turn.step(3.0))
    assert not any(turn.step(3.0, vEgo=0.0, standstill=True))
    assert any(turn.step(1.0)), "it takes over a second time, and that has to be heard, too"

  def test_nothing_to_say(self):
    turn = Turn()
    turn.step(1.0, steeringPressed=True)
    assert not any(turn.step(3.0, brakePressed=True)) and not any(turn.step(3.0, vEgo=0.0, standstill=True)), "he waits for somebody"
    turn = Turn()
    turn.step(1.0, finish=False)
    assert not any(turn.step(3.0, finish=False, signal=False)), "the steering comes back after the signal, as always"
    turn = Turn()
    turn.step(1.0, on=False)
    assert not any(turn.step(3.0, on=True, signal=False)), "switching on has its own chime"

  def test_goes_before_you_turn(self):
    names = [source.__name__ for _, source in SOURCES]
    assert names.index("TurnTaken") < names.index("YourTurn")
