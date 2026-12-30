"""Turns that the car may not be able to steer: how they are found on the route, and when the driver hears about them."""
import inspect
import json
import math
import random
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.navigation.navd import RouteEngine
from openpilot.selfdrive.navigation.route import METERS_PER_DEGREE, cumulative_distance
from openpilot.selfdrive.navigation.tight_turns import (DEFAULT_LIMIT, FAR_SIDE, HORIZON, LIMIT_PARAM, NEAR_SIDE, TIGHTEST_RADIUS, CarShape,
                                                        RouteTurns, angle_limit, find_turns)
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import ET, EVENTS, EmptyAlert, Priority
from openpilot.selfdrive.ui.whiskers.nav_text import turn_note
from openpilot.whiskers.tests.test_dm_off import sonata_cp
from openpilot.whiskers.tight_turn import (ALERT_TYPE, ENGAGE_SECONDS, LEAD_DISTANCE, LEAD_SECONDS, READ_SECONDS, STALE_SECONDS, TightTurnWarning,
                                           distance_text)

SONATA = CarShape()
TORQUE_FAULT = 90  # degrees at the wheel: beyond it the Sonata's steering reports a fault when it is asked for torque for longer. Tight, whatever the limit
ROUTES = json.loads(Path(__file__).with_name("tight_turn_routes.json").read_text())["routes"]
AudibleAlert = log.SelfdriveState.AudibleAlert


def road(*pieces, origin=(-117.17, 32.75), bearing=0.0, spacing=2.0) -> np.ndarray:
  """(longitude, latitude) points of straight pieces, given as meters, and curves, given as (radius, degrees), to the right positive. A radius of 0 is
  a corner, as two streets make on a map."""
  points, heading = [np.zeros(2)], math.radians(bearing)
  for piece in pieces:
    if not isinstance(piece, tuple):
      points.append(points[-1] + piece * np.array([math.sin(heading), math.cos(heading)]))
      continue
    radius, degrees = piece
    if radius == 0:
      heading += math.radians(degrees)
      continue
    count = max(round(radius * math.radians(abs(degrees)) / spacing), 1)
    for _ in range(count):
      heading += math.radians(degrees) / count / 2
      points.append(points[-1] + 2 * radius * math.sin(math.radians(abs(degrees)) / count / 2) * np.array([math.sin(heading), math.cos(heading)]))
      heading += math.radians(degrees) / count / 2
  xy = np.array(points)
  return np.array(origin) + xy / METERS_PER_DEGREE / np.array([math.cos(math.radians(origin[1])), 1.0])


def geometry(steps):
  return [np.array(step['geometry']['coordinates'], dtype=float) for step in steps]


