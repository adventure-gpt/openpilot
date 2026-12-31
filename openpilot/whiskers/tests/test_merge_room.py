"""Making room for a car from an on-ramp: merge_room.py, with real messages. The first scene is like drive 00000020, 22:24."""
import numpy as np

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.tools.whiskers import lead_scenarios as ls
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers import slowdowns
from openpilot.whiskers.merge_room import JERK, MOST, SHED, Merging, MergeRoom
from openpilot.whiskers.tests.test_route_turn import FakeSM

MPH = 0.44704
OPENS_AT = 12.0  # s


class Highway:
  """20 Hz. We are in the right lane, a ramp joins at OPENS_AT and a car is on it"""
  def __init__(self, speed=67.0, other=49.0, ahead=62.0, gains=0.6, side=(6.6, 3.7), over=4.0, seen_at=OPENS_AT, opens=2.2, shoulder=2.8, on=True):
    self.v = self.set = speed * MPH
    self.other, self.gap, self.gains, self.side, self.over, self.seen_at = other * MPH, ahead, gains, side, over, seen_at
    self.opens, self.shoulder = opens, shoulder
    self.t = self.a = 0.0
    self.lead = self.signal = None
    self.sm, self.log = FakeSM(), []
    params = Params()
    params.put_bool("WhiskersMergeRoom", on, block=True)
    self.slowdowns = slowdowns.Slowdowns(sonata(), DT_MDL, params)
    self.slowdowns.sources = {k: s for k, s in self.slowdowns.sources.items() if k == "mergeRoom"}

  def step(self, driver=False):
    sm, there = self.sm, self.t >= self.seen_at
    sm.updated = dict.fromkeys(sm.updated, False)
    edge = 1.8 + self.shoulder + (self.opens if self.t > OPENS_AT - 1.0 else 0.0)
    msg = messaging.new_message('modelV2', valid=True)
    line = lambda y: log.XYZTData.new_message(x=[0.0, 100.0], y=[y] * 2, z=[0.0, 0.0], t=[0.0, 1.0])  # noqa: E731
    msg.modelV2.laneLines = [line(y) for y in (-5.4, -1.8, 1.8, 4.6)]
    msg.modelV2.laneLineProbs = [0.9, 0.98, 0.95, 0.05]
    msg.modelV2.roadEdges = [line(-9.0), line(edge)]
    msg.modelV2.position = line(0.0)
    msg.modelV2.position.x = (self.v * np.array(ModelConstants.T_IDXS)).tolist()
    msg.modelV2.position.y = [0.0] * len(ModelConstants.T_IDXS)
    sm.put('modelV2', msg)
    msg = messaging.new_message('carState', valid=True)
    msg.carState.vEgo, msg.carState.aEgo, msg.carState.rightBlinker = self.v, self.a, self.signal == "right"
    sm.put('carState', msg)
    msg = messaging.new_message('radarState', valid=True)
    if self.lead is not None:
      msg.radarState.leadOne.present, msg.radarState.leadOne.dRel = True, self.lead
    sm.put('radarState', msg)
    msg = messaging.new_message('radarTracks', valid=True)
    right = float(np.interp(self.t - self.seen_at, [0.0, self.over], self.side))
    if there and self.gap > 0.5:
      msg.radarTracks.points = [{"trackId": 7, "dRel": self.gap, "yRel": -right, "vRel": self.other - self.v}]
    sm.put('radarTracks', msg)
    planned = float(np.clip((self.set - self.v) * 0.3, -0.5, 0.6))
    if driver:
      self.slowdowns.reset(sm, self.v)
      accel = 0.0
    else:
      accel = self.slowdowns.update(sm, self.v, self.a, planned)
    self.log.append((self.t, self.v, planned, accel, self.slowdowns.slowed_by, self.gap))
    self.a += (accel - self.a) * DT_MDL / 0.3
    self.v += self.a * DT_MDL
    if there:
      self.other = min(self.other + self.gains * DT_MDL, max(self.other, 60 * MPH))
      self.gap += (self.other - self.v) * DT_MDL
    self.t += DT_MDL

  def drive(self, seconds, driver=lambda t: False):
    while self.t < seconds:
      self.step(driver(self.t))
    return self

  def acting(self):
    return [t for t, *_, by, _ in self.log if by == "mergeRoom"]

  def slowest(self):
    return min(v for _, v, *_ in self.log) / MPH


