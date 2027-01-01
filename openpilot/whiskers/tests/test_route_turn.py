"""Turns of the route at corners: the slowdown, what the driving model is told, and "You Turn". With real messages."""
import itertools
import math

import numpy as np

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers.route_turn import (ALONE, ALONE_SPEED, FINISH_PARAM, GAS_SPEED, HARDEST, LEFT, NONE, OUT, RIGHT, SPEED_PARAM, SPEEDS, TELL_DISTANCE,
                                           TRY_PARAM, NextTurn, NoSignal, TurnDesire, TurnSpeed)
from openpilot.whiskers.tests.test_steering_torque import car_params
from openpilot.whiskers.tight_turn import NOT_TURNING, YourTurn

T = np.array(ModelConstants.T_IDXS)
LENGTH = 20.0  # m of the turn


class FakeSM(dict):
  def __init__(self):
    super().__init__()
    self.updated, self.valid = {}, {}
    self.put('whiskersLaneChange', messaging.new_message('whiskersLaneChange'), False)
    self.put('vehicleParameters', messaging.new_message('vehicleParameters'))

  def put(self, name, msg, valid=True):
    self[name], self.updated[name], self.valid[name] = getattr(msg.as_reader(), name), True, valid


class Drive:
  """20 Hz: a car that comes to a right angle of the route. The model plans it from `plans` m before on. stops: it wants to stand before it."""
  def __init__(self, at=150.0, side=RIGHT, speed=15.0, signal=60.0, plans=0.0, radius=13.0, heading=90.0, stops=None, at_corner=(), dt=DT_MDL):
    self.at, self.side, self.v, self.set, self.signal, self.plans, self.radius, self.heading = at, side, speed, speed, signal, plans, radius, heading
    self.model_stops, self.at_corner, self.dt = stops, list(at_corner), dt
    self.x = self.a = 0.0
    self.frame = 0
    self.sm = FakeSM()
    self.map_valid, self.nav_valid, self.off_route, self.straight_after = True, True, False, 0.0
    self.lag = 0.0  # m that the map has the turn farther ahead than it is
    self.log = []
    self.gas = self.brake = False

  def messages(self):
    sm = self.sm
    sm.updated = dict.fromkeys(sm.updated, False)
    d = self.at - self.x
    if self.frame % round(1 / self.dt) == 0:
      msg = messaging.new_message('whiskersNavState', valid=self.nav_valid)
      msg.whiskersNavState.offRoute = self.off_route
      if d > -LENGTH - 20:
        msg.whiskersNavState.turns = [{"start": d + self.lag, "end": d + self.lag + LENGTH, "radius": self.radius,
                                       "heading": self.side * self.heading, "tight": True}]
      sm.put('whiskersNavState', msg, self.nav_valid)
      msg = messaging.new_message('navInstruction', valid=self.nav_valid)
      msg.navInstruction.maneuverType, msg.navInstruction.maneuverModifier = 'turn', 'right' if self.side == RIGHT else 'left'
      msg.navInstruction.maneuverDistance = max(d + self.lag + LENGTH / 2, 0.0)
      sm.put('navInstruction', msg, self.nav_valid)
      msg = messaging.new_message('whiskersMapInfo', valid=self.map_valid)
      msg.whiskersMapInfo.stops = [{"distance": d - 4.0, "kind": kind} for kind in self.at_corner]
      sm.put('whiskersMapInfo', msg, self.map_valid)
    msg = messaging.new_message('carState')
    on = d < abs(self.signal) and d > -LENGTH
    side = self.side if self.signal > 0 else -self.side
    msg.carState.vEgo, msg.carState.leftBlinker, msg.carState.rightBlinker = self.v, on and side == LEFT, on and side == RIGHT
    msg.carState.gasPressed, msg.carState.brakePressed = self.gas, self.brake
    sm.put('carState', msg)
    msg = messaging.new_message('modelV2')
    v = np.full(len(T), max(self.v, 0.0))
    if self.model_stops is not None:
      v = np.maximum(self.v - self.v ** 2 / (2 * max(d - 4.0, 0.5)) * T, 0.0)  # at the line
    x = np.r_[0.0, np.cumsum(np.diff(T) * (v[1:] + v[:-1]) / 2)]
    rate = np.where((x > d) & (x < d + LENGTH) & (d < self.plans), self.side * math.radians(self.heading) / LENGTH * v, 0.0)
    model = msg.modelV2
    model.position.x, model.velocity.x, model.orientationRate.z = x.tolist(), v.tolist(), rate.tolist()
    model.orientation.z = np.r_[0.0, np.cumsum(np.diff(T) * rate[1:])].tolist()
    model.action.desiredCurvature = self.side * math.radians(self.heading) / LENGTH if -LENGTH < d < 0 and self.plans else 0.0
    sm.put('modelV2', msg)
    msg = messaging.new_message('controlsState')
    msg.controlsState.curvature = model.action.desiredCurvature
    sm.put('controlsState', msg)

  def step(self, source=None, gas=False):
    self.messages()
    planned = float(np.clip((self.set - self.v) * 0.5, -1.2, 1.2))
    if gas:  # as slowdowns.py does while the driver has the speed
      msg = self.sm['carState'].as_builder()
      msg.gasPressed = True
      self.sm['carState'] = msg.as_reader()
      source.watch(self.sm, self.v)
      source.reset()
      wish = None
    else:
      wish = source.update(self.sm, self.v, self.a, planned) if source is not None else None
    self.log.append((self.at - self.x, self.v, planned, wish))
    accel = 1.0 if gas else planned if wish is None else min(planned, wish)
    self.a += (accel - self.a) * min(self.dt / 0.3, 1.0)
    self.v = max(self.v + self.a * self.dt, 0.0)
    self.x += self.v * self.dt
    self.frame += 1

  def speed_at(self, d):
    return next(v for at, v, *_ in self.log if at <= d)

  @property
  def slowed(self):
    return [(d, wish) for d, _, planned, wish in self.log if wish is not None and wish < planned]


