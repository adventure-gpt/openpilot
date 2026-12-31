"""Making room for a car from an on-ramp: merge_room.py, with real messages. The first scene is like drive 00000020, 22:24."""
import numpy as np

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers import slowdowns
from openpilot.whiskers.merge_room import JERK, MOST, SHED, MergeRoom
from openpilot.whiskers.tests.test_route_turn import FakeSM

MPH = 0.44704
OPENS_AT = 12.0  # s


class Highway:
  """20 Hz. We are in the right lane, a ramp joins at OPENS_AT and a car is on it"""
  def __init__(self, speed=67.0, other=49.0, ahead=62.0, gains=0.6, side=(6.6, 3.7), over=4.0, seen_at=OPENS_AT, opens=2.2, shoulder=2.8, on=True):
    self.v = self.set = speed * MPH
    self.other, self.gap, self.gains, self.side, self.over, self.seen_at = other * MPH, ahead, gains, side, over, seen_at
    self.opens, self.shoulder = opens, shoulder
    self.t = self.a = 0.0
    self.lead = self.signal = None
    self.sm, self.log = FakeSM(), []
    params = Params()
    params.put_bool("WhiskersMergeRoom", on, block=True)
    self.slowdowns = slowdowns.Slowdowns(sonata(), DT_MDL, params)
    self.slowdowns.sources = {k: s for k, s in self.slowdowns.sources.items() if k == "mergeRoom"}

  def step(self, driver=False):
    sm, there = self.sm, self.t >= self.seen_at
    sm.updated = dict.fromkeys(sm.updated, False)
    edge = 1.8 + self.shoulder + (self.opens if self.t > OPENS_AT - 1.0 else 0.0)
    msg = messaging.new_message('modelV2', valid=True)
    line = lambda y: log.XYZTData.new_message(x=[0.0, 100.0], y=[y] * 2, z=[0.0, 0.0], t=[0.0, 1.0])  # noqa: E731
    msg.modelV2.laneLines = [line(y) for y in (-5.4, -1.8, 1.8, 4.6)]
    msg.modelV2.laneLineProbs = [0.9, 0.98, 0.95, 0.05]
    msg.modelV2.roadEdges = [line(-9.0), line(edge)]
    msg.modelV2.position = line(0.0)
    msg.modelV2.position.x = (self.v * np.array(ModelConstants.T_IDXS)).tolist()
    msg.modelV2.position.y = [0.0] * len(ModelConstants.T_IDXS)
    sm.put('modelV2', msg)
    msg = messaging.new_message('carState', valid=True)
    msg.carState.vEgo, msg.carState.aEgo, msg.carState.rightBlinker = self.v, self.a, self.signal == "right"
    sm.put('carState', msg)
    msg = messaging.new_message('radarState', valid=True)
    if self.lead is not None:
      msg.radarState.leadOne.present, msg.radarState.leadOne.dRel = True, self.lead
    sm.put('radarState', msg)
    msg = messaging.new_message('radarTracks', valid=True)
    right = float(np.interp(self.t - self.seen_at, [0.0, self.over], self.side))
    if there and self.gap > 0.5:
      msg.radarTracks.points = [{"trackId": 7, "dRel": self.gap, "yRel": -right, "vRel": self.other - self.v}]
    sm.put('radarTracks', msg)
    planned = float(np.clip((self.set - self.v) * 0.3, -0.5, 0.6))
    if driver:
      self.slowdowns.reset(sm, self.v)
      accel = 0.0
    else:
      accel = self.slowdowns.update(sm, self.v, self.a, planned)
    self.log.append((self.t, self.v, planned, accel, self.slowdowns.slowed_by, self.gap))
    self.a += (accel - self.a) * DT_MDL / 0.3
    self.v += self.a * DT_MDL
    if there:
      self.other = min(self.other + self.gains * DT_MDL, max(self.other, 60 * MPH))
      self.gap += (self.other - self.v) * DT_MDL
    self.t += DT_MDL

  def drive(self, seconds, driver=lambda t: False):
    while self.t < seconds:
      self.step(driver(self.t))
    return self

  def acting(self):
    return [t for t, *_, by, _ in self.log if by == "mergeRoom"]

  def slowest(self):
    return min(v for _, v, *_ in self.log) / MPH


class TestMergeRoom(OpenpilotTestCase):
  def test_a_car_from_the_ramp(self):
    with_it, without = Highway().drive(24.0), Highway(on=False).drive(24.0)
    assert not without.acting() and with_it.acting()[0] - OPENS_AT < 1.5
    assert with_it.gap > 25.0 > without.gap + 10.0
    accels = np.array([accel for _, _, _, accel, _, _ in with_it.log])
    assert accels.min() >= -MOST - 1e-6 and np.diff(accels).min() >= -max(JERK) * DT_MDL - 1e-6
    assert 67.0 - with_it.slowest() < SHED / MPH + 1.0

  def test_it_speeds_up_again(self):
    road = Highway().drive(40.0)
    assert max(road.acting()) - min(road.acting()) < 14.0 and road.v > 66.0 * MPH

  def test_cars_that_need_no_room(self):
    for name, road in {"no ramp": Highway(opens=0.0), "always a lane there": Highway(shoulder=5.5), "stays out": Highway(side=(6.6, 6.6)),
                       "leaves": Highway(side=(3.2, 7.0)), "beside us": Highway(ahead=12.0), "as fast": Highway(other=66.0), "faster": Highway(other=72.0),
                       "brakes": Highway(gains=-2.5), "much slower and near": Highway(other=40.0, ahead=36.0), "in town": Highway(speed=35.0, other=25.0),
                       "long after the ramp": Highway(seen_at=OPENS_AT + 26.0)}.items():
      assert not road.drive(OPENS_AT + 40.0 if "long" in name else OPENS_AT + 9.0).acting(), name

  def test_not_while_we_leave_or_follow_a_nearer_car(self):
    signals, follows = Highway(), Highway()
    signals.signal, follows.lead = "right", 30.0
    assert not signals.drive(22.0).acting() and not follows.drive(22.0).acting()

  def test_the_driver_has_the_speed(self):
    """The ramp and the car are seen meanwhile, so it is there right after"""
    road = Highway().drive(24.0, driver=lambda t: t < OPENS_AT + 2.0)
    assert OPENS_AT + 2.0 <= road.acting()[0] < OPENS_AT + 2.3

  def test_a_new_plan_without_new_reports(self):
    source, sm = MergeRoom(sonata(), DT_MDL), FakeSM()
    for name in ('modelV2', 'carState', 'radarState', 'radarTracks'):
      sm.put(name, messaging.new_message(name), valid=False)
    sm.updated = dict.fromkeys(sm.updated, False)
    for _ in range(100):
      assert source.update(sm, 30.0, 0.0, 0.0) is None

  def test_the_log(self):
    road = Highway().drive(OPENS_AT + 3.0)
    message = messaging.new_message('whiskersSpeedPlan').whiskersSpeedPlan
    road.slowdowns.fill(message)
    assert str(message.slowedBy) == "mergeRoom" and message.mergeRoom.active and message.mergeRoom.why.startswith("car from the right")
    assert message.mergeRoom.accel < 0.0 and 0.0 < message.mergeRoom.speed < road.v