def several(cars, seconds=16.0, v=68 * MPH, starts=(7.0, 7.0)):
  """Ours beside a ramp's lane that has just begun. cars: [(m ahead, speed over the time, when it starts to come over)]. The rule's own numbers, without
  messages: [(t, our speed, the acceleration it wants, [m ahead of each])]. starts: m to the right of each at first"""
  rule, at, out, a = Merging(DT_MDL), [ahead for ahead, *_ in cars], [], 0.0
  for i in range(round(-4.0 / DT_MDL), round(seconds / DT_MDL)):
    t = i * DT_MDL
    points = []
    for k, (_, speed, over) in enumerate(cars):
      now = float(np.interp(t, *speed)) * MPH
      right = float(np.interp(t, [0.0, 2.0, over, over + 3.0], [starts[k], 3.6, 3.6, 0.0]))
      if t >= 0.0:
        at[k] += (now - v) * DT_MDL
        if at[k] > 2.0:
          points.append((k, at[k], right, now))
    ramp = rule.watch(v, 1.8, 4.6 if t < 0.0 else 7.0, 0.95, points)
    wants = rule.update(v, ramp, min([x for (*_, over), x in zip(cars, at, strict=True) if t > over + 2.0 and x > 0.0], default=np.inf))
    a += ((wants or 0.0) - a) * DT_MDL / 0.5
    v += a * DT_MDL
    out.append((t, v, wants, list(at)))
  return out


class TestMergeRoom(OpenpilotTestCase):
  def test_a_car_from_the_ramp(self):
    with_it, without = Highway().drive(24.0), Highway(on=False).drive(24.0)
    assert not without.acting() and with_it.acting()[0] - OPENS_AT < 1.5
    assert with_it.gap > 25.0 > without.gap + 10.0
    accels = np.array([accel for _, _, _, accel, _, _ in with_it.log])
    assert accels.min() >= -MOST - 1e-6 and np.diff(accels).min() >= -max(JERK) * DT_MDL - 1e-6
    assert 67.0 - with_it.slowest() < SHED / MPH + 1.0

  def test_it_speeds_up_again(self):
    road = Highway().drive(40.0)
    assert max(road.acting()) - min(road.acting()) < 14.0 and road.v > 66.0 * MPH

  def test_cars_that_need_no_room(self):
    for name, road in {"no ramp": Highway(opens=0.0), "always a lane there": Highway(shoulder=5.5), "stays out": Highway(side=(6.6, 6.6)),
                       "leaves": Highway(side=(3.2, 7.0)), "beside us": Highway(ahead=12.0), "as fast": Highway(other=66.0), "faster": Highway(other=72.0),
                       "brakes": Highway(gains=-2.5), "much slower and near": Highway(other=40.0, ahead=36.0), "in town": Highway(speed=35.0, other=25.0),
                       "long after the ramp": Highway(seen_at=OPENS_AT + 26.0)}.items():
      assert not road.drive(OPENS_AT + 40.0 if "long" in name else OPENS_AT + 9.0).acting(), name

  def test_not_while_we_leave_or_follow_a_nearer_car(self):
    signals, follows = Highway(), Highway()
    signals.signal, follows.lead = "right", 30.0
    assert not signals.drive(22.0).acting() and not follows.drive(22.0).acting()

  def test_the_driver_has_the_speed(self):
    """The ramp and the car are seen meanwhile, so it is there right after"""
    road = Highway().drive(24.0, driver=lambda t: t < OPENS_AT + 2.0)
    assert OPENS_AT + 2.0 <= road.acting()[0] < OPENS_AT + 2.3

  def test_a_new_plan_without_new_reports(self):
    source, sm = MergeRoom(sonata(), DT_MDL), FakeSM()
    for name in ('modelV2', 'carState', 'radarState', 'radarTracks'):
      sm.put(name, messaging.new_message(name), valid=False)
    sm.updated = dict.fromkeys(sm.updated, False)
    for _ in range(100):
      assert source.update(sm, 30.0, 0.0, 0.0) is None

  def test_the_log(self):
    road = Highway().drive(OPENS_AT + 3.0)
    message = messaging.new_message('whiskersSpeedPlan').whiskersSpeedPlan
    road.slowdowns.fill(message)
    assert str(message.slowedBy) == "mergeRoom" and message.mergeRoom.active and message.mergeRoom.why.startswith("car from the right")
    assert message.mergeRoom.accel < 0.0 and 0.0 < message.mergeRoom.speed < road.v