class TestGeometry(unittest.TestCase):
  def test_wheel_angle(self):
    """The Sonata's own numbers: 90 degrees at the wheel is a circle of 27.6 m, and one of 12.2 m takes 200."""
    self.assertAlmostEqual(SONATA.radius(90), 27.6, delta=0.05)
    self.assertAlmostEqual(SONATA.wheel_angle(27.6), 90, delta=0.2)
    self.assertAlmostEqual(SONATA.wheel_angle(12.2), 200, delta=2)
    assert SONATA.wheel_angle(0.1) == SONATA.wheel_angle(TIGHTEST_RADIUS) < 500, "the wheel turns no further"

  def test_straight_and_gentle(self):
    for path in (road(2000), road(200, (400, 90), 200), road(200, (80, 90), 200), road(300, (0, 15), 300), road(300, (0, -15), 300)):
      assert find_turns(path) == []

  def test_corners(self):
    """A corner between two streets, which the map draws without any radius. Turning right is the tighter one."""
    for degrees in (60, 90, 120):
      right, = find_turns(road(300, (0, degrees), 300))
      left, = find_turns(road(300, (0, -degrees), 300))
      self.assertAlmostEqual(right.radius, NEAR_SIDE / math.radians(degrees), delta=0.3)
      self.assertAlmostEqual(left.radius, FAR_SIDE / math.radians(degrees), delta=0.3)
      self.assertAlmostEqual(right.heading, degrees, delta=1)
      self.assertAlmostEqual(left.heading, -degrees, delta=1)
      assert right.angle > left.angle > TORQUE_FAULT
      for turn in (right, left):
        assert 285 < turn.start < 300 < turn.end < 315

  def test_what_drivers_did(self):
    """Medians of the public drives: 194 degrees at the wheel for a right turn at an ordinary corner, 161 for a left one."""
    self.assertAlmostEqual(find_turns(road(300, (0, 90), 300))[0].angle, 194, delta=25)
    self.assertAlmostEqual(find_turns(road(300, (0, -90), 300))[0].angle, 161, delta=25)

  def test_driving_on_the_left(self):
    right, left = (find_turns(road(300, (0, degrees), 300), near_side='left')[0] for degrees in (90, -90))
    assert left.angle > right.angle > TORQUE_FAULT

  def test_drawn_curves(self):
    """A curve that the map does draw has its own radius, however many points it has."""
    for radius in (12, 20, 30, 45):
      for sign in (1, -1):
        for spacing in (1.5, 6.0):
          turn, = find_turns(road(200, (radius, sign * 180), 200, spacing=spacing))
          self.assertAlmostEqual(turn.radius, radius, delta=0.12 * radius)
          self.assertAlmostEqual(turn.heading, sign * 180, delta=5)
          self.assertAlmostEqual(turn.end - turn.start, radius * math.pi, delta=25)
    # with a short curve the car turns over a longer stretch than the line does, as at a corner
    self.assertAlmostEqual(find_turns(road(200, (5, 90), 200))[0].angle, find_turns(road(200, (0, 90), 200))[0].angle, delta=15)

  def test_tighter_is_more(self):
    corners = [find_turns(road(300, (0, degrees), 300))[0].angle for degrees in range(40, 171, 10)]
    assert corners == sorted(corners)

  def test_jogs_in_the_lines(self):
    """The map's lines step sideways where a road gets a median or another lane. The car doesn't."""
    for jog in (1, 2, 3):
      assert all(turn.angle < TORQUE_FAULT for turn in find_turns(road(300, (0, 90), jog, (0, -90), 300))), jog
    rng = np.random.default_rng(1)
    path = road(*[10] * 200)
    noisy = path + rng.normal(0, 0.5 / METERS_PER_DEGREE, path.shape)
    assert all(turn.angle < TORQUE_FAULT for turn in find_turns(noisy))

  def test_two_turns_and_a_u_turn(self):
    turns = find_turns(road(200, (0, 90), 60, (0, -90), 200))
    assert [turn.heading > 0 for turn in turns] == [True, False] and turns[0].end < turns[1].start
    assert find_turns(road(200, (0, 90), 12, (0, 90), 200))[0].angle > 270  # across a median
    assert find_turns(road(200, (0, 180), 200))[0].angle > 270              # on the spot
    turn, = find_turns(road(200, (20, 340), 200))                           # a loop
    self.assertAlmostEqual(turn.heading, 340, delta=8)

  def test_anywhere_and_any_length(self):
    """The same corner everywhere, and also at the far end of a long route."""
    for origin in ((0., 0.), (-117.17, 32.75), (24.9, 60.2), (174.8, -41.3), (179.9999, 10.)):
      for bearing in range(0, 360, 30):
        turn, = find_turns(road(100, (0, 90), 100, origin=origin, bearing=bearing))
        self.assertAlmostEqual(turn.angle, 213, delta=6)
    path = road(*[25] * 40000, (0, 90), 500)  # 1,000 km to the north
    start = time.perf_counter()
    turn, = find_turns(path)
    assert time.perf_counter() - start < 5
    self.assertAlmostEqual(turn.heading, 90, delta=8)
    self.assertAlmostEqual((turn.start + turn.end) / 2, 1e6, delta=300)

  def test_nothing_to_go_on(self):
    for path in (np.empty((0, 2)), [[1., 2.]], [[1., 2.], [1., 2.]], [[1., 2.], [math.nan, 2.], [1., 3.]]):
      assert find_turns(np.array(path)) == []