def through(drive, source=None, seconds=60.0):
  source = source or TurnSpeed(car_params(), drive.dt)
  while drive.x < drive.at + 80 and drive.frame < seconds / drive.dt:
    drive.step(source)
  return source


class TestTurnSpeed(OpenpilotTestCase):
  def test_in_time(self):
    for side in (LEFT, RIGHT):
      for speed in (9.0, 13.0, 15.5):
        drive = Drive(side=side, speed=speed, plans=30.0)
        through(drive)
        assert SPEEDS[0] - 0.2 < drive.speed_at(0.0) < 5.5, (speed, drive.speed_at(0.0))
        assert min(v for _, v, *_ in drive.log) > SPEEDS[0] - 0.4, "never as good as standing in the turn"
        assert all(wish is None or -HARDEST - 1e-6 <= wish for *_, wish in drive.log)
        assert drive.speed_at(-70.0) > 6.0, "and away again after it"
        out = [a for (d0, v0, *_), (_, v1, *_) in itertools.pairwise(drive.log) if -LENGTH < d0 < 0 for a in [(v1 - v0) / DT_MDL]]
        assert max(out) <= OUT + 0.1, "no leap in the turn"

  def test_only_the_route(self):
    """Nobody signals and the model goes straight on: a little slower, and then on."""
    drive = Drive(signal=0.0)
    through(drive)
    assert min(v for _, v, *_ in drive.log) > ALONE_SPEED - 0.3
    assert all(wish >= -ALONE - 1e-6 for _, wish in drive.slowed) and drive.slowed
    assert drive.speed_at(-40.0) > drive.speed_at(20.0) + 1.0

  def test_not_asked_for(self):
    for change in ("other side", "off route", "no navigation", "bend"):
      drive = Drive(signal=-60.0 if change == "other side" else 0.0, heading=30.0 if change == "bend" else 90.0)
      drive.off_route, drive.nav_valid = change == "off route", change != "no navigation"
      through(drive)
      late = [d for d, _ in drive.slowed if d < 35.0]
      assert not late if change == "other side" else not drive.slowed, change

  def test_never_faster(self):
    drive = Drive(plans=30.0)
    source = TurnSpeed(car_params(), DT_MDL)
    through(drive, source)
    assert all(b - a <= 0.151 * 1.01 or b == planned for (*_, planned, a), (*_, b) in itertools.pairwise(drive.log)
               if a is not None and b is not None), "back to the plan without a jerk"
    wish = messaging.new_message('whiskersSpeedPlan').whiskersSpeedPlan.routeTurn
    source.fill(wish)
    assert "right turn of 13 m" in wish.why

  def test_the_drivers_gas_in_a_turn(self):
    """2026-12-30, drive 21, 23:50 and 23:53: he gave gas in a left turn, and the car braked in it, and once more when it was behind him"""
    for lag in (0.0, 14.0, 24.0):
      for until in (-10.0, -LENGTH - 1.0):  # lets go in the middle, or right after it
        drive, source = Drive(side=LEFT, speed=12.0, plans=30.0, at=60.0), TurnSpeed(car_params(), DT_MDL)
        drive.v, drive.lag = 5.0, lag
        while drive.x < drive.at + 60:
          drive.step(source, gas=until < drive.at - drive.x < 12.0)
        after = [(d, wish) for d, _, planned, wish in drive.log if d < -LENGTH - 1.0 and wish is not None and wish < min(planned, 0.0)]
        assert all(b > a for (_, a), (_, b) in itertools.pairwise(after)) and min([d for d, _ in after], default=0.0) > -LENGTH - 10.0, \
          f"{lag} {until}: once the turn is over, braking for it only fades: {after}"
        inside = [wish for d, *_, wish in drive.log if d < until and wish is not None]
        assert min(inside, default=0.0) > -HARDEST

  def test_the_drivers_gas_before_a_turn(self):
    """6:05 of the same drive: down to 8 mph for a corner "of 9 m" that was one of 34. He knows better, but it still isn't a road for 33 mph"""
    lowest = {}
    for gas in (False, True):
      drive, source = Drive(speed=15.0, plans=0.0, radius=9.0), TurnSpeed(car_params(), DT_MDL)
      left = 25
      while drive.x < drive.at - 1.0:
        press = gas and left > 0 and (source.active or left < 25)
        left -= press
        drive.step(source, gas=press)
      lowest[gas] = drive.v
    assert lowest[False] < 5.0 and GAS_SPEED - 0.5 < lowest[True] < GAS_SPEED + 1.0, lowest

  def test_the_path_counts_after_the_gas(self):
    """What the model sees of a corner that is really tight slows the car all the same"""
    drive, source = Drive(speed=13.0, plans=35.0, radius=13.0), TurnSpeed(car_params(), DT_MDL)
    while drive.x < drive.at - 1.0:
      drive.step(source, gas=70.0 < drive.at - drive.x < 80.0 and source.last is not None)
      source.gas = True
    assert drive.v < 6.5, drive.v

  def test_the_gas_is_for_one_turn(self):
    drive, source = Drive(plans=30.0, at=60.0), TurnSpeed(car_params(), DT_MDL)
    while drive.x < drive.at + 5.0:
      drive.step(source, gas=drive.at - drive.x < 5.0)
    assert source.gas and source.done > 10.0
    drive.at += 160.0  # the next one, the same way
    while drive.x < drive.at - 60.0:
      drive.step(source)
    assert not source.gas and source.done == 0.0 and not source.turned

  def test_no_turn_from_before_the_drivers_part(self):
    """Drive 21, 6:05: he had driven himself for a while, and it braked with 1.8 m/s^2 for a corner that he had passed long before. The map had none there"""
    for ahead in (40.0, 5.0):
      drive, source = Drive(at=150.0), TurnSpeed(car_params(), DT_MDL)
      while drive.at - drive.x > ahead:
        drive.step(source)
      drive.at = drive.x - 1000.0  # he takes another way
      for _ in range(round(8.0 / DT_MDL)):
        drive.step(source, gas=True)
      drive.log.clear()
      for _ in range(round(5.0 / DT_MDL)):
        drive.step(source)
      assert not drive.slowed, f"{ahead}: {drive.slowed[:3]}"

  def test_another_turn_begins_anew(self):
    """Drive e, 31:40: after a turn that it hadn't seen end, it held the car back for the next one, 759 m ahead"""
    drive, source = Drive(at=150.0), TurnSpeed(car_params(), DT_MDL)
    while not source.active:
      drive.step(source)
    drive.at += 700.0  # another route
    while drive.at - drive.x > 150.0:
      drive.step(source)
    assert not [d for d, wish in drive.slowed if 160.0 < d < 690.0]

  def test_navd_goes_away(self):
    drive = Drive(plans=0.0)
    source = TurnSpeed(car_params(), DT_MDL)
    while drive.x < 110:
      drive.step(source)
    assert source.active
    for _ in range(100):
      drive.messages()
      drive.sm.updated['whiskersNavState'] = False
      wish = source.update(drive.sm, 8.0, 0.0, 0.5)
    assert wish is None and not source.active and source.next.turn is None

  def test_nonsense(self):
    turn = NextTurn(DT_MDL)
    for start, end, radius, heading in ((math.nan, 1, 9, 90), (10, 30, 0, 90), (10, 30, math.inf, 90), (10, 30, 9, math.nan)):
      sm = FakeSM()
      msg = messaging.new_message('whiskersNavState')
      msg.whiskersNavState.turns = [{"start": start, "end": end, "radius": radius, "heading": heading}]
      sm.put('whiskersNavState', msg)
      msg = messaging.new_message('navInstruction')
      msg.navInstruction.maneuverType, msg.navInstruction.maneuverModifier, msg.navInstruction.maneuverDistance = 'turn', 'right', 20.0
      sm.put('navInstruction', msg)
      assert turn.update(sm, 10.0) is None


