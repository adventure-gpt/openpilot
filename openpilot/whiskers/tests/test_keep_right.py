"""Keep Right Without Lines: moves the car over on a road without lines, a little and never far, and does nothing on any other road or for the driver."""
import math
import unittest
from collections import deque

import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car.honda.values import CAR as HONDA
from openpilot.cereal import log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL, DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
from openpilot.selfdrive.modeld.fill_model_msg import PublishState, fill_model_msg
from openpilot.whiskers import keep_right
from openpilot.whiskers.keep_right import (AFTER_LEFT, GAIN, GIVE_WAY, HALF_WIDTH, IN_A_BEND, MAX_JERK, MORE, MOST_OFF, OUT, PARAM, ROUTE_GAIN,
                                           KeepRight, KeepRightControl)
from openpilot.whiskers.lane_guard import LaneGuard
from openpilot.whiskers.models import KNAV, KNAV_MEMORY, KNAV_STEER, STOCK
from openpilot.whiskers.tests.test_dm_off import sonata_cp
from openpilot.whiskers.tests.test_lane_guard import T, picture

V = 9.0
STRONGEST = GAIN * MOST_OFF


def road(room=1.7, width=7.0, line=0.05, stds=(0.8, 0.5), **more) -> log.ModelDataV2:
  """A road without lines. room: m from the car's right side to the edge."""
  right = room + HALF_WIDTH
  return picture(probs=(line, line), edges=(right - width, right), edge_stds=stds, v=more.pop("v", V), **more)


def after(seconds=5.0, keeper=None, hands_off=True, v=V, curvature=0.0, **more) -> float:
  keeper = keeper or KeepRight()
  model = road(v=v, **more)
  for _ in range(round(seconds / DT_MDL)):
    added = keeper.update(model, v, curvature, hands_off)
  assert math.isclose(added * max(v, keep_right.SPEED[1]) ** 2, keeper.accel, abs_tol=1e-9)
  return keeper.accel