class TestRealRoutes(unittest.TestCase):
  """Routes from OpenStreetMap, as navd gets them."""

  def maneuvers(self, name):
    steps = ROUTES[name]
    route = RouteTurns(steps, geometry(steps))
    return route, [(float(route.step_start[i]), s['maneuver']['type'], s['maneuver']['modifier']) for i, s in enumerate(steps)][1:-1]

  def test_city(self):
    route, maneuvers = self.maneuvers("san_diego_downtown")
    assert [(m[1], m[2]) for m in maneuvers] == [('turn', 'right'), ('turn', 'left'), ('turn', 'right'), ('turn', 'right')]
    assert len(route.turns) == 5, "with one bend that isn't tight"
    for turn, (at, _, modifier) in zip([turn for turn in route.turns if turn.angle > TORQUE_FAULT], maneuvers, strict=True):
      assert turn.start < at < turn.end and (turn.heading > 0) == (modifier == 'right')

  def test_highway(self):
    """26 km, most of it highway with ramps: only the turns in town are tight."""
    route, maneuvers = self.maneuvers("seattle")
    tight = [turn for turn in route.turns if turn.angle > TORQUE_FAULT]
    assert len(tight) == 5
    assert all(any(turn.start - 15 < at < turn.end + 15 and kind in ('turn', 'end of road') for at, kind, _ in maneuvers) for turn in tight)
    assert not any(1000 < turn.start < 24000 for turn in tight)

  def test_mountain(self):
    """Hairpins aren't maneuvers: no directions, no arrow, and yet the tightest turns of the route."""
    route, maneuvers = self.maneuvers("lookout_mountain")
    hairpins = [turn for turn in route.turns if abs(turn.heading) > 150 and turn.angle > TORQUE_FAULT]
    assert len(hairpins) == 4
    for turn in hairpins:
      assert not any(turn.start - 15 < at < turn.end + 15 for at, _, _ in maneuvers)

  def test_limit_decides(self):
    counts = [sum(turn.angle > limit for name in ROUTES for turn in self.maneuvers(name)[0].turns) for limit in (90, 135, 180)]
    assert counts == sorted(counts, reverse=True) and counts[0] == 19 and 0 < counts[2] < counts[1]


class TestSettings(OpenpilotTestCase):
  def test_limit(self):
    params = Params()
    assert angle_limit(params) == DEFAULT_LIMIT == params.get_default_value(LIMIT_PARAM) == 135, "the operator's choice after the first drives"
    for value, limit in ((0, 0), (-5, 0), (1, 45), (120, 120), (9999, 450)):
      params.put(LIMIT_PARAM, value, block=True)
      assert angle_limit(params) == limit

  def test_the_cars_own_shape(self):
    params = Params()
    assert CarShape.read(params) == CarShape(2.84, 15.3)
    CP = sonata_cp()
    params.put("CarParamsPersistent", CP.to_bytes(), block=True)
    shape = CarShape.read(params)
    self.assertAlmostEqual(shape.wheelbase, 2.84, places=3)
    self.assertAlmostEqual(shape.steer_ratio, 15.3, delta=0.05)
    CP = CP.as_reader().as_builder()
    CP.wheelbase, CP.steerRatio = 2.7, 0.0  # not a real car
    params.put("CarParamsPersistent", CP.to_bytes(), block=True)
    assert CarShape.read(params) == CarShape()
    params.put("CarParamsPersistent", b"nonsense", block=True)
    assert CarShape.read(params) == CarShape()


