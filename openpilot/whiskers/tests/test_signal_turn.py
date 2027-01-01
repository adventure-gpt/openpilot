"""A turn that the driver signals, without a route: which road of the map it is, and the slowdown for it. With real messages, in a closed loop."""
from openpilot.cereal import messaging
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import road_ahead
from openpilot.whiskers.route_turn import LEFT, RIGHT
from openpilot.whiskers.signal_turn import EXIT_UNSURE, SignalExit, SignalTurn
from openpilot.whiskers.tests.test_mapinfo import MapTestCase, Town, crossroads
from openpilot.whiskers.tests.test_route_turn import Drive, through
from openpilot.whiskers.tests.test_steering_torque import car_params


class Street(Drive):
  """No route. roads: (m beyond the crossing at `at`, degrees to the right, a driveway)"""
  def __init__(self, roads=((0.0, 90.0, False), (0.0, -90.0, False)), on_route=False, motorway=False, changing=False, until=None, **kwargs):
    super().__init__(**kwargs)
    self.roads, self.on_route, self.motorway, self.changing, self.until = roads, on_route, motorway, changing, until
    self.nav_valid = False

  def messages(self):
    super().messages()
    middle = self.at + 10.0 - self.x
    if self.sm.updated['whiskersMapInfo']:
      msg = messaging.new_message('whiskersMapInfo', valid=self.map_valid)
      info = msg.whiskersMapInfo
      info.onRoute, info.motorway = self.on_route, self.motorway
      info.branches = [{"distance": middle + d, "heading": h, "service": s} for d, h, s in sorted(self.roads) if middle + d > 0]
      self.sm.put('whiskersMapInfo', msg, self.map_valid)
    if self.until is not None and self.at - self.x < self.until:  # the signal is off again
      msg = self.sm['carState'].as_builder()
      msg.leftBlinker = msg.rightBlinker = False
      self.sm['carState'] = msg.as_reader()
    if self.changing:
      msg = messaging.new_message('modelV2')
      msg.modelV2 = self.sm['modelV2'].as_builder()
      msg.modelV2.meta.laneChangeState = 'laneChangeStarting'
      self.sm.put('modelV2', msg)


def drive(**kwargs) -> Street:
  street = Street(**{"signal": 140.0, "at": 200.0} | kwargs)
  through(street, SignalTurn(car_params(), DT_MDL))
  return street


class TestSignalTurn(OpenpilotTestCase):
  def test_in_time(self):
    for side in (LEFT, RIGHT):
      for speed in (9.0, 13.0, 15.5):
        street = drive(side=side, speed=speed, plans=30.0)
        assert street.speed_at(0.0) < 6.5, (speed, street.speed_at(0.0))
        assert min(v for _, v, *_ in street.log) > 3.0, "never as good as standing"
        assert min(wish for _, wish in street.slowed) > -2.0
        assert street.speed_at(-70.0) > 6.0, "and away again after it"

  def test_not_asked_for(self):
    for name, change in {"no signal": {"signal": 0.0}, "no road there": {"roads": ((0.0, -90.0, False),)}, "a fork": {"roads": ((0.0, 25.0, False),)},
                         "a route": {"on_route": True}, "motorway": {"motorway": True}, "lane change": {"changing": True, "until": 90.0},
                         "too close": {"signal": 25.0}, "over before it counts": {"until": 135.0}}.items():
      street = drive(speed=15.0, **change)
      assert not street.slowed, name

  def test_a_nudge_before_the_corner(self):
    """openpilot takes the signal and a hand on the wheel for a lane change, as long as the signal is on"""
    street = drive(speed=13.0, changing=True, signal=160.0)
    assert street.speed_at(0.0) < 6.5, street.speed_at(0.0)

  def test_he_changes_his_mind(self):
    street = drive(speed=15.0, until=60.0)
    late = [d for d, wish in street.slowed if d < 30.0]
    assert street.slowed and not late, "without the signal it lets go"
    assert street.speed_at(0.0) > 8.0

  def test_drives_past(self):
    """He signals for longer than that, and goes on straight: held back only as far as the crossing"""
    street = drive(speed=12.0, roads=((0.0, 90.0, False),), plans=0.0)
    assert min(d for d, wish in street.slowed if wish < 0.3) > -50.0
    assert street.speed_at(-75.0) > 7.0

  def test_the_signal_is_for_one_turn(self):
    """Drive 4c, 2:38: 3 s after his left turn the signal was still on, and the car braked for the next street on the left"""
    # the model's path has the second turn; m of the first one with a radius of 15 m; whether the map has that one, too
    for path, turns, mapped, slows in ((0.0, 20.0, False, False), (0.0, 8.0, True, False), (0.0, 0.0, True, True), (80.0, 20.0, False, True)):
      for side in (LEFT, RIGHT):
        roads = ((0.0, side * 90.0, False),) + (((-160.0, side * 52.0, False),) if mapped else ())
        street = Street(side=side, at=200.0, signal=195.0, plans=path, speed=10.0, roads=roads)
        source = SignalTurn(car_params(), DT_MDL)
        messages = street.messages

        def turning(street=street, side=side, messages=messages, turns=turns):
          messages()
          msg = messaging.new_message('controlsState')
          msg.controlsState.curvature = side / 15.0 if 30.0 < street.x < 30.0 + turns else 0.0  # 76 or 30 degrees
          street.sm.put('controlsState', msg)

        street.messages = turning
        while street.x < street.at:
          street.step(source)
        assert bool([d for d, wish in street.slowed if d < 140.0 and wish < -0.3]) == slows, (path, turns, mapped, side)

  def test_set_right_behind_it(self):
    """Drive 35, 2:33: he took it himself, the signal is off, and at 30 mph he presses Set while the map still has the car in the turn"""
    street, source = Street(at=200.0, signal=80.0, until=-5.0, speed=11.0, roads=((0.0, 90.0, False),)), SignalTurn(car_params(), DT_MDL)
    street.x, street.set = 110.0, 18.0
    while street.x < street.at + 80.0:
      street.step(source, gas=street.x < street.at + 8.0)
    assert not [wish for d, wish in street.slowed if d < -8.0]

  def test_which_road(self):
    street = drive(speed=13.0, roads=((-60.0, 90.0, True), (0.0, 90.0, False)))
    assert street.speed_at(45.0) > 9.0 and street.speed_at(0.0) < 6.5, "the street, not the driveway before it"
    street = drive(speed=13.0, roads=((0.0, 90.0, True),))
    assert street.speed_at(0.0) < 6.5, "a driveway, if there is nothing else"
    street = drive(speed=15.0, signal=90.0, roads=((-45.0, 90.0, False), (0.0, 90.0, False)))
    assert street.speed_at(45.0) > 10.0 and street.speed_at(0.0) < 7.0, "one that he can't mean any more"

  def test_gas(self):
    street, source = Street(at=200.0, signal=140.0, speed=13.0), SignalTurn(car_params(), DT_MDL)
    while street.x < street.at + 60.0:
      street.step(source, gas=20.0 < street.at - street.x < 60.0)
    assert street.speed_at(0.0) > 8.0, "his gas says that it was too slow"


