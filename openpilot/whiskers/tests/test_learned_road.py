"""What the driving does with a road it remembers: closed loops with real messages, in plannerd's 20 Hz and with the lane guard."""
import math
import unittest

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.whiskers import slowdowns
from openpilot.whiskers.lane_guard import HALF_WIDTH, STRAIGHT_MARGIN, LaneGuard
from openpilot.whiskers.learned_road import (EXTRA_ROOM, JUNCTION_MOST, MIN_CURVE_SPEED, SERVICE, STOP_HARDEST, STOP_JERK, LearnedCurves, LearnedMargin,
                                             LearnedStops)
from openpilot.whiskers.map_curves import JERK, MAX_DECEL
from openpilot.whiskers.tests import test_lane_guard, test_map_curves

MPH = CV.MPH_TO_MS
LEARNED = {"passes": 4, "times": 4, "days": 3, "learned": True}
ONCE = {"passes": 1, "times": 1, "days": 1, "learned": False}


class Memory(test_map_curves.FakeSM):
  def camera(self, *stops, looking=True):
    """What signsd says, m ahead of the car"""
    msg = messaging.new_message('whiskersRoadSigns', valid=True)
    msg.whiskersRoadSigns.looking, msg.whiskersRoadSigns.stops = looking, list(stops)
    self._set('whiskersRoadSigns', msg)

  def signal(self, right: bool, on: bool = True):
    msg = messaging.new_message('carState', valid=True)
    msg.carState.rightBlinker, msg.carState.leftBlinker = on and right, on and not right
    self._set('carState', msg)

  def signs(self, *stops):
    msg = messaging.new_message('whiskersMapInfo', valid=True)
    msg.whiskersMapInfo.stops = list(stops)
    self._set('whiskersMapInfo', msg)

  def road(self, valid=True, **fields):
    msg = messaging.new_message(SERVICE, valid=valid)
    for name, value in fields.items():
      setattr(msg.whiskersRoadMemory, name, value)
    self._set(SERVICE, msg, valid)


class CurveDrive(test_map_curves.Drive):
  """The same closed loop as for the map's curves, without a map and without a route: only the memory speaks."""

  def __init__(self, comfort=35 * MPH, seen=LEARNED, **kwargs):
    super().__init__(source=LearnedCurves(None, DT_MDL), **kwargs)
    self.comfort, self.seen = comfort, seen
    self.sm = Memory()
    self.sm.signal(True, False)
    self.sm.road()
    self.sm.map_info = self.say

  def say(self, curves, on_route=True, valid=True):
    self.sm.road(valid, curves=[{"start": c["start"] - 30, "tight": c["start"], "end": c["end"], "radius": c["radius"], "heading": c["heading"],
                                 "seen": self.seen, "speed": self.comfort} for c in curves])


