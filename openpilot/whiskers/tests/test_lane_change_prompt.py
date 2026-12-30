"""The text asking to steer, right after a lane change: upstream's own state machine at 20 Hz, the prompt at selfdrived's 100 (WhiskersPilot)."""
import unittest

from opendbc.car import structs

from openpilot.cereal import log
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.whiskers.lane_change_prompt import WAIT_SECONDS, LaneChangePrompt

State = log.LaneChangeState


class TestLaneChangePrompt(unittest.TestCase):
  def setUp(self):
    self.helper, self.prompt, self.frame = DesireHelper(), LaneChangePrompt(), 0

  def drive(self, seconds: float, signal: str = "", steer: bool = False, changing: bool = False) -> tuple[float, float]:
    """Seconds that the text was there, and that the car changed lanes. changing: the driving model is still at it"""
    text = change = 0
    for _ in range(round(seconds / DT_CTRL)):
      if self.frame % 5 == 0:
        torque = (1.0 if signal == "left" else -1.0) * steer
        self.helper.update(structs.CarState(vEgo=30.0, leftBlinker=signal == "left", rightBlinker=signal == "right", steeringPressed=steer,
                                            steeringTorque=torque).as_reader(), True, 1.0 if changing else 0.0)
      state = self.helper.lane_change_state
      hidden = self.prompt.hidden(self.frame * DT_CTRL, state, self.helper.lane_change_direction)
      text += state == State.preLaneChange and not hidden
      change += state == State.laneChangeStarting
      self.frame += 1
    return text * DT_CTRL, change * DT_CTRL

  def change(self, signal: str) -> None:
    assert self.drive(1.0, signal)[0] > 0.9, "asks before the first one"
    assert self.drive(4.0, signal, steer=True, changing=True)[1] > 3.9

  def test_the_signal_stays_on_a_little(self):
    self.change("left")
    text, change = self.drive(3.0, "left")
    assert text == 0.0 and change < 0.1, "nothing to read, and the lane change ends as before"
    assert self.drive(5.0)[0] == 0.0
    self.change("left")

  def test_a_forgotten_signal(self):
    self.change("right")
    text, _ = self.drive(10.0, "right")
    self.assertAlmostEqual(text, 10.0 - WAIT_SECONDS, delta=0.1)

  def test_a_second_one_at_once(self):
    self.change("left")
    self.drive(1.5, "left")
    assert self.drive(3.0, "left", steer=True, changing=True)[1] > 2.9, "the text waits, the lane change doesn't"

  def test_back_again(self):
    """Off and on again, or over to the other side: a new wish"""
    for off in (0.2, 0.0):
      self.setUp()
      self.change("left")
      self.drive(1.0, "left")
      self.drive(off)
      assert self.drive(2.0, "right")[0] > 1.8, off
    self.setUp()
    self.change("left")
    self.drive(1.0, "left")
    self.drive(0.2)
    assert self.drive(2.0, "left")[0] > 1.8
