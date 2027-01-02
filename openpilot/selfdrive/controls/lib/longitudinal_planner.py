#!/usr/bin/env python3
import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed, steering_at_limit
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, LongitudinalPlanSource, get_T_FOLLOW
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan, should_stop
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog
from openpilot.whiskers import driving_mode, features
from openpilot.whiskers.approach import PlannerApproach
from openpilot.whiskers.close_follow import CloseFollow
from openpilot.whiskers.dash_speed import DashSpeed
from openpilot.whiskers.hard_brake import HardBrake, braking_limit
from openpilot.whiskers.lead_braking import NOTHING
from openpilot.whiskers.lead_ease import SURE_SOON, LeadEase
from openpilot.whiskers.second_witness import Rushes, witnessed
from openpilot.whiskers.slowdowns import Slowdowns
from openpilot.whiskers.start_behind import StartBehind
from openpilot.whiskers.steady_follow import SteadyFollow

J_CRUISE_VALS = [1.6, 1.2, 0.8, 0.6]
J_CRUISE_BP = [0., 10.0, 25., 40.]
A_CRUISE_MIN = -0.5
A_FORCE_DECEL_MIN = -1.2  # unresponsive driver, soft disable
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]


def get_cruise_accel(v_cruise, v_ego, a_cruise_prev, a_target_prev, dt, a_min=A_CRUISE_MIN, too_fast=1.0):
  if not np.isfinite(a_cruise_prev):
    a_cruise_prev = a_target_prev if np.isfinite(a_target_prev) else 0.0
  if not np.isfinite(a_target_prev):
    a_target_prev = a_cruise_prev
  target_accel = np.clip((v_cruise - v_ego) * (too_fast if v_cruise < v_ego else 1.0), a_min, ACCEL_MAX)
  j_cruise = np.interp(v_ego, J_CRUISE_BP, J_CRUISE_VALS)
  target_accel = float(np.clip(target_accel, min(a_cruise_prev, a_target_prev) - j_cruise * dt, a_cruise_prev + j_cruise * dt))

  return target_accel