class TestNavd(OpenpilotTestCase):
  """The real route engine, driven along a real route."""

  def setUp(self):
    super().setUp()
    self.params = Params()
    self.steps = [{**step, 'bannerInstructions': []} for step in ROUTES["san_diego_downtown"]]
    self.path = np.concatenate(geometry(self.steps))
    self.distance = cumulative_distance(self.path)
    self.engine = RouteEngine(MagicMock(frame=1), MagicMock(), params=self.params)
    self.engine.last_position, self.engine.last_bearing = tuple(self.path[0]), 90.
    answer = MagicMock(status_code=200)
    answer.json.return_value = {'code': 'Ok', 'routes': [{'legs': [{'steps': self.steps}]}]}
    with patch('requests.Session.post', return_value=answer):
      self.engine.calculate_route(tuple(self.path[-1]))

  def at(self, meters: float, aside: float = 0.0):
    self.engine.step_idx = max(int((self.engine.route_turns.step_start <= meters).sum()) - 1, 0)
    self.engine.last_position = tuple(np.interp(meters, self.distance, self.path[:, axis]) + aside / METERS_PER_DEGREE for axis in (0, 1))
    self.engine.pm.send.reset_mock()
    self.engine.send_instruction()
    sent = {call.args[0]: getattr(call.args[1].as_reader(), call.args[0]) for call in self.engine.pm.send.call_args_list}
    return sent['navInstruction'], sent['whiskersNavState']

  def test_turns_come_closer(self):
    before, done = None, []
    self.params.put(LIMIT_PARAM, TORQUE_FAULT, block=True)  # what this route's turns were sorted by
    for meters in range(0, int(self.distance[-1]) - 100, 10):
      ni, state = self.at(meters)
      assert state.steeringAngleLimit == TORQUE_FAULT
      assert all(turn.tight == (turn.steeringAngle > TORQUE_FAULT) == (turn.radius < 27.6) for turn in state.turns)
      nearest = state.turns[0]
      assert [turn.start for turn in state.turns] == sorted(turn.start for turn in state.turns) and nearest.end > 0
      if before is not None and len(before.turns) == len(state.turns):
        self.assertAlmostEqual(before.turns[0].start - nearest.start, 10, delta=3)
      if before is not None and len(before.turns) > len(state.turns):
        done.append(before.turns[0].tight)
        assert before.turns[0].end <= 13, "gone before it was over"
      if ni.maneuverDistance > 15:  # what the panel says about the next maneuver
        assert turn_note(state, True, ni.maneuverDistance) == "Tight turn: you steer", meters
      before = state
    assert done == [True, True, False, True]

  def test_the_next_maneuver_is_not_the_tight_one(self):
    _, state = self.at(0)
    assert not turn_note(state, True, 700.) or any(t.start - 30 < 700 < t.end + 30 for t in state.turns)
    assert not turn_note(state, True, 400.) and not turn_note(state, False, state.turns[0].start)

  def test_off_the_route(self):
    """After a missed turn nothing is known about the road ahead, until there is another route."""
    assert len(self.at(300)[1].turns)
    assert not len(self.at(300, aside=60)[1].turns)

  def test_settings_take_effect_on_the_way(self):
    for limit, tight in ((180, [True, False, False, False, True]), (0, [False] * 5), (45, [True] * 5)):
      self.params.put(LIMIT_PARAM, limit, block=True)
      state = self.at(0)[1]
      assert [turn.tight for turn in state.turns] == tight and state.steeringAngleLimit == limit, "the estimates are for the log, whatever the limit"
      assert bool(turn_note(state, True, 76.)) == tight[0]

  def test_horizon(self):
    steps = [{'distance': 5000., 'driving_side': 'right', 'geometry': {'coordinates': road(5000, (0, 90), 5000)[:2].tolist()}},
             {'distance': 5000., 'driving_side': 'right', 'geometry': {'coordinates': road(5000, (0, 90), 5000)[1:].tolist()}}]
    turns = RouteTurns(steps, geometry(steps))
    assert not turns.ahead(0, 5000 - HORIZON - 50) and len(turns.ahead(0, 5000 - HORIZON + 50)) == 1
    self.assertAlmostEqual(turns.ahead(0, 4900.)[0].start, turns.ahead(1, -100.)[0].start, delta=0.1)
    assert len(turns.ahead(1, 5.)) == 1 and not turns.ahead(1, 30.)


class FakeSM(dict):
  def __init__(self):
    super().__init__(whiskersNavState=messaging.new_message('whiskersNavState').as_reader().whiskersNavState)
    self.updated, self.valid = {'whiskersNavState': False}, {'whiskersNavState': True}

  def turns(self, turns):
    msg = messaging.new_message('whiskersNavState', valid=True)
    msg.whiskersNavState.turns = [{'start': start, 'end': end, 'tight': tight} for start, end, tight in turns]
    self['whiskersNavState'] = msg.as_reader().whiskersNavState