class TestCurves(unittest.TestCase):
  def test_a_curve_it_knows(self):
    drive = CurveDrive().until(x=900)
    assert 33 * MPH <= drive.speed_at(500) <= 38 * MPH, drive.speed_at(500)
    assert drive.accels.min() >= -MAX_DECEL - 1e-6 and np.abs(np.diff(drive.accels)).max() / DT_MDL <= JERK + 0.01
    assert all(wish is None or min(planned, wish) <= planned for _, _, planned, wish, _ in drive.log)
    assert drive.source.active is None and drive.source.accel is None, "released behind it"

  def test_not_after_one_drive(self):
    assert not CurveDrive(seen=ONCE).until(x=700).braked

  def test_the_camera_has_to_agree(self):
    drive = CurveDrive()
    drive.model_sees = False
    drive.until(x=700)
    assert drive.source.why == "the model sees a straight road" and drive.speed_at(690) > drive.speed_at(drive.braked[-1][0])

  def test_a_turn_at_a_junction_has_a_floor(self):
    drive = CurveDrive(comfort=2.0, radius=20.0, length=30.0, at=400, speed=35 * MPH)
    drive.until(x=395)
    assert drive.v >= MIN_CURVE_SPEED - 0.5, drive.v

  def test_a_turn_at_a_junction_is_slowed_for_late(self):
    """0000004d, 1:37: it began 144 m before the turn, and the driver pressed the gas"""
    drive = CurveDrive(comfort=6.0, radius=20.0, length=33.0, at=400, speed=33 * MPH)
    drive.until(x=400)
    assert 50 < 400 - drive.braked[0][0] < 90, 400 - drive.braked[0][0]
    assert drive.v < 7.5 and drive.accels.min() >= -JUNCTION_MOST - 1e-6, (drive.v, drive.accels.min())

  def test_the_gas_before_a_turn_at_a_junction(self):
    """He goes on, until he signals for it after all or the model's path has it"""
    for signal, sees in ((False, False), (True, False), (False, True)):
      drive = CurveDrive(comfort=6.0, radius=20.0, length=33.0, at=400, speed=33 * MPH)
      drive.model_sees = False
      drive.until(x=335)
      assert drive.braked and drive.source.active is not None
      drive.source.reset()
      drive.v, before = 33 * MPH, len(drive.log)
      drive.model_sees = sees
      drive.sm.signal(right=drive.curve()["heading"] > 0, on=signal)
      drive.until(x=375)
      assert any(wish is not None and wish < -0.3 for *_, wish, _ in drive.log[before:]) == (signal or sees), (signal, sees)

  def test_he_signals_the_other_way(self):
    """00000051, 16:44: all drives had turned left there, he signaled to the right and did that, and it braked with 2.0 for the left turn"""
    for since in (0, 335):  # before it would begin, and while it slows down
      drive = CurveDrive(comfort=6.0, radius=20.0, length=33.0, at=400, speed=33 * MPH)
      drive.until(x=since)
      assert bool(drive.braked) == (since > 0)
      drive.sm.signal(right=drive.curve()["heading"] < 0)
      before = len(drive.log)
      drive.until(x=380)
      assert drive.source.active is None and all(wish is None or wish > -0.3 for *_, wish, _ in drive.log[before + 40:]), since

  def test_the_camera_sees_a_bend_the_other_way(self):
    drive = CurveDrive(comfort=6.0, radius=20.0, length=33.0, at=400, speed=33 * MPH)
    drive.until(x=340)
    curve = drive.source.active
    assert curve is not None and drive.source._model_view(drive.sm, curve) == "bends"
    curve.side = -curve.side
    assert drive.source._model_view(drive.sm, curve) != "bends"

  def test_no_longer_known(self):
    drive = CurveDrive().until(x=350)
    assert drive.braked
    drive.sending = False
    drive.sm.road(valid=False)
    drive.until(seconds=6)
    assert drive.source.active is None and drive.source.accel is None

  def test_bad_numbers(self):
    good = {"start": 170., "tight": 200., "end": 300., "radius": 80., "heading": 90., "seen": LEARNED, "speed": 12.}
    for key, value in (("speed", 0.0), ("speed", math.nan), ("tight", math.inf), ("end", -5.0), ("heading", math.nan), ("radius", math.nan)):
      source, sm = LearnedCurves(None, DT_MDL), Memory()
      sm.road(curves=[good | {key: value}])
      assert source.update(sm, 30.0, 0.0, 0.0) is None, (key, value)