class TestKeepRight(unittest.TestCase):
  def test_moves_over(self):
    assert 0.1 < after(room=1.7) < STRONGEST + 1e-6            # as on the operator's road
    assert after(room=2.4) > after(room=1.7)
    assert abs(after(room=1.0)) < 0.02                         # already there: about where it is on a road with a center line

  def test_never_on_a_road_with_lines(self):
    for line in (0.46, 0.6, 0.95):
      assert after(room=2.2, line=line) == 0.0
    keeper = KeepRight()
    assert after(keeper=keeper, room=2.2) > 0.1
    after(seconds=1.6, keeper=keeper, room=2.2, line=0.9)      # and one that begins ends it
    assert keeper.accel == 0.0

  def test_one_line_is_a_line(self):
    keeper = KeepRight()
    model = picture(probs=(0.02, 0.9), edges=(-5.0, 2.6), edge_stds=(0.8, 0.5), v=V)
    for _ in range(100):
      assert keeper.update(model, V, 0.0, True) == 0.0

  def test_only_when_sure_of_both_edges(self):
    assert after(stds=(0.8, 1.6)) == 0.0
    assert after(stds=(2.6, 0.5)) == 0.0
    keeper, rng = KeepRight(), np.random.default_rng(1)        # the right edge jumps around, though each picture claims to be sure
    for _ in range(200):
      keeper.update(road(room=1.7 + rng.choice((-1.3, 1.3))), V, 0.0, True)
      assert abs(keeper.accel) < 0.1

  def test_only_where_two_cars_fit_and_it_is_a_road(self):
    assert after(width=4.5, room=1.6) == 0.0                   # a driveway, a lane for one
    assert after(width=11.0, room=5.0) == 0.0                  # a parking lot, a crossing
    assert after(width=5.6, room=1.2) > 0.0

  def test_bounds(self):
    for room in np.linspace(-1.0, 6.0, 8):
      for width in np.linspace(4.0, 12.0, 5):
        assert abs(after(seconds=4.0, room=float(room), width=float(width))) <= STRONGEST + 1e-6
    keeper, before = KeepRight(), 0.0
    for k in range(400):
      keeper.update(road(room=3.0 if k // 60 % 2 else 0.2), V, 0.0, True)
      assert abs(keeper.accel - before) <= MAX_JERK * DT_MDL + 1e-9
      before = keeper.accel

  def test_steers_back_from_the_edge(self):
    assert after(room=0.1) < -0.05
    assert after(room=0.6) < -0.02                             # already here, because the model often sees the edge too far out
    assert after(room=0.9) == 0.0                              # between the two it leaves it to the model

  def test_a_driveway_is_not_followed(self):
    keeper = KeepRight()
    before = after(keeper=keeper, room=1.4)
    after(seconds=1.0, keeper=keeper, room=4.0, width=9.6)
    assert keeper.accel < before + GAIN * 0.6

  def test_the_driver_is_first(self):
    keeper = KeepRight()
    assert after(keeper=keeper) > 0.1
    after(seconds=0.4, keeper=keeper, hands_off=False)
    assert keeper.accel == 0.0
    after(seconds=0.9, keeper=keeper)
    assert keeper.accel == 0.0
    assert after(seconds=2.0, keeper=keeper) > 0.05
    keeper.update(road(), V, 0.0, False, to_the_left=True)     # who steers to the left wants more room at the right
    after(seconds=AFTER_LEFT - 0.2, keeper=keeper)
    assert keeper.accel == 0.0
    assert after(seconds=3.0, keeper=keeper) > 0.05

  def test_learns_the_drivers_place(self):
    def nudge(keeper, room, to_the_left, seconds=0.6, line=0.05):
      after(seconds=2.0, keeper=keeper, line=line, room=1.2)
      for _ in range(round(seconds / DT_MDL)):
        keeper.update(road(room=room, line=line), V, 0.0, False, to_the_left=to_the_left, to_the_right=not to_the_left)
      after(seconds=0.5, keeper=keeper, room=room, line=line)
    keeper = KeepRight()
    after(keeper=keeper)
    usual = keeper.gap
    nudge(keeper, 2.0, True)
    first = keeper.gap
    assert usual + 0.1 < first < usual + MORE, "halfway to where they let go"
    nudge(keeper, 2.0, True)
    assert first < keeper.gap <= 7.0 / 2 - 2 * HALF_WIDTH + 0.01, "never with the left side over the middle"
    second = keeper.gap
    after(seconds=15.0, keeper=keeper, line=0.9)               # a road with lines, and then another one without
    after(seconds=5.0, keeper=keeper)
    self.assertAlmostEqual(keeper.gap, second, places=2)
    nudge(keeper, 0.9, False)
    assert keeper.gap < second, "to the right they take some of it back"
    for change in ({"seconds": 0.15}, {"to_the_left": False}, {"room": 0.8}, {"line": 0.9}):
      keeper = KeepRight()
      nudge(keeper, **({"room": 2.0, "to_the_left": True} | change))
      assert keeper.more == 0.0, change

  def test_gives_way_when_the_model_goes_around_something(self):
    keeper = KeepRight()
    assert after(keeper=keeper) > 0.1
    after(seconds=2.5, keeper=keeper, drift=-1.0)
    assert keeper.accel == 0.0 and keeper.yielding == GIVE_WAY
    after(seconds=GIVE_WAY - 1.0, keeper=keeper)               # nor right behind it
    assert keeper.accel == 0.0
    assert after(seconds=4.0, keeper=keeper) > 0.1

  def test_a_curve_is_not_something_to_go_around(self):
    """The path goes to the left before the edges do."""
    keeper = KeepRight()
    assert after(keeper=keeper) > 0.1
    after(seconds=0.6, keeper=keeper, drift=-1.5)
    assert keeper.yielding == GIVE_WAY
    after(seconds=0.1, keeper=keeper, bend=-1 / 250, curvature=-1 / 250)
    assert 0 < keeper.yielding <= IN_A_BEND
    assert after(seconds=3.5, keeper=keeper, bend=-1 / 250, curvature=-1 / 250) > 0.05
    after(seconds=2.5, keeper=keeper, bend=-1 / 250, curvature=-1 / 250, drift=-4.0)
    assert keeper.accel == 0.0 and keeper.yielding == GIVE_WAY, "farther to the left than the curve"

  def test_curves(self):
    for bend in (-1 / 300, 1 / 600):
      assert 0.05 < after(room=1.8, bend=bend, curvature=bend) <= STRONGEST + 1e-6, bend
    assert after(room=1.8, bend=0.06, curvature=0.06) == 0.0   # a turn at a junction
    for bend in (1 / 150, -1 / 130):                           # there is less pavement at the right than the model sees
      assert after(room=2.6, bend=bend, curvature=bend) == 0.0, bend
      assert after(room=0.0, bend=bend, curvature=bend) < -0.05, "but away from the edge it still steers"
    for bend in (1 / 150, -1 / 130):                           # nor on the straight before one
      assert after(room=2.6, bend=bend) == 0.0, bend

  def test_an_unsure_edge_is_nearer(self):
    """The less sure the model is of the right edge, the more often there is only gravel and leaves in front of it."""
    sure, unsure, guessing = (after(room=2.0, stds=(0.8, std)) for std in (0.35, 0.8, 1.3))
    assert sure > unsure + 0.08 and unsure > guessing + 0.08 and guessing < 0.03, (sure, unsure, guessing)
    keeper = KeepRight()
    after(keeper=keeper, room=2.0, stds=(0.8, 0.8))
    assert math.isclose(keeper.room, 2.0 - 0.45 * keep_right.OUT[1], abs_tol=0.01)
    after(keeper=keeper, room=2.0, stds=(1.3, 0.3))
    assert math.isclose(keeper.room, 2.0, abs_tol=0.01), "the left one counts where it is seen"

  def test_speed(self):
    assert after(v=3.5, room=2.5) == 0.0
    assert after(v=24.0, room=2.5) == 0.0
    assert after(v=15.0, room=2.0) > 0.1

  def test_bad_input(self):
    keeper = KeepRight()
    after(keeper=keeper)
    assert keeper.update(log.ModelDataV2.new_message(), V, 0.0, True) == 0.0
    for bad in (math.nan, math.inf):
      assert keeper.update(road(), bad, 0.0, True) == 0.0
      assert keeper.update(road(), V, bad, True) == 0.0
      assert keeper.update(road(stds=(0.8, bad)), V, 0.0, True) == 0.0
      for model in (road(room=bad), road(drift=bad)):
        with np.errstate(invalid="ignore"):  # infinity less infinity: numpy may say so, what counts is what comes out
          for _ in range(20):
            assert math.isfinite(keeper.update(model, V, 0.0, True)) and abs(keeper.accel) <= STRONGEST
      after(seconds=3.0, keeper=keeper)
      assert math.isfinite(keeper.accel)

  def test_shortcuts(self):
    """They give what np.interp gives, to the last bit: it is only slower."""
    rng = np.random.default_rng(3)
    for xs in (keep_right.T_GRID, keep_right.X_GRID, list(keep_right.SPEED)):
      ys = rng.normal(0.0, 3.0, len(xs)).tolist()
      places = [*rng.uniform(xs[0], xs[-1], 50).tolist(), *xs[:-1]]
      for place, spot in zip(places, keep_right.spots(places, xs), strict=True):
        assert keep_right.at(place, xs, ys) == keep_right.of(spot, ys) == np.interp(place, xs, ys)
      for beyond in (xs[0] - 1.0, xs[-1], xs[-1] + 1.0):
        assert keep_right.at(beyond, xs, ys) == np.interp(beyond, xs, ys)

  def test_grids_are_the_models(self):
    """The times and distances of a modelV2 aren't read from it."""
    shapes = {'plan': (33, 15), 'plan_stds': (33, 15), 'lane_lines': (4, 33, 2), 'lane_lines_stds': (4, 33, 2), 'lane_lines_prob': (8,),
              'road_edges': (2, 33, 2), 'road_edges_stds': (2, 33, 2), 'lead': (3, 6, 4), 'lead_stds': (3, 6, 4), 'lead_prob': (3,), 'desire_state': (8,),
              'desire_pred': (4, 8), 'meta': (55,)}
    message = messaging.new_message('modelV2')
    fill_model_msg(message, {name: np.zeros((1, *shape), np.float32) for name, shape in shapes.items()}, log.ModelDataV2.Action.new_message(),
                   PublishState(), 1, 1, 1, 0.0, 0, 0.0, True)
    model = message.modelV2.as_reader()
    assert list(model.position.t) == list(model.orientation.t) == keep_right.T_GRID
    assert [list(edge.x) for edge in model.roadEdges] == [keep_right.X_GRID] * 2

  def drive(self, seen=1.0, spring=0.15, delay=0.39, lag=0.12, width=7.0, room=1.7, seconds=40.0, edge_wrong=0.0) -> np.ndarray:
    """The car on a straight road, with a driving model that goes back to its own place in the road with `spring` m/s^2 for each meter, and that sees only
    `seen` of a move to the side in the road's edges, as measured. Its path hardly shows that it goes back: by 0.1 m for each meter, 0.2 m here. Returns the
    real room at the right, every picture."""
    keeper, y, heading, curvature, asked = KeepRight(), 0.0, 0.0, 0.0, 0.0
    queue, out = deque([0.0] * round(delay / DT_CTRL)), []
    for _ in range(round(seconds / DT_MDL)):
      plan = -0.2 * y * (T / 3) ** 2 + V * heading * T * np.exp(-T / 2)
      model = road(room=room - seen * y + edge_wrong, width=width + edge_wrong, path=plan)
      wanted = -(spring * y + 0.9 * V * heading) / V ** 2
      added = keeper.update(model, V, curvature, True)
      for _ in range(round(DT_MDL / DT_CTRL)):
        asked, _ = clip_curvature(V, asked, wanted + added, 0.0)
        queue.append(asked)
        curvature += (queue.popleft() - curvature) * DT_CTRL / (lag + DT_CTRL)
        heading += V * curvature * DT_CTRL
        y += V * math.sin(heading) * DT_CTRL
      out.append(room - y)
    return np.array(out)

  def test_closed_loop(self):
    for seen in (1.0, 0.6, 0.3):
      for spring in (0.1, 0.3):
        for late in (0.0, 0.15):
          room = self.drive(seen, spring, 0.39 + late, 0.12 + late)
          what = f"sees {seen}, spring {spring}, late {late}: {room[-1]:.2f} m, least {room.min():.2f} m"
          assert 0.5 < room.min() and room[-1] < 1.6, what
          assert np.ptp(room[-100:]) < 0.05, what              # it settles, and doesn't swing

  def test_a_strong_or_weak_model_does_not_make_it_wander(self):
    """Taking the model's answer for something to go around would let it go and come back, again and again."""
    for seen, spring in ((1.0, 0.4), (0.3, 0.1), (0.3, 0.4)):
      assert np.ptp(self.drive(seen, spring, room=2.2)[-200:]) < 0.05, (seen, spring)

  def test_wrong_edge(self):
    """The model's edge 0.6 m too far out, as wrong as it says it may be, and blind to most of the move: still on the pavement."""
    assert self.drive(seen=0.3, spring=0.15, edge_wrong=0.6).min() > 0.25


class SM(dict):
  def __init__(self, model, speed=V):
    super().__init__({name: getattr(messaging.new_message(name), name) for name in ('carState', 'whiskersRoad', 'whiskersModelState')}, modelV2=model)
    self['carState'].vEgo, self['whiskersModelState'].activeModel = speed, STOCK
    self.updated = {'modelV2': True}
    self.valid, self.alive = (dict.fromkeys(('whiskersRoad', 'whiskersModelState'), True) for _ in range(2))


class TestInControlsd(OpenpilotTestCase):
  def control(self, on=True, CP=None) -> KeepRightControl:
    params = Params()
    params.put_bool(PARAM, on, block=True)
    return KeepRightControl(CP or sonata_cp(), params)

  def run_for(self, control, sm, seconds=5.0) -> float:
    for _ in range(round(seconds / DT_MDL)):
      added = control.update(sm, True, 0.0)
    return added

  def test_only_for_this_car_and_when_on(self):
    assert self.run_for(self.control(), SM(road())) > 0
    off, other = self.control(on=False), sonata_cp()
    other.carFingerprint = HONDA.HONDA_CIVIC
    for control in (off, self.control(CP=other)):
      assert self.run_for(control, SM(road())) == 0.0 and control.services == []

  def test_when_it_steps_back(self):
    def signal(sm):
      sm['carState'].leftBlinker = True

    def steers(sm):
      sm['carState'].steeringPressed = True

    def blind_spot(sm):
      sm['carState'].rightBlindspot = True

    def one_way(sm):
      sm['whiskersRoad'].oneWay = True

    def changes_lanes(sm):
      sm['modelV2'].meta.laneChangeState = "laneChangeStarting"
    for change in (signal, steers, blind_spot, one_way, changes_lanes):
      control, sm = self.control(), SM(road())
      assert self.run_for(control, sm) > 0
      change(sm)
      assert self.run_for(control, sm, 2.0) == 0.0, change.__name__
    control, sm = self.control(), SM(road())
    self.run_for(control, sm)
    assert control.update(sm, False, 0.0) == 0.0               # disengaged: at once

  def test_an_old_or_unsure_map_says_nothing(self):
    for field in ("alive", "valid"):
      control, sm = self.control(), SM(road())
      sm['whiskersRoad'].oneWay = True
      getattr(sm, field)['whiskersRoad'] = False
      assert self.run_for(control, sm) > 0

  def test_the_driving_models(self):
    """Half as much with a route model, and nothing without knowing which one drives."""
    for name in (KNAV, KNAV_MEMORY, KNAV_STEER):
      control, usual, sm = self.control(), self.control(), SM(road())
      full = self.run_for(usual, sm)
      sm['whiskersModelState'].activeModel = name
      self.assertAlmostEqual(self.run_for(control, sm), full * ROUTE_GAIN / GAIN, places=6, msg=name)
    for name in ("big", ""):
      control, sm = self.control(), SM(road())
      sm['whiskersModelState'].activeModel = name
      assert self.run_for(control, sm) == 0.0, name
    for field in ("alive", "valid"):
      control, sm = self.control(), SM(road())
      getattr(sm, field)['whiskersModelState'] = False
      assert self.run_for(control, sm) == 0.0, field
    control, sm = self.control(), SM(road())                   # a destination is set on the way, and reached
    full = self.run_for(control, sm)
    sm['whiskersModelState'].activeModel = KNAV
    assert 0 < self.run_for(control, sm, 1.0) < full
    sm['whiskersModelState'].activeModel = STOCK
    assert self.run_for(control, sm) == full

  def test_a_nudge_to_the_left_lasts(self):
    for torque, resumes in ((-300.0, True), (300.0, False)):   # positive is to the left
      control, sm = self.control(), SM(road())
      sm['carState'].steeringPressed, sm['carState'].steeringTorque = True, torque
      self.run_for(control, sm, 0.5)
      sm['carState'].steeringPressed = False
      assert (self.run_for(control, sm, 5.0) > 0) == resumes

  def test_failure_leaves_the_model(self):
    control, sm = self.control(), SM(road())
    self.run_for(control, sm)

    def fail(*_):
      raise ValueError("broken")
    control.keeper.update = fail
    assert control.update(sm, True, 0.0) == 0.0 and control.keeper is None
    assert control.update(sm, True, 0.0) == 0.0

  def test_log(self):
    control, sent = self.control(), []

    class PM:
      def send(self, name, msg):
        sent.append((name, msg))
    self.run_for(control, SM(road()))
    control.send(PM())
    control.send(PM())                                         # once per picture
    assert len(sent) == 1 and sent[0][0] == 'whiskersKeepRight'
    state = sent[0][1].whiskersKeepRight
    nearer = (0.5 - OUT[0]) * OUT[1]                           # the right edge counts as nearer: road() is 0.5 m sure of it
    assert state.ready and state.accel > 0.1 and state.unmarked == 1.0 and abs(state.width - (7.0 - nearer)) < 0.02 and 0.9 < state.target < 1.2
    assert abs(state.gap - (1.7 - nearer)) < 0.02 and not state.givingWay

  def test_leaves_the_guard_alone(self):
    """On a road with lines the steering is what it was, to the last bit."""
    control, sm = self.control(), SM(picture(left=-1.4, right=1.8, v=V))
    guard = LaneGuard()
    for _ in range(100):
      wanted = guard.update(sm['modelV2'], V, True)
      assert wanted + control.update(sm, True, 0.0) == wanted
