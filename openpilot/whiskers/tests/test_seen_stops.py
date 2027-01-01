"""Stopping for signs and red lights: camera and map through signsd's logic and message to the planner's source and a car with lag, in one loop."""
import math
from unittest import mock

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers import seen_stops, signsd, slowdowns
from openpilot.whiskers.road_signs import LIGHT_TO_LINE, MAP_LIGHT_TO_LINE
from openpilot.whiskers.seen_stops import ALONE, HARDEST, SeenStops
from openpilot.whiskers.tests.test_dm_off import sonata_cp
from openpilot.whiskers.tests.test_road_signs import GREEN, OFF, RED, Thing

SERVICES = sorted({'modelV2', 'carState', 'extrinsicsCalibration', 'radarState', 'vehicleParameters', *slowdowns.SERVICES})  # as in plannerd


class Messages(dict):
  def __init__(self):
    super().__init__()
    self.updated, self.valid = dict.fromkeys(SERVICES, False), dict.fromkeys(SERVICES, True)
    self.seen, self.logMonoTime = dict.fromkeys(SERVICES, True), dict.fromkeys(SERVICES, 0)
    for name in SERVICES:
      self.send(messaging.new_message(name, valid=True))
    self.updated = dict.fromkeys(SERVICES, False)

  def send(self, msg):
    name = msg.which()
    self[name], self.updated[name], self.valid[name], self.logMonoTime[name] = getattr(msg.as_reader(), name), True, msg.valid, msg.logMonoTime


class Drive:
  """A straight road, cruise at the speed at the start, a car that follows the plan with a third of a second of lag"""
  def __init__(self, things=(), mapped=(), speed=13.0, level=1, seed=0):
    Params().put("WhiskersSeenStops", level, block=True)
    self.things, self.mapped, self.v, self.cruise = list(things), list(mapped), speed, speed
    self.at, self.a, self.time, self.frame = 0.0, 0.0, 100.0, 0
    self.sm, self.signs, self.source = Messages(), signsd.RoadSigns(), SeenStops(None, DT_MDL)
    self.rng, self.alive, self.log = np.random.default_rng(seed), True, []
    self.signs.stops.eye.height = 1.22
    self.motorway = False

  def step(self, gas=False):
    self.sm.updated = dict.fromkeys(SERVICES, False)
    self.time += DT_MDL
    CS = messaging.new_message('carState', valid=True)
    CS.carState.vEgo = self.v
    self.sm.send(CS)
    model = messaging.new_message('modelV2', valid=True)
    model.modelV2.position.x = np.linspace(0, 100, 33).tolist()
    model.modelV2.position.y = [0.0] * 33
    self.sm.send(model)
    if self.frame % 20 == 0:
      info = messaging.new_message('whiskersMapInfo', valid=True)
      info.whiskersMapInfo.stops = [{'distance': place - self.at, 'kind': kind, 'facesUs': True} for place, kind in self.mapped if -5 < place - self.at < 300]
      info.whiskersMapInfo.motorway = self.motorway
      self.sm.send(info)
    if self.alive:
      self.signs.drive(self.sm, self.time)
      if self.frame % 5 == 0:
        seen = [s for t in self.things if (s := t.seen(self.signs.stops.eye, self.at, self.rng)) is not None]
        self.signs.look(self.sm, seen, self.time)
        self.sm.send(signsd.message(self.signs, self.signs.decide(self.sm, self.time), seen, self.frame, True, [0.008] * 4, ""))
    planned = float(np.clip((self.cruise - self.v) * 0.5, -1.0, 1.0))
    if gas:
      self.source.reset()
      wanted, hold = 1.0, False
    else:
      wanted, hold = self.source.update(self.sm, self.v, self.a, planned), self.source.hold
    accel = planned if wanted is None else min(wanted, planned) if not gas else wanted
    self.a += (accel - self.a) * DT_MDL / 0.3
    self.v = max(self.v + self.a * DT_MDL, 0.0)
    self.at += self.v * DT_MDL
    self.frame += 1
    self.log.append((self.at, self.v, accel, hold, wanted is not None and wanted < planned - 1e-6))
    return self

  def run(self, seconds=40.0, until=math.inf):
    for _ in range(int(seconds / DT_MDL)):
      if self.at >= until:
        break
      self.step()
    return self

  @property
  def hardest(self):
    return -min(a for _, _, a, _, _ in self.log)

  @property
  def asked(self):
    return any(asked for *_, asked in self.log)


def sign(place=250.0, **kwargs):
  return Thing("stopSign", place, **kwargs)


def lights(lamps, place=270.0):
  return [Thing("signal", place, side=side, up=5.5, height=1.05, lamps=lamps) for side in (0.0, 4.0)]