class Highway(Street):
  """An exit to the right that begins at `fork` m before `at`, where its curve begins. exits: he takes it"""
  def __init__(self, exits=True, right=True, fork=150.0, radius=60.0, outer=True, **kwargs):
    super().__init__(**{"at": 400.0, "speed": 27.0, "plans": 100.0, "motorway": True} | kwargs)
    self.exits, self.right, self.fork, self.curve_radius, self.outer = exits, right, fork, radius, outer

  def messages(self):
    super().messages()
    msg = messaging.new_message('modelV2')
    msg.modelV2 = self.sm['modelV2'].as_builder()
    model, far = msg.modelV2, 4.6 if self.outer else 8.2
    model.laneLineProbs, model.roadEdgeStds = [0.9, 0.9, 0.9, 0.1 if self.outer else 0.9], [0.3, 0.3]
    model.roadEdges = [{"y": [-9.0] * 33}, {"y": [far] * 33}]
    self.sm.put('modelV2', msg)
    if not self.sm.updated['whiskersMapInfo']:
      return
    curve_at, fork = self.at - self.x, self.at - self.x - self.fork
    curve = {"start": curve_at, "end": curve_at + 100.0, "radius": self.curve_radius, "heading": 90.0}
    msg = messaging.new_message('whiskersMapInfo', valid=True)
    info = msg.whiskersMapInfo
    behind = fork < -80.0  # the map notices it some 3 s later
    info.motorway, info.onRoute = not (behind and self.exits), self.on_route
    if behind and self.exits:
      info.onRamp, info.curves = True, [curve] if curve_at > -100.0 else []
    elif 0.0 < fork < 400.0:
      info.exits = [{"distance": fork, "right": self.right, "curves": [curve]}]
    self.sm.put('whiskersMapInfo', msg)


def highway(signal=280.0, **kwargs) -> Highway:
  car = Highway(signal=signal, **kwargs)
  through(car, SignalExit(car_params(), DT_MDL))
  return car


