import itertools
import unittest

from openpilot.cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.whiskers import start_behind
from openpilot.whiskers.start_behind import StartBehind


def lead(speed: float, accel: float = 1.0, distance: float = 5.0, present: bool = True):
  radar = log.RadarState()
  radar.leadOne.present, radar.leadOne.dRel, radar.leadOne.vLead, radar.leadOne.aLeadK = present, distance, speed, accel
  return radar.leadOne


class TestStartBehind(unittest.TestCase):
  def start(self, ahead, v: float = 0.0, model: float = 0.5, stop: bool = False, planned: float = 0.2, cruise: float = 2.0, most: float = 1.5,
            frames: int = 40) -> list[float]:
    """The plan of every frame, after a standstill"""
    rule = StartBehind(DT_MDL)
    rule.update(0.0, lead(0.0, 0.0), 0.0, True, -0.1, cruise, most)
    return [rule.update(v, ahead, model, stop, planned, cruise, most) for _ in range(frames)]

  def test_it_pulls_off_with_the_car_ahead(self):
    out = self.start(lead(3.0))
    assert out[-1] == 1.5
    assert all(b - a <= start_behind.JERK * DT_MDL + 1e-6 for a, b in itertools.pairwise([0.2, *out]))

  def test_only_when_everything_says_so(self):
    for name, out in {"held": self.start(lead(3.0), stop=True), "model": self.start(lead(3.0), model=-0.2), "calm": self.start(lead(3.0), most=0.0),
                      "stands": self.start(lead(0.2)), "slows": self.start(lead(3.0, accel=-1.0)), "no car": self.start(lead(3.0, present=False)),
                      "as fast": self.start(lead(2.0), v=2.0), "no room": self.start(lead(2.5, distance=3.6), v=2.0)}.items():
      assert out == [0.2] * len(out), name
    assert self.start(lead(3.0), planned=-0.5)[-1] == -0.5

  def test_no_more_than_the_others_allow(self):
    assert self.start(lead(3.0), cruise=0.6)[-1] == 0.6
    assert self.start(lead(3.0, accel=0.0))[-1] == start_behind.LEAD_PULLS  # it only creeps
    assert self.start(lead(3.0), planned=1.9)[-1] == 1.9                    # the plan wants more by itself

  def test_not_while_driving(self):
    rule = StartBehind(DT_MDL)
    assert [rule.update(4.0, lead(8.0, distance=20.0), 0.5, False, 0.2, 2.0, 1.5) for _ in range(20)] == [0.2] * 20

  def test_one_noisy_frame_is_no_start(self):
    rule = StartBehind(DT_MDL)
    out = [rule.update(0.0, lead(3.0 if k % 5 == 0 else 0.0), 0.5, False, 0.2, 2.0, 1.5) for k in range(50)]
    assert out == [0.2] * 50


if __name__ == "__main__":
  unittest.main()
