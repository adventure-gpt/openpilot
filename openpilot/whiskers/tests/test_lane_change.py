"""Lane changes without a nudge and for the route: what starts one, what holds it, and what must never happen."""
import random
import unittest

from opendbc.can.packer import CANPacker
from opendbc.car import Bus, structs
from opendbc.car.can_definitions import CanData
from opendbc.car.car_helpers import interfaces
from opendbc.car.honda.values import CAR as HONDA
from opendbc.car.hyundai.values import CAR as HYUNDAI, DBC, HyundaiFlags
from openpilot.cereal import log, messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.desire_helper import LANE_CHANGE_SPEED_MIN, DesireHelper
from openpilot.selfdrive.selfdrived.events import ET, EVENTS
from openpilot.whiskers.car_state import LCA_WATCHING, blind_spots_watched, has_blind_spot_sensors
from openpilot.whiskers.lane_change import (AUTO_SPEED_MIN, CLEAR_STEADY, LEFT, NONE, REQUEST_MORE, REQUEST_SECONDS, RIGHT, SETTLE_SECONDS, SIGNAL_STEADY,
                                            Guidance, LaneChangeAssist, LaneView, route_signals, turn_signals_supported)

State = log.LaneChangeState
OFF, PENDING, CHANGING = State.off, State.preLaneChange, State.laneChangeStarting
FAST, CITY = 65 * CV.MPH_TO_MS, 30 * CV.MPH_TO_MS
SETTINGS = ("WhiskersAutoLaneChange", "WhiskersRouteLaneChange", "WhiskersTurnSignals")



def car_params(name: str, fingerprint: dict[int, dict[int, int]], flags: int = 0):
  """CarParams as modeld reads them: made by the car's own interface, and through a message."""
  CP = interfaces[name].get_params(name, {bus: fingerprint.get(bus, {}) for bus in range(8)}, [], alpha_long=True, is_release=False, docs=False)
  CP.flags |= int(flags)
  return messaging.log_from_bytes(CP.to_bytes(), structs.CarParams)


SONATA = car_params(HYUNDAI.HYUNDAI_SONATA, {0: {0x58b: 8}})
SONATA_NO_SENSORS = car_params(HYUNDAI.HYUNDAI_SONATA, {})
# LKA steering, blinkers over CAN FD, blind spot sensors
CAN_SIGNAL = car_params(HYUNDAI.HYUNDAI_IONIQ_6, {0: {0x1ba: 32}, 1: {0x1ba: 32, 0x1cf: 8}, 2: {0x50: 16}, 5: {0x1ba: 32}, 6: {0x50: 16}},
                        HyundaiFlags.CANFD_ENABLE_BLINKERS)  # which upstream has code for, but sets for no car
CIVIC = car_params(HONDA.HONDA_CIVIC_2022, {})
EXIT = [True, True, True, False]  # lanes from left to right at a place where the outer one leaves the route


def model(left=True, right=True, left_edge=9.0, right_edge=9.0):
  """What the driving model sees: lines on both sides of the car's lane, and of the lanes beside it if there are any."""
  msg = messaging.new_message('modelV2').modelV2  # a builder, as modeld passes it
  msg.laneLines = [{'y': [y] * 33} for y in (-5.4, -1.8, 1.8, 5.4)]
  msg.laneLineProbs = [0.9 * left, 0.95, 0.95, 0.9 * right]
  msg.roadEdges = [{'y': [y] * 33} for y in (-left_edge, right_edge)]
  msg.roadEdgeStds = [0.3, 0.3]
  return msg


def car(signal=NONE, speed=FAST, torque=0.0, blind=(), brake=False, accel=0.0):
  return structs.CarState(vEgo=speed, aEgo=accel, leftBlinker=signal in (LEFT, "hazard"), rightBlinker=signal in (RIGHT, "hazard"),
                          brakePressed=brake, steeringPressed=torque != 0.0, steeringTorque=torque, leftBlindspot=LEFT in blind,
                          rightBlindspot=RIGHT in blind).as_reader()


class Nav:
  """The SubMaster modeld would pass, with an optional route."""
  def __init__(self, mtype="", modifier="", distance=0.0, motorway=True, guides=(), speed=FAST, text="Exit 12", watched=True,
               one_way=True, off_route=False):
    names = ('navInstruction', 'whiskersNavState', 'carState', 'whiskersCarState', 'whiskersRoad')
    self.valid = dict.fromkeys(names, bool(mtype)) | {'whiskersCarState': True, 'whiskersRoad': True}
    self.alive, self.logMonoTime = dict(self.valid), dict.fromkeys(names, 0)
    self.data = {'carState': car(speed=speed)}
    for name, values in (('navInstruction', {'maneuverType': mtype, 'maneuverModifier': modifier, 'maneuverDistance': distance, 'maneuverPrimaryText': text}),
                         ('whiskersNavState', {'motorway': motorway, 'offRoute': off_route, 'laneGuides': [{'distance': d, 'valid': v} for d, v in guides]}),
                         ('whiskersCarState', {'blindSpotsWatched': watched}), ('whiskersRoad', {'oneWay': one_way})):
      msg = messaging.new_message(name)
      setattr(msg, name, values)
      self.data[name] = getattr(msg.as_reader(), name)

  def __getitem__(self, name):
    return self.data[name]


