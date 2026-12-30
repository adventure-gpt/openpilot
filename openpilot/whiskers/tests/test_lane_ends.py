"""Making room where our own lane ends and a car is beside us: lane_ends.py, with real messages. The first test is what happened on 2026-12-30."""
import numpy as np

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers import slowdowns
from openpilot.whiskers.lane_ends import GENTLE, GONE, JERK, PATIENCE, SHED, LaneEnds, Narrowing
from openpilot.whiskers.tests.test_route_turn import FakeSM

MPH = 0.44704
# 0x20, 70:48 to 71:02 every half second: the left and the right line, and the certainty of both
LEFT = [2.1, 2.0, 2.1, 2.0, 2.4, 2.4, 2.4, 2.0, 2.1, 2.0, 1.9, 1.9, 1.7, 1.8, 1.8, 1.6, 1.7, 1.7, 1.5, 1.5, 1.3, 1.4, 1.2, 1.3, 1.6, 2.9, 2.7, 3.3, 3.0]
RIGHT = [-1.7, -1.8, -1.8, -1.9, -1.9, -1.9, -1.9, -1.9, -1.9, -1.9, -1.8, -1.8, -1.8, -1.7, -1.7, -1.7, -1.6, -1.6, -1.6, -1.5, -1.5, -1.4, -1.3, -1.3, -1.3,
         -1.3, -1.2, -1.2, -1.4]
SURE = [.99, .99, .99, .97, .35, .34, .34, .41, .53, .91, .98, .99, .97, .99, .98, .99, .98, .97, .99, .95, .98, .90, .96, .68, .19, .43, .51, .73, .29]


VAN = {"other": 72.5, "other_at": -22.0 - 8.2 * 7.5 * MPH}


class Road:
  """20 Hz: our car, the lines of its lane, and one car beside or behind that keeps its speed"""
  def __init__(self, lines, speed=65.0, other=72.0, other_at=-14.0, side="left", on=True):
    self.lines, self.v, self.set, self.other, self.gap, self.side = lines, speed * MPH, speed * MPH, other * MPH, other_at, side
    self.t = self.a = 0.0
    self.sm, self.log = FakeSM(), []
    self.sm.alive = dict.fromkeys(slowdowns.SERVICES, False)
    params = Params()
    params.put_bool("WhiskersLaneEnds", on, block=True)
    self.slowdowns = slowdowns.Slowdowns(sonata(), DT_MDL, params)

  def beside(self) -> bool:
    return -22.0 < self.gap < -0.8  # its rear against our front bumper. Worked back from when the radar first had the van, 5 m ahead at 71:03.2

  def step(self, driver=False):
    sm = self.sm
    sm.updated = dict.fromkeys(sm.updated, False)
    left, right, sure = self.lines(self.t)
    msg = messaging.new_message('modelV2', valid=True)
    msg.modelV2.laneLines = [log.XYZTData.new_message(x=[0.0, 50.0], y=[-float(y)] * 2, z=[0.0, 0.0], t=[0.0, 1.0])
                              for y in (left + 3.6, left, right, right - 3.0)]
    msg.modelV2.laneLineProbs = [0.8, sure, sure, 0.01]
    msg.modelV2.position.x = (self.v * np.array(ModelConstants.T_IDXS)).tolist()
    sm.put('modelV2', msg)
    msg = messaging.new_message('carState', valid=True)
    msg.carState.vEgo, msg.carState.aEgo = self.v, self.a
    msg.carState.leftBlindspot, msg.carState.rightBlindspot = self.beside() and self.side == "left", self.beside() and self.side == "right"
    sm.put('carState', msg)
    msg = messaging.new_message('radarTracks', valid=True)
    if self.gap > 2.0:
      msg.radarTracks.points = [{"trackId": 1, "dRel": self.gap, "yRel": 3.4 if self.side == "left" else -3.4, "vRel": self.other - self.v}]
    sm.put('radarTracks', msg)
    planned = float(np.clip((self.set - self.v) * 0.5, -1.2, 0.8))
    if driver:
      self.slowdowns.reset(sm)
      accel = 0.0
    else:
      accel = self.slowdowns.update(sm, self.v, self.a, planned)
    self.log.append((self.t, self.v, planned, accel, self.slowdowns.slowed_by, self.gap))
    self.a += (accel - self.a) * DT_MDL / 0.3
    self.v += self.a * DT_MDL
    self.gap += (self.other - self.v) * DT_MDL
    self.t += DT_MDL

  def drive(self, seconds, driver=lambda t: False):
    while self.t < seconds:
      self.step(driver(self.t))
    return self

  def acting(self):
    return [t for t, *_, by, _ in self.log if by == "laneEnds"]


def recorded(t):
  i = min(int(t / 0.5), len(LEFT) - 1)
  return LEFT[i], RIGHT[i], SURE[i]


