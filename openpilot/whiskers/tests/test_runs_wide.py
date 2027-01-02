"""When "Take Control" is worth it in a bend: runs_wide.py, with real messages."""
import numpy as np

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers.runs_wide import HAND_FOR, OFF_PATH, PARAM, SLOW_SECONDS, STRAIGHT_BELOW, RunsWide, off_path, room_ahead, straight_on

X, T = ModelConstants.X_IDXS, ModelConstants.T_IDXS


def model(curvature: float, v: float, lines=(-1.8, 1.8), probs=(0.9, 0.9)):
  """What the driving model says in the middle of a lane that bends like this. To the right is positive."""
  msg = messaging.new_message('modelV2').modelV2
  msg.position.t, msg.position.x = T, [v * t for t in T]
  msg.position.y = [curvature * (v * t) ** 2 / 2 for t in T]
  msg.action.desiredCurvature = curvature
  msg.init('laneLines', 4)
  for line, y in zip(msg.laneLines, (lines[0] - 3.6, *lines, lines[1] + 3.6), strict=True):
    line.x, line.y = X, [y + curvature * x * x / 2 for x in X]
  msg.laneLineProbs = [0.0, *probs, 0.0]
  return msg


def turns(v: float, asked: float, *degrees: tuple[float, float]):
  """A path that has turned by so many degrees after so many meters, and what is asked for now"""
  msg = model(asked, v)
  x = [v * t for t in T]
  turned = np.radians(np.interp(x, [0.0, *(at for at, _ in degrees)], [0.0, *(angle for _, angle in degrees)]))
  msg.orientation.t, msg.orientation.z = T, turned.tolist()
  msg.position.y = np.r_[0.0, np.cumsum(np.tan((turned[1:] + turned[:-1]) / 2) * np.diff(x))].tolist()
  return msg