class Case(OpenpilotTestCase):
  def assist(self, *settings, CP=SONATA, pause=0) -> LaneChangeAssist:
    params = Params()
    params.put("WhiskersSignalPause", pause, block=True)  # it decides from which speed on there are lane changes
    for name in SETTINGS:
      params.put_bool(name, name in settings, block=True)
    self.nav, self.model = Nav(), model()
    return LaneChangeAssist(CP, params)

  def run_for(self, a: LaneChangeAssist, seconds: float, carstate, active=True, prob=0.5):
    """Same inputs for a while; the states passed through."""
    states = []
    for _ in range(round(seconds / DT_MDL)):
      a.update(carstate, active, prob, self.model, self.nav)
      if not states or states[-1] != a.lane_change_state:
        states.append(a.lane_change_state)
    return states

  @staticmethod
  def message(a: LaneChangeAssist):
    msg = messaging.new_message('whiskersLaneChange').whiskersLaneChange
    a.fill(msg)
    return msg


class TestCars(unittest.TestCase):
  def test_what_each_car_can_do(self):
    can = {name: (has_blind_spot_sensors(CP), turn_signals_supported(CP))
           for name, CP in (("sonata", SONATA), ("no sensors", SONATA_NO_SENSORS), ("lka steering", CAN_SIGNAL), ("civic", CIVIC))}
    assert can == {"sonata": (True, False), "no sensors": (False, False), "lka steering": (True, True), "civic": (False, False)}

  def test_sonata_sensors_are_only_trusted_while_they_watch(self):
    CI = interfaces[SONATA.carFingerprint](SONATA)
    packer = CANPacker(DBC[SONATA.carFingerprint][Bus.pt])
    for status in (0, 1, LCA_WATCHING, 3, 1, LCA_WATCHING):
      for i in range(5):
        address, dat, bus = packer.make_can_msg("LCA11", 0, {"CF_Lca_Stat": status})
        CI.update([(i * 20_000_000, [CanData(address, dat, bus)])])
      assert blind_spots_watched(CI) == (status == LCA_WATCHING), status
    civic = interfaces[CIVIC.carFingerprint](CIVIC)
    assert not blind_spots_watched(civic)


class TestManyLanes(Case):
  """Three lanes, and the route leaves on the right."""
  def asks(self, guides, distance, left=True, right=True, left_edge=9.0, right_edge=9.0) -> str:
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
    self.nav = Nav("off ramp", "slight right", distance, guides=[(distance, guides)])
    self.model = model(left=left, right=right, left_edge=left_edge, right_edge=right_edge)
    self.run_for(a, 1.5, car())
    return str(self.message(a).routeRequest)

  def test_two_changes_are_asked_for_earlier(self):
    one_lane = [False, False, True]
    leftmost = {"left": False, "left_edge": 3.0}
    late, early = 0.9 * REQUEST_SECONDS * FAST, (REQUEST_SECONDS + 0.8 * REQUEST_MORE) * FAST
    assert self.asks(one_lane, late, **leftmost) == self.asks(one_lane, late) == RIGHT
    assert self.asks(one_lane, early, **leftmost) == RIGHT, "two lanes to go"
    assert self.asks(one_lane, early) == NONE, "one, as far as anybody can tell"
    assert self.asks(one_lane, (REQUEST_SECONDS + 1.5 * REQUEST_MORE) * FAST, **leftmost) == NONE

  def test_exit_with_two_lanes(self):
    leftmost = {"left": False, "left_edge": 3.0}
    late = 0.9 * REQUEST_SECONDS * FAST
    assert self.asks([False, True, True], late, **leftmost) == RIGHT, "from the leftmost lane it takes one"
    assert self.asks([False, True, True], late) == NONE, "from the middle none"
    assert self.asks([False, True, True], late, right=False, right_edge=3.0) == NONE


class TestSpeed(Case):
  def test_from_10_mph_with_the_pause_at_10(self):
    for pause, least in ((0, 20), (10, 10), (20, 20), (30, 20)):
      for mph in (9, 11, 19, 21):
        a = self.assist(pause=pause)
        self.run_for(a, 1.0, car(speed=mph * CV.MPH_TO_MS))
        states = self.run_for(a, 1.0, car(LEFT, speed=mph * CV.MPH_TO_MS))
        assert (PENDING in states) == (mph > least), (pause, mph)