def with_the_planner(on, speed=67.0, other=50.0, ahead=62.0, gains=0.6, comes_in=(4.0, 8.0), seconds=22.0):
  """The same ramp with the real radar tracker, planner, speed control and a model of the car. The car on the ramp ends up in our lane and is the lead
  there. The driving model never brakes for it by itself. Returns rows of t, v, a, gap, whether ours made room"""
  params = Params()
  params.put_bool("WhiskersMergeRoom", on, block=True)
  CP, v = sonata(), speed * MPH
  planner, control, radard, plant = ls.LongitudinalPlanner(CP, init_v=v), ls.LongControl(CP), ls.RadarD(CP.radarDelay), ls.Plant(CP, ls.BRAKE_LAG, None)
  planner.slowdowns.sources = {k: s for k, s in planner.slowdowns.sources.items() if k == "mergeRoom"}
  sm = ls.Messages()
  sm.updated = dict.fromkeys(('modelV2', 'carState', 'radarState', 'radarTracks'), True)
  limits, a, command, theirs, rows = (ls.min_accel(CP), ls.CarControllerParams.ACCEL_MAX), 0.0, 0.0, other * MPH, []
  gap, lead_t = ahead, np.array(ModelConstants.LEAD_T_IDXS)
  line = lambda y: {"x": [0.0, 100.0], "y": [y] * 2, "z": [0.0, 0.0], "t": [0.0, 1.0]}  # noqa: E731
  for t in np.arange(0.0, OPENS_AT + seconds, DT_MDL):
    there = t >= OPENS_AT
    right = float(np.interp(t - OPENS_AT, [0.0, *comes_in], [6.6, 3.9, 0.0]))
    model, radar = log.ModelDataV2.new_message(), ls.car.RadarData.new_message()
    n = len(ModelConstants.T_IDXS)
    model.velocity.x = [v] * n
    model.position = {"x": (v * np.array(ModelConstants.T_IDXS)).tolist(), "y": [0.0] * n, "z": [0.0] * n, "t": list(ModelConstants.T_IDXS)}
    model.laneLines, model.laneLineProbs = [line(y) for y in (-5.4, -1.8, 1.8, 4.6)], [0.9, 0.98, 0.95, 0.05]
    model.roadEdges = [line(-9.0), line(4.6 + (2.2 if t > OPENS_AT - 1.0 else 0.0))]
    model.action.desiredAcceleration = float(a + 0.5)
    for i, lead in enumerate(model.init('leadsV3', 3)):
      lead.prob, lead.probTime, lead.t = 0.95 if there and right < 1.5 else 0.01, ModelConstants.LEAD_T_OFFSETS[i], lead_t.tolist()
      lead.x, lead.y, lead.v, lead.a = (gap + 1.52 + theirs * lead_t).tolist(), [right] * len(lead_t), [theirs] * len(lead_t), [0.0] * len(lead_t)
      lead.xStd, lead.yStd, lead.vStd = [2.0] * len(lead_t), [0.5] * len(lead_t), [1.0] * len(lead_t)
    if there:
      radar.points = [{"trackId": 7, "dRel": gap, "yRel": -right, "vRel": theirs - v}]
    sm.receive(modelV2=model, carState=ls.car.CarState(vEgo=v, aEgo=a, vCruise=speed * MPH * 3.6),
               controlsState=log.ControlsState(longControlState=control.long_control_state),
               selfdriveState=log.SelfdriveState(enabled=True), vehicleParameters=log.VehicleParameters(), carControl=ls.car.CarControl())
    radard.update(sm, radar)
    sm.receive(radarState=radard.radar_state, radarTracks=radar)
    planner.update(sm)
    assert not on or "mergeRoom" in planner.slowdowns.sources, "the source failed"
    for _ in range(ls.SUBSTEPS):
      wanted = float(np.clip(control.update(True, ls.car.CarState(vEgo=v, aEgo=a), planner.output_a_target, planner.output_should_stop, limits), *limits))
      command += float(np.clip(wanted - command, -ls.BRAKE_JERK * ls.DT_CTRL, ls.GAS_JERK * ls.DT_CTRL))
      a = plant.step(command, a, v)
      v = max(v + a * ls.DT_CTRL, 0.0)
    if there:
      theirs = min(theirs + gains * DT_MDL, max(theirs, 60 * MPH))
      gap += (theirs - v) * DT_MDL
    rows.append((t - OPENS_AT, v, a, gap, planner.slowdowns.slowed_by == "mergeRoom"))
  return np.array(rows)