class Drive:
  """selfdrived's 100 Hz loop around the warning, with its real alert manager and a road with tight turns on it. navd sends once a second."""

  def __init__(self, turns, speed=12.0, gps_error=0.0, seed=0):
    self.road = [(start, end, True) for start, end in turns]
    self.speed, self.engaged, self.steering, self.navd = speed, True, False, True
    self.warning, self.manager, self.sm = TightTurnWarning(), AlertManager(), FakeSM()
    self.position, self.frame, self.gps_error, self.rng = 0.0, 0, gps_error, random.Random(seed)
    self.other = None
    self.chimes: list[float] = []   # where one started, as soundd would
    self.texts: list[tuple[float, str]] = []
    self.sound = AudibleAlert.none
    self.cut_short = 0              # announcements that ended because the driver took over, took the wheel or navd stopped

  def step(self):
    self.sm.updated['whiskersNavState'] = self.navd and self.frame % 100 == 0
    if self.sm.updated['whiskersNavState']:
      here = self.position + self.rng.uniform(-self.gps_error, self.gps_error)
      self.sm.turns([(start - here, end - here, tight) for start, end, tight in self.road if 0 < end - here and start - here < HORIZON])
    CS = messaging.new_message('carState').carState
    CS.vEgo, CS.standstill, CS.steeringPressed = self.speed, self.speed < 0.1, self.steering
    alerts = [a for a in (self.warning.update(self.sm, CS, self.engaged, self.manager.current_alert.alert_type, False), self.other) if a is not None]
    self.manager.add_many(self.frame, alerts)
    self.manager.process_alerts(self.frame, set() if self.engaged else {ET.WARNING})
    current = self.manager.current_alert
    if self.sound == AudibleAlert.prompt and not self.showing and (not self.engaged or self.steering or self.warning.age > STALE_SECONDS):
      self.cut_short += 1
    if current.audible_alert != self.sound and current.audible_alert == AudibleAlert.prompt and current.alert_type == ALERT_TYPE:
      self.chimes.append(self.position)
    self.sound = current.audible_alert
    if current.alert_type == ALERT_TYPE:
      self.texts.append((self.position, current.alert_text_2))
    self.position += self.speed * DT_CTRL
    self.frame += 1
    return current

  def until(self, position=None, seconds=None):
    end = self.frame + round(seconds / DT_CTRL) if seconds is not None else math.inf
    while self.frame < end and (position is None or self.position < position):
      self.step()

  @property
  def showing(self):
    return self.manager.current_alert.alert_type == ALERT_TYPE