class TestBlinkerOnly(Case):
  def test_signal_alone_changes_lanes(self):
    for side, desire in ((LEFT, log.Desire.laneChangeLeft), (RIGHT, log.Desire.laneChangeRight)):
      a = self.assist("WhiskersAutoLaneChange")
      self.run_for(a, 2.0, car())
      assert self.run_for(a, SIGNAL_STEADY - 0.1, car(side)) == [PENDING]
      assert self.message(a).armed and str(self.message(a).waitingFor) == "nothing"
      assert self.run_for(a, 0.3, car(side))[-1] == CHANGING
      assert a.desire == desire and self.message(a).assisted

  def test_a_tap_is_enough_and_one_signal_is_one_lane(self):
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    self.run_for(a, 1.5, car(LEFT))
    assert self.run_for(a, 2.0, car())[-1] == CHANGING  # the lamp goes out by itself after three flashes
    self.run_for(a, 1.0, car(), prob=0.0)
    assert a.lane_change_state == OFF
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    self.run_for(a, 4.0, car(LEFT))
    # still signaling after the change: upstream offers another one for a nudge, and nothing happens without it
    assert CHANGING not in self.run_for(a, 0.1, car(LEFT), prob=0.0)[1:]
    assert self.run_for(a, 60.0, car(LEFT), prob=0.0) == [PENDING] and not self.message(a).armed
    assert self.run_for(a, 0.1, car(LEFT, torque=1.0))[-1] == CHANGING

  def test_a_nudged_lane_change_uses_up_the_signal_too(self):
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    self.run_for(a, 0.3, car(RIGHT))
    assert self.run_for(a, 0.5, car(RIGHT, torque=-1.0))[-1] == CHANGING
    assert not self.message(a).assisted
    self.run_for(a, 1.0, car(RIGHT), prob=0.0)
    assert self.run_for(a, 4 * SETTLE_SECONDS, car(RIGHT)) == [PENDING]
    self.run_for(a, 0.5, car())
    assert self.run_for(a, 2.0, car(RIGHT))[-1] == CHANGING  # a new signal is a new request

  def test_a_signal_from_before_engaging_does_not_count(self):
    # such as when the driver engages while finishing a lane change by hand
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 5.0, car(LEFT), active=False)
    assert self.run_for(a, 4 * SETTLE_SECONDS, car(LEFT)) == [PENDING]
    self.run_for(a, 0.5, car())
    assert self.run_for(a, 2.0, car(LEFT))[-1] == CHANGING
    # nor one that was on while steering was interrupted
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    self.run_for(a, 0.5, car(LEFT))
    self.run_for(a, 0.5, car(LEFT), active=False)
    assert self.run_for(a, 4 * SETTLE_SECONDS, car(LEFT)) == [PENDING]
    # the nudge still works
    assert self.run_for(a, 0.5, car(LEFT, torque=1.0))[-1] == CHANGING

  def test_off_means_a_nudge(self):
    a = self.assist("WhiskersRouteLaneChange", "WhiskersTurnSignals")
    self.run_for(a, 2.0, car())
    assert self.run_for(a, 30.0, car(LEFT)) == [PENDING] and not self.message(a).armed

  def test_what_holds_it(self):
    held = {
      "blindSpot": (car(LEFT, blind=(LEFT,)), model()),
      "lane": (car(LEFT), model(left=False)),
      "speed": (car(LEFT, speed=AUTO_SPEED_MIN - 0.5), model()),
      "slowing": (car(LEFT, accel=-1.5), model()),
    }
    for reason, (carstate, view) in held.items():
      a = self.assist("WhiskersAutoLaneChange")
      self.run_for(a, 2.0, car())
      self.model = view
      assert self.run_for(a, 20.0, carstate) == [PENDING], reason
      msg = self.message(a)
      assert str(msg.waitingFor) == reason and not msg.armed
    # a blind spot on the other side holds nothing
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car(blind=(RIGHT,)))
    assert self.run_for(a, 2.0, car(LEFT, blind=(RIGHT,)))[-1] == CHANGING

  def test_it_goes_once_the_lane_has_been_clear_for_a_while(self):
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    self.run_for(a, 5.0, car(LEFT, blind=(LEFT,)))
    assert self.run_for(a, CLEAR_STEADY - 0.1, car(LEFT)) == [PENDING]
    assert self.run_for(a, 0.3, car(LEFT))[-1] == CHANGING

  def test_a_blink_of_the_lane_line_does_not_start_over(self):
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    seen, lost, edge = model(), model(left=False), model(left=False, left_edge=2.5)
    for _ in range(3):  # a line that comes and goes
      self.model = seen
      self.run_for(a, 0.1, car(LEFT))
      self.model = lost
      assert self.run_for(a, 0.2, car(LEFT)) == [PENDING] and self.message(a).armed
    self.run_for(a, 3.0, car(LEFT))
    assert a.lane_change_state == PENDING and str(self.message(a).waitingFor) == "lane", "gone for good, and never started without it"
    self.model = seen
    self.run_for(a, 0.5, car(LEFT))
    self.model = edge  # the end of the road counts at once
    self.run_for(a, DT_MDL, car(LEFT))
    assert str(self.message(a).waitingFor) == "lane"

  def test_shoulder_is_not_a_lane(self):
    for view in (model(right=False, right_edge=5.0), model(right=False, right_edge=2.4), model(right=True, right_edge=3.6)):
      a = self.assist("WhiskersAutoLaneChange")
      self.model = view
      self.run_for(a, 2.0, car())
      assert self.run_for(a, 20.0, car(RIGHT)) == [PENDING]
      assert self.run_for(a, 0.1, car(RIGHT, torque=-1.0))[-1] == CHANGING, "a nudge works as in upstream"

  def test_blind_spot_sensors_that_do_not_watch_need_the_nudge(self):
    a = self.assist("WhiskersAutoLaneChange")
    self.nav = Nav(watched=False)
    self.run_for(a, 2.0, car())
    assert self.run_for(a, 20.0, car(LEFT)) == [PENDING] and str(self.message(a).waitingFor) == "blindSpotSensors"
    assert self.run_for(a, 0.1, car(LEFT, torque=1.0))[-1] == CHANGING

  def test_left_only_where_nothing_can_be_oncoming(self):
    # signaling left on a country road to turn into a driveway must not move the car into the oncoming lane
    nav_two_way, silent, invalid = Nav(one_way=False), Nav(), Nav()
    silent.alive['whiskersRoad'] = invalid.valid['whiskersRoad'] = False
    for nav in (nav_two_way, silent, invalid):
      a = self.assist("WhiskersAutoLaneChange")
      self.nav = nav
      self.run_for(a, 2.0, car())
      assert self.run_for(a, 20.0, car(LEFT)) == [PENDING]
      assert str(self.message(a).waitingFor) == "oncoming" and not self.message(a).armed
      assert self.run_for(a, 0.1, car(LEFT, torque=1.0))[-1] == CHANGING, "the nudge still works"
      a = self.assist("WhiskersAutoLaneChange")
      self.nav = nav
      self.run_for(a, 2.0, car())
      assert self.run_for(a, 2.0, car(RIGHT))[-1] == CHANGING, "to the right nothing is oncoming"
    a = self.assist("WhiskersAutoLaneChange")
    self.nav = Nav("off ramp", "slight right", 5000.0, one_way=False)  # the route knows the highway too
    self.run_for(a, 2.0, car())
    assert self.run_for(a, 2.0, car(LEFT))[-1] == CHANGING

  def test_driver_cancels(self):
    for against in (car(LEFT, torque=-1.0), car(RIGHT), car("hazard"), car(torque=-1.0)):
      a = self.assist("WhiskersAutoLaneChange")
      self.run_for(a, 2.0, car())
      assert self.run_for(a, 2.5, car(LEFT))[-1] == CHANGING
      self.run_for(a, DT_MDL, against)
      assert a.lane_change_state != CHANGING and a.desire == log.Desire.none
      assert CHANGING not in self.run_for(a, 30.0, car(LEFT if against.leftBlinker else NONE)), "it doesn't try again"

  def test_steering_against_it_beforehand_holds_it(self):
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    assert self.run_for(a, 20.0, car(LEFT, torque=-1.0)) == [PENDING]

  def test_car_appearing_in_the_blind_spot(self):
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    self.run_for(a, SIGNAL_STEADY + 0.5, car(LEFT))
    assert a.lane_change_state == CHANGING
    self.run_for(a, DT_MDL, car(LEFT, blind=(LEFT,)))
    assert a.lane_change_state != CHANGING
    # once it is well under way, going back is no safer: as upstream, it finishes
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    self.run_for(a, SIGNAL_STEADY + 3.0, car(LEFT))
    assert self.run_for(a, 1.0, car(LEFT, blind=(LEFT,))) == [CHANGING]

  def test_nothing_without_steering_and_nothing_left_over(self):
    a = self.assist("WhiskersAutoLaneChange")
    assert self.run_for(a, 10.0, car(LEFT), active=False) == [OFF]
    a = self.assist("WhiskersAutoLaneChange")
    self.run_for(a, 2.0, car())
    self.run_for(a, 2.0, car(LEFT))
    assert self.run_for(a, DT_MDL, car(LEFT), active=False) == [OFF] and not a.assisted

  def test_signal_for_the_routes_turn_is_not_a_lane_change(self):
    a = self.assist("WhiskersAutoLaneChange")
    speed = AUTO_SPEED_MIN + 1
    self.nav = Nav("turn", "right", 180.0, motorway=False, speed=speed)
    self.run_for(a, 2.0, car(speed=speed))
    assert self.run_for(a, 10.0, car(RIGHT, speed=speed)) == [PENDING] and str(self.message(a).waitingFor) == "turn"
    a = self.assist("WhiskersAutoLaneChange")
    self.nav = Nav("turn", "right", 180.0, motorway=False, speed=speed)
    self.run_for(a, 2.0, car(speed=speed))
    assert self.run_for(a, 2.0, car(LEFT, speed=speed))[-1] == CHANGING, "the other way is a lane change"