class TestWithThePlanner(OpenpilotTestCase):
  def test_merges(self):
    """Softer and with more room than without it, however that car comes, and back at the set speed or behind it afterwards"""
    for name, scene in {"like 22:24, but it comes in": {}, "like 57:46": {"speed": 63.0, "other": 50.0, "ahead": 50.0, "comes_in": (3.0, 6.2)},
                        "far slower": {"other": 45.0, "ahead": 70.0}, "keeps its speed": {"other": 55.0, "gains": 0.0},
                        "quickly in": {"comes_in": (1.5, 3.0)}}.items():
      with_it, without = with_the_planner(True, **scene), with_the_planner(False, **scene)
      for what, r in (("with", with_it), ("without", without)):
        print(f"{name}, {what}: hardest {r[:, 2].min():.2f} m/s2, least gap {r[:, 3].min():.1f} m, "
              + f"slowest {r[:, 1].min() / MPH:.1f} mph, at the end {r[-1, 1] / MPH:.1f} mph {r[-1, 3]:.0f} m, "
              + f"made room for {r[:, 4].sum() * DT_MDL:.1f} s")
      assert with_it[:, 4].any() and not without[:, 4].any(), name
      assert with_it[:, 2].min() >= without[:, 2].min() - 0.1 and with_it[:, 3].min() >= without[:, 3].min() - 0.5, name
      assert with_it[:, 1].min() > without[:, 1].min() - 2.0 * MPH, name

  def test_not_beside_a_nearer_one(self):
    """WhiskersSim, 2026-12-30: ours eased off for the first of three while it passed the last, stayed right beside that one, and it came over"""
    near = (24.0, ([0.0, 8.0], [52.0, 58.0]), 9.0)
    far = (88.0, ([0.0, 7.0], [52.0, 60.0]), 5.0)
    drive = several([far, near])
    past = next(t for t, _, _, at in drive if at[1] < -9.6)  # our rear bumper is past its front
    assert past < 8.0 and not [t for t, _, wants, _ in drive if wants is not None and t < past]
    assert [t for t, _, wants, _ in several([far]) if wants is not None and t < 2.0], "without the nearer one it eases off at once"

  def test_not_beside_a_nearer_one_that_is_still_on_the_ramp(self):
    """The same scene with the real driving model: the nearer one was 8 m to the right when it eased off for the other"""
    far, near = (62.0, ([0.0, 7.0], [52.0, 60.0]), 5.0), ([0.0, 8.0], [52.0, 58.0])
    for ahead in (23.0, 26.0, 29.0):
      drive = several([far, (ahead, near, 9.0)], starts=(6.5, 10.0))
      comes_over = next(at[1] for t, _, _, at in drive if t > 10.0)
      assert comes_over < -9.6 or comes_over > 8.0, (ahead, comes_over)

  def test_a_nearer_one_that_we_hardly_pass_changes_nothing(self):
    drive = several([(70.0, ([0.0], [52.0]), 6.0), (24.0, ([0.0], [65.0]), 6.0)])
    assert [t for t, _, wants, _ in drive if wants is not None and t < 2.0]

  def test_one_that_lets_us_go(self):
    """It brakes on its own lane and waits for a gap: ours took off 14 mph for it"""
    drive = several([(70.0, ([0.0, 3.0, 10.0, 16.0], [52.0, 52.0, 30.0, 8.0]), 99.0)])
    acts = [t for t, _, wants, _ in drive if wants is not None]
    assert acts and max(acts) < 5.0 and min(v for _, v, *_ in drive) > 57.5 * MPH

  def test_one_that_brakes_as_it_comes_in_still_gets_room(self):
    drive = several([(70.0, ([0.0, 4.0, 8.0], [52.0, 52.0, 40.0]), 3.0)])
    assert max(t for t, _, wants, _ in drive if wants is not None) > 4.5