class Told:
  """The source alone: what signsd says is written here, and the car does what the source asks for"""
  def __init__(self, speed: float):
    self.source, self.sm, self.v, self.x = SeenStops(None, DT_MDL), Messages(), speed, 0.0
    self.source.level, self.asked, self.frame = 2, [], 0

  def run(self, seconds: float, *stops: tuple[float, dict], planned: float = 0.0):
    """stops: for each its place, and what differs from a red light that only the camera sees"""
    for _ in range(round(seconds / DT_MDL)):
      self.sm.updated = dict.fromkeys(SERVICES, False)
      if self.frame % 5 == 0:
        msg = messaging.new_message('whiskersRoadSigns', valid=True)
        msg.whiskersRoadSigns.stops = [{"id": 5, "kind": "signal", "action": "stop", "camera": True, "distance": place - self.x, **stop}
                                       for place, stop in stops]
        self.sm.send(msg)
      wanted = self.source.update(self.sm, self.v, 0.0, planned)
      self.asked.append(-min(wanted or 0.0, 0.0))
      self.v = max(self.v + (planned if wanted is None else min(wanted, planned)) * DT_MDL, 0.0)
      self.x += self.v * DT_MDL
      self.frame += 1
    return self

  def step_with(self, *stops):
    """One step, with what the radar and the map just said"""
    msg = messaging.new_message('whiskersRoadSigns', valid=True)
    msg.whiskersRoadSigns.stops = [{"id": 5, "kind": "signal", "action": "stop", "camera": True, "distance": place - self.x, **stop} for place, stop in stops]
    self.sm.send(msg)
    wanted = self.source.update(self.sm, self.v, 0.0, 0.0)
    self.asked.append(-min(wanted or 0.0, 0.0))
    self.v = max(self.v + min(wanted or 0.0, 0.0) * DT_MDL, 0.0)
    self.x += self.v * DT_MDL

  def gas(self, seconds: float, accel: float = 1.0):
    """The driver presses the gas pedal, as the planner tells it"""
    CS = messaging.new_message('carState', valid=True)
    CS.carState.gasPressed = True
    self.sm.send(CS)
    released = messaging.new_message('carState', valid=True)
    pressed = round(seconds / DT_MDL)
    for i in range(pressed + 4):  # openpilot's speed control comes back a little later than the pedal
      if i == pressed:
        self.sm.send(released)
      self.source.watch(self.sm, self.v)
      self.source.reset()
      self.v += accel * DT_MDL * (i < pressed)
      self.x += self.v * DT_MDL
      self.frame += 1
    return self


