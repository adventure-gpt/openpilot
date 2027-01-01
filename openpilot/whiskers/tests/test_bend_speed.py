"""Slowing down a little before tight bends that the map and the model both show: bend_speed.py, with real messages."""
import math

import numpy as np

from openpilot.cereal import messaging
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.whiskers.bend_speed import HARDEST, HOLDS, MOST_BANK, OUT, WIDER, BendSpeed
from openpilot.whiskers.tests.test_route_turn import FakeSM
from openpilot.whiskers.tests.test_steering_torque import car_params

T = np.array(ModelConstants.T_IDXS)


class Drive:
  """20 Hz: a car on a road with one bend. share: how much of the bend the model has in its path before the car is in it."""
  def __init__(self, radius=60.0, heading=60.0, speed=15.0, share=0.5, side=1, at=150.0, drawn=None, roll=0.0, known=True):
    self.radius, self.heading, self.set, self.v, self.share, self.side, self.at = radius, heading, speed, speed, share, side, at
    self.length = radius * math.radians(heading)
    self.drawn = drawn or (lambda d: radius)  # m, the map's radius by the m to the bend
    self.x = self.a = 0.0
    self.frame, self.sm, self.map_says, self.log = 0, FakeSM(), True, []
    msg = messaging.new_message('vehicleParameters')
    msg.vehicleParameters.roll = roll      # positive: the right side is lower
    self.sm.put('vehicleParameters', msg, known)

  def step(self, source):
    sm, d = self.sm, self.at - self.x
    sm.updated = dict.fromkeys(sm.updated, False)
    if self.frame % 20 == 0 and self.map_says:
      msg = messaging.new_message('whiskersMapInfo', valid=True)
      if d + self.length > 0:
        msg.whiskersMapInfo.curves = [{"start": max(d, 0.0), "end": d + self.length, "radius": self.drawn(d), "heading": self.side * self.heading}]
      sm.put('whiskersMapInfo', msg)
    x = max(self.v, 1.0) * T
    msg = messaging.new_message('modelV2')
    msg.modelV2.position.x, msg.modelV2.velocity.x = x.tolist(), np.full(len(T), max(self.v, 1.0)).tolist()
    seen = self.share if d > 0 else 1.0
    msg.modelV2.orientationRate.z = np.where((x > d) & (x < d + self.length), self.side * seen * self.v / self.radius, 0.0).tolist()
    sm.put('modelV2', msg)
    planned = float(np.clip((self.set - self.v) * 0.5, -1.2, 1.5))
    wish = source.update(sm, self.v, self.a, planned)
    self.log.append((d, self.v, planned, wish))
    self.a += ((planned if wish is None else min(planned, wish)) - self.a) * DT_MDL / 0.3
    self.v += self.a * DT_MDL
    self.x += self.v * DT_MDL
    self.frame += 1

  def through(self):
    source = BendSpeed(car_params(), DT_MDL)
    while self.x < self.at + self.length + 100:
      self.step(source)
    return source

  def speeds(self, near, far):
    return [v for d, v, *_ in self.log if near <= d <= far]