class TestWarning(unittest.TestCase):
  def test_one_turn(self):
    for speed in (3., 8., 12., 20., 30., 45.):
      drive = Drive([(1000, 1022)], speed)
      drive.until(1300)
      assert len(drive.chimes) == 1, (speed, drive.chimes)
      lead = min(max(speed * LEAD_SECONDS, LEAD_DISTANCE[0]), LEAD_DISTANCE[1])
      self.assertAlmostEqual(1000 - drive.chimes[0], lead, delta=1)
      assert lead / speed > 8.5, "time to react"
      positions = [position for position, _ in drive.texts]
      assert positions[-1] < 1022 + 0.3 * speed, "over when the turn is"
      assert len(positions) == round((positions[-1] - positions[0]) / speed / DT_CTRL) + 1, "without a gap"

  def test_what_it_says(self):
    drive = Drive([(1000, 1022)], 18.0)
    drive.until(1100)
    texts = [text for i, (_, text) in enumerate(drive.texts) if not i or text != drive.texts[i - 1][1]]
    assert texts == ["Tight Turn in 600 ft", "Tight Turn in 500 ft", "Tight Turn in 400 ft", "Tight Turn in 300 ft", "Tight Turn in 200 ft",
                     "Tight Turn in 100 ft", "Tight Turn"]
    assert [distance_text(m, True) for m in (174, 135, 60, 16)] == ["180 m", "140 m", "60 m", "20 m"]
    drive = Drive([(100, 122)])
    alert = drive.step()
    assert alert.alert_text_1 == "You Steer" and alert.audible_alert == AudibleAlert.none and alert.event_type == ET.WARNING
    drive.until(seconds=ENGAGE_SECONDS - 0.02)
    assert drive.showing and not drive.chimes, "the chime for engaging is heard to its end"
    drive.until(seconds=0.05)
    assert drive.showing and drive.sound == AudibleAlert.prompt

  def test_only_while_engaged(self):
    drive = Drive([(1000, 1022), (2000, 2022)])
    drive.engaged = False
    drive.until(1100)
    assert not drive.texts and not drive.chimes
    drive.until(1900)
    drive.engaged = True  # late, and close to the next one
    drive.until(2100)
    assert len(drive.chimes) == 1 and drive.chimes[0] < 1900 + drive.speed * ENGAGE_SECONDS + 1
    drive = Drive([(1000, 1022)])
    drive.until(900)
    drive.engaged = False
    drive.step()
    assert not drive.showing, "gone with the first frame after taking over"

  def test_quiet_once_the_driver_steers(self):
    drive = Drive([(1000, 1022)])
    drive.until(900)
    assert drive.showing
    drive.steering = True
    drive.until(seconds=0.3)
    assert not drive.showing
    drive.until(1100)
    assert len(drive.chimes) == 1 and not drive.showing
    # someone who steers all the way through the turn doesn't need to be told, on 2026-12-29 it was said to them twice in half a second
    drive = Drive([(1000, 1022)])
    drive.steering = True
    drive.until(1010)
    drive.steering = False
    drive.until(1100)
    assert not drive.chimes
    # someone who lets go before it does, at once
    drive = Drive([(1000, 1022)])
    drive.steering = True
    drive.until(960)
    drive.steering = False
    drive.until(1100)
    assert len(drive.chimes) == 1 and drive.chimes[0] < 960 + drive.speed
    # and one who lets go again before the turn gets the text back, without another chime
    drive = Drive([(1000, 1022)], 6.0)
    drive.until(900)
    drive.steering = True
    drive.until(seconds=1)
    drive.steering = False
    drive.until(seconds=2)
    assert not drive.showing
    drive.until(seconds=2)
    assert drive.showing and len(drive.chimes) == 1

  def test_time_to_read_it(self):
    """Drive 23, 0:49, 1:23 and 2:27: a touch of the wheel shortly before the chime, and the text was gone when it had sounded"""
    for touched in (0.6, 1.0, 2.5):
      drive = Drive([(1000, 1022)])
      drive.until(1000 - LEAD_DISTANCE[0] - touched * drive.speed)
      drive.steering = True
      drive.until(seconds=0.05)
      drive.steering = False
      while not drive.chimes:
        drive.step()
      for _ in range(round((READ_SECONDS - 0.1) / DT_CTRL)):
        drive.step()
        assert drive.showing, f"{touched} s before it, gone after {(drive.position - drive.chimes[0]) / drive.speed:.2f} s"
      drive.until(1100)
      assert len(drive.chimes) == 1

  def test_a_nudge_doesnt_repeat_the_chime(self):
    """soundd plays a chime to its end, so a hand on the wheel in the middle of it is no reason for another one."""
    drive = Drive([(1000, 1022)])
    while not drive.chimes:
      drive.step()
    drive.until(seconds=0.4)
    for _ in range(5):
      drive.steering = not drive.steering
      drive.until(seconds=0.7)
    drive.steering = False
    drive.until(1100)
    assert len(drive.chimes) == 1

  def test_at_a_red_light(self):
    drive = Drive([(1000, 1022)])
    drive.until(950)
    drive.speed = 0.0
    drive.until(seconds=0.5)
    assert not drive.showing
    drive.until(seconds=60)
    assert not drive.showing and len(drive.chimes) == 1
    drive.speed = 5.0
    drive.until(seconds=0.5)
    assert drive.showing
    drive.until(1100)
    assert len(drive.chimes) == 1

  def test_several_turns(self):
    drive = Drive([(1000, 1022), (1050, 1072), (1110, 1132)])  # through a small roundabout, or around a corner twice
    drive.until(1300)
    assert len(drive.chimes) == 1 and drive.texts[-1][0] > 1130
    drive = Drive([(1000 + 200 * i, 1022 + 200 * i) for i in range(5)])  # every block
    drive.until(2100)
    assert len(drive.chimes) == 5
    assert all(start - LEAD_DISTANCE[0] - 5 < chime < start - 100 for chime, start in zip(drive.chimes, range(1000, 2000, 200), strict=True))

  def test_gps_errors_dont_repeat_it(self):
    for seed in range(20):
      drive = Drive([(1000, 1022), (1400, 1422)], random.Random(seed).choice([4., 9., 15.]), gps_error=15.0, seed=seed)
      drive.until(1600)
      assert len(drive.chimes) == 2, (seed, drive.chimes)

  def test_the_turn_before_comes_back(self):
    """The GPS puts the car back into the turn it just left while the next one is being announced."""
    drive = Drive([(1000, 1022), (1210, 1232)], 12.0)
    drive.until(1026)
    assert len(drive.chimes) == 1
    drive.until(1031)
    assert len(drive.chimes) == 2 and drive.sound == AudibleAlert.prompt
    drive.warning.turns = [(start - 20, end + 20) for start, end in drive.warning.turns]
    drive.warning.turns.insert(0, (drive.warning.odometer - 20, drive.warning.odometer + 10))
    drive.navd = False
    for _ in range(20):
      drive.step()
      assert drive.sound == AudibleAlert.prompt
    drive.navd = True
    drive.until(1300)
    assert len(drive.chimes) == 2

  def test_braking_for_the_turn(self):
    """The announcement comes earlier at speed. It doesn't go away when the car slows down."""
    drive = Drive([(1000, 1022)], 30.0)
    drive.until(705)
    assert drive.showing
    while drive.position < 1000:
      drive.speed = max(drive.speed - 0.02, 5.0)
      drive.step()
      assert drive.showing
    assert len(drive.chimes) == 1

  def test_a_new_route_to_the_same_turn(self):
    drive = Drive([(1000, 1022)], 8.0)
    drive.until(850)
    assert len(drive.chimes) == 1
    turns, drive.road = drive.road, []
    drive.until(seconds=5)
    assert not drive.showing
    drive.road = turns
    drive.until(1100)
    assert len(drive.chimes) == 1
    drive.road = [(1500, 1522, True)]
    drive.until(1600)
    assert len(drive.chimes) == 2

  def test_navd_stops(self):
    drive = Drive([(1000, 1022)], 5.0)
    drive.until(850)
    assert drive.showing
    drive.navd = False
    drive.until(seconds=STALE_SECONDS + 1.3)
    assert not drive.showing
    drive = Drive([(1000, 1022)], 5.0)
    drive.until(850)
    drive.sm.valid['whiskersNavState'] = False
    drive.until(seconds=0.3)
    assert not drive.showing

  def test_not_tight(self):
    drive = Drive([])
    drive.road = [(1000, 1022, False)]
    drive.until(1100)
    assert not drive.texts

  def test_everything_else_goes_first(self):
    """In particular upstream's own "Take Control: Turn Exceeds Steering Limit", whichever came first."""
    for name in ('steerSaturated', 'fcw'):
      event = log.OnroadEvent.EventName.schema.enumerants[name]
      alert = next(iter(EVENTS[event].values()))
      alert.alert_type, alert.event_type = f"{name}/warning", ET.WARNING
      for before in (True, False):
        drive = Drive([(1000, 1022)])
        drive.until(700 if before else 900)
        drive.other = alert
        drive.until(950)
        assert drive.manager.current_alert.alert_type == alert.alert_type
        drive.other = None
        drive.until(1000)
        assert drive.showing and len(drive.chimes) == 1, "the driver hears about the turn after it"
    # nothing for the moment has a lower priority, apart from messages that are there all the time
    kinds = (ET.WARNING, ET.SOFT_DISABLE, ET.IMMEDIATE_DISABLE)
    lower = {a.priority for event in EVENTS.values() for kind, a in event.items() if hasattr(a, 'priority') and kind in kinds}
    drive = Drive([(100, 122)])
    assert drive.step().priority == Priority.LOWER <= min(lower)

  def test_random_drives(self):
    """Whatever happens, it never raises, never speaks to somebody who drives by hand, and never says a turn twice."""
    for seed in range(12):
      rng = random.Random(seed)
      turns = [(s, s + rng.uniform(10, 60)) for s in np.cumsum([rng.uniform(150, 900) for _ in range(12)]).tolist()]
      drive = Drive(turns, gps_error=rng.uniform(0, 15), seed=seed)
      while drive.position < turns[-1][1] + 200 and drive.frame < 100000:
        drive.speed = rng.choice([0.0, 2.0, 8.0, 15.0, 30.0])
        drive.engaged, drive.steering, drive.navd = rng.random() < 0.8, rng.random() < 0.2, rng.random() < 0.95
        for _ in range(rng.randint(1, 800)):
          alert = drive.step()
          assert alert.alert_type in ("", ALERT_TYPE) and (drive.engaged or alert is EmptyAlert)
      assert len(drive.chimes) <= len(turns) + drive.cut_short, (seed, drive.chimes)

  def test_nonsense(self):
    warning, sm = TightTurnWarning(), FakeSM()
    CS = messaging.new_message('carState').carState
    for start, end in ((math.nan, 10), (10, math.nan), (math.inf, math.inf), (-math.inf, 5), (50, 20), (1e30, 1e31)):
      sm.turns([(start, end, True)])
      sm.updated['whiskersNavState'] = True
      for _ in range(3):
        alert = warning.update(sm, CS, True, "", False)
        assert alert is None or alert.alert_text_1 == "You Steer"