class TestTurnDesire(OpenpilotTestCase):
  def told(self, drive, lat=True, ours=False, on=True, sees_route=True, gas=(39.0, 15.0)):
    """(m before the turn, what the model was told) while the car drives at its speed, with the gas held between these places"""
    Params().put_bool(TRY_PARAM, on, block=True)
    desire, last, said, speed = TurnDesire(Params()), None, [], TurnSpeed(car_params(), DT_MDL)
    while drive.x < drive.at + 30 and drive.frame < 2000:
      drive.gas = gas[1] < drive.at - drive.x < gas[0]
      drive.messages()
      drive.sm.updated.pop('modelV2', None)
      tell = desire.update(drive.sm, last, lat, sees_route, ours)
      if tell != log.Desire.none:
        said.append((drive.at - drive.x, tell))
      last = drive.sm['modelV2']
      drive.step(speed)
    self.desire = desire
    return said

  def test_told_with_the_drivers_signal(self):
    for side, desire in ((LEFT, log.Desire.turnLeft), (RIGHT, log.Desire.turnRight)):
      said = self.told(Drive(side=side, plans=30.0))
      assert said and {tell for _, tell in said} == {desire} and TELL_DISTANCE - 25 < said[0][0] <= TELL_DISTANCE - 5, said[:1]
      gaps = [a - b for (a, _), (b, _) in itertools.pairwise(said)]
      assert max(gaps) < 1.0, "told once, without a gap: only the beginning counts for the model"

  def test_not_told(self):
    """Each of these alone keeps it from being told."""
    assert not self.told(Drive(), on=False), "off by default"
    assert not Params().get_default_value(TRY_PARAM)
    assert not self.told(Drive(signal=0.0)), "no signal"
    assert not self.told(Drive(signal=-60.0)), "signal to the other side"
    assert not self.told(Drive(), ours=True), "WhiskersPilot's own signal doesn't say that the way is clear"
    assert not self.told(Drive(), lat=False), "the driver steers"
    assert not self.told(Drive(), sees_route=False), "the usual driving model doesn't know where the corner is"
    assert not self.told(Drive(), gas=(0.0, 0.0)), "without the driver's gas, also where the map has neither a light nor a sign"
    assert not self.told(Drive(at_corner=["signal"]), gas=(0.0, 0.0)), "a traffic light"
    assert not self.told(Drive(at_corner=["stopSign"])), "a stop sign that the car hasn't stood at"
    drive = Drive()
    drive.map_valid = False
    assert not self.told(drive), "without the map nobody knows about lights"
    drive = Drive()
    drive.off_route = True
    assert not self.told(drive)
    drive = Drive(speed=22.0)
    assert all(d < 45 for d, _ in self.told(drive)), "too fast at first"

  def test_after_the_stop_sign(self):
    Params().put_bool(TRY_PARAM, True, block=True)
    drive, desire, last = Drive(at_corner=["stopSign"], speed=8.0), TurnDesire(Params()), None
    said, waited = [], []
    for frame in range(1400):
      drive.gas = 700 <= frame < 760  # what lets go of a complete stop
      d = drive.at - drive.x
      if d < 6.0 and frame < 700:
        drive.v = drive.a = 0.0  # it stands at the sign
      elif d < 40.0:
        drive.v = min(max(drive.v, 0.1) + 0.05, 4.0) if d < 6.0 else 5.0
      drive.messages()
      tell = desire.update(drive.sm, last, True, True)
      last = drive.sm['modelV2']
      drive.x += drive.v * DT_MDL
      drive.frame += 1
      said.append((frame, d, tell))
      waited.append(desire.waits)
    first = next(frame for frame, _, tell in said if tell != log.Desire.none)
    assert first >= 730, "only once it is held"
    assert waited[699] and not any(waited[735:760]) and not waited[0], "it says what it waits for"
    assert all(tell == log.Desire.none for _, d, tell in said if d < -LENGTH - 5), "and not after the turn"

  def at_a_corner(self, corner, gas, stands=(200, 700), plan_stops=False, side=RIGHT, brake=(0, 0)):
    """Frames of being told. The car stands in front of the corner in these frames, and the gas is pressed in those."""
    Params().put_bool(TRY_PARAM, True, block=True)
    drive, desire, last, told, takes = Drive(at_corner=corner, speed=5.0, stops=True if plan_stops else None, side=side), TurnDesire(Params()), None, [], []
    for frame in range(1300):
      d = drive.at - drive.x
      if d < 6.0 and frame < stands[1] and stands[0] < stands[1]:
        drive.v = 0.0
      else:
        drive.v = 4.0 if d < 6.0 else 5.0
      drive.gas, drive.brake = gas[0] <= frame < gas[1], brake[0] <= frame < brake[1]
      drive.messages()
      if desire.update(drive.sm, last, True, True) != log.Desire.none:
        told.append(frame)
      takes.append(desire.takes)
      last = drive.sm['modelV2']
      drive.x, drive.frame = drive.x + drive.v * DT_MDL, drive.frame + 1
    assert any(takes), "the signal is for a turn that WhiskersPilot makes, so it doesn't pause the steering"
    return told

  def test_gas_is_the_go_ahead(self):
    for corner in (["signal"], ["stopSign"], ["signal", "stopSign"]):
      told = self.at_a_corner(corner, gas=(700, 740))
      assert told and 729 <= told[0] < 735, (corner, told[:1])
      assert not self.at_a_corner(corner, gas=(0, 0)), "it moves along, as behind a car, and nobody has said that the way is clear"
      assert not self.at_a_corner(corner, gas=(300, 340), stands=(200, 700)), "it stood again since"
    told = self.at_a_corner(["signal"], gas=(700, 740), plan_stops=True)
    assert told and told[0] < 735, "a right turn on red is the driver's to decide"

  def test_a_tap_moves_the_car_up(self):
    """2026-12-31, at a red light and in front of a road: 0.7 and 1.2 s of gas, to see more"""
    for corner in (["signal"], ["stopSign"], []):
      for seconds in (0.7, 1.2):
        assert not self.at_a_corner(corner, gas=(700, 700 + round(seconds / DT_MDL))), (corner, seconds)

  def test_the_brake_calls_it_off(self):
    for corner in (["signal"], ["stopSign"], []):
      told = self.at_a_corner(corner, gas=(700, 735), brake=(738, 745))
      assert told and max(told) < 738, "and it takes a new go afterwards"
      assert not self.at_a_corner(corner, gas=(700, 740), brake=(700, 740)), "both feet"

  def test_not_left_at_a_red_light(self):
    assert not self.at_a_corner(["signal"], gas=(700, 740), plan_stops=True, side=LEFT)
    assert self.at_a_corner(["signal"], gas=(700, 740), side=LEFT), "the model goes, too"
    assert self.at_a_corner(["stopSign"], gas=(700, 740), plan_stops=True, side=LEFT), "a sign doesn't turn green"

  def test_no_turn_without_the_gas_where_the_map_has_nothing(self):
    """2026-12-31, from a parking lot onto a road: it would have turned at 8 mph"""
    never = (1, 0)
    assert not self.at_a_corner([], gas=(0, 0), stands=never) and not self.at_a_corner([], gas=(0, 0))
    assert self.at_a_corner([], gas=(500, 540), stands=never)

  def finishing(self, turned: float, plans=60.0, signal=60.0, sees_route=True, heading=90.0):
    """Where the driver, who turns by that many degrees from the corner on, would get the steering back"""
    drive, desire, last, where = Drive(speed=4.0, plans=plans, signal=signal, heading=heading), TurnDesire(Params()), None, []
    while drive.x < drive.at + 60:
      d = drive.at - drive.x
      drive.messages()
      done = -d / LENGTH * heading
      msg = messaging.new_message('controlsState')
      msg.controlsState.curvature = drive.side * math.radians(heading) / LENGTH if 0 < done < turned else 0.0
      drive.sm.put('controlsState', msg)
      assert desire.update(drive.sm, last, False, sees_route) == log.Desire.none, "it is never told"
      if desire.finish:
        where.append(done)
      last = drive.sm['modelV2']
      drive.x, drive.frame = drive.x + drive.v * DT_MDL, drive.frame + 1
    return where

  def test_finishes_what_the_driver_began(self):
    where = self.finishing(90.0)
    assert where and 43 < where[0] < 53, where[:1]
    assert not self.finishing(35.0), "not half of it yet: from there it ran wide and turned too far"
    assert not self.finishing(60.0, plans=-100.0), "the model wants to go straight on"
    assert not self.finishing(90.0, signal=-60.0) and not self.finishing(90.0, signal=0.0), "without the signal nothing is paused"
    assert not self.finishing(90.0, sees_route=False), "the usual driving model doesn't know where the road goes on"
    Params().put_bool(FINISH_PARAM, False, block=True)
    assert not self.finishing(90.0)

  def test_green_light_without_standing(self):
    never = (1, 0)
    assert self.at_a_corner(["signal"], gas=(500, 540), stands=never)
    assert not self.at_a_corner(["signal"], gas=(0, 0), stands=never)
    assert not self.at_a_corner(["signal"], gas=(0, 1300), stands=never), "a foot that is on the gas all the way says nothing about the corner"
    assert not self.at_a_corner(["stopSign"], gas=(500, 540), stands=never), "a stop sign takes a stop"

  def test_signal_is_not_for_a_lane_change(self):
    for param in (True, False):
      Params().put_bool(SPEED_PARAM, param, block=True)
      Params().put_bool(FINISH_PARAM, False, block=True)
      drive = Drive(speed=11.0)
      desire, helper, states = TurnDesire(Params()), DesireHelper(), set()
      while drive.x < drive.at - 10:
        drive.messages()
        CS = drive.sm['carState']
        desire.update(drive.sm, None, True, True)
        helper.update(NoSignal(CS) if desire.for_turn(CS) else CS, True, 0.0)
        states.add(int(helper.lane_change_state))
        drive.x += drive.v * DT_MDL
        drive.frame += 1
      assert (int(log.LaneChangeState.preLaneChange) in states) == (not param), (param, states)
    drive = Drive(at=400.0, signal=390.0, speed=11.0)          # more than 12 s and 200 m
    desire = TurnDesire(Params())
    for _ in range(40):
      drive.messages()
      desire.update(drive.sm, None, True, True)
      drive.x, drive.frame = drive.x + drive.v * DT_MDL, drive.frame + 1
    assert not desire.for_turn(drive.sm['carState']), "far from the turn the signal is for the lane"