class TestForTheRoute(Case):
  def test_asks_for_the_signal_and_goes(self):
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
    self.nav = Nav("off ramp", "slight right", 900.0, guides=[(900.0, [False, False, False, True])])
    self.run_for(a, 2.0, car())
    msg = self.message(a)
    assert (str(msg.routeRequest), str(msg.signalPrompt), str(msg.signalRequest), msg.forTurn) == (RIGHT, RIGHT, NONE, False)
    assert self.run_for(a, 20.0, car()) == [OFF], "never without the turn signal"
    assert self.run_for(a, SIGNAL_STEADY + 0.3, car(RIGHT))[-1] == CHANGING
    assert str(self.message(a).signalPrompt) == NONE

  def test_the_signal_for_a_turn(self):
    """Close to a turn of the route modeld takes the signal for that turn. Only a lane that the route needs comes before it."""
    for guides, state in (([(300.0, [False, True])], CHANGING), ([(300.0, [True])], OFF)):
      a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
      self.nav = Nav("turn", "right", 300.0, guides=guides, motorway=False, speed=CITY)
      self.run_for(a, 3.0, car(speed=CITY))
      a.signal_for_turn = True
      assert self.run_for(a, SIGNAL_STEADY + 0.3, car(RIGHT, speed=CITY))[-1] == state, guides

  def test_only_when_the_route_needs_it(self):
    lanes = [False, False, True, True]
    for nav in (Nav(), Nav("off ramp", "slight right", 3000.0), Nav("off ramp", "slight right", 100.0),  # too early, too late
                Nav("continue", "straight", 900.0), Nav("arrive", "right", 900.0), Nav("fork", "slight right", 900.0),
                Nav("off ramp", "slight right", 900.0, guides=[(900.0, lanes)])):  # already in a lane that works
      a = self.assist("WhiskersRouteLaneChange")
      self.nav = nav
      self.run_for(a, 3.0, car())
      assert str(self.message(a).routeRequest) == NONE, nav.data
      assert self.run_for(a, 10.0, car(RIGHT)) == [PENDING]

  def test_left_only_on_motorways(self):
    for motorway, wanted in ((True, LEFT), (False, NONE)):
      a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
      self.nav = Nav("off ramp", "slight left", 900.0, motorway=motorway)
      self.run_for(a, 3.0, car())
      assert str(self.message(a).routeRequest) == wanted

  def test_on_streets_the_route_has_to_know_the_lane_too(self):
    for guides, wanted in (((), NONE), ([(300.0, [True])], NONE), ([(300.0, [False, True])], RIGHT)):
      a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
      self.nav = Nav("turn", "right", 300.0, motorway=False, guides=guides, speed=CITY)
      self.run_for(a, 2.0, car(speed=CITY))
      assert str(self.message(a).routeRequest) == wanted, guides

  def test_the_nudge_confirms_it(self):
    a = self.assist("WhiskersRouteLaneChange")
    self.nav = Nav("off ramp", "slight right", 900.0)
    self.run_for(a, 2.0, car())
    assert str(self.message(a).signalPrompt) == RIGHT
    assert self.run_for(a, 8.0, car(RIGHT)) == [PENDING] and not self.message(a).armed
    assert CHANGING not in self.run_for(a, 0.5, car(RIGHT, torque=1.0))  # the other way
    self.run_for(a, 0.5, car(RIGHT))
    assert CHANGING not in self.run_for(a, 0.5, car(RIGHT, torque=-1.0, blind=(RIGHT,)))
    self.run_for(a, 0.5, car(RIGHT))
    assert self.run_for(a, 0.5, car(RIGHT, torque=-1.0))[-1] == CHANGING and not self.message(a).assisted

  def test_waits_for_an_earlier_exit(self):
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
    ours = (900.0, [False, False, False, True])
    self.nav = Nav("off ramp", "slight right", 900.0, guides=[(200.0, EXIT), ours])
    self.run_for(a, 3.0, car())
    assert str(self.message(a).signalPrompt) == NONE
    assert self.run_for(a, 10.0, car(RIGHT)) == [PENDING] and str(self.message(a).waitingFor) == "exit"
    self.nav = Nav("off ramp", "slight right", 690.0, guides=[(690.0, ours[1])])  # past it
    assert self.run_for(a, 1.5, car(RIGHT))[-1] == CHANGING

  def test_several_lanes_one_at_a_time(self):
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
    self.nav = Nav("off ramp", "slight right", 1000.0)
    self.run_for(a, 2.0, car())
    assert self.run_for(a, 2.0, car(RIGHT))[-1] == CHANGING
    self.run_for(a, 0.1, car(RIGHT), prob=0.0)
    assert a.lane_change_state == PENDING
    assert CHANGING not in self.run_for(a, SETTLE_SECONDS - 0.5, car(RIGHT), prob=0.0)
    assert CHANGING in self.run_for(a, 3.0, car(RIGHT))
    self.run_for(a, 0.1, car(RIGHT), prob=0.0)
    self.model = model(right=False, right_edge=5.0)  # in the outer lane now
    assert self.run_for(a, 20.0, car(RIGHT), prob=0.0)[-1] == PENDING and str(self.message(a).routeRequest) == NONE

  def test_driver_declines_until_the_next_maneuver(self):
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
    self.nav = Nav("off ramp", "slight right", 900.0)
    self.run_for(a, 2.0, car())
    assert str(self.message(a).routeRequest) == RIGHT
    self.run_for(a, 1.0, car(LEFT))
    self.run_for(a, 10.0, car())
    assert str(self.message(a).routeRequest) == NONE
    self.nav = Nav("off ramp", "slight right", 1000.0, text="Exit 13")
    self.run_for(a, 2.0, car())
    assert str(self.message(a).routeRequest) == RIGHT

  def test_a_missing_line_does_not_drop_the_request(self):
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange")
    self.nav = Nav("off ramp", "slight right", 900.0)
    self.run_for(a, 2.0, car())
    self.model = model(right=False)
    self.run_for(a, 0.2, car())
    assert str(self.message(a).signalPrompt) == RIGHT or a.request == RIGHT
    self.run_for(a, 1.0, car())
    assert a.request == NONE


