"""Slowing down for a curve that only the map knows yet: closed loops with real messages, and in the real longitudinal planner."""
import math
import unittest

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.curve_speed import MAX_LAT_ACCEL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers import slowdowns
from openpilot.whiskers.map_curves import JERK, LATERAL, MAX_DECEL, MAX_SECONDS, MOST_LATERAL, PUSHED, WIDE, MapCurves, lateral

MPH = CV.MPH_TO_MS
RAMP = 122.0  # m radius: 35 mph at 2 m/s^2


class FakeSM(dict):
  def __init__(self):
    super().__init__()
    self.updated, self.valid = {}, {}
    self.map_info([])
    self.model(0.0, None)

  def _set(self, name, msg, valid=True):
    self[name], self.updated[name], self.valid[name] = getattr(msg.as_reader(), name), True, valid

  def map_info(self, curves, on_route=True, valid=True):
    msg = messaging.new_message('whiskersMapInfo', valid=valid)
    msg.whiskersMapInfo.onRoute, msg.whiskersMapInfo.curves = on_route, curves
    self._set('whiskersMapInfo', msg, valid)

  def model(self, v, bend, accel=0.0):
    """The model's path for the next 10 s: straight, but for the curve from bend[0] to bend[1] m with radius bend[2]."""
    msg = messaging.new_message('modelV2', valid=True)
    x = [max(v, 5.0) * t for t in ModelConstants.T_IDXS]
    msg.modelV2.position.x = x
    msg.modelV2.orientation.z = [float(np.clip(d - bend[0], 0, bend[1] - bend[0]) / bend[2]) if bend else 0.0 for d in x]
    msg.modelV2.action.desiredAcceleration = accel
    self._set('modelV2', msg)


class Drive:
  """20 Hz, as plannerd: a car that would keep its set speed, and a curve ahead. The map speaks once a second."""

  def __init__(self, at=500.0, length=150.0, radius=RAMP, speed=65 * MPH, advisory=0.0, source=None):
    self.at, self.length, self.radius, self.advisory = at, length, radius, advisory
    self.set, self.v, self.a, self.x, self.frame = speed, speed, 0.0, 0.0, 0
    self.source = source or MapCurves(None, DT_MDL)
    self.sm = FakeSM()
    self.on_route, self.sending, self.model_sees, self.camera_brakes = True, True, True, 0.0
    self.log: list[tuple[float, float, float, float | None, str]] = []  # x, v, planned, wish, why

  def curve(self):
    return {"start": self.at - self.x, "end": self.at + self.length - self.x, "radius": self.radius,
            "heading": math.degrees(self.length / self.radius), "advisorySpeed": self.advisory}

  def step(self):
    self.sm.updated = dict.fromkeys(self.sm.updated, False)
    if self.sending and self.frame % 20 == 0:
      self.sm.map_info([self.curve()] if self.at + self.length - self.x > -20 else [], self.on_route)
    bend = (self.at - self.x, self.at + self.length - self.x, self.radius) if self.model_sees else None
    self.sm.model(self.v, bend, self.camera_brakes)
    planned = float(np.clip((self.set - self.v) * 0.5, -1.2, 1.0))
    wish = self.source.update(self.sm, self.v, self.a, planned)
    accel = planned if wish is None else min(planned, wish)
    self.log.append((self.x, self.v, planned, wish, self.source.why))
    self.a = accel
    self.v = max(self.v + accel * DT_MDL, 0.0)
    self.x += self.v * DT_MDL
    self.frame += 1

  def until(self, x=math.inf, seconds=80.0):
    end = self.frame + round(seconds / DT_MDL)
    while self.frame < end and self.x < x:
      self.step()
    return self

  def speed_at(self, x):
    return next(v for at, v, *_ in self.log if at >= x)

  @property
  def accels(self):
    return np.array([planned if wish is None else min(planned, wish) for _, _, planned, wish, _ in self.log])

  @property
  def braked(self):
    return [(x, wish) for x, _, _, wish, _ in self.log if wish is not None and wish < -0.05]


