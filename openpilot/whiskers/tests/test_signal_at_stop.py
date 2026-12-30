"""Whether a turn signal is for a turn or a lane change. With real messages and upstream's state machine."""
from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.whiskers.route_turn import NoSignal
from openpilot.whiskers.signal_at_stop import PARAM, SignalAtStop
from openpilot.whiskers.tests.test_lane_change import model

PENDING, CHANGING = log.LaneChangeState.preLaneChange, log.LaneChangeState.laneChangeStarting


class FakeSM(dict):
  def __init__(self):
    super().__init__()
    self.updated, self.valid = {}, {}


class TestSignalAtStop(OpenpilotTestCase):
  def drive(self, kind="stopSign", mph=40.0, signal=80.0, a=0.0, faces=True, on=True, until=-60.0, nudge=None, route=False,
            planned=None, plans=True, slows_to=None, one_way=False, lanes=True):
    """Lane change states on the way past a stop, with the signal on from `signal` m before it."""
    Params().put_bool(PARAM, on, block=True)
    rule, helper, sm, states = SignalAtStop(Params()), DesireHelper(), FakeSM(), set()
    for name in ("whiskersNavState", "whiskersRoad"):
      sm[name], sm.valid[name] = getattr(messaging.new_message(name), name), False
    if one_way:
      road = messaging.new_message('whiskersRoad').whiskersRoad
      road.oneWay = True
      sm['whiskersRoad'], sm.valid['whiskersRoad'] = road, True
    beside = model() if lanes else model(right=False)
    helper.speed_min = 10 * CV.MPH_TO_MS
    d, v, frame = 200.0, mph * CV.MPH_TO_MS, 0
    while d > until:
      sm.updated['whiskersMapInfo'] = frame % 20 == 0
      if sm.updated['whiskersMapInfo']:
        msg = messaging.new_message('whiskersMapInfo')
        if d > -10:
          msg.whiskersMapInfo.stops = [{"distance": d, "kind": kind, "facesUs": faces}]
        sm['whiskersMapInfo'], sm.valid['whiskersMapInfo'] = msg.whiskersMapInfo, True
      sm.updated['whiskersSpeedPlan'] = planned is not None and (plans or frame < 10)
      if sm.updated['whiskersSpeedPlan']:
        msg = messaging.new_message('whiskersSpeedPlan')
        plan = msg.whiskersSpeedPlan
        if planned == "approach":
          plan.approach.stopping, plan.approach.stopDistance = 0.0 < d < 90.0 or not plans, max(d, 0.0) if plans else 1.0
        else:
          plan.seenStop.active, plan.seenStop.distance = 0.0 < d < 90.0, max(d, 0.0)
        sm['whiskersSpeedPlan'], sm.valid['whiskersSpeedPlan'] = plan, True
      if slows_to is not None and d < signal:
        a = -1.0 if v > slows_to * CV.MPH_TO_MS else 0.0
        v = max(v + a * DT_MDL, slows_to * CV.MPH_TO_MS)
      CS = messaging.new_message('carState').carState
      CS.vEgo, CS.aEgo, CS.rightBlinker = v, a, d < signal
      if nudge is not None and nudge > d > nudge - 5.0:
        CS.steeringPressed, CS.steeringTorque = True, -200.0
      sm['carState'] = CS
      turn = rule.update(sm, beside, route and 30.0 > d > 0.0, helper.lane_change_state == CHANGING)
      helper.update(NoSignal(CS) if turn else CS, True, 0.5)
      states.add(helper.lane_change_state)
      d, frame = d - v * DT_MDL, frame + 1
    return states

  def test_stop_sign(self):
    assert self.drive() == {log.LaneChangeState.off}, "all the way, also behind the corner"
    assert self.drive(nudge=40.0) == {log.LaneChangeState.off}
    assert PENDING in self.drive(on=False)
    assert PENDING in self.drive(faces=False), "it is the crossing road's"
    assert PENDING in self.drive(kind="yield")
    assert PENDING in self.drive(signal=150.0), "well before it, it is for the lane"

  def test_light(self):
    assert self.drive("signal", mph=22, signal=45) == {log.LaneChangeState.off}
    assert self.drive("signal", mph=35, signal=45, a=-1.5) == {log.LaneChangeState.off}
    assert PENDING in self.drive("signal", mph=40, signal=60), "past a green light at full speed"

  def test_stop_that_only_the_planner_knows(self):
    for planned in ("approach", "seen"):
      assert self.drive("yield", signal=55.0, planned=planned) == {log.LaneChangeState.off}, planned
      assert PENDING in self.drive("yield", signal=130.0, planned=planned)
    assert PENDING in self.drive("yield", signal=55.0, planned="approach", plans=False), "an old message says nothing"

  def test_speed(self):
    off = {log.LaneChangeState.off}
    assert self.drive("yield", mph=34, slows_to=12) == off, "slowing in town"
    assert PENDING in self.drive("yield", mph=34), "but not at a steady speed"
    assert PENDING in self.drive("yield", mph=34, slows_to=12, one_way=True), "in a jam"
    assert self.drive("yield", mph=14, lanes=False) == off, "no lane there"
    assert PENDING in self.drive("yield", mph=14), "there is one"
    assert self.drive("yield", mph=14, lanes=False, on=False) != off

  def test_lane_change_under_way_goes_on(self):
    assert CHANGING in self.drive(signal=150.0, nudge=130.0)

  def test_after_a_turn_of_the_route(self):
    assert self.drive("yield", signal=28.0, route=True) == {log.LaneChangeState.off}, "the signal that is still on behind it starts nothing"
