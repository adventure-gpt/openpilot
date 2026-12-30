"""One lost picture is a hiccup, not a fault (whiskers/lost_poses.py). tools/whiskers/lost_pictures.py replays it with recorded drives."""
import unittest
from pathlib import Path

import openpilot.cereal.messaging as messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.test import OpenpilotTestCase
from openpilot.tools.whiskers import lost_pictures
from openpilot.whiskers.lost_poses import LostPoses


class TestLostPoses(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.sm = messaging.SubMaster(['carState', 'extrinsicsCalibration', 'cameraOdometry'], poll='cameraOdometry')
    self.poses, self.t = LostPoses(), 100.0

  def step(self, pose: bool | None = True, car=True) -> bool:
    """A picture later. None: there was no pose"""
    self.t += 0.05
    messages = [messaging.new_message(s, valid=v) for s, v in (('carState', car), ('extrinsicsCalibration', True))]
    if pose is not None:
      messages.append(messaging.new_message('cameraOdometry', valid=pose))
    self.sm.update_msgs(self.t, [m.as_reader() for m in messages])
    self.poses.update(self.sm)
    return self.poses.all_valid(self.sm)

  def test_nothing_is_valid_before_a_good_pose(self):
    assert not self.poses.all_valid(self.sm)
    assert [self.step(p) for p in (None, False, False, True)] == [False, False, False, True]

  def test_one_bad_pose(self):
    assert self.step()
    assert self.step(None) and self.step(False) and self.step(None) and self.step()

  def test_two_in_a_row(self):
    assert self.step() and self.step(False)
    assert not self.step(False) and not self.step(None) and not self.step(False)
    assert self.step()

  def test_nothing_else_may_be_bad(self):
    assert self.step() and not self.step(car=False) and not self.step(False, car=False) and self.step()

  def test_both_processes_use_it(self):
    for name in ("calibrationd", "locationd"):
      text = (Path(BASEDIR) / f"openpilot/selfdrive/locationd/{name}.py").read_text()
      assert text.count("poses.update(sm)") == 1 == text.count("poses.all_valid(sm)"), name


class TestLostPictures(unittest.TestCase):
  def log(self):
    out = []
    for i in range(1200):
      for which in ("modelV2", "cameraOdometry", "carState"):
        m = messaging.new_message(which, valid=True)
        if which != "carState":
          getattr(m, which).frameId = 1000 + i
        out.append(m.as_reader())
    return out

  def test_taken_out_as_modeld_does(self):
    for row, times, every, most in ((1, 1, 0, 0.5), (2, 1, 0, 1.0), (3, 1, 0, 1.5), (1, 20, 3, 9.0)):
      out = lost_pictures.lose(self.log(), 600, row, times, every)
      poses = [m for m in out if m.which() == "cameraOdometry"]
      assert len(poses) == 1200 - row * times and sum(not m.valid for m in poses) == times
      share = max(m.modelV2.frameDropPerc for m in out if m.which() == "modelV2")
      assert most * 0.9 < share < most * 1.01, (row, times, share)
      assert (share > 1.0) == (row > 2 or times > 1), "from there on selfdrived says that the model lags"


if __name__ == "__main__":
  unittest.main()