class TestCurve(unittest.TestCase):
  def check_gentle(self, drive):
    accels = drive.accels
    assert accels.min() >= -MAX_DECEL - 1e-6, accels.min()
    assert np.abs(np.diff(accels)).max() / DT_MDL <= JERK + 0.01, np.abs(np.diff(accels)).max() / DT_MDL
    assert all(wish is None or min(planned, wish) <= planned for _, _, planned, wish, _ in drive.log)

  def test_the_ramp(self):
    drive = Drive().until(x=900)
    target = math.sqrt(LATERAL * RAMP)
    assert abs(target - 35 * MPH) < 0.3 and LATERAL < MAX_LAT_ACCEL
    assert drive.speed_at(500) <= target + 1.0, drive.speed_at(500)
    assert drive.speed_at(500) >= target - 2.0
    assert max(v for x, v, *_ in drive.log if 500 <= x <= 650) <= target + 1.0
    first = drive.braked[0][0]
    assert 150 < 500 - first < 500, "not too late, and not from the start"
    self.check_gentle(drive)
    assert drive.speed_at(899) > 29 - 8 and drive.source.active is None and drive.source.accel is None, "released behind the curve"

  def test_at_several_speeds_and_radii(self):
    for speed, radius in ((25, 30), (35, 60), (45, 60), (55, 150), (70, 122), (75, 250), (80, 400)):
      drive = Drive(at=600, radius=radius, speed=speed * MPH, length=max(radius * 0.8, 50)).until(x=800)
      target = max(math.sqrt(lateral(radius) * radius), 7.0)
      if speed * MPH <= target + 1.5:
        assert not drive.braked, (speed, radius)
        continue
      assert drive.speed_at(600) <= target + 1.5, (speed, radius, drive.speed_at(600), target)
      self.check_gentle(drive)

  def test_ramp_of_an_interchange(self):
    """0x21, 10:24: 300 m on the map, 63 mph. It braked to 52, and the driver drove the bend with 57 to 60"""
    assert not Drive(radius=300.0, length=400.0, speed=60 * MPH).until(x=950).braked
    drive = Drive(radius=300.0, length=400.0, speed=63 * MPH).until(x=950)
    assert min(v for x, v, *_ in drive.log if x <= 900) > 56 * MPH
    self.check_gentle(drive)
    assert Drive(radius=300.0, length=400.0, speed=75 * MPH).until(x=950).speed_at(500) < 64 * MPH, "it still slows down for what is too fast"

  def test_speeding_up_toward_a_curve(self):
    """0x21, 10:21 to 10:27: 61 mph, set to 65, a ramp for 57. It went to 64, and from there down to 56 with all the braking it may do"""
    wide = 291.0  # m, for the 57 mph that the ramp of 262 m had that day, when WIDE gave 0.5
    target = math.sqrt(lateral(wide) * wide)
    assert abs(target - 57 * MPH) < 0.3

    def drive(speed, at, radius=wide):
      drive = Drive(at=float(at), radius=radius, length=340.0)
      drive.v = speed * MPH
      return drive.until(x=at + 340.0)
    for speed, at in ((61, 230), (61, 150), (61, 120), (58, 180), (58, 300), (58, 500), (62, 100)):
      ramp = drive(speed, at)
      assert ramp.accels.min() > -0.9, (speed, at, ramp.accels.min())  # it was up to 1.5
      assert abs(ramp.speed_at(at) - target) < 0.3, (speed, at, ramp.speed_at(at))
      assert min(v for x, v, *_ in ramp.log if x < at + 340.0) > min(target, speed * MPH) - 0.2, "no slower than it has to be"
    for speed in (30, 45, 55):  # hardly faster than the curve allows when it gets there: left alone, as before
      assert not drive(speed, 230, radius=367.0).braked, speed

  def test_more_in_wide_bends(self):
    assert lateral(30.0) == lateral(120.0) == LATERAL, "corners and tight ramps as before"
    assert LATERAL < lateral(200.0) < lateral(300.0) == lateral(499.0) == LATERAL + WIDE[1][1] < MOST_LATERAL == MAX_LAT_ACCEL

  def test_not_when_slippery(self):
    drive = Drive(radius=300.0, length=400.0, speed=63 * MPH)
    drive.sm.data = drive.sm
    drive.sm.alive = {'whiskersCarState': True}
    msg = messaging.new_message('whiskersCarState', valid=True)
    msg.whiskersCarState.wipers, msg.whiskersCarState.outsideTempValid, msg.whiskersCarState.outsideTemp = "low", True, 1.0
    drive.sm._set('whiskersCarState', msg)
    assert drive.until(x=950).speed_at(500) <= math.sqrt(LATERAL * 300.0) + 1.0

  def test_advisory_sign(self):
    drive = Drive(advisory=25 * MPH).until(x=510)
    assert drive.speed_at(500) <= 25 * MPH * 1.1 + 1.0

  def test_a_curve_that_appears_late(self):
    drive = Drive(at=120)
    drive.until(x=300)
    self.check_gentle(drive)
    assert drive.braked and drive.accels.min() >= -MAX_DECEL - 1e-6

  def test_wide_or_slight_curves_are_left_alone(self):
    assert not Drive(radius=600).until(x=700).braked
    assert not Drive(length=30).until(x=700).braked, "14 degrees"

  def test_off_route(self):
    drive = Drive()
    drive.on_route = False
    assert not drive.until(x=700).braked

  def test_leaving_the_route(self):
    drive = Drive().until(x=350)
    assert drive.braked
    drive.on_route = False
    drive.until(seconds=4)
    assert drive.source.active is None and drive.source.accel is None

  def test_the_model_sees_a_straight_road(self):
    drive = Drive()
    drive.model_sees = False
    drive.until(x=700)
    assert drive.source.why == "the model sees a straight road"
    last = drive.braked[-1][0]
    assert 500 - 70 < last < 500, "given up once the curve is close enough to be seen"
    assert drive.speed_at(690) > drive.speed_at(last), "and the speed comes back"
    self.check_gentle(drive)

  def test_a_straight_road_where_the_map_has_a_short_curve(self):
    """A corner of the route that the car isn't taking. Under 15 m of length nothing ended it: 16 mph on a straight road."""
    for length, radius in ((8.0, 7.0), (12.0, 24.0), (14.0, 14.0), (16.0, 24.0), (25.0, 16.0)):
      for speed in (30 * MPH, 36 * MPH, 52 * MPH):
        drive = Drive(length=length, radius=radius, speed=speed)
        drive.model_sees = False
        drive.until(x=600)
        assert drive.source.why == "the model sees a straight road", (length, radius)
        assert drive.braked[-1][0] < 500 - 20 and min(v for _, v, *_ in drive.log) > 21 * MPH, (length, radius, speed / MPH)
        self.check_gentle(drive)
        taken = Drive(length=length, radius=radius, speed=speed).until(x=500)
        assert taken.v < 17 * MPH, "with the curve in the model's path it slows all the way"

  def test_the_map_goes_quiet(self):
    for how in ("stale", "invalid"):
      drive = Drive().until(x=350)
      assert drive.braked
      drive.sending = False
      if how == "invalid":
        drive.sm.map_info([drive.curve()], valid=False)
      drive.until(seconds=6)
      assert drive.source.active is None and drive.source.accel is None, how
      assert drive.log[-1][3] is None
      self.check_gentle(drive)

  def test_timeout(self):
    """Standing in front of a curve, as at a light: it can't hold on forever."""
    drive = Drive().until(x=350)
    drive.set = 0.0
    drive.until(seconds=MAX_SECONDS + 20)
    assert drive.source.active is None and drive.source.why == "timed out"
    assert drive.source.accel is None

  def test_the_camera_takes_over(self):
    drive = Drive().until(x=430)
    assert drive.source.active is not None
    drive.camera_brakes = -2.0  # the model now brakes harder than asked for
    drive.until(seconds=4)
    assert drive.source.why == "the camera slows for it" and drive.source.active is None

  def test_braking_the_model_doesnt_see_the_reason_for(self):
    drive = Drive().until(x=300)
    drive.camera_brakes = -2.0  # for something else, long before the curve is in view
    drive.until(seconds=2)
    assert drive.source.active is not None

  def test_two_curves(self):
    drive = Drive(at=500, radius=200)

    def both():
      second = {"start": 800 - drive.x, "end": 900 - drive.x, "radius": 60., "heading": 95.}
      return [drive.curve(), second]
    drive.sm.map_info = (lambda original: lambda curves, on_route=True, valid=True: original(both(), on_route, valid))(drive.sm.map_info)
    model = drive.sm.model  # which sees whichever of the two comes next
    drive.sm.model = lambda v, bend, accel=0.0: model(v, bend if drive.x < 650 else (800 - drive.x, 900 - drive.x, 60.), accel)
    drive.until(x=510)
    assert drive.speed_at(499) <= math.sqrt(LATERAL * 200) + 1.5
    drive.until(x=810)
    assert drive.speed_at(799) <= math.sqrt(LATERAL * 60) + 1.5

  def test_bad_numbers(self):
    for key, value in (("radius", 0.0), ("radius", math.nan), ("start", math.inf), ("end", -5.0), ("heading", math.nan)):
      source = MapCurves(None, DT_MDL)
      sm = FakeSM()
      sm.map_info([{"start": 200., "end": 300., "radius": 80., "heading": 90.} | {key: value}])
      assert source.update(sm, 30.0, 0.0, 0.0) is None, (key, value)

  def test_fill_and_reset(self):
    drive = Drive().until(x=350)
    wish = messaging.new_message('whiskersSpeedPlan').whiskersSpeedPlan.mapCurve
    drive.source.fill(wish)
    assert wish.active and wish.accel < 0 and abs(wish.speed - math.sqrt(LATERAL * RAMP)) < 0.1 and 0 < wish.distance < 200 and "mph curve" in wish.why
    drive.source.reset()
    assert drive.source.active is None and drive.source.accel is None

  def test_gas_in_front_of_a_curve(self):
    """The driver presses the gas for a second while it slows down. It used to brake again a second later, down to the same speed"""
    def pedal(drive, seconds, accel):
      for _ in range(round(seconds / DT_MDL)):
        drive.source.reset()
        drive.v += accel * DT_MDL
        drive.x += drive.v * DT_MDL
    fast = math.sqrt(LATERAL * RAMP)
    drive = Drive().until(x=270)
    begun, at = drive.v, drive.x
    pedal(drive, 1.0, 0.5)
    drive.until(x=700)
    assert drive.speed_at(500) <= PUSHED * fast + 1.0 and PUSHED ** 2 * LATERAL <= MAX_LAT_ACCEL + 0.01
    assert min(v for x, v, *_ in drive.log if at < x < 640) >= PUSHED * fast - 1.0, "as slow as if nobody had pressed it"
    assert begun < 65 * MPH

    drive = Drive().until(x=270)  # with the brake it is as before
    pedal(drive, 1.0, -2.0)
    drive.until(x=700)
    assert drive.speed_at(520) <= fast + 1.0

    drive = Drive().until(x=270)  # and so is the next curve
    pedal(drive, 1.0, 0.5)
    drive.radius = 80.0
    drive.at += 150.0
    drive.until(x=700)
    assert drive.speed_at(drive.at + 1) <= math.sqrt(LATERAL * 80.0) + 1.5