class TestRunsWide(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    Params().put_bool(PARAM, True, block=True)  # off by default

  def test_room(self):
    for side in (1, -1):
      m = model(side * 0.012, 13.0)
      self.assertAlmostEqual(room_ahead(m, 13.0, side * 0.012), 1.8 - 0.93, places=2)  # it follows the lane
      self.assertAlmostEqual(off_path(m, side * 0.012), 0.0, places=2)
      assert room_ahead(m, 13.0, side * 0.009) < room_ahead(m, 13.0, side * 0.012), "turning less brings the line on the outside nearer"
      assert off_path(m, side * 0.009) > 0.2 and off_path(m, side * 0.014) < 0

  def test_a_little_less_is_no_reason(self):
    for side in (1, -1):
      wide = RunsWide()
      assert not wide.leaving(model(side * 0.012, 13.0), 13.0, side * 0.0095), "a fifth less, and most of a meter left"
      assert wide.leaving(model(side * 0.012, 13.0, (-1.0, 1.0)), 13.0, side * 0.0095), "over the line in a moment"
      assert not wide.leaving(model(side * 0.012, 13.0, (-2.6, 1.0) if side > 0 else (-1.0, 2.6)), 13.0, side * 0.0095), "the line inside doesn't matter"

  def test_without_lines(self):
    wide = RunsWide()
    faint = model(0.02, 11.0, probs=(0.1, 0.1))
    assert room_ahead(faint, 11.0, 0.0) is None
    assert not wide.leaving(faint, 11.0, 0.016) and wide.leaving(faint, 11.0, 0.008)
    assert off_path(faint, 0.016) < OFF_PATH < off_path(faint, 0.008)
    assert not wide.leaving(messaging.new_message('modelV2').modelV2, 11.0, 0.0), "no path, nothing to leave"

  def test_slow_turn(self):
    wide, tight, steps = RunsWide(), model(0.08, 4.5), int(SLOW_SECONDS / DT_CTRL)
    said = [wide.slow_turn(tight, 4.5, 0.04, 1.0, True) for _ in range(steps + 5)]
    assert not any(said[:steps - 2]) and said[-1], "at the limit for a while and still far from what is asked"
    assert not wide.slow_turn(tight, 4.5, 0.04, 1.0, False), "a hand is there"
    assert not any(wide.slow_turn(tight, 4.5, 0.075, 1.0, True) for _ in range(2 * steps)), "nearly there"
    assert not any(wide.slow_turn(tight, 4.5, 0.04, 0.7, True) for _ in range(2 * steps)), "the motor has more to give"
    assert not any(wide.slow_turn(tight, 0.5, 0.04, 1.0, True) for _ in range(2 * steps)), "as good as standing"
    assert not any(wide.slow_turn(tight, 12.0, 0.04, 1.0, True) for _ in range(2 * steps)), "openpilot's own rule looks there"

  def says(self, path, v, curvature, seconds=1.0):
    wide = RunsWide()
    said = [wide.slow_turn(path, v, curvature, 1.0, True) for _ in range(int(seconds / DT_CTRL))]
    assert wide.on, "no error in it"
    return said[-1]

  def test_straight_road(self):
    """00000054 3:33, 13 mph: half a meter beside the middle after the driver's own turn"""
    for side in (1, -1):
      over = turns(5.86, side * 0.0199, (5.0, side * 2.5), (20.0, side * 3.0), (60.0, side * 2.0))
      assert straight_on(over) and not self.says(over, 5.86, side * 0.0092)
      assert not self.says(over, 5.86, side * 0.0092, 5.0), "nor later"
      assert self.says(over, STRAIGHT_BELOW + 0.1, side * 0.0092), "as before from 15 mph on"
      assert self.says(over, 5.86, side * -0.06), "the car gets off that path"
      over.orientation.z = []
      assert not straight_on(over) and self.says(over, 5.86, side * 0.0092), "not known"

  def test_real_turns_below_15(self):
    for side in (1, -1):
      for v in (2.0, 4.5, 6.6):
        for name, *path in (("corner", (15.0, 90.0)), ("bend of 50 m radius", (20.0, 23.0)), ("short bend", (6.0, 8.0), (60.0, 8.0)),
                            ("begins in 10 m", (10.0, 0.0), (20.0, 40.0)),
                            ("S, back after it", (8.0, 12.0), (20.0, -5.0)), ("the end of a corner", (8.0, 20.0))):
          there = turns(v, side * 0.05, *((at, side * angle) for at, angle in path))
          assert self.says(there, v, side * 0.025), (name, v, side)

  def test_a_turn_right_after_straight_road_is_told_at_once(self):
    wide = RunsWide()
    for _ in range(int(2 * SLOW_SECONDS / DT_CTRL)):
      assert not wide.slow_turn(turns(5.0, 0.05, (20.0, 2.0)), 5.0, 0.03, 1.0, True)
    assert wide.slow_turn(turns(5.0, 0.05, (20.0, 60.0)), 5.0, 0.03, 1.0, True)

  def test_a_hand_against_the_motor(self):
    """00000051 3:32: to the left is a positive torque of the hand and a negative curvature"""
    steps = int(SLOW_SECONDS / DT_CTRL)
    for side in (1, -1):
      wide, tight, fast = RunsWide(), model(side * 0.03, 8.0), model(side * 0.012, 13.0, (-1.0, 1.0))
      def drive(hand, seconds, wide=wide, tight=tight, side=side):
        said = []
        for _ in range(int(seconds / DT_CTRL)):
          wide.hand(hand * side, side * 0.03)
          said.append(wide.slow_turn(tight, 8.0, side * 0.018, 1.0, True))
        return said
      assert not any(drive(130.0, 3.0)), "it holds the wheel back"
      assert not any(drive(-60.0, HAND_FOR / 2)) and not wide.leaving(fast, 13.0, side * 0.0095), "and did a moment ago"
      after = drive(0.0, HAND_FOR / 2 + 1.0)
      assert not any(after[:int(HAND_FOR / 2 / DT_CTRL) + steps - 2])
      assert after[-1] and wide.leaving(fast, 13.0, side * 0.0095), "the hand has gone, and the turn doesn't work"
      assert drive(-130.0, 0.1)[-1], "a hand that helps is no reason to keep quiet"

  def test_off_is_upstream(self):
    Params().put_bool(PARAM, False, block=True)
    wide = RunsWide()
    assert wide.leaving(model(0.012, 13.0), 13.0, 0.012)
    assert not any(wide.slow_turn(model(0.08, 4.5), 4.5, 0.0, 1.0, True) for _ in range(500))

  def test_a_failure_is_upstream_too(self):
    wide = RunsWide()
    assert wide.leaving(None, 13.0, 0.0) and not wide.on
    wide = RunsWide()
    assert not wide.slow_turn(None, 5.0, 0.0, 1.0, True) and not wide.on