class LongitudinalPlanner:
  def __init__(self, CP, init_v=0.0, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    self.fcw = False
    self.dt = dt
    self.accel_boost = AccelBoost()
    self.curve_speed = CurveSpeed(dt)
    self.hard_brake = HardBrake(CP, braking_limit(CP), dt)  # WhiskersPilot
    self.slowdowns = Slowdowns(CP, dt)  # WhiskersPilot
    self.approach = PlannerApproach(CP, dt)  # WhiskersPilot
    self.start_behind = StartBehind(dt)  # WhiskersPilot
    self.lead_ease = LeadEase(dt, CP.longitudinalActuatorDelay)
    self.lead_ease_soon = LeadEase(dt, CP.longitudinalActuatorDelay, SURE_SOON)
    params = Params()  # WhiskersPilot: all are read once, when the drive starts
    self.modes = driving_mode.Modes.create(CP, params)
    self.long_follow = features.on(params, "WhiskersLongFollow")
    # only with Stronger Emergency Braking: without it a car ahead that stops suddenly was hit (simulated)
    self.close_follow = CloseFollow(CP.openpilotLongitudinalControl and self.hard_brake.enabled and features.on(params, "WhiskersCloseFollow"), dt)
    self.second_witness = features.on(params, "WhiskersSecondWitness")
    self.rushes = Rushes()
    self.ease_at_steering_limit = features.on(params, "WhiskersSteerLimitSlowdown")
    self.steady_follow = SteadyFollow(CP.openpilotLongitudinalControl and features.on(params, "WhiskersSteadyFollow"), dt)
    self.dash_speed = DashSpeed(CP.openpilotLongitudinalControl and features.on(params, "WhiskersDashSpeed"), params.get_bool("IsMetric"), dt)

    self.v_desired_filter = FirstOrderFilter(init_v, 2.0, self.dt)
    self.a_cruise = init_a
    self.output_a_target = init_a
    self.output_should_stop = False

    self.v_desired_trajectory = np.zeros(CONTROL_N)
    self.a_desired_trajectory = np.zeros(CONTROL_N)
    self.j_desired_trajectory = np.zeros(CONTROL_N)

  def update(self, sm):
    v_ego = sm['carState'].vEgo
    personality = sm['selfdriveState'].personality
    v_cruise_kph = min(sm['carState'].vCruise, V_CRUISE_MAX)
    v_cruise = self.dash_speed.update(sm['carState'], v_cruise_kph * CV.KPH_TO_MS)  # WhiskersPilot
    a_cruise_min = A_CRUISE_MIN
    if sm['controlsState'].forceDecel:
      v_cruise = 0.0
      a_cruise_min = A_FORCE_DECEL_MIN

    long_control_off = sm['controlsState'].longControlState == LongCtrlState.off

    # Reset current state when not engaged, or user is controlling the speed
    reset_state = long_control_off if self.CP.openpilotLongitudinalControl else not sm['selfdriveState'].enabled
    # PCM cruise speed may be updated a few cycles later, check if initialized
    v_cruise_initialized = sm['carState'].vCruise != V_CRUISE_UNSET
    reset_state = reset_state or not v_cruise_initialized

    if reset_state:
      self.v_desired_filter.x = v_ego
      self.output_a_target = np.clip(sm['carState'].aEgo, ACCEL_MIN, ACCEL_MAX)
      self.a_cruise = self.output_a_target
      self.accel_boost.reset()
      self.curve_speed.reset()
      self.hard_brake.reset()
      self.slowdowns.reset(sm, v_ego)
      self.approach.reset(sm)
      self.start_behind.reset()
      self.lead_ease.reset()
      self.lead_ease_soon.reset()
      self.steady_follow.reset()
      self.close_follow.reset()

    # Prevent divergence, smooth in current v_ego
    self.v_desired_filter.x = max(0.0, self.v_desired_filter.update(v_ego))

    # WhiskersPilot: the gap to the car ahead in s, without More Room Behind Cars. Shorter at low speed: Closer at Low Speed
    follow = get_T_FOLLOW(personality, self.long_follow)
    leads = sm['radarState'].leadOne, sm['radarState'].leadTwo
    closer = self.close_follow.update(v_ego, leads, follow + self.approach.lead_room, self.approach.slippery)
    follow -= closer
    kept = follow + self.approach.lead_room

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    # WhiskersPilot: how it stops is a setting of its own
    self.mpc.set_weights(prev_accel_constraint, personality=self.modes.for_lead(personality, sm['radarState']) if self.modes is not None else personality)
    lead_braking = self.approach.lead_braking(sm) if self.CP.openpilotLongitudinalControl else NOTHING  # WhiskersPilot: by its speed
    if self.CP.openpilotLongitudinalControl:
      self.mpc.set_cur_state(self.v_desired_filter.x, max(self.output_a_target, ACCEL_MIN))  # WhiskersPilot: hard braking is outside the MPC's range
      self.mpc.update(sm['modelV2'], sm['radarState'], personality=personality, long_follow=self.long_follow, room=self.approach.lead_room - closer,
                      seen=lead_braking)
    else:
      self.mpc.set_cur_state(v_ego, sm['carState'].aEgo)
      self.mpc.update(None, sm['radarState'], personality=personality, long_follow=self.long_follow)

    self.v_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.v_solution)
    self.a_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.a_solution)
    self.j_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC[:-1], self.mpc.j_solution)

    # TODO counter is only needed because radar is glitchy, remove once radar is gone
    self.fcw = self.mpc.crash_cnt > 2 and not sm['carState'].standstill
    if self.fcw:
      cloudlog.info("FCW triggered")

    # Save starting point for next iteration
    a_prev = self.output_a_target

    action_t =  self.CP.longitudinalActuatorDelay + DT_MDL
    output_a_target_mpc = get_accel_from_plan(self.v_desired_trajectory, self.a_desired_trajectory, CONTROL_N_T_IDX,
                                              action_t=action_t)
    output_should_stop_mpc = should_stop(v_ego, output_a_target_mpc)
    # WhiskersPilot: Keep Up Speed. No harder than it takes behind a measured car, while there is road left
    easy = self.CP.openpilotLongitudinalControl and self.approach.enabled and self.approach.settings.floor and not reset_state
    if easy and self.mpc.source == LongitudinalPlanSource.lead0:
      output_a_target_mpc = self.lead_ease.update(v_ego, sm['carState'].aEgo, sm['radarState'].leadOne, lead_braking.after, kept, output_a_target_mpc)
    else:
      self.lead_ease.reset()
    # nor for a car that the camera only expects ahead
    if easy and self.mpc.source == LongitudinalPlanSource.lead1 and not sm['radarState'].leadOne.present:
      output_a_target_mpc = self.lead_ease_soon.update(v_ego, sm['carState'].aEgo, sm['radarState'].leadTwo, lead_braking.after, kept, output_a_target_mpc)
    else:
      self.lead_ease_soon.reset()
    # WhiskersPilot: ease off as for a sharp curve while the steering is at its limit, never on an old message
    saturated = self.ease_at_steering_limit and getattr(sm, "alive", {}).get("controlsState", False) and \
                getattr(sm, "valid", {}).get("controlsState", False) and steering_at_limit(sm['controlsState'].lateralControlState)
    curve_offset = self.curve_speed.update(sm['modelV2'], sm['vehicleParameters'].roll, saturated)
    output_a_target_e2e = sm['modelV2'].action.desiredAcceleration + curve_offset
    output_should_stop_e2e = sm['modelV2'].action.shouldStop

    a_cruise = get_cruise_accel(v_cruise, self.v_desired_filter.x, self.a_cruise, self.output_a_target, self.dt, a_cruise_min,
                                1.0 if sm['controlsState'].forceDecel else self.approach.coast)  # WhiskersPilot
    if np.isfinite(a_cruise):
      self.a_cruise = a_cruise
    cruise_should_stop = should_stop(v_ego, self.a_cruise)

    output_a_target_e2e = self.accel_boost.update(sm, output_a_target_e2e, curve_offset,
                                                  self.modes.pulling_off(personality)[:2] if self.modes is not None else None,
                                                  sm['radarState'].leadOne if self.modes is not None else None)

    # WhiskersPilot: Keep Up Speed. It raises the model's request alone, so cruise, the lead planner and everything below still have their say
    if self.approach.enabled and not reset_state:
      output_a_target_e2e = self.approach.floor(sm, v_cruise, follow, output_a_target_e2e, curve_offset < 0.0, closer)

    candidates = [(output_a_target_mpc, self.mpc.source, output_should_stop_mpc),
                  (self.a_cruise, LongitudinalPlanSource.cruise, cruise_should_stop),
                  (output_a_target_e2e, LongitudinalPlanSource.e2e, output_should_stop_e2e)]

    output_a_target, self.mpc.source, _ = min(candidates, key=lambda c: c[0])
    self.output_should_stop = any(should_stop for _, _, should_stop in candidates)
    # WhiskersPilot: less gas behind a car that is only a little faster for a moment
    if not reset_state:
      output_a_target = self.steady_follow.update(v_ego, sm['radarState'].leadOne, sm['carState'].leftBlinker or sm['carState'].rightBlinker, kept,
                                                  float(output_a_target))
    self.output_a_target = np.clip(output_a_target, ACCEL_MIN, ACCEL_MAX)

    # WhiskersPilot: with the car ahead, when it drives off. Before everything that slows down
    if self.modes is not None and not reset_state:
      self.output_a_target = self.start_behind.update(v_ego, sm['radarState'].leadOne, sm['modelV2'].action.desiredAcceleration, self.output_should_stop,
                                                      float(self.output_a_target), float(self.a_cruise), self.modes.pulling_off(personality).behind,
                                                      model_stops=bool(output_should_stop_e2e))
      self.output_should_stop = self.output_should_stop and not self.start_behind.lets_go

    # WhiskersPilot: reasons to go slower, each with its own setting. Without any the plan stays as it is
    if self.slowdowns.sources and not reset_state:
      self.output_a_target = self.slowdowns.update(sm, v_ego, sm['carState'].aEgo, self.output_a_target,
                                                    self.approach.stops, self.approach.stands, self.approach.expects)
      self.output_should_stop = self.output_should_stop or self.slowdowns.hold

    # WhiskersPilot: one rule for stops, curves and the car ahead. It only ever makes the plan slower
    if self.approach.enabled and not reset_state:
      self.output_a_target = self.approach.cap(float(self.output_a_target))
      self.output_should_stop = self.output_should_stop or self.approach.hold

    # WhiskersPilot: no less than it takes to stay clear of a car ahead that brakes hard
    if not reset_state and self.approach.enabled:
      self.output_a_target = self.hard_brake.least(v_ego, sm['carState'].aEgo, sm['radarState'].leadOne, lead_braking, float(self.output_a_target))

    # WhiskersPilot: only when ACCEL_MIN doesn't stop the car in time, and only on a car set up for it
    hard_brake = None
    rushes = self.second_witness and self.rushes.update(sm)
    if not reset_state:
      hard_brake = self.hard_brake.update(v_ego, sm['carState'].aEgo, sm['radarState'], witnessed(sm, rushes) if self.second_witness else None,
                                          seen=lead_braking)
    if hard_brake is not None:
      self.output_a_target = hard_brake
      self.fcw = True

    self.v_desired_filter.x = self.v_desired_filter.x + self.dt * (self.output_a_target + a_prev) / 2.0

  def publish(self, sm, pm):
    plan_send = messaging.new_message('longitudinalPlan')

    plan_send.valid = sm.all_checks()

    longitudinalPlan = plan_send.longitudinalPlan
    longitudinalPlan.modelMonoTime = sm.logMonoTime['modelV2']
    longitudinalPlan.processingDelay = (plan_send.logMonoTime - sm.logMonoTime['modelV2']) / 1e9
    longitudinalPlan.solverExecutionTime = self.mpc.solve_time

    longitudinalPlan.speeds = self.v_desired_trajectory.tolist()
    longitudinalPlan.accels = self.a_desired_trajectory.tolist()
    longitudinalPlan.jerks = self.j_desired_trajectory.tolist()

    longitudinalPlan.hasLead = sm['radarState'].leadOne.present or sm['radarState'].leadTwo.present
    longitudinalPlan.longitudinalPlanSource = self.mpc.source
    longitudinalPlan.fcw = self.fcw

    longitudinalPlan.aTarget = float(self.output_a_target)
    longitudinalPlan.shouldStop = bool(self.output_should_stop)
    longitudinalPlan.allowBrake = True

    pm.send('longitudinalPlan', plan_send)

    if self.slowdowns.sources or self.approach.enabled:  # WhiskersPilot
      msg = messaging.new_message('whiskersSpeedPlan', valid=plan_send.valid)
      self.slowdowns.fill(msg.whiskersSpeedPlan)
      self.approach.fill(msg.whiskersSpeedPlan.approach)
      pm.send('whiskersSpeedPlan', msg)