class TestTurnSignals(Case):
  def drive_past_turn(self, a, distance=200.0, speed=CITY, lamp_works=True):
    """WhiskersPilot's request works the lamp, as on a car that supports it. Returns [(distance, request, prompt, lamp)]."""
    log_, lamp = [], NONE
    while distance > -40.0:
      self.nav = (Nav("turn", "right", distance, motorway=False, speed=speed, text="Main St") if distance > -20 else
                  Nav("continue", "straight", 900., text="Main St"))
      a.update(car(lamp, speed=speed), True, 0.0, self.model, self.nav)
      msg = self.message(a)
      log_.append((distance, str(msg.signalRequest), str(msg.signalPrompt), lamp, a.lane_change_state))
      # controlsd: a pending lane change keeps its lamp on, otherwise WhiskersPilot's request does
      wanted = NONE if not lamp_works else str(msg.signalRequest) if a.lane_change_state == OFF else a.change_side
      lamp = wanted
      distance -= speed * DT_MDL
    return log_

  def test_signals_for_a_turn_and_stops_after_it(self):
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange", "WhiskersTurnSignals", CP=CAN_SIGNAL)
    self.model = model(right=False, right_edge=4.0)
    for speed in (CITY, 15.0, AUTO_SPEED_MIN + 3):
      history = self.drive_past_turn(a, 400.0, speed)
      on = [d for d, _, _, lamp, _ in history if lamp == RIGHT]
      assert 60 < max(on) < 110 and min(on) > -25, (speed, max(on), min(on))
      assert history[-1][3] == NONE, "the lamp goes out"
      assert {state for *_, state in history} == {OFF}, "a turn's signal never becomes a lane change"
      assert {prompt for _, _, prompt, _, _ in history} == {NONE}

  def test_other_cars_get_a_reminder(self):
    a = self.assist("WhiskersTurnSignals")
    history = self.drive_past_turn(a, lamp_works=False)
    assert {request for _, request, *_ in history} == {NONE}
    asked = [d for d, _, prompt, *_ in history if prompt == RIGHT]
    assert asked and max(asked) < 110
    self.nav = Nav("turn", "right", 50.0, motorway=False, speed=CITY)
    self.run_for(a, 0.5, car(RIGHT, speed=CITY))
    assert str(self.message(a).signalPrompt) == NONE, "no reminder once the signal is on"

  def asked(self, a, nav, seconds=1.0, signal=NONE, speed=CITY) -> set[str]:
    self.nav, asked = nav, set()
    for _ in range(round(seconds / DT_MDL)):
      a.update(car(signal, speed=speed), True, 0.0, self.model, self.nav)
      asked.add(str(self.message(a).signalPrompt))
    return asked

  def test_no_reminder_for_a_turn_that_is_over(self):
    """Drive 23, 0:47, and drive 21, 4:11: he let WhiskersPilot drive again after the turn, and it asked for the signal for it"""
    for distance in (-14.0, -6.0, 5.0, 12.0):
      a = self.assist("WhiskersTurnSignals")
      assert self.asked(a, Nav("turn", "left", distance, motorway=False, speed=CITY)) == {NONE}, distance
    a = self.assist("WhiskersTurnSignals")
    nav = Nav("turn", "left", 40.0, motorway=False, speed=CITY, off_route=True)
    assert self.asked(a, nav) == {NONE}
    assert self.asked(a, Nav("turn", "left", 40.0, motorway=False, speed=CITY)) == {LEFT}
    assert self.asked(a, Nav("turn", "left", 8.0, motorway=False, speed=CITY)) == {LEFT}, "it stays until the turn"
    assert self.asked(a, Nav("turn", "left", -1.0, motorway=False, speed=CITY)) == {NONE}

  def test_no_reminder_right_after_the_signal(self):
    """Drive 21, 21:52: the signal of his lane change to the exit went out, and 0.1 s later it asked for it"""
    a = self.assist("WhiskersTurnSignals")
    assert self.asked(a, Nav("off ramp", "right", 400.0), 3.0, RIGHT, FAST) == {NONE}
    assert self.asked(a, Nav("off ramp", "right", 100.0), 3.0, NONE, FAST) == {NONE}
    assert self.asked(a, Nav("off ramp", "right", 900.0), 10.0, NONE, FAST) == {NONE}
    assert self.asked(a, Nav("off ramp", "right", 100.0), 1.0, NONE, FAST) == {RIGHT}
    a = self.assist("WhiskersTurnSignals")
    assert self.asked(a, Nav("turn", "right", 300.0, speed=CITY), 1.0, LEFT) == {NONE}
    assert self.asked(a, Nav("turn", "right", 40.0, speed=CITY)) == {RIGHT}, "a signal to the other side is none for this turn"

  def test_openpilots_own_lane_change_signal(self):
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange", "WhiskersTurnSignals", CP=CAN_SIGNAL)
    self.nav = Nav("off ramp", "slight right", 900.0)
    lamp, states, lamps = NONE, [], []
    for i in range(round(30 / DT_MDL)):
      since = i * DT_MDL
      if since > 8.0:
        self.model = model(right=False, right_edge=5.0)  # it is in the exit lane from here on
      a.update(car(lamp), True, 0.5 if since < 8.0 else 0.0, self.model, self.nav)
      lamp = str(self.message(a).signalRequest) if a.lane_change_state == OFF else a.change_side
      if not states or states[-1] != a.lane_change_state:
        states.append(a.lane_change_state)
      if not lamps or lamps[-1] != lamp:
        lamps.append(lamp)
    assert states == [OFF, PENDING, CHANGING, OFF] and lamps == [NONE, RIGHT, NONE], (states, lamps)

  def test_driver_signals_the_other_way(self):
    a = self.assist("WhiskersAutoLaneChange", "WhiskersRouteLaneChange", "WhiskersTurnSignals", CP=CAN_SIGNAL)
    self.nav = Nav("off ramp", "slight right", 900.0)
    self.run_for(a, 1.5, car())
    assert str(self.message(a).signalRequest) == RIGHT
    self.run_for(a, 0.2, car(LEFT))
    assert str(self.message(a).signalRequest) == NONE