class TestSeenStops(OpenpilotTestCase):
  def test_sign_on_the_map(self):
    for speed in (7.0, 11.0, 15.6, 20.0, 24.0):
      for camera in (True, False):
        for off in (-8.0, 0.0, 8.0):
          with self.subTest(speed=speed, camera=camera, off=off):
            drive = Drive([sign()] if camera else [], [(250.0 + off, "stopSign")], speed)
            if not camera:  # hidden: the camera says nothing, but it doesn't have a clear view either
              drive.signs.stops._clear_views = lambda *_: None
            drive.run(70)
            line = 248.0 if camera else 250.0 + off
            self.assertLess(drive.v, 0.1)
            self.assertTrue(drive.source.hold)
            self.assertLess(abs(drive.at - line), 5.5 if camera else 3.0)
            self.assertLess(drive.hardest, HARDEST + 0.01)
            jerks = np.diff([a for _, _, a, _, _ in drive.log]) / DT_MDL
            self.assertGreater(jerks.min(), -seen_stops.JERK_ON - 0.01)

  def test_only_the_camera(self):
    self.assertFalse(Drive([sign()], level=1).run(until=300).asked)
    drive = Drive([sign()], level=2).run()
    self.assertLess(drive.v, 0.1)
    self.assertLess(abs(drive.at - 248.0), 4.0)
    self.assertLess(drive.hardest, ALONE + 0.01)

  def test_nothing_there(self):
    self.assertFalse(Drive([], [], level=2).run(until=300).asked)
    self.assertFalse(Drive(lights(GREEN) + lights(OFF, 400.0), [(255.0, "signal")], level=2).run(until=420).asked)
    self.assertFalse(Drive([sign(height=0.28)], level=2).run(until=300).asked)  # the small one on a stop-ahead sign

  def test_motorway(self):
    """A red light that only the camera sees is a car's brake lights there, but at a toll booth, where the car comes slowly, it is one"""
    def drive(speed, motorway=True, mapped=(), things=None):
      drive = Drive(lights(RED) if things is None else things, mapped, speed, level=2)
      drive.motorway = motorway
      return drive.run(60, until=235.0)
    self.assertFalse(drive(25.0).asked)
    self.assertFalse(drive(25.0, things=[sign()]).asked)
    self.assertTrue(drive(25.0, motorway=False).asked)
    self.assertTrue(drive(25.0, mapped=[(255.0, "signal")]).asked)
    booth = drive(13.0).run(30)
    self.assertLess(booth.v, 0.1)
    self.assertAlmostEqual(booth.at, 270.0 - LIGHT_TO_LINE, delta=5.0)

  def test_a_light_that_is_nearer_than_it_looks(self):
    """Its distance comes from its size: one without a plate behind it seems 17 % farther away until the car is close"""
    line, hardest = 120.0, {}
    for unsure in (0.0, seen_stops.UNSURE):
      for speed in (12.0, 20.0):
        told = Told(speed)
        with mock.patch.object(seen_stops, "UNSURE", unsure):
          for _ in range(100):
            seems = told.x + (line + LIGHT_TO_LINE - told.x) * 1.17 - LIGHT_TO_LINE if line - told.x > 30.0 else line
            told.run(0.25, (seems, {}))
        hardest[unsure, speed] = told.x - line, max(told.asked)
    self.assertGreater(hardest[0.0, 20.0][0], 1.0)  # over the line
    self.assertLess(hardest[seen_stops.UNSURE, 20.0][0], 0.5)
    self.assertAlmostEqual(hardest[0.0, 12.0][1], hardest[seen_stops.UNSURE, 12.0][1], delta=0.15)  # an easy stop stays as it is

  def test_a_light_seen_late(self):
    """45 mph, 115 m before the line: more than 2.2 m/s^2, and running a red light or a sign is worse than firm brakes. Also a yellow one that will be red"""
    light, yellow, sign = Told(20.0), Told(20.0), Told(20.0)
    for told, kind, lamp in ((light, "signal", "red"), (yellow, "signal", "yellow"), (sign, "stopSign", "red")):
      for _ in range(100):
        # told too near from afar, as real lights are
        told.run(0.25, (115.0 - (10.0 if told.x < 50.0 else 0.0), {"kind": kind, "lamp": lamp, "onMap": False}))
    for told, hardest in ((light, seen_stops.HARDEST_LIGHT), (yellow, seen_stops.HARDEST_LIGHT), (sign, seen_stops.HARDEST_SIGN)):
      self.assertLess(told.v, 0.1)
      self.assertLess(told.x, 115.5)
      self.assertLess(max(told.asked), hardest + 0.01)
      self.assertGreater(max(told.asked), HARDEST)

  def test_a_light_turns_yellow(self):
    """At 40 mph: near the line the car is through before it is red, and nothing brakes. Farther away it stands before the line. In between, where it can do
    neither, it drives on, and is never slowed and then in the junction"""
    ends = {}
    for first in range(10, 130, 5):
      told, passed = Told(17.9), None
      while told.v > 0.1 and told.x < first + 10.0:
        seconds = len(told.asked) * DT_MDL
        lamp = "yellow" if seconds < 3.4 else "red"
        told.run(0.25, (float(first), {"kind": "signal", "lamp": lamp, "action": "stop", "onMap": False}))
        passed = told.v if passed is None and told.x > first + 1.0 else passed
      ends[first] = passed
      if passed is not None:
        self.assertLess(max(told.asked), 0.1, first)
      else:
        self.assertLess(max(told.asked), seen_stops.HARDEST_LIGHT + 0.01, first)
    self.assertEqual([first for first, passed in ends.items() if passed is not None], list(range(10, min(f for f, p in ends.items() if p is None), 5)))
    self.assertTrue(60 <= max(first for first, passed in ends.items() if passed is not None) <= 80, ends)

  def test_a_red_light_at_55_mph(self):
    """Told 135 m ahead by map and camera, that takes 2.6 m/s^2 with the time until the brakes are on. It isn't put off until the last 60 m"""
    told = Told(24.6)
    while told.v > 0.1 and told.x < 150.0:
      told.run(0.25, (135.0, {"kind": "signal", "lamp": "red", "onMap": True}))
    self.assertLess(told.x, 135.5)
    self.assertLess(max(told.asked), 3.0)

  def test_yellow_turns_red_on_the_way(self):
    """At 55 mph, still more than NEAR away: the brakes don't ease off just because it is red now"""
    for first in (130.0, 140.0):
      with self.subTest(first=first):
        told = Told(24.6)
        for lamp, seconds in (("yellow", 3.0), ("red", 0.0)):
          while told.v > 0.1 and (lamp == "red" or len(told.asked) * DT_MDL < seconds):
            told.run(0.25, (first, {"kind": "signal", "lamp": lamp, "onMap": True}))
          if lamp == "yellow":
            before, frames = told.asked[-1], len(told.asked)
        self.assertGreater(min(told.asked[frames:frames + 12]), before - 0.15)
        self.assertLess(told.x, first + 0.5)

  def test_a_yellow_light_out_of_sight(self):
    """The camera loses it for 4 s while the car brakes. It is red by then, so the stop goes on, also if nothing is told anymore. A green one ends it"""
    for on_map, back in ((True, "red"), (False, "red"), (True, "green"), (False, "green")):
      with self.subTest(on_map=on_map, back=back):
        told = Told(24.6)
        told.run(1.0, (140.0, {"kind": "signal", "lamp": "yellow", "onMap": on_map}))
        told.run(3.0, *(((140.0, {"kind": "signal", "lamp": "other", "action": "nothing", "camera": False, "onMap": True}),) if on_map else ()))
        self.assertGreater(min(told.asked[-40:]), 1.5)
        speed = told.v
        told.run(15.0, (140.0, {"id": 5 if on_map else 6, "kind": "signal", "lamp": back, "action": "stop" if back == "red" else "nothing", "onMap": on_map}))
        if back == "red":
          self.assertLess(told.v, 0.1)
          self.assertLess(told.x, 141.0)
        else:
          self.assertGreater(told.v, speed - 2.0)

  def test_a_green_light_looks_yellow(self):
    """Twice in a row, which is when signsd tells it. The brakes hardly come on, and go at once"""
    told = Told(17.9)
    for lamp, seconds in (("green", 1.0), ("yellow", 0.25), ("green", 3.0)):
      told.run(seconds, (90.0, {"kind": "signal", "lamp": lamp, "action": "nothing" if lamp == "green" else "stop"}))
    self.assertLess(max(told.asked), 0.9)
    self.assertGreater(told.v, 17.5)

  def test_a_hard_stop_ends_gently(self):
    """The line turns out to be 10 m nearer at the last moment. The car brakes hard, but not down to standing: with 3 m/s^2 there everybody is thrown back"""
    for kind, lamp in (("signal", "red"), ("stopSign", "other")):
      with self.subTest(kind=kind):
        source, sm, v, a, x, asked = SeenStops(None, DT_MDL), Messages(), 17.0, 0.0, 0.0, []
        source.level = 2
        while v > 0.1 and len(asked) < 1000:
          msg = messaging.new_message('whiskersRoadSigns', valid=True)
          msg.whiskersRoadSigns.stops = [{"id": 5, "kind": kind, "lamp": lamp, "action": "stop", "camera": True,
                                          "distance": 100.0 + (10.0 if x < 94.0 else 0.0) - x}]
          sm.updated = dict.fromkeys(SERVICES, False)
          sm.send(msg)
          asked.append(-min(source.update(sm, v, a, 0.0) or 0.0, 0.0))
          a += (-asked[-1] - a) * DT_MDL / 0.5  # brakes that are half a second behind
          v += a * DT_MDL
          x += v * DT_MDL
        self.assertLess(x, 105.0)
        self.assertGreater(max(asked), 2.5)
        self.assertLess(-a, 1.2)

  def test_wrong_map(self):
    """No sign where the map has one, in a clear view: slower, but no stop"""
    drive = Drive([], [(250.0, "stopSign")]).run(60, until=300)
    self.assertGreaterEqual(drive.at, 300)
    slowest = min(v for _, v, *_ in drive.log)
    self.assertTrue(3.5 < slowest < 7.5, slowest)
    self.assertGreater(drive.v, slowest + 2)

  def test_gas(self):
    """The driver drives on, while braking or standing: the same sign doesn't stop the car again"""
    for standing in (False, True):
      drive = Drive([sign()], [(250.0, "stopSign")])
      drive.run(60 if standing else 100, until=math.inf if standing else 205.0)
      self.assertEqual(standing, drive.source.hold)
      self.assertTrue(drive.asked)
      for _ in range(30):
        drive.step(gas=True)
      drive.log = []
      drive.run(until=330)
      self.assertFalse(drive.asked)
      self.assertGreaterEqual(drive.at, 330)

  def test_red_light(self):
    for mapped, level, place in (([(255.0, "signal")], 1, 255.0 - MAP_LIGHT_TO_LINE), ([], 2, 270.0 - LIGHT_TO_LINE)):
      drive = Drive(lights(RED), mapped, level=level).run(60)
      self.assertLess(drive.v, 0.1)
      self.assertAlmostEqual(drive.at, place, delta=5.0)
      self.assertTrue(drive.source.hold)
    self.assertFalse(Drive(lights(RED), [], level=1).run(until=300).asked)

  def test_a_sign_that_approach_slows_down_for(self):
    """0000004c, 6:31, and 0000004f, 7:26: where the road ends, 109 m ahead and uphill, and 79 m before it the camera lost it in a bend"""
    def drive(expects=True, lost=79.0, off=9.0, gone=-math.inf, **sign) -> Told:
      """expects: the map does, off m after the place, until gone m before it. lost: from there on the map is all that is left, and it isn't sure"""
      told = Told(14.6)
      for _ in range(700):
        left = 120.0 - told.x
        told.source.expected = left + off if expects and left > gone else None
        seen = {"onMap": True} if left > lost else {"onMap": True, "camera": False, "action": "nothing"}
        told.run(DT_MDL, (120.0 if left > lost else 120.0 + off, {"kind": "stopSign", **seen, **sign}))
        if told.v < 0.3 or told.x > 130.0:
          break
      return told
    for name, kwargs in {"lost": {}, "never lost": {"lost": -9.0}, "the map has it right": {"off": 0.0},
                         "the map knows nothing": {"expects": False, "lost": -9.0}}.items():
      told = drive(**kwargs)
      began = next(i for i, asked in enumerate(told.asked) if asked > 0.0)
      assert 117.0 < told.x < 121.0 and told.v < 0.3, (name, told.x, told.v)
      assert 0.8 < 14.6 ** 2 / (2 * (120.0 - 14.6 * DT_MDL * began)) < 1.1, name
      assert max(told.asked) < 1.6, (name, max(told.asked))
      first, last = began, next((i for i in range(began + 20, len(told.asked)) if told.asked[i] < 0.6), len(told.asked))
      assert sum(told.asked[i] * DT_MDL for i in range(first, last)) > 11.0, f"{name}: the brakes let go on the way"
    for name, kwargs in {"nobody expects one": {"expects": False}, "the map doesn't any more": {"gone": 60.0},
                         "another place": {"off": 45.0}, "only the camera had it": {"onMap": False}}.items():
      assert drive(**kwargs).x > 130.0, name

  def test_a_queue_at_a_light_that_seems_nearer(self):
    """0000004d, 0:49: the lamps seemed to be 10 m ahead, a car stood at 38 m, and the map has the line there, too"""
    def drive(car=None, light=150.0, moving=0.0, on_map=True) -> Told:
      told = Told(10.0)
      for _ in range(500):
        told.sm.send(messaging.new_message('radarState', valid=True))
        if car is not None:
          radar = messaging.new_message('radarState', valid=True)
          lead = radar.radarState.leadOne
          lead.present, lead.dRel, lead.vLead = True, car - told.x, moving
          told.sm.send(radar)
        info = messaging.new_message('whiskersMapInfo', valid=True)
        info.whiskersMapInfo.stops = [{'distance': light - told.x, 'kind': 'signal', 'facesUs': True}]
        told.sm.send(info)
        told.sm.updated = dict.fromkeys(SERVICES, True)
        told.step_with((112.0, {"onMap": on_map, "lamp": "red"}))
        if told.v < 0.3 or told.x > 113.0:  # from there on the car ahead has it
          break
      return told
    queue = drive(car=140.0)
    assert queue.x > 113.0 and 5.0 < queue.v < 7.5 and max(queue.asked) < 1.5, (queue.x, queue.v, max(queue.asked))
    for name, other in {"nobody there": {}, "it goes": {"car": 140.0, "moving": 4.0}, "a car that stands in the junction": {"car": 147.0},
                        "the map knows nothing": {"car": 140.0, "on_map": False}}.items():
      other = drive(**other)
      assert other.v < 1.5 or other.x < 113.0, (name, other.x, other.v)

  def test_turns_green(self):
    drive = Drive(lights(RED), [(255.0, "signal")]).run(until=215)
    self.assertLess(drive.a, -0.5)
    for light in drive.things:
      light.lamps = GREEN
    start = drive.time
    while drive.source.active is not None:
      drive.step()
    self.assertLess(drive.time - start, 1.2)
    drive.log = []
    drive.run(until=330)
    self.assertGreaterEqual(drive.at, 330)
    self.assertLess(drive.hardest, 1.6)

  def test_told_twice(self):
    """One junction with the same number at two places, as on the recorded drives: the map's point lies farther on, or its lights in two rows"""
    for order in (1, -1):
      source, sm, v, x = SeenStops(None, DT_MDL), Messages(), 13.0, 0.0
      source.level = 2
      asked = []
      for frame in range(400):
        sm.updated = dict.fromkeys(SERVICES, False)
        if frame % 5 == 0:
          msg = messaging.new_message('whiskersRoadSigns', valid=True)
          both = [{"id": 5, "kind": "signal", "distance": 100.0 - x, "action": "stop", "camera": True, "onMap": True},
                  {"id": 5, "kind": "signal", "distance": 132.0 - x, "action": "stop", "camera": True}]
          msg.whiskersRoadSigns.stops = both[::order] if frame > 100 else both[:1]  # the second only comes later, and nothing may change
          sm.send(msg)
        wanted = source.update(sm, v, 0.0, 0.0)
        asked.append(wanted or 0.0)
        v = max(v + (wanted or 0.0) * DT_MDL, 0.0)
        x += v * DT_MDL
      self.assertTrue(source.hold and 97.0 < x <= 100.5, (order, x))
      self.assertGreater(min(asked), -HARDEST)

  def test_a_tap_of_the_gas_is_for_both(self):
    """The camera has one sign as two, as in the drive 0000001f at 25:22: a tap of the gas is for that place, not for one of the two"""
    for kind in ("stopSign", "signal"):
      for farther in (0.5, 1.5, 3.0, 6.0):
        for tap in (0.2, 1.0, 1.5):
          drive, two = Told(11.0), [(60.0, {"id": 1, "kind": kind}), (60.0 + farther, {"id": 2, "kind": kind})]
          drive.run(20.0, *two)
          self.assertTrue(drive.source.hold, (kind, farther))
          for _ in range(int(tap / DT_MDL)):
            drive.source.reset()
            drive.v += 1.2 * DT_MDL
            drive.x += drive.v * DT_MDL
          drive.asked.clear()
          drive.run(5.0, *two, planned=1.0)
          self.assertFalse(any(drive.asked) or drive.source.hold, (kind, farther, tap))

  def test_a_tap_on_the_way_only_moves_it_up(self):
    """Where map and camera agree, or close to the line. A longer press ends the stop, and so does a tap farther away for a sign that only the camera sees"""
    for kind in ("stopSign", "signal"):
      for on_map, near, press, stops in ((True, False, 0.4, True), (True, False, 1.5, False), (False, False, 0.4, kind == "signal"),
                                         (True, True, 0.4, True), (False, True, 0.4, True), (False, True, 1.5, False)):
        with self.subTest(kind=kind, on_map=on_map, near=near, press=press):
          drive, there = Told(11.0), (60.0, {"kind": kind, "lamp": "red", "onMap": on_map})
          while drive.v > (2.0 if near else 8.0):
            drive.run(DT_MDL, there)
          drive.gas(press)
          drive.asked.clear()
          drive.run(20.0, there, planned=0.0 if stops else 1.0)
          self.assertEqual(drive.source.hold, stops, drive.x)
          if stops:
            self.assertTrue(56.0 < drive.x < (62.5 if near else 61.0), drive.x)
            self.assertLess(max(drive.asked), HARDEST + 0.5)
          else:
            self.assertFalse(any(drive.asked))

  def test_a_tap_ends_a_stop_for_what_was_just_seen(self):
    """A light that only the camera has, and only for a moment: that may be a mistake, and a tap ends it. A yellow one is like a red one"""
    for lamp, seen, stops in (("red", 2.0, True), ("red", 0.7, False), ("yellow", 2.0, True), ("yellow", 0.7, False)):
      drive, there = Told(13.0), (55.0, {"lamp": lamp})
      drive.run(seen, there)
      self.assertIsNotNone(drive.source.active, (lamp, seen))
      drive.gas(0.3)
      self.assertEqual(drive.source.active is not None, stops, (lamp, seen))

  def test_a_tap_over_the_line_drives_on(self):
    drive, there = Told(11.0), (60.0, {"kind": "stopSign", "onMap": True})
    while drive.x < 59.0 and drive.v > 0.8:
      drive.run(DT_MDL, there)
    while drive.x < 60.2:
      drive.gas(DT_MDL)
    drive.asked.clear()
    drive.run(5.0, there, planned=1.0)
    self.assertFalse(any(drive.asked) or drive.source.hold)

  def test_after_standing_a_tap_is_enough(self):
    drive, there = Told(11.0), (60.0, {"kind": "stopSign", "onMap": True})
    drive.run(20.0, there)
    self.assertTrue(drive.source.hold)
    drive.gas(0.2)
    drive.asked.clear()
    drive.run(5.0, there, planned=1.0)
    self.assertFalse(any(drive.asked) or drive.source.hold)

  def test_the_next_sign_still_counts(self):
    """Driving on at one stop sign isn't driving on at the one at the next corner"""
    drive, two = Told(11.0), [(60.0, {"id": 1, "kind": "stopSign"}), (100.0, {"id": 2, "kind": "stopSign"})]
    drive.run(20.0, *two)
    self.assertTrue(drive.source.hold)
    drive.source.reset()
    drive.v = 6.0
    drive.run(20.0, *two)
    self.assertTrue(drive.source.hold and 95.0 < drive.x < 101.0, drive.x)

  def test_too_late(self):
    """First seen right in front of a fast car: this isn't the one to slam the brakes"""
    drive = Drive([], [(250.0, "stopSign")], speed=20.0)
    drive.mapped = []
    drive.run(until=205)
    drive.mapped, drive.things = [(250.0, "stopSign")], [sign()]
    drive.run(until=300)
    self.assertFalse(drive.asked)

  def test_how_hard(self):
    """What the camera sees may take HARDEST, a ramp at a time. What only the map says may not: then the same stop is begun earlier or not at all"""
    drive = Told(16.0).run(1.0, (75.0, {}))
    self.assertLess(max(drive.asked), 1.2)
    self.assertTrue(ALONE + 0.1 < max(drive.run(12.0, (75.0, {})).asked) < HARDEST + 0.01)
    self.assertTrue(drive.source.hold)
    alone = {"camera": False, "onMap": True, "kind": "stopSign"}
    self.assertEqual(max(Told(16.0).run(4.0, (75.0, alone)).asked), 0.0)
    self.assertTrue(0.5 < max(Told(16.0).run(12.0, (95.0, alone)).asked) < ALONE + 0.01)

  def test_not_too_late_for_good(self):
    """Told far too near at first, as from afar: nothing yet. With the right place it is a stop like any other"""
    drive = Told(16.0).run(1.0, (30.0, {}))
    self.assertEqual(max(drive.asked), 0.0)
    drive.run(20.0, (100.0, {}))
    self.assertTrue(drive.source.hold and 96.0 < drive.x < 101.0, drive.x)

  def test_slower_when_both_agree(self):
    """Too late to stop at the line, but not by much: with map and camera the car brakes all the same, with the camera alone it doesn't begin"""
    both, camera = (Told(16.0).run(2.0, (62.0, {"onMap": mapped})) for mapped in (True, False))
    self.assertGreater(max(both.asked), 1.5)
    self.assertEqual(max(camera.asked), 0.0)

  def test_the_end_of_a_stop(self):
    """The light's place moves behind the car, or it isn't told anymore, at a walking pace at the line: the car comes to a stand. Green ends it"""
    red, green = {"onMap": True}, {"onMap": True, "action": "nothing"}
    for then, stands in (([], True), ([(60.0, green)], False), ([(60.0, green), (57.0, red)], True)):
      drive = Told(11.0)
      while drive.v > 2.5:
        drive.run(DT_MDL, (60.0, red))
      self.assertGreater(drive.x, 55.0)
      drive.asked = []
      drive.run(6.0, *then)
      self.assertEqual(drive.v < 0.1, stands, then)
      self.assertEqual(drive.source.hold, stands, then)

  def test_a_stop_that_approach_makes(self):
    """Left to it, until that isn't enough, or until it doesn't mean to stop there anymore"""
    sign = {"onMap": True, "kind": "stopSign"}

    def drive_on(drive, seconds, planned):
      for _ in range(round(seconds / DT_MDL)):
        drive.source.planned_stops = (planned - drive.x,) if planned else ()
        drive.run(DT_MDL, (130.0, sign))
      return drive

    for planned, begins in ((None, False), (70.0, False), (126.0, True), (150.0, True)):  # a stop somewhere else doesn't count. From afar the places may differ
      drive = drive_on(Told(15.6), 4.0, planned)
      self.assertEqual(max(drive.asked) == 0.0, begins, planned)
    self.assertGreater(drive_on(drive, 0.3, None).asked[-1], 0.2)
    drive_on(drive, 15.0, None)
    self.assertTrue(drive.source.hold and 127.0 < drive.x < 131.0, drive.x)

    never = drive_on(Told(15.6), 16.0, 128.0)  # approach.py means to stop and doesn't brake: too late for the line, but slow over it
    self.assertTrue(0.0 < max(never.asked) < seen_stops.HARDEST_SIGN + 0.01)
    self.assertLess(never.v, 3.0)

  def _stands_by_approach(self, kind="stopSign", car=None):
    """approach.py has stopped the car 4 m before the line, and this source had nothing to do"""
    drive, there = Told(0.0), (4.0, {"onMap": True, "kind": kind, **({"lamp": "red"} if kind == "signal" else {})})
    drive.source.planned_stops = (0.0,)
    if car is not None:
      self._lead(drive, car)
    drive.run(2.0, there)
    return drive, there

  def test_driving_on_from_a_stop_that_approach_made(self):
    """Gas for 0.4 to 2 s, and let go before the line, where the car stopped again and was held (simulated, 2 of 6)"""
    for kind in ("stopSign", "signal"):
      for seconds in (0.4, 1.0, 2.0):
        with self.subTest(kind=kind, seconds=seconds):
          drive, there = self._stands_by_approach(kind)
          drive.source.hold = False
          drive.gas(seconds, 1.2)
          drive.source.planned_stops = ()
          drive.asked.clear()
          drive.run(6.0, there, (there[0] + 3.0, {**there[1], "id": 9}), planned=0.5)  # the camera has it a second time
          self.assertFalse(any(drive.asked) or drive.source.hold)
          drive.run(20.0, (drive.x + 50.0, {**there[1], "id": 11}))
          self.assertTrue(drive.source.hold, "the next one counts")

  def test_driving_on_while_approach_brakes(self):
    """A long press on the way ends that stop as well, a tap doesn't"""
    for seconds, stops in ((0.4, True), (1.5, False)):
      drive, there = Told(9.0), (45.0, {"onMap": True, "kind": "stopSign"})
      drive.source.planned_stops = (43.0,)
      drive.run(0.5, there)
      self.assertIsNone(drive.source.active)
      drive.gas(seconds, 0.5)
      drive.source.planned_stops = ()
      drive.run(20.0, there, planned=0.0)
      self.assertEqual(drive.source.hold, stops, (seconds, drive.x))

  def test_stands_where_the_camera_shows_room(self):
    """0000003d 6:21: approach.py stood farther on, but this one had begun first"""
    ends = []
    for more in (None, 0.8, 5.0):
      drive = Told(9.0)
      while drive.v > 0.0 and drive.x < 60.0:
        drive.source.stands = None if more is None else max(40.0 + more - drive.x, 0.0)
        drive.run(DT_MDL, (40.0, {"onMap": True, "kind": "stopSign"}))
      ends.append(drive.x)
    self.assertAlmostEqual(ends[1] - ends[0], 0.8, delta=0.4)
    self.assertLess(ends[2] - ends[0], 1.2 + 0.4)

  def test_gas_behind_a_car_is_not_for_the_sign(self):
    """Second in the row: he sets off with the car ahead, and has yet to stop at the line himself"""
    drive, there = Told(0.0), (14.0, {"onMap": True, "kind": "stopSign"})
    drive.source.planned_stops = (0.0, 12.0)
    self._lead(drive, 6.0)
    drive.run(2.0, there)
    self.assertTrue(drive.source.behind_car)
    self._lead(drive, 14.0, 3.0)
    drive.gas(1.2, 1.2)
    self._lead(drive)
    drive.source.planned_stops = ()
    drive.run(20.0, there, planned=0.5)
    self.assertTrue(drive.source.hold and drive.x < 16.0, drive.x)

  @staticmethod
  def _lead(drive, distance=None, speed=0.0):
    msg = messaging.new_message('radarState', valid=True)
    if distance is not None:
      msg.radarState.leadOne.present, msg.radarState.leadOne.dRel, msg.radarState.leadOne.vLead = True, distance, speed
    drive.sm.send(msg)

  def test_queue_at_a_light(self):
    """Behind a car at a red light the driver doesn't have to press the gas once it is green, also with the line told too near. First at the line, yes"""
    red, green = (60.0, {"onMap": True}), (60.0, {"onMap": True, "action": "nothing"})
    for lead, held in ((None, True), (5.0, False), (30.0, True)):
      with self.subTest(lead=lead):
        drive = Told(11.0)
        self._lead(drive, lead)
        drive.run(16.0, red)
        self.assertLess(drive.v, 0.1)
        self.assertEqual(drive.source.hold, held)
        self._lead(drive, lead, 3.0)  # it drives off, and the light's change is told a little later
        drive.run(1.0, red).run(1.5, green)
        self.assertEqual(drive.source.hold, held)
        self.assertEqual(drive.asked[-1] > 0.0, held)

  def test_car_ahead_turns_right_on_red(self):
    drive = Told(11.0)
    self._lead(drive, 5.0)
    drive.run(16.0, (60.0, {"onMap": True}))
    self.assertFalse(drive.source.hold)
    self._lead(drive)
    drive.run(4.0, (60.0, {"onMap": True}))
    self.assertTrue(drive.source.hold)
    self.assertGreater(min(drive.asked[-60:]), 0.0)

  def test_queue_at_a_stop_sign(self):
    """Second in the queue it moves up once the car ahead has gone, and stops again at the line"""
    sign = (30.0, {"kind": "stopSign", "onMap": True})
    drive = Told(6.0)
    drive.run(2.0, sign)
    drive.x, drive.v = 23.0, 0.0  # the car ahead made it stop here, 7 m before the line
    drive.source.odometer = drive.x
    self._lead(drive, 5.0)
    drive.run(3.0, sign)
    self.assertFalse(drive.source.hold)
    self._lead(drive, 7.0, 2.0)
    drive.run(1.5, sign, planned=1.5)
    self.assertGreater(drive.v, 0.3)
    self._lead(drive)
    drive.run(10.0, sign, planned=1.5)
    self.assertLess(drive.v, 0.1)
    self.assertGreater(drive.x, 28.0)
    self.assertLess(drive.x, 31.0)
    self.assertLess(max(drive.asked[-200:]), 1.9)
    self.assertTrue(drive.source.hold)

  def test_signsd_ends(self):
    drive = Drive([sign()], [(250.0, "stopSign")]).run(until=200)
    self.assertTrue(drive.asked)
    drive.alive = False
    drive.log = []
    drive.run(30, until=330)
    self.assertGreaterEqual(drive.at, 330)
    self.assertFalse(drive.log[-1][-1])

  def test_in_plannerd(self):
    """Off, it isn't there. On, it is one of the sources, and says in the log what it did"""
    params = Params()
    params.put("WhiskersSeenStops", 0, block=True)
    self.assertNotIn("seenStop", slowdowns.Slowdowns(sonata_cp(), DT_MDL).sources)
    params.put("WhiskersSeenStops", 1, block=True)
    CP = sonata_cp()
    CP.openpilotLongitudinalControl = True
    down = slowdowns.Slowdowns(CP, DT_MDL)
    self.assertIn("seenStop", down.sources)
    sources = set(down.sources)
    down.update(Messages(), 10.0, 0.0, 0.0, (40.0,))
    self.assertEqual(down.sources["seenStop"].planned_stops, (40.0,))
    drive = Drive([sign()], [(250.0, "stopSign")]).run(until=215)
    down.sources["seenStop"] = drive.source
    self.assertLess(down.update(drive.sm, drive.v, drive.a, 0.0), -0.4)
    self.assertEqual(down.slowed_by, "seenStop")
    self.assertEqual(set(down.sources), sources, "a slowdown failed, and was off")
    plan = messaging.new_message('whiskersSpeedPlan')
    down.fill(plan.whiskersSpeedPlan)
    wish = plan.whiskersSpeedPlan.seenStop
    self.assertTrue(wish.active)
    self.assertEqual((wish.speed, str(plan.whiskersSpeedPlan.slowedBy)), (0.0, "seenStop"))
    self.assertAlmostEqual(wish.distance, 248 - drive.at, delta=4.0)
