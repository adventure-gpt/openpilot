#!/usr/bin/env python3
"""extract.py OUT RLOG...: everything the premium audit measures, one .npz per minute. Reads logs only.

F: one row per picture of the driving model (20 Hz), with what every other service said last. C: one row per carState (100 Hz). I: the accelerometer.
Written for docs/whiskerspilot/audit; it shares no code with approach_check.py, the pipeline's signals or the lane guard's scripts, so that it can
check them."""

import os
import sys
import time

import numpy as np
import zstandard

from openpilot.cereal import log

F_NAMES = (
  "t frame v a set lat_on long_on steer_pressed gas brake blink_l blink_r standstill plan_a plan_src plan_stop cmd_a curv curv_want curv_model "
  + "m_a m_stop lp0 lp1 lp2 lp3 ls1 ls2 es0 es1 lc lc_dir lead lead_d lead_v lead_a lead_p lead2 lead2_d lead2_v ml_p ml_d ml_v ml_a roll "
  + "torque sat angle angle_off delay lat gps_lon gps_lat gps_acc gps_brg nav_d nav_ok enabled personality knav cal_yaw cal_pitch cal_h conf"
).split()
C_NAMES = (
  "t v v_raw a angle rate steer_pressed gas brake set standstill long_on lat_on cmd_a out_a plan_a torque sat curv curv_want enabled blink_l blink_r".split()
)


def g(o, *names, d=0.0):
  for n in names:
    try:
      return getattr(o, n)
    except Exception:
      continue
  return d