class TestMessages(Case):
  class SM(dict):
    def __init__(self, alive=True, **fields):
      msg = messaging.new_message('whiskersLaneChange', valid=True)
      msg.whiskersLaneChange = fields
      super().__init__(whiskersLaneChange=msg.as_reader().whiskersLaneChange)
      self.data, self.alive, self.valid = self, {'whiskersLaneChange': alive}, {'whiskersLaneChange': True}

  def test_alerts(self):
    def alert(side, *args, **kwargs):
      name = {LEFT: log.OnroadEvent.EventName.preLaneChangeLeft, RIGHT: log.OnroadEvent.EventName.preLaneChangeRight}[side]
      a = EVENTS[name][ET.WARNING](SONATA, car(), self.SM(*args, **kwargs), False, 0, None)
      return a.alert_text_1, a.audible_alert
    prompt, silent = structs.CarControl.HUDControl.AudibleAlert.prompt, structs.CarControl.HUDControl.AudibleAlert.none
    upstream = "Steer Left to Start Lane Change Once Safe", silent
    assert alert(LEFT) == alert(LEFT, False, armed=True) == alert(LEFT, waitingFor="blindSpot") == upstream
    assert alert(LEFT, armed=True) == ("Changing Lanes Left Once Clear", silent)
    assert alert(RIGHT, signalPrompt=RIGHT) == ("Signal Right to Change Lanes", prompt)
    assert alert(RIGHT, signalPrompt=RIGHT, forTurn=True) == ("Signal Right for Your Turn", prompt)
    # WhiskersPilot's own idea, with its own signal: the driver should hear about it
    assert alert(RIGHT, armed=True, routeRequest=RIGHT, signalRequest=RIGHT) == ("Changing Lanes Right Once Clear", prompt)

  def test_signals_for_controlsd(self):
    assert route_signals(self.SM(signalRequest=LEFT)) == (True, False)
    assert route_signals(self.SM(signalRequest=RIGHT)) == (False, True)
    assert route_signals(self.SM()) == route_signals(self.SM(alive=False, signalRequest=LEFT)) == (False, False)