class TestBendSpeed(OpenpilotTestCase):
  def test_slower_before_it(self):
    for side in (1, -1):
      drive = Drive(side=side)
      source = drive.through()
      wanted = math.sqrt(HOLDS * 60.0)
      assert min(drive.speeds(-drive.length, 0)) < wanted + 1.0 and min(drive.speeds(-200, 200)) > wanted - 0.7, "to what the steering holds, not further"
      assert min(wish for *_, wish in drive.log if wish is not None) >= -HARDEST[1] - 1e-6 and "60 m bend" in source.why
      assert not any(wish < -0.1 for d, *_, wish in drive.log if wish is not None and d < -32.0), "no braking from the tight part on"
      inside = [planned if wish is None else min(planned, wish) for d, _, planned, wish in drive.log if -drive.length < d < 0]
      assert max(inside) <= OUT + 0.01, "no leap out of it"

  def test_a_road_that_is_tilted_to_the_outside(self):
    """Drives 0x3a and 0x41: a left bend of 90 m on a road that falls away to the right. What holds it on a flat road doesn't there"""
    for side in (1, -1):
      def drive(side=side, **tilt):
        d = Drive(radius=90.0, heading=57.0, speed=14.2, side=side, **tilt)
        d.through()
        return d
      flat = drive()
      assert all(wish is None for *_, wish in flat.log), "0.8 m/s too fast is no reason"
      for same in (drive(roll=side * 0.04), drive(roll=-side * 0.04, known=False), drive(roll=math.nan)):
        assert same.log == flat.log, "nothing is faster or slower than on a flat road"
      outward = drive(roll=-side * 0.04)
      holds = HOLDS + WIDER[1][1] - 0.04 * 9.81
      assert all(v ** 2 / 90.0 < holds + 0.15 for v in outward.speeds(-40, -25)), "where it is tightest the steering holds it"
      assert min(outward.speeds(-200, 200)) > math.sqrt(holds * 90.0) - 0.7
      assert min(wish for *_, wish in outward.log if wish is not None) > -0.75
      steep = drive(roll=-side * 0.15)
      assert min(steep.speeds(-200, 200)) > math.sqrt((HOLDS + WIDER[1][1] - MOST_BANK) * 90.0) - 0.7, "a measured tilt that can't be is not believed"

  def test_a_little_more_in_wider_ones(self):
    """Torque holds 2.5 in the median from 70 m on, and 1.95 below that"""
    for radius, more in ((50.0, 0.0), (64.0, 0.0), (83.0, WIDER[1][1]), (100.0, WIDER[1][1])):
      drive = Drive(radius=radius, heading=70.0, speed=17.0)
      drive.through()
      assert abs(min(drive.speeds(-200, 200)) - math.sqrt((HOLDS + more) * radius)) < 0.7, (radius, min(drive.speeds(-200, 200)))

  def test_only_what_both_show(self):
    for drive in (Drive(share=0.1), Drive(radius=130.0), Drive(radius=25.0), Drive(heading=15.0), Drive(speed=11.0)):
      drive.through()
      assert all(wish is None or wish >= planned for d, _, planned, wish in drive.log if d > 0), (drive.radius, drive.share)
    drive = Drive()
    drive.map_says = False
    drive.sm.put('whiskersMapInfo', messaging.new_message('whiskersMapInfo'), False)
    source = drive.through()
    assert all(wish is None for *_, wish in drive.log) and source.active is None

  def test_in_the_bend_the_model_counts(self):
    """Two places on 2026-12-31, both braked in with 1.1 m/s^2: the map had 58 m only once the car was in a bend of about 95 m, and 87 m for one of about 100
    that the car was a little too fast for"""
    for radius, speed, share, drawn in ((95.0, 12.9, 0.9, lambda d: 58.0 if d < 5.0 else 130.0), (100.0, 15.2, 0.4, lambda d: 87.0)):
      drive = Drive(radius=radius, speed=speed, share=share, drawn=drawn)
      drive.through()
      inside = [wish for d, *_, wish in drive.log if d < -2.0 and wish is not None]
      assert min(inside, default=0.0) > -0.75, (radius, min(inside, default=0.0))
      assert min(drive.speeds(-drive.length, 0)) > min(speed, math.sqrt(HOLDS * radius)) - 1.5, (radius, min(drive.speeds(-drive.length, 0)))

  def test_all_of_it_in_a_bend_that_is_tighter_than_on_the_map(self):
    """0000003d, 3:51: 49 m where the map has 56, and the steering was at its limit. A little too fast there is no reason to brake less"""
    def hardest(share: float) -> float:
      drive, source = Drive(radius=56.0, speed=11.8), BendSpeed(car_params(), DT_MDL)
      drive.x = drive.at - 30.0
      while drive.x < drive.at + 14.0:
        drive.v, drive.a = 11.8, 0.0  # as a car that doesn't slow down
        drive.step(source)
        if drive.x > drive.at:
          drive.radius = 56.0 / share  # what the model has, on the same map
          drive.drawn = lambda d: 56.0
      return min(wish for d, *_, wish in drive.log if d < -4.0 and wish is not None)
    assert hardest(1.15) < -1.0 and hardest(1.0) < -1.0 and hardest(0.8) > -0.85, [hardest(share) for share in (1.15, 1.0, 0.8)]

  def test_as_tight_as_the_map_has_it(self):
    """Where the model has the bend too, the car still comes down to what the steering holds"""
    drive = Drive(radius=60.0, speed=16.0, share=0.9)
    drive.through()
    assert min(drive.speeds(-drive.length, 0)) ** 2 / 60.0 < HOLDS * 1.1

  def test_a_hint_is_a_gentle_reason(self):
    hint, sure = Drive(share=0.32), Drive(share=0.7)
    hint.through()
    sure.through()
    hardest = [min((wish for d, *_, wish in drive.log if wish is not None and d > 5), default=0.0) for drive in (hint, sure)]
    assert -HARDEST[0] - 0.1 < hardest[0] < 0 and hardest[1] < hardest[0]

  def test_the_model_changes_its_mind(self):
    drive, source = Drive(), BendSpeed(car_params(), DT_MDL)
    while drive.x < drive.at - 40:
      drive.step(source)
    assert source.active is not None
    drive.share = 0.0
    for _ in range(20):
      drive.step(source)
    assert source.active is None