class StopDrive:
  """A car that would keep its speed, and never sees the line by itself."""

  def __init__(self, at=400.0, speed=40 * MPH, sure=True, first=0.0, every=20, wobble=0.0):
    self.at, self.set, self.v, self.a, self.x, self.frame = at, speed, speed, 0.0, 0.0, 0
    self.sure, self.first, self.every, self.wobble = sure, first, every, wobble
    self.lines = [at]
    self.light = lambda x: None  # the lamp that the camera sees from here, or None
    self.on_map: dict | None = None
    self.source, self.sm = LearnedStops(None, DT_MDL), Memory()
    self.sm.road()
    self.valid = self.sending = True
    self.log: list[tuple[float, float, float]] = []

  def step(self, engaged=True):
    self.sm.updated = dict.fromkeys(self.sm.updated, False)
    if self.sending and self.frame % self.every == 0 and self.x >= self.first:
      off = self.wobble * (1 if self.frame // self.every % 2 else -1)
      self.sm.road(self.valid, stops=[{"distance": at - self.x + off, "seen": LEARNED, "always": True, "sure": self.sure} for at in self.lines
                                      if at - self.x > -10])
    lamp = self.light(self.x)
    if lamp is not None and self.frame % 5 == 0:
      self.sm.camera({"id": 7, "kind": "signal", "distance": self.at + 12 - self.x, "camera": True, "strong": True, "lamp": lamp,
                      "action": "stop" if lamp == "red" else "nothing"})
    if self.on_map is not None and self.frame % 20 == 0:
      self.sm.signs(self.on_map | {"distance": self.at - 5 - self.x})
    planned = float(np.clip((self.set - self.v) * 0.5, -1.2, 1.5))
    if engaged:
      wish = self.source.update(self.sm, self.v, self.a, planned)
      assert wish is None or math.isfinite(wish)
      self.a = planned if wish is None else min(planned, wish)
    else:
      self.source.reset()
      self.a = 0.5
    self.v = max(self.v + self.a * DT_MDL, 0.0)
    self.x += self.v * DT_MDL
    self.log.append((self.x, self.v, self.a))
    self.frame += 1

  def until(self, x=math.inf, seconds=90.0, engaged=True, standing=False):
    end = self.frame + round(seconds / DT_MDL)
    while self.frame < end and self.x < x and not (standing and self.v == 0):
      self.step(engaged)
    return self


class TestStops(unittest.TestCase):
  def test_at_the_line_from_any_speed(self):
    for speed in (15, 25, 35, 45, 55, 65):
      for wobble in (0.0, 1.5):
        drive = StopDrive(speed=speed * MPH, at=600, wobble=wobble).until(seconds=130, standing=True)
        assert 595.5 <= drive.x <= 600.5 + wobble, (speed, wobble, drive.x)
        accels = np.array([a for *_, a in drive.log])
        assert accels.min() >= -1.2 - wobble / 4 > -STOP_HARDEST, (speed, wobble, accels.min())
        assert np.abs(np.diff(accels)).max() / DT_MDL <= STOP_JERK * 2 + 0.01
        drive.step()
        assert drive.source.hold

  def test_then_openpilot_has_it_again(self):
    drive = StopDrive().until(standing=True).until(seconds=1.5)
    assert not drive.source.active and not drive.source.hold and drive.source.why == "stopped"
    drive.until(seconds=15)
    assert drive.x > drive.at + 30, "it isn't stopped a second time at the same line"

  def test_only_where_it_is_sure(self):
    assert StopDrive(sure=False).until(x=450).v > 39 * MPH

  def test_too_late_is_left_to_the_driver(self):
    drive = StopDrive(first=330.0).until(x=450)
    assert min(a for *_, a in drive.log) >= -0.01, "70 m at 40 mph would take 2.3 m/s^2: a surprise for whoever is behind"

  def test_the_gas_pedal_drives_on(self):
    drive = StopDrive().until(x=330)
    assert drive.source.active and drive.a < -0.5
    drive.until(seconds=1.0, engaged=False)
    slowest = drive.v
    drive.until(x=420)
    assert min(v for x, v, _ in drive.log if 345 < x < 420) >= slowest - 0.3 and not drive.source.active

  def test_the_next_one_counts_again(self):
    drive = StopDrive()
    drive.lines = [400.0, 900.0]
    drive.until(x=330).until(seconds=1.0, engaged=False).until(x=420)
    drive.until(standing=True)
    assert 895 < drive.x < 901, drive.x

  def test_the_road_is_lost(self):
    for how in ("quiet", "invalid"):
      drive = StopDrive().until(x=330)
      assert drive.source.active
      if how == "quiet":
        drive.sending = False
      else:
        drive.valid = False
      drive.until(seconds=8)
      assert not drive.source.active and drive.source.accel is None and drive.v > 25 * MPH, how

  def test_a_green_light_that_no_map_has(self):
    drive = StopDrive()
    drive.light = lambda x: "green" if x > 200 else None
    drive.until(x=450)
    assert min(a for *_, a in drive.log) > -0.01 and drive.v > 39 * MPH

  def test_a_light_seen_while_it_brakes(self):
    drive = StopDrive()
    drive.light = lambda x: "green" if x > 330 else "other" if x > 200 else None
    drive.until(x=330)
    assert drive.source.active and drive.a < -0.5
    before = drive.v
    drive.until(x=450)
    accels = np.array([a for *_, a in drive.log])
    assert not drive.source.active and drive.source.why == "the camera sees a green light there" and min(v for x, v, _ in drive.log if x > 330) > before - 1.0
    assert np.abs(np.diff(accels)).max() / DT_MDL <= STOP_JERK * 2 + 0.01, "softly"

  def test_never_let_go_at_a_red_one(self):
    without = StopDrive().until(standing=True)
    for lamps in (lambda x: "red", lambda x: "red" if x < 340 else "other", lambda x: "yellow", lambda x: "other", lambda x: "green" if x < 200 else "red"):
      drive = StopDrive()
      drive.light = lamps
      assert drive.until(standing=True).log == without.log

  def test_a_sign_on_the_map_counts_more(self):
    without = StopDrive().until(standing=True)
    for on_map, stops in (({"basis": "mapped"}, True), ({"basis": "published"}, True), ({"basis": "learned"}, False), ({"facesUs": False}, False)):
      drive = StopDrive()
      drive.light, drive.on_map = lambda x: "green", {"kind": "stopSign", "facesUs": True} | on_map
      drive.until(x=450, seconds=40, standing=True)
      assert (drive.log == without.log) == stops and (drive.v == 0) == stops, on_map

  def test_what_it_says(self):
    drive = StopDrive().until(x=330)
    wish = messaging.new_message('whiskersSpeedPlan').whiskersSpeedPlan.learnedStop
    drive.source.fill(wish)
    assert wish.active and wish.accel < 0 and 60 < wish.distance < 75 and "always a stop here" in wish.why


class TestMargin(OpenpilotTestCase):
  CURVE = {"start": 40., "tight": 60., "end": 160., "radius": 120., "seen": LEARNED, "speed": 14., "cuts": True}

  def margin(self, on=True, heading=80.0, **fields):
    for name in ("WhiskersRoadMemory", "WhiskersLearnedMargin"):
      Params().put_bool(name, on, block=True)
    margin, sm = LearnedMargin(Params()), Memory()
    sm.road(curves=[self.CURVE | {"heading": heading} | fields])
    return margin, sm

  def test_only_on_the_inside_and_only_there(self):
    for heading, sides in ((80.0, (0.0, EXTRA_ROOM)), (-80.0, (EXTRA_ROOM, 0.0))):
      margin, sm = self.margin(heading=heading)
      found = []
      for i in range(1400):
        sm.updated[SERVICE] = i == 0
        if i % 100 == 0 and i:  # once a second, from where the car is by now
          moved = i * 0.15
          sm.road(curves=[self.CURVE | {"heading": heading, "start": 40. - moved, "tight": 60. - moved, "end": 160. - moved}])
        found.append(margin.update(sm, 15.0, DT_CTRL))
      assert found[100] == sides and found[1000] == sides, "from 2.5 s before to its end"
      assert found[1200] == (0.0, 0.0), found[1200]

  def test_not_without_a_reason(self):
    for fields in ({"cuts": False}, {"seen": ONCE}, {"start": 300., "end": 400.}, {"start": math.nan}):
      margin, sm = self.margin(**fields)
      assert margin.update(sm, 15.0, DT_CTRL) == (0.0, 0.0), fields

  def test_off(self):
    margin, _ = self.margin(on=False)
    assert margin.services == [] and margin.update(None, 15.0, DT_CTRL) == (0.0, 0.0)
    assert LearnedMargin(Params()).on is False
    Params().put_bool("WhiskersLearnedMargin", True, block=True)
    assert not LearnedMargin(Params()).on, "nothing is remembered"

  def test_a_failure_is_the_end_of_it(self):
    margin, _ = self.margin()
    assert margin.update({}, 15.0, DT_CTRL) == (0.0, 0.0) and not margin.on

  def test_in_the_lane_guard(self):
    """No room more or less with nothing said, and a bit more of a push with it."""
    assert LaneGuard().extra == (0.0, 0.0)
    after = {}
    for extra in ((0.0, 0.0), (0.0, EXTRA_ROOM), (EXTRA_ROOM, 0.0)):
      guard = LaneGuard()
      guard.extra = extra
      after[extra] = test_lane_guard.after(guard=guard, left=-1.95, right=1.25, bend=test_lane_guard.CURVE)
    assert after[0.0, EXTRA_ROOM] < after[0.0, 0.0] - 0.02 < 0, "farther from the right line, which is to the left"
    assert after[EXTRA_ROOM, 0.0] == after[0.0, 0.0], "the other line isn't close"

  def test_on_top_of_a_straight_road_s_margin(self):
    """Before a curve that it knows, the road is still straight: what was learned adds to the little that the guard keeps from the center line there."""
    def push(gap: float, extra: float) -> float:
      guard = LaneGuard(room=True)
      guard.extra = (extra, 0.0)
      left = -HALF_WIDTH - gap
      return test_lane_guard.after(guard=guard, left=left, right=left + 3.4)
    straight = STRAIGHT_MARGIN[0]
    assert push(straight + EXTRA_ROOM / 2, 0.0) == 0.0, "room to go around something"
    assert push(straight + EXTRA_ROOM / 2, EXTRA_ROOM) > 0.0, "less of it with a curve ahead that it has cut before"
    assert push(straight + EXTRA_ROOM + 0.05, EXTRA_ROOM) == 0.0, "the two add up, no more"


class TestInThePlanner(OpenpilotTestCase):
  def test_the_settings(self):
    from openpilot.tools.whiskers.lead_scenarios import sonata
    for param, field in (("WhiskersLearnedCurves", "learnedCurve"), ("WhiskersLearnedStops", "learnedStop")):
      Params().put_bool(param, False, block=True)
      assert field not in slowdowns.Slowdowns(sonata(), DT_MDL).sources
      Params().put_bool(param, True, block=True)
      sources = slowdowns.Slowdowns(sonata(), DT_MDL)
      assert field in sources.sources
      msg = messaging.new_message('whiskersSpeedPlan')
      msg.whiskersSpeedPlan.slowedBy = field  # the schema knows both
      assert hasattr(msg.whiskersSpeedPlan, field)


if __name__ == "__main__":
  unittest.main()