class TestSelfdrived(OpenpilotTestCase):
  """The real selfdrived: the warning reaches the screen and the speaker, and nothing else."""

  def run_one(self, tight: bool, engaged: bool = True):
    from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD, State
    sd = SelfdriveD(CP=sonata_cp())
    sd.initialized = True
    sd.pm = MagicMock()
    sd.state_machine.state = State.enabled if engaged else State.disabled
    nav = FakeSM()
    nav.turns([(100., 122., tight)])
    CS = messaging.new_message('carState').carState
    CS.vEgo, CS.canValid = 12., True
    states = []
    for frame in range(150):
      sd.sm.frame = frame
      sd.sm.data['whiskersNavState'], sd.sm.updated['whiskersNavState'], sd.sm.valid['whiskersNavState'] = nav['whiskersNavState'], frame % 100 == 0, True
      sd.events.clear()
      sd.enabled, sd.active = sd.state_machine.update(sd.events)
      sd.update_alerts(CS)
      sd.publish_selfdriveState(CS)
    for call in sd.pm.send.call_args_list:
      if call.args[0] == 'selfdriveState':
        states.append(call.args[1].as_reader().selfdriveState.to_dict())
    return sd, states

  def test_reaches_the_driver_and_nothing_else(self):
    sd, warned = self.run_one(True)
    _, plain = self.run_one(False)
    assert warned[10]['alertText1'] == "You Steer" and warned[10]['alertText2'] == "Tight Turn in 300 ft" and warned[10]['alertType'] == ALERT_TYPE
    assert warned[10]['alertSound'] == 'none' and warned[110]['alertSound'] == 'prompt'
    assert warned[-1]['alertSound'] == 'none' and warned[-1]['alertSize'] == 'mid'
    for a, b in zip(warned, plain, strict=True):
      assert {key for key in a if a[key] != b[key]} <= {'alertText1', 'alertText2', 'alertStatus', 'alertSize', 'alertType', 'alertSound'}
      assert a['alertHudVisual'] == 'none', "nothing on the car's own dashboard, which on a Hyundai goes with the steering message"
    assert not sd.events.names and 'whiskersNavState' in sd.sm.ignore_alive and 'whiskersNavState' in sd.sm.ignore_valid, "it drives on without navd"

  def test_not_while_driving_by_hand(self):
    _, states = self.run_one(True, engaged=False)
    assert all(state['alertType'] != ALERT_TYPE for state in states)

  def test_what_drives_by_it(self):
    """The warning is advisory only. The turns of the route themselves are what route_turn.py slows down for and tells the model about, with settings of
    their own, and it doesn't go by the warning."""
    readers = set()
    for folder in ("controls", "car", "pandad", "modeld", "locationd", "selfdrived"):
      for file in (Path(BASEDIR) / "openpilot/selfdrive" / folder).rglob("*.py"):
        if "tests" not in file.parts and "whiskersNavState" in file.read_text():
          readers.add(file.name)
    assert readers == {"modeld.py"}
    from openpilot.whiskers import notices, route_turn, slowdowns
    assert "whiskersNavState" in notices.SERVICES and "whiskersNavState" in route_turn.SERVICES
    sources = [source for _, _, source in slowdowns.SOURCES if "whiskersNavState" in Path(inspect.getfile(source)).read_text()]
    assert sources == [route_turn.TurnSpeed], "nothing else slows down for it"
    for name in ("lane_change.py", "route_turn.py"):
      source = (Path(BASEDIR) / "openpilot/whiskers" / name).read_text()
      assert ".tight" not in source and "steeringAngleLimit" not in source, name


if __name__ == "__main__":
  unittest.main()