class TestInThePlanner(OpenpilotTestCase):
  """The real longitudinal planner of the Sonata, with the setting off and on."""

  def plan(self, on: bool, curve: bool = True, speed: float = 29.0):
    from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
    Params().put_bool("WhiskersMapCurves", on, block=True)
    CP = sonata()
    planner = LongitudinalPlanner(CP, init_v=speed)
    assert ("mapCurve" in planner.slowdowns.sources) == on
    sm = messaging.SubMaster(['carControl', 'carState', 'controlsState', 'radarState', 'modelV2', 'selfdriveState', 'vehicleParameters',
                              *slowdowns.SERVICES])
    targets = []
    for frame in range(100):
      messages = {name: messaging.new_message(name, valid=True) for name in
                  ('carControl', 'carState', 'controlsState', 'radarState', 'modelV2', 'selfdriveState', 'vehicleParameters', 'whiskersMapInfo')}
      cs = messages['carState'].carState
      cs.vEgo, cs.vCruise, cs.aEgo = speed, speed * 3.6, 0.0
      messages['controlsState'].controlsState.longControlState = 'pid'
      messages['selfdriveState'].selfdriveState.enabled = True
      model = messages['modelV2'].modelV2
      x = [speed * t for t in ModelConstants.T_IDXS]
      model.position.x, model.position.t, model.velocity.x = x, list(ModelConstants.T_IDXS), [speed] * len(x)
      model.acceleration.x = [0.0] * len(x)
      model.init('leadsV3', 3)
      model.orientation.z = model.orientationRate.z = [0.0] * len(x)
      model.action.desiredAcceleration = 0.5
      info = messages['whiskersMapInfo'].whiskersMapInfo
      info.onRoute = True
      if curve:
        info.curves = [{"start": 150., "end": 300., "radius": 80., "heading": 107.}]
      for name, msg in messages.items():
        sm.data[name] = getattr(msg.as_reader(), name)
        sm.updated[name] = name != 'whiskersMapInfo' or frame % 20 == 0
        sm.valid[name], sm.seen[name] = True, True
        sm.logMonoTime[name] = msg.logMonoTime
      planner.update(sm)
      targets.append(float(planner.output_a_target))
    return planner, targets

  def test_off_changes_nothing_and_on_slows(self):
    _, without = self.plan(False, curve=False)
    _, off = self.plan(False)
    planner, on = self.plan(True)
    assert off == without
    assert planner.slowdowns.slowed_by == "mapCurve" and on[-1] < -0.8 and min(on) >= -MAX_DECEL - 1e-6
    assert all(a <= b + 1e-6 for a, b in zip(on, off, strict=True))


if __name__ == "__main__":
  unittest.main()
