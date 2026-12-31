"""The set speed as the car's speedometer shows it: dash_speed.py, with the real planner and speed control."""
import math

import numpy as np

from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers import lead_scenarios as ls
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers.dash_speed import MOST, DashSpeed

MPH = 0.44704


def speedometer(v, more=0.0277, offset=-0.5):
  """What the Sonata's shows, m/s: whole km/h from the car, made whole mph as its carstate.py does. Fitted to four drives"""
  kph = math.floor((v / MPH * (1.0 + more) + offset) * 1.609344 + 0.5)
  return math.floor(kph * 0.621371 + 0.621371) * MPH


def drive(on, changes, seconds, start=60.0, shown=speedometer, metric=False):
  """An empty road. changes: (s, mph shown as the set speed). Returns rows of t, v, a, mph on the speedometer, mph set"""
  params = Params()
  params.put_bool("WhiskersDashSpeed", on, block=True)
  params.put_bool("IsMetric", metric, block=True)
  CP, v = sonata(), start * MPH
  planner, control, plant, sm = ls.LongitudinalPlanner(CP, init_v=v), ls.LongControl(CP), ls.Plant(CP, ls.BRAKE_LAG, None), ls.Messages()
  sm.updated = dict.fromkeys(('modelV2', 'carState', 'radarState', 'radarTracks'), True)
  planner.slowdowns.sources = {}  # they have tests of their own
  limits, a, command, rows, n = (ls.min_accel(CP), ls.CarControllerParams.ACCEL_MAX), 0.0, 0.0, [], len(ModelConstants.T_IDXS)
  for t in np.arange(0.0, seconds, DT_MDL):
    chosen = [mph for when, mph in changes if when <= t][-1]
    model = log.ModelDataV2.new_message()
    model.velocity.x = [v] * n
    model.position = {"x": (v * np.array(ModelConstants.T_IDXS)).tolist(), "y": [0.0] * n, "z": [0.0] * n, "t": list(ModelConstants.T_IDXS)}
    model.action.desiredAcceleration = 1.5
    model.init('leadsV3', 3)
    sm.receive(modelV2=model, radarState=log.RadarState.new_message(), vehicleParameters=log.VehicleParameters(), carControl=ls.car.CarControl(),
               carState=ls.car.CarState(vEgo=v, aEgo=a, vEgoCluster=shown(v), vCruise=chosen * 1.6),  # a press on the buttons is 1.6 km/h
               controlsState=log.ControlsState(longControlState=control.long_control_state), selfdriveState=log.SelfdriveState(enabled=True))
    planner.update(sm)
    for _ in range(ls.SUBSTEPS):
      wanted = float(np.clip(control.update(True, ls.car.CarState(vEgo=v, aEgo=a), planner.output_a_target, planner.output_should_stop, limits), *limits))
      command += float(np.clip(wanted - command, -ls.BRAKE_JERK * ls.DT_CTRL, ls.GAS_JERK * ls.DT_CTRL))
      a = plant.step(command, a, v)
      v = max(v + a * ls.DT_CTRL, 0.0)
    rows.append((t, v, a, round(shown(v) / MPH), chosen))
  return np.array(rows)


class TestDashSpeed(OpenpilotTestCase):
  def test_settles_where_the_dash_shows_it(self):
    for mph in (40, 65, 70, 80):
      with_it, without = (drive(on, [(0.0, mph)], 100.0, start=mph - 5.0)[-800:] for on in (True, False))  # the last 40 s
      more, before = with_it[:, 3] - mph, without[:, 3] - mph
      print(f"set to {mph}: the dash shows {sorted(set(more))} more, without it {sorted(set(before))}; "
            + f"{with_it[-1, 1] / MPH:.1f} and {without[-1, 1] / MPH:.1f} mph")
      assert np.mean(more == 0) > 0.95 and abs(more).max() <= 1, mph
      assert mph < 60 or before.min() >= 1, "it isn't needed"
      assert np.count_nonzero(np.diff(with_it[:, 3])) <= 2, "the number on the dash goes up and down"
      assert np.ptp(with_it[:, 1]) < 0.5 * MPH and abs(with_it[:, 2]).max() < 0.1, "it hunts for the speed"

  def test_nobody_feels_it(self):
    """It learns while the car already holds the speed, and after another speed was chosen"""
    r = drive(True, [(0.0, 70), (60.0, 65), (100.0, 75)], 150.0, start=69.6)
    assert abs(r[:1200, 2]).max() < 0.25, r[:1200, 2].min()
    assert [r[int(t / DT_MDL), 3] for t in (59.0, 98.0, 149.0)] == [70, 65, 75]

  def test_never_faster(self):
    class CS:
      vEgo, aEgo = 30.0, 0.0
    for unit, metric in ((MPH, False), (1 / 3.6, True)):
      for share in (-0.1, -0.02, 0.0, 0.01, 0.05, 0.1, 0.5, 5.0, math.nan, math.inf):
        dash = DashSpeed(True, metric, DT_MDL)
        CS.vEgoCluster = 30.0 * (1.0 + share)
        for _ in range(4000):
          for cruise in (0.0, 8.0, 31.1, 70.4 * unit):
            assert cruise * (1.0 - MOST) - 0.51 * unit <= dash.update(CS, cruise) <= cruise, (share, cruise)
        assert dash.update(CS, 0.0) == 0.0, "stopping stays stopping"
        if not 0.0 < share < 0.12:
          assert dash.update(CS, 31.1) == 31.1, share

  def test_off(self):
    class CS:
      vEgo, aEgo, vEgoCluster = 30.0, 0.0, 31.0
    dash = DashSpeed(False, False, DT_MDL)
    assert {dash.update(CS, 31.123) for _ in range(2000)} == {31.123}

  def test_a_speedometer_without_a_difference(self):
    with_it, without = (drive(on, [(0.0, 70)], 40.0, shown=lambda v: v) for on in (True, False))
    assert np.array_equal(with_it[:, 1], without[:, 1])
    with_it, without = (drive(on, [(0.0, 70)], 40.0, shown=lambda v: 0.0) for on in (True, False))  # a car that doesn't tell
    assert np.array_equal(with_it[:, 1], without[:, 1])