class TestYourTurn(OpenpilotTestCase):
  def said(self, **kwargs):
    drive, notice, out, shown = Drive(dt=DT_CTRL, speed=8.0, at=80.0, **kwargs), YourTurn(), [], ""
    while drive.x < drive.at + 40:
      drive.messages()
      alert = notice.update(drive.sm, drive.sm['carState'], True, shown, False)
      shown = alert.alert_type if alert else ""
      if alert:
        out.append((drive.at - drive.x, alert))
      drive.x, drive.frame = drive.x + drive.v * DT_CTRL, drive.frame + 1
    return out

  def test_press_the_gas(self):
    drive, notice = Drive(dt=DT_CTRL, speed=0.0, at=6.0, side=LEFT), YourTurn()
    drive.messages()
    msg = messaging.new_message('whiskersLaneChange', valid=True)
    msg.whiskersLaneChange.turnWaits = True
    drive.sm.put('whiskersLaneChange', msg)
    alert = notice.update(drive.sm, drive.sm['carState'], True, "", False)
    assert (alert.alert_text_1, alert.alert_text_2) == ("Hold the Gas to Turn Left", "Once the way is clear")
    assert notice.update(drive.sm, drive.sm['carState'], False, "", False) is None

  def test_not_turning(self):
    out = self.said(plans=0.0)
    assert 12 < out[0][0] < 20 and out[0][1].alert_text_1 == "You Turn" and out[0][1].alert_type == NOT_TURNING
    sounds = [str(alert.audible_alert) for _, alert in out]
    assert sounds[0] != sounds[-1] and len({*sounds}) == 2 and sounds.count(sounds[0]) <= 2, "one chime"

  def test_silent(self):
    assert not self.said(plans=30.0), "the model plans it"
    assert not self.said(plans=0.0, signal=-60.0), "the driver goes the other way"
    without = self.said(plans=0.0, signal=0.0)
    assert without and len({str(alert.audible_alert) for _, alert in without}) == 1, "no signal, no chime"
    assert NONE == 0
