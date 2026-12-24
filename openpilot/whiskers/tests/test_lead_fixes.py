"""Upstream's late-braking and stuck-planner fixes (openpilot PRs 39668 and 39694), as they apply to the Sonata with radar points. The PRs'
own tests are next to radard, the planner and the MPC."""
import math
import unittest
from unittest import mock

from openpilot.cereal import log, messaging
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import long_mpc
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA, RadarD

V_EGO = 20.0
FIELDS = ('dRel', 'vLead', 'aLeadK')


class TestLeadKalmanAcrossTrackIds(OpenpilotTestCase):
  """A radar gives the same car a new track id now and then, often while it brakes."""

  def setup_method(self):
    self.sm = messaging.SubMaster(['modelV2', 'carState', 'radarTracks'], poll='modelV2')
    self.radard = RadarD()
    self.frame = 0

  def step(self, leads, points):
    """leads: up to two (distance, speed) the camera is sure of. points: {track id: (distance, speed)} the radar reports."""
    self.frame += 1
    cs = messaging.new_message('carState', valid=True)
    cs.carState.vEgo = V_EGO
    mv = messaging.new_message('modelV2', valid=True)
    mv.modelV2.velocity.x = [V_EGO]
    mv.modelV2.init('leadsV3', 2)
    for lead, (distance, speed) in zip(mv.modelV2.leadsV3, leads, strict=False):
      lead.prob = 0.99
      lead.x, lead.y, lead.v, lead.a = [distance + RADAR_TO_CAMERA], [0.0], [speed], [0.0]
      lead.xStd, lead.yStd, lead.vStd = [1.0], [0.5], [1.0]
    rt = messaging.new_message('radarTracks', valid=True)
    for point, (track_id, (distance, speed)) in zip(rt.radarTracks.init('points', len(points)), points.items(), strict=True):
      point.trackId, point.dRel, point.vRel = track_id, distance, speed - V_EGO
    self.sm.update_msgs(self.frame * DT_MDL, [m.as_reader() for m in (cs, mv, rt)])
    self.radard.update(self.sm, self.sm['radarTracks'])
    return self.radard.radar_state

  def brake(self, track_id, seconds=2.0, distance=60.0, speed=V_EGO, accel=-3.0, more=()):
    for _ in range(int(seconds / DT_MDL)):
      distance += (speed - V_EGO) * DT_MDL
      speed += accel * DT_MDL
      others = [car for _, car in more]
      state = self.step([(distance, speed), *others], {track_id: (distance, speed), **dict(more)})
    return state, distance, speed

  def test_new_id_keeps_the_braking(self):
    state, distance, speed = self.brake(1)
    before = state.leadOne.aLeadK
    assert before < -2.0
    state = self.step([(distance, speed)], {2: (distance, speed)})
    assert state.leadOne.radar and state.leadOne.radarTrackId == 2
    assert abs(state.leadOne.aLeadK - before) < 0.5, state.leadOne.aLeadK

  def test_another_car_starts_fresh(self):
    _, distance, speed = self.brake(1)
    state = self.step([(distance - 20, speed + 5)], {2: (distance - 20, speed + 5)})
    assert state.leadOne.radarTrackId == 2 and state.leadOne.aLeadK == 0.0

  def test_lead_that_moves_to_second_place_keeps_the_braking(self):
    """A cut-in in front of the braking car, which changes its id in the same frame: the second lead takes what was the first one's."""
    state, distance, speed = self.brake(1)
    before = state.leadOne.aLeadK
    state = self.step([(15.0, V_EGO), (distance, speed)], {3: (15.0, V_EGO), 2: (distance, speed)})
    assert state.leadOne.radarTrackId == 3 and state.leadTwo.radarTrackId == 2
    assert abs(state.leadTwo.aLeadK - before) < 0.5, state.leadTwo.aLeadK

  def test_both_leads_on_one_track_update_it_once(self):
    _, distance, speed = self.brake(1)
    state = self.step([(distance, speed), (distance, speed)], {1: (distance, speed)})
    assert state.leadOne.radarTrackId == state.leadTwo.radarTrackId == 1
    assert state.leadOne.vLeadK == state.leadTwo.vLeadK and state.leadOne.aLeadK == state.leadTwo.aLeadK


class TestSolverRecovery(OpenpilotTestCase):
  """One bad number must not leave the lead MPC failing for the rest of the drive."""

  def run_mpc(self, field):
    """One frame with a NaN in that field of the radar's lead, then two good ones."""
    mpc = long_mpc.LongitudinalMpc()
    states = []
    for bad in (True, False, False):
      radar_state = log.RadarState.new_message()
      lead = radar_state.leadOne
      lead.present, lead.dRel, lead.vLead, lead.aLeadK, lead.aLeadTau = True, 20.0, 10.0, 0.0, 1.5
      if bad:
        setattr(lead, field, math.nan)
      states.append(radar_state)
    for radar_state in states:
      mpc.set_cur_state(20.0, 0.0)
      mpc.update(None, radar_state)
    return mpc

  def test_recovers(self):
    for field in FIELDS:
      with self.subTest(field=field):
        mpc = self.run_mpc(field)
        assert mpc.solution_status == 0 and mpc.a_solution[1] < 0.0

  def test_the_fix_is_needed(self):
    """The control: with the solver reused and only reset, as before, it stays broken. When this fails, acados has fixed it itself."""
    status = {}
    for field in FIELDS:
      real, made = long_mpc.AcadosOcpSolverCython, []

      def reuse(*args, real=real, made=made):
        if made:
          made[0].reset()
        else:
          made.append(real(*args))
        return made[0]

      with mock.patch.object(long_mpc, 'AcadosOcpSolverCython', reuse):
        status[field] = self.run_mpc(field).solution_status
    assert any(status.values()), status


if __name__ == "__main__":
  unittest.main()