class TestSignalExit(OpenpilotTestCase):
  def test_in_time(self):
    """His exit of drive 1f, 24:35: 60 mph, the signal 200 m before the ramp, and then a curve for 36"""
    car = highway(signal=350.0, radius=126.0, fork=104.0)
    assert 15.0 < car.speed_at(5.0) < 18.5, car.speed_at(5.0)
    assert min(wish for _, wish in car.slowed) > -1.6
    assert max(d for d, _ in car.slowed) > 200.0

  def test_not_asked_for(self):
    for name, change in {"no signal": {"signal": 0.0}, "the other side": {"right": False}, "a route": {"on_route": True}}.items():
      assert not highway(**change).slowed, name

  def test_a_lane_change_before_an_exit(self):
    """Drives 1d, 13:46 and 51:26: 3 and 4.4 s of signal, off again well before the ramp"""
    assert not highway(signal=400.0, until=320.0, exits=False, at=600.0).slowed, "not even close to it"
    car = highway(signal=280.0, until=200.0, exits=False)
    assert car.log[-1][1] > 24.0 and min((wish for d, wish in car.slowed if d < 130.0), default=0.0) > -0.7, "over as soon as the signal is"

  def test_from_another_lane(self):
    """Signaled for a lane change right before an exit, 65 mph: from the outermost lane that would cost 10 mph"""
    for until in (164.0, 104.0, 74.0):  # m before the curve, 104 of them behind the beginning of the ramp
      assert not highway(signal=until + 116.0, until=until, exits=False, outer=False, speed=29.0, fork=104.0, radius=126.0, at=900.0, plans=0.0).slowed, until

  def test_an_exit_from_another_lane(self):
    """It waits for the map, and then slows down for what is left of the ramp"""
    car = highway(signal=400.0, outer=False, fork=250.0)
    assert car.slowed and max(d for d, _ in car.slowed) < 250.0 - 80.0

  def test_signaled_too_late(self):
    """Drive 20, 77:14: a signal 1 s before a ramp that he passes, on for longer than that"""
    assert not highway(signal=170.0, exits=False).slowed

  def test_stays_on_the_highway(self):
    """With the signal on past the ramp, the map takes it back"""
    car = highway(signal=500.0, exits=False, plans=0.0, at=600.0, fork=350.0)
    fork = 350.0
    late = [wish for d, wish in car.slowed if d < fork - EXIT_UNSURE - 60.0]  # with its next message, and then it eases off
    assert min(late, default=0.0) > -0.3

  def test_after_his_gas(self):
    car, source = Highway(signal=350.0), SignalExit(car_params(), DT_MDL)
    while car.x < car.at:
      car.step(source, gas=120.0 < car.at - car.x < 260.0)  # held over the beginning of the ramp
    assert min(wish for d, wish in car.slowed if d < 110.0) < -0.8, "it has seen meanwhile that he took the exit"


class TestBranches(MapTestCase):
  def test_crossing(self):
    ahead = self.car(crossroads()).drive(0, 100)
    assert [(round(b.distance), round(b.heading), b.service) for b in sorted(ahead.branches, key=lambda b: b.heading)] == \
           [(300, -90, False), (300, 90, False)]

  def test_driveway_and_one_way(self):
    town = Town()
    town.road((0, 0), (0, 200), (0, 300), (0, 800), name="Main Street")
    town.road((0, 200), (60, 200), highway="service")
    town.road((-150, 300), (0, 300), name="Elm Street", oneway="yes")  # comes out onto ours: nobody may turn into it
    ahead = self.car(town).drive(0, 50)
    assert (150, 90, True) in [(round(b.distance), round(b.heading), b.service) for b in ahead.branches]
    assert not [b for b in ahead.branches if abs(b.distance - 250) < 20], "one way against us"

  def test_reach(self):
    car = self.car(crossroads())
    assert not car.drive(0, 300, 180.0).branches, "driving away from it"

  def test_how_far(self):
    town = Town()
    town.road((0, 0), (0, 600), (0, 900), name="Main Street")
    town.road((0, 600), (200, 600), name="Oak Avenue")
    assert not self.car(town).drive(0, 550 - road_ahead.BRANCH_REACH).branches
    assert len(self.car().drive(0, 650 - road_ahead.BRANCH_REACH).branches) == 1


class TestExits(MapTestCase):
  def town(self) -> Town:
    town = Town()
    town.road((0, 0), (0, 500), (0, 1500), highway="motorway", oneway="yes", ref="I 95")
    town.road((0, 500), (40, 650), (60, 800), (160, 860), (400, 860), highway="motorway_link", oneway="yes")
    return town

  def test_exit(self):
    car = self.car(self.town())
    exit_, = car.drive(0, 200).exits
    assert round(exit_.distance) == 300 and exit_.right
    assert exit_.curves and all(c.start > 300 - road_ahead.JOG for c in exit_.curves) and any(c.heading > 30 for c in exit_.curves)

  def test_only_from_a_highway(self):
    town = self.town()
    town.ways[0][1]["highway"] = "secondary"
    assert not self.car(town).drive(0, 200).exits

  def test_on_the_ramp(self):
    ahead = self.car(self.town()).drive(100, 824, 59.0)
    assert ahead.ramp and not ahead.exits