class TestInvariants(Case):
  def sequence(self, rng: random.Random, frames: int):
    """Hours of random driving, held for random times."""
    out, signal = [], NONE
    while len(out) < frames:
      if rng.random() < 0.5:  # a signal outlasts other things, also a whole lane change
        signal = rng.choice([NONE, NONE, LEFT, RIGHT, "hazard"])
      speed = rng.choice([5.0, 12.0, AUTO_SPEED_MIN - 1, AUTO_SPEED_MIN + 2, FAST])
      carstate = car(signal, speed, rng.choice([0.0, 0.0, 0.0, 1.0, -1.0]),
                     rng.choice([(), (), (LEFT,), (RIGHT,), (LEFT, RIGHT)]), rng.random() < 0.05, rng.choice([0.0, 0.0, -2.0]))
      nav = rng.choice([Nav(), Nav("off ramp", rng.choice(["slight left", "slight right"]), rng.uniform(-20, 1500), rng.random() < 0.5,
                                   [(rng.uniform(0, 1500), [rng.random() < 0.5 for _ in range(4)])], speed),
                        Nav("turn", rng.choice(["left", "right"]), rng.uniform(-20, 300), False, (), speed)])
      view = model(rng.random() < 0.8, rng.random() < 0.8, rng.choice([2.5, 9.0, 9.0]), rng.choice([2.5, 9.0, 9.0]))
      watched = rng.random() < 0.8
      nav.data['whiskersCarState'] = Nav(watched=watched)['whiskersCarState']
      nav.alive['whiskersCarState'] = watched or rng.random() < 0.5
      one_way = rng.random() < 0.7
      nav.data['whiskersRoad'] = Nav(one_way=one_way)['whiskersRoad']
      nav.valid['whiskersRoad'] = one_way or rng.random() < 0.5
      active, prob = rng.random() < 0.9, rng.choice([0.0, 0.5, 1.0])
      out += [(carstate, active, prob, view, nav)] * rng.randint(1, 100)
    return out

  def test_all_off_is_exactly_upstream(self):
    a, upstream = self.assist(), DesireHelper()
    for carstate, active, prob, view, nav in self.sequence(random.Random(1), 40000):
      a.update(carstate, active, prob, view, nav)
      upstream.update(carstate, active, prob)
      assert (a.lane_change_state, a.lane_change_direction, a.desire) == (upstream.lane_change_state, upstream.lane_change_direction, upstream.desire)

  def never(self, pause: int, least: float) -> int:
    starts = assisted = slow = 0
    for seed, CP in enumerate((SONATA, CAN_SIGNAL, SONATA_NO_SENSORS, CIVIC)):
      a = self.assist(*SETTINGS, CP=CP, pause=pause)
      signal, meant, spent = NONE, False, NONE
      for carstate, active, prob, view, nav in self.sequence(random.Random(seed), 100000):
        lamps = (carstate.leftBlinker, carstate.rightBlinker)
        now = {(True, False): LEFT, (False, True): RIGHT}.get(lamps, NONE)
        meant = active and (meant or now != signal)  # WhiskersPilot has been steering ever since this signal came on
        if not any(lamps) or (now != NONE and now != spent):
          spent = NONE
        signal, spent_before = now, spent
        before = a.lane_change_state
        a.update(carstate, active, prob, view, nav)
        if a.lane_change_state == CHANGING and before != CHANGING:
          spent = signal
        if a.lane_change_state != CHANGING or before == CHANGING:
          assert a.lane_change_state == CHANGING or a.desire == log.Desire.none
          continue
        starts += 1
        side = a.change_side
        slow += carstate.vEgo < LANE_CHANGE_SPEED_MIN
        assert active and carstate.vEgo >= least
        assert (carstate.leftBlinker, carstate.rightBlinker) == (side == LEFT, side == RIGHT), "only with the car's signal on"
        assert not (carstate.leftBlindspot if side == LEFT else carstate.rightBlindspot)
        nudged = carstate.steeringPressed and (carstate.steeringTorque > 0) == (side == LEFT)
        if a.assisted:
          assisted += 1
          assert meant, "not for a signal from before engaging"
          known = nav.valid['whiskersRoad'] and nav['whiskersRoad'].oneWay
          assert side == RIGHT or known or (nav['navInstruction'].maneuverType and nav['whiskersNavState'].motorway), "never into an oncoming lane"
          assert spent_before == NONE or a.request == side, "one signal, one lane, unless the route needs more"
          assert nav['whiskersCarState'].blindSpotsWatched and nav.alive['whiskersCarState']
          assert a.lanes.adjacent(side) and a.lanes.now[side] >= 1 and not carstate.brakePressed and not a._steers_against(carstate, side)
          if carstate.vEgo < AUTO_SPEED_MIN:  # only for the route, and to the left only where nothing can be oncoming
            assert nav['navInstruction'].maneuverType and Guidance.from_messages(nav).side == side
            assert side == RIGHT or nav['whiskersNavState'].motorway
        else:
          assert nudged
    assert starts > 100 and assisted > 30, (starts, assisted)
    return slow

  def test_what_never_happens(self):
    assert self.never(0, LANE_CHANGE_SPEED_MIN) == 0

  def test_what_never_happens_from_10_mph(self):
    """As it comes: the same rules, and only the least speed is another."""
    assert self.never(10, 10 * CV.MPH_TO_MS) > 0


class TestLaneView(unittest.TestCase):
  def test_counts(self):
    view = LaneView()
    for m, expected in ((model(), (1, 1)), (model(left=False, left_edge=2.5), (0, 1)), (model(right=False), (1, -1)),
                        (messaging.new_message('modelV2').modelV2, (-1, -1))):
      view.update(m)
      assert (view.now[LEFT], view.now[RIGHT]) == expected


if __name__ == "__main__":
  unittest.main()
