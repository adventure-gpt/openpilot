"""A turn that the driver signals, without a route: which road of the map it is, and the slowdown for it. With real messages, in a closed loop."""
from openpilot.cereal import messaging
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation import road_ahead
from openpilot.whiskers.route_turn import LEFT, RIGHT
from openpilot.whiskers.signal_turn import SignalTurn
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
                         "a route": {"on_route": True}, "motorway": {"motorway": True}, "lane change": {"changing": True},
                         "too close": {"signal": 25.0}, "over before it counts": {"until": 135.0}}.items():
      street = drive(speed=15.0, **change)
      assert not street.slowed, name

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