def main():
  out = sys.argv[1]
  os.makedirs(out, exist_ok=True)
  for path in sys.argv[2:]:
    name = os.path.basename(os.path.dirname(path))
    dst = f"{out}/{name}.npz"
    if os.path.exists(dst):
      continue
    t0 = time.monotonic()
    raw = zstandard.ZstdDecompressor().decompressobj().decompress(open(path, "rb").read())
    s = dict.fromkeys(set(F_NAMES) | set(C_NAMES) | {"out_a"}, 0.0)
    F, C, I, lines, edges, plan, events, alerts, params, cams = [], [], [], [], [], [], [], [], {}, {}
    had, alert = set(), ""
    msgs = []
    try:
      for m in log.Event.read_multiple_bytes(raw):
        msgs.append((m.logMonoTime, m))
    except Exception as e:
      print("cut", name, e, flush=True)
    msgs.sort(key=lambda x: x[0])
    small = not any(m.which() == "carControl" for _, m in msgs[:2000])  # a small log: engaged or not comes from controlsState
    for tt, m in msgs:
      t = tt * 1e-9
      try:
        k = m.which()
      except Exception:
        continue
      if k == "carState":
        c = m.carState
        s.update(
          v=c.vEgo,
          v_raw=c.vEgoRaw,
          a=c.aEgo,
          set=c.vCruise,
          steer_pressed=c.steeringPressed,
          gas=c.gasPressed,
          brake=c.brakePressed,
          blink_l=c.leftBlinker,
          blink_r=c.rightBlinker,
          standstill=c.standstill,
          angle=c.steeringAngleDeg,
          rate=c.steeringRateDeg,
        )
        s["t"] = t
        C.append([float(s[n]) for n in C_NAMES])
        for b in c.buttonEvents:
          events.append((t, "button", f"{b.type}:{int(b.pressed)}"))
      elif k == "carControl":
        c = m.carControl
        s.update(long_on=c.longActive, lat_on=c.latActive, cmd_a=c.actuators.accel, torque=c.actuators.torque, enabled=c.enabled)
      elif k == "carOutput":
        s["out_a"] = m.carOutput.actuatorsOutput.accel
      elif k == "controlsState":
        c = m.controlsState
        s.update(curv=c.curvature, curv_want=c.desiredCurvature)
        torque = c.lateralControlState.torqueState if c.lateralControlState.which() == "torqueState" else None
        s["sat"] = torque.saturated if torque is not None else 0
        if small:
          s.update(
            long_on=c.longControlState.raw > 0,
            enabled=c.longControlState.raw > 0,
            lat_on=torque is not None and torque.active,
            torque=torque.output if torque is not None else 0.0,
          )
      elif k == "selfdriveState":
        c = m.selfdriveState
        s["personality"] = c.personality.raw
        if c.alertType != alert:
          alert = c.alertType
          if alert:
            alerts.append((t, alert, c.alertStatus.raw, c.alertSize.raw, c.alertText1, c.alertText2, str(c.alertSound)))
      elif k == "longitudinalPlan":
        c = m.longitudinalPlan
        s.update(plan_a=c.aTarget, plan_src=c.longitudinalPlanSource.raw, plan_stop=c.shouldStop)
      elif k == "radarState":
        a, b = m.radarState.leadOne, m.radarState.leadTwo
        s.update(lead=a.present, lead_d=a.dRel, lead_v=a.vLead, lead_a=a.aLeadK, lead_p=a.modelProb, lead2=b.present, lead2_d=b.dRel, lead2_v=b.vLead)
      elif k == "vehicleParameters":
        s.update(roll=m.vehicleParameters.roll, angle_off=m.vehicleParameters.angleOffsetDeg)
      elif k == "lateralDelay":
        s["delay"] = m.lateralDelay.lateralDelay
      elif k in ("gpsLocation", "gpsLocationExternal"):
        c = getattr(m, k)
        if c.hasFix:
          s.update(gps_lon=c.longitude, gps_lat=c.latitude, gps_acc=c.horizontalAccuracy, gps_brg=c.bearingDeg)
      elif k == "navInstruction":
        s.update(nav_d=m.navInstruction.maneuverDistance, nav_ok=m.valid)
      elif k == "whiskersModelState":
        w = m.whiskersModelState
        s["knav"] = float(str(w.activeModel) != "stock")
        if "ws" not in params:
          params["ws"] = str(w)[:1500]
      elif k == "extrinsicsCalibration":
        c = m.extrinsicsCalibration
        if len(c.rpyCalib) == 3:
          s.update(cal_pitch=c.rpyCalib[1], cal_yaw=c.rpyCalib[2])
        if len(c.height):
          s["cal_h"] = c.height[0]
      elif k == "accelerometer":
        v = m.accelerometer
        try:
          I.append([t, *v.acceleration.v])
        except Exception:
          pass
      elif k == "onroadEvents":
        now = {str(e.name) for e in m.onroadEvents}
        for n in now - had:
          events.append((t, "event", n))
        for n in had - now:
          events.append((t, "over", n))
        had = now
      elif k == "narrowRoadEncodeIdx":
        cams[m.narrowRoadEncodeIdx.frameId] = m.narrowRoadEncodeIdx.segmentId
      elif k == "initData":
        c = m.initData
        params["commit"], params["branch"] = c.gitCommit, c.gitBranch
        for e in c.params.entries:
          if (
            e.key.startswith(("Whiskers", "Alpha", "Longitudinal", "Experimental", "Nav", "Speed"))
            and "Token" not in e.key
            and "Destination" not in e.key
            and "Recents" not in e.key
            and "Favor" not in e.key
            and "Position" not in e.key
          ):
            params[e.key] = bytes(e.value)[:80].decode(errors="replace")
      elif k == "modelV2":
        q = m.modelV2
        L = q.leadsV3
        s.update(
          t=t,
          frame=q.frameId,
          curv_model=q.action.desiredCurvature,
          m_a=q.action.desiredAcceleration,
          m_stop=q.action.shouldStop,
          lc=q.meta.laneChangeState.raw,
          lc_dir=q.meta.laneChangeDirection.raw,
          conf=q.confidence.raw,
        )
        if len(q.laneLineProbs) == 4:
          s.update({f"lp{i}": q.laneLineProbs[i] for i in range(4)}, ls1=q.laneLineStds[1], ls2=q.laneLineStds[2], es0=q.roadEdgeStds[0], es1=q.roadEdgeStds[1])
        if len(L):
          s.update(ml_p=L[0].prob, ml_d=L[0].x[0], ml_v=L[0].v[0], ml_a=L[0].a[0])
        F.append([float(s[n]) for n in F_NAMES])
        lines.append([np.asarray(q.laneLines[i].y, np.float32)[:21] for i in range(4)] if len(q.laneLines) == 4 else np.zeros((4, 21), np.float32))
        edges.append([np.asarray(q.roadEdges[i].y, np.float32)[:21] for i in range(2)] if len(q.roadEdges) == 2 else np.zeros((2, 21), np.float32))
        z = np.zeros(33)
        plan.append(
          [np.asarray(p, np.float32) if len(p) == 33 else z for p in (q.position.x, q.position.y, q.velocity.x, q.orientationRate.z, q.orientation.z)]
        )
    np.savez_compressed(
      dst + ".tmp.npz",
      F=np.array(F, np.float64),
      C=np.array(C, np.float64),
      I=np.array(I, np.float64),
      lines=np.array(lines, np.float16),
      edges=np.array(edges, np.float16),
      plan=np.array(plan, np.float32),
      F_names=F_NAMES,
      C_names=C_NAMES,
      events=np.array(events, dtype=object),
      alerts=np.array(alerts, dtype=object),
      params=np.array([params], dtype=object),
      cams=np.array(sorted(cams.items()), np.int64).reshape(-1, 2),
    )
    os.rename(dst + ".tmp.npz", dst)
    print(name, len(F), len(C), len(I), f"{time.monotonic() - t0:.0f} s", flush=True)


if __name__ == "__main__":
  main()
