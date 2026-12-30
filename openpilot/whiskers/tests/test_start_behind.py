import itertools
import unittest

from openpilot.cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.whiskers import start_behind
from openpilot.whiskers.start_behind import StartBehind


def lead(speed: float, accel: float = 1.0, distance: float = 5.0, present: bool = True, radar_sees: bool = False):
  radar = log.RadarState()
  radar.leadOne.present, radar.leadOne.dRel, radar.leadOne.vLead, radar.leadOne.aLeadK = present, distance, speed, accel
  radar.leadOne.radar = radar_sees
  return radar.leadOne


class TestStartBehind(unittest.TestCase):
  def start(self, ahead, v: float = 0.0, model: float = 0.5, stop: bool = False, planned: float = 0.2, cruise: float = 2.0, most: float = 1.5,
            frames: int = 40) -> list[float]:
    """The plan of every frame, after a standstill"""
    rule = StartBehind(DT_MDL)
    rule.update(0.0, lead(0.0, 0.0), 0.0, True, -0.1, cruise, most)
    return [rule.update(v, ahead, model, stop, planned, cruise, most) for _ in range(frames)]

  def test_it_pulls_off_with_the_car_ahead(self):
    out = self.start(lead(3.0, accel=2.0, distance=12.0))
    assert out[-1] == 1.5 + start_behind.WEAK_V[0] <= start_behind.MOST  # the car gives less than that at first
    assert self.rolls_on(5.5) == 1.5  # and none of that later
    assert all(b - a <= start_behind.JERK * DT_MDL + 1e-6 for a, b in itertools.pairwise([0.2, *out]))

  def rolls_on(self, v: float) -> float:
    rule = StartBehind(DT_MDL)
    rule.update(0.0, lead(0.0, 0.0), 0.0, True, -0.1, 2.0, 1.5)
    return [rule.update(v, lead(9.0, accel=2.0, distance=30.0), 0.5, False, 0.2, 2.0, 1.5) for _ in range(40)][-1]

  def test_the_stronger_push_needs_room_and_ends_early(self):
    """A car that stops again 3 to 5 s after it left made for hard braking otherwise"""
    near, far = (self.start(lead(3.0, accel=2.0, distance=d), frames=60)[-1] for d in (5.0, 12.0))
    assert 1.5 < near < far
    pulls = {v: self.start(lead(v + 1.0, accel=2.0, distance=20.0), v=v, planned=0.1, frames=60)[-1] for v in (2.0, 3.0, 3.5)}
    assert abs(pulls[3.5] - 1.0) < 1e-6 and pulls[3.5] < pulls[3.0] < pulls[2.0]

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


  def rolling(self, ahead, model: float = 0.4, model_stops: bool = False, planned: float = 0.02, stop: bool = True, frames: int = 20, most: float = 1.5):
    """The plan and whether the lead planner's standstill counts, with a car ahead that has just begun to roll"""
    rule = StartBehind(DT_MDL)
    rule.update(0.0, lead(0.0, 0.0), 0.0, True, -0.1, 2.0, most)
    return [(rule.update(0.0, ahead, model, stop, planned, 2.0, most, model_stops), rule.lets_go) for _ in range(frames)][-1]

  def test_the_standstill_does_not_come_back(self):
    """Drive 00000021, 36:25: the car ahead rolled with 0.6 mph and the model wanted to go, but the brake came back"""
    plan, lets_go = self.rolling(lead(0.3, 0.2, radar_sees=True))
    assert lets_go and plan == start_behind.MOVES_US

  def test_it_counts_the_speed_it_still_gains(self):
    """Close behind a car it can still stop from the speed it has, but not from the one it will have when the brakes answer"""
    close = lead(2.0, distance=4.7)
    assert self.start(close, v=1.0, planned=0.2, frames=60)[-1] < 1.0
    assert self.start(lead(2.0, distance=12.0), v=1.0, planned=0.2, frames=60)[-1] == 1.5

  def test_what_still_holds_it(self):
    for name, out in {"the model stops": self.rolling(lead(0.3, 0.2, radar_sees=True), model_stops=True),
                      "the model hesitates": self.rolling(lead(0.3, 0.2, radar_sees=True), model=0.1),
                      "only the camera": self.rolling(lead(0.3, 0.2)), "it stops again": self.rolling(lead(0.3, -0.1, radar_sees=True)),
                      "it stands": self.rolling(lead(0.1, 0.2, radar_sees=True)), "too close": self.rolling(lead(0.3, 0.2, 3.0, radar_sees=True)),
                      "a reason to brake": self.rolling(lead(0.3, 0.2, radar_sees=True), planned=-0.4),
                      "calm": self.rolling(lead(0.3, 0.2, radar_sees=True), most=0.0)}.items():
      assert not out[1] and out[0] <= 0.02, name


if __name__ == "__main__":
  unittest.main()