def ending(at=6.0, over=8.0, by=1.4, sure=0.97):
  """A lane of 3.7 m that gets narrower from `at` on"""
  return lambda t: (1.85 - by / 2 * np.clip((t - at) / over, 0, 1), -1.85 + by / 2 * np.clip((t - at) / over, 0, 1), sure)


def lane_changes(t):
  """To the right, 3.7 m in 4 s: the lines go by, and then the next ones are ours"""
  over = 0.925 * (t % 8) if t % 8 < 4 else 3.7
  over -= 3.7 * (over > 1.85)
  return 1.85 + over, -1.85 + over, 0.97


class TestLaneEnds(OpenpilotTestCase):
  def test_the_van(self):
    # it came into the blind spot 8.2 s after the start of the numbers. The driver braked after 12.9 s, and it was past after 14.1
    road, lazy = Road(recorded, **VAN).drive(20.0), Road(recorded, **VAN, on=False).drive(20.0)
    first = road.acting()[0]
    assert 8.2 < first < 10.5, f"at least 2 s before the driver did, not {first:.1f} s"
    past = [next(t for t, *_, gap in r.log if gap > -0.8) for r in (road, lazy)]
    assert past[0] < 14.2 < past[1] and not lazy.acting(), past
    assert min(accel for _, _, _, accel, *_ in road.log) >= -GENTLE - 1e-6 and min(v for _, v, *_ in road.log) > 65 * MPH - SHED - 0.6
    assert road.log[-1][1] > 63 * MPH, "and then it goes back to the set speed"

  def test_with_the_foot_on_the_gas(self):
    road = Road(recorded, **VAN).drive(20.0, driver=lambda t: 8.5 < t < 11.8)
    assert 11.8 <= road.acting()[0] < 11.9, "it has watched the lane meanwhile, but does nothing against the driver"

  def test_only_with_somebody_there(self):
    assert not Road(ending(), other_at=-300.0).drive(25.0).acting()
    for side in ("left", "right"):
      assert Road(ending(), side=side, other=66.0, other_at=-8.0).drive(25.0).acting(), side

  def test_only_when_it_narrows(self):
    same = {"other": 65.0, "other_at": -5.0}  # beside us all the time
    assert Road(ending(), **same).drive(20.0).acting()
    assert not Road(ending(by=0.4), **same).drive(25.0).acting(), "a bit"
    assert not Road(lambda t: (1.45, -1.45, 0.97), **same).drive(25.0).acting(), "narrow all along"
    assert not Road(ending(sure=0.6), **same).drive(25.0).acting(), "uncertain lines"
    assert not Road(ending(over=0.1), **same).drive(25.0).acting(), "a line that jumps"
    assert not Road(ending(), speed=30.0, other=30.0, other_at=-5.0).drive(25.0).acting(), "in town"
    assert not Road(lane_changes, **same).drive(25.0).acting()

  def test_not_beside_one_that_falls_back(self):
    road = Road(ending(), other=61.0, other_at=20.0).drive(25.0)
    assert any(-22 < gap < 0 and 10 < t < 18 for t, *_, gap in road.log) and not road.acting(), "easing off would keep it there"

  def test_gentle_and_not_for_ever(self):
    road = Road(ending(), other=60.0, other_at=-5.0)
    road.other = property  # stays beside us whatever we do
    while road.t < 40.0:
      road.gap, road.other = -5.0, road.v
      road.step()
    acting = road.acting()
    assert acting[-1] - acting[0] < PATIENCE + 2.0 and min(v for _, v, *_ in road.log) > 65 * MPH - SHED - 0.6
    accel = np.array([accel for _, _, _, accel, *_ in road.log])
    assert np.abs(np.diff(accel)).max() <= max(JERK) * DT_MDL + 1e-6, "no jolt, on or off"
    assert accel.max() <= 0.8

  def test_gone_a_moment_longer(self):
    road = Road(ending(), other=70.0, other_at=-40.0).drive(30.0)
    past = next(t for t, *_, gap in road.log if gap > -0.8)
    slower = [t for t, _, _, accel, by, _ in road.log if by == "laneEnds" and accel <= 0.01]
    assert past + GONE - 0.1 < slower[-1] < past + GONE + 0.2, "it doesn't speed up until then"

  def test_message(self):
    road = Road(ending(), other=65.0, other_at=-5.0)
    while not road.acting():
      road.step()
    message = messaging.new_message('whiskersSpeedPlan').whiskersSpeedPlan
    road.slowdowns.fill(message)
    assert str(message.slowedBy) == "laneEnds" and message.laneEnds.active and "car on the left" in message.laneEnds.why

  def test_nothing_known(self):
    source, sm = LaneEnds(sonata(), DT_MDL), FakeSM()
    for name in ('modelV2', 'carState', 'radarTracks'):
      sm.put(name, messaging.new_message(name), valid=False)
    assert source.update(sm, 29.0, 0.0, 0.5) is None
    lane = Narrowing()
    assert not any(lane.update(DT_MDL, float("nan"), -1.8, 0.99) for _ in range(400))
