#!/usr/bin/env python3
"""full.py OUT RLOG...: one .npz per minute with everything that a drive check looks at, above all the car ahead. Reads logs only.

R: one row per picture of the driving model (20 Hz), as things stood when the planner had answered it. C: one row per carState (100 Hz).
plan: the model's plan (position x, y, speed), mpc: the lead planner's speeds and accelerations, lines: lane lines and road edges.
notes: buttons, alerts, events, marks, map, log errors, the state of the device. Places stay in it: never into the repository."""

import json
import os
import sys
import time

import numpy as np

from openpilot.tools.whiskers.audit.logs import read

LEAD = "on d y vr v a tau p".split()
SEEN = "p x y v a xs vs x2 v2 x4 v4".split()
R_NAMES = (
  "t frame v v_raw a set gas brake steer_pressed angle blink_l blink_r standstill enabled long_on lat_on lcs cmd_a out_a cruise_ok "
  + "plan_a plan_src plan_stop fcw mpc_a m_a m_stop m_curv conf drop exec lc lc_dir personality "
  + " ".join(f"r{i}_{n}" for i in (1, 2) for n in LEAD)
  + " "
  + " ".join(f"m{i}_{n}" for i in (1, 2, 3) for n in SEEN)
  + " ap_reason ap_hold ap_stopping ap_stop_d ap_even ap_curve ap_lead ap_stop ap_push ap_sign ap_junction ap_sign_d ap_curve_v slowed "
  + "map_limit map_reach map_age gps_lat gps_lon gps_acc gps_brg nav_d nav_ok curv curv_want torque sat roll "
  + "lp0 lp1 lp2 lp3 ls1 ls2 es0 es1 kr_wanted lg_wanted knav pitch brake3 brake5"
).split()
C_NAMES = "t v v_raw a gas brake standstill long_on lcs cmd_a out_a plan_a plan_stop angle rate steer_pressed torque curv curv_want lat_on yaw".split()
REASONS = ["nothing", "even", "curve", "lead", "stop", "sign", "junction"]
PRIVATE = (
  "Token",
  "Destination",
  "Recents",
  "Favor",
  "Position",
  "Dongle",
  "Serial",
  "Ssh",
  "SSH",
  "Github",
  "IMEI",
  "Imei",
  "Key",
  "Wifi",
  "Email",
  "Home",
  "Work",
)
DT = 0.05
T17 = np.array([10.0 * (i / 32) ** 2 for i in range(17)])


def mpc_accel(speeds, accels, action_t=0.55):
  """What the lead planner alone asked for: as openpilot's get_accel_from_plan"""
  if len(speeds) != 17:
    return 0.0
  v_now, a_now = speeds[0], accels[0]
  return float(2 * (np.interp(action_t, T17, speeds) - v_now) / action_t - a_now)


def lead(s, name, m):
  s.update(
    {
      name + "on": m.present,
      name + "d": m.dRel,
      name + "y": m.yRel,
      name + "vr": m.vRel,
      name + "v": m.vLead,
      name + "a": m.aLeadK,
      name + "tau": m.aLeadTau,
      name + "p": m.modelProb,
    }
  )


def note_map(info):
  return {
    "stops": [{"d": round(x.distance, 1), "kind": str(x.kind), "us": x.facesUs, "ends": x.roadEnds} for x in info.stops],
    "curves": [[round(c.start, 1), round(c.end, 1), round(c.radius, 1)] for c in info.curves][:6],
    "limit": info.speedLimit,
    "reach": round(info.reach, 1),
  }


def one(path, dst):
  s = dict.fromkeys([*R_NAMES, *C_NAMES], 0.0)
  s["map_age"] = 1e3
  R, C, plan, mpc, lines, notes, info = [], [], [], [], [], [], {}
  now, alert, row, blank = set(), "", None, np.zeros(33)
  told, wishes, by_limit, set_was = 0.0, None, False, 0.0

  def finish():
    if row is not None:
      R.append([float(s[n]) for n in R_NAMES])
      plan.append(row[0])
      mpc.append(row[1])
      lines.append(row[2])

  for tt, m in read(path):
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
        gas=c.gasPressed,
        brake=c.brakePressed,
        steer_pressed=c.steeringPressed,
        angle=c.steeringAngleDeg,
        rate=c.steeringRateDeg,
        blink_l=c.leftBlinker,
        blink_r=c.rightBlinker,
        standstill=c.standstill,
        cruise_ok=c.cruiseState.available,
        yaw=c.yawRate,
      )
      keep, s["t"] = s["t"], t
      C.append([float(s[n]) for n in C_NAMES])
      s["t"] = keep
      for b in c.buttonEvents:
        notes.append((t, "button", f"{b.type}:{int(b.pressed)}"))
    elif k == "carControl":
      c = m.carControl
      s.update(long_on=c.longActive, lat_on=c.latActive, enabled=c.enabled, cmd_a=c.actuators.accel, torque=c.actuators.torque)
      if len(c.orientationNED) == 3:
        s["pitch"] = c.orientationNED[1]
    elif k == "carOutput":
      s["out_a"] = m.carOutput.actuatorsOutput.accel
    elif k == "controlsState":
      c = m.controlsState
      s.update(lcs=c.longControlState.raw, curv=c.curvature, curv_want=c.desiredCurvature)
      if c.lateralControlState.which() == "torqueState":
        s["sat"] = c.lateralControlState.torqueState.saturated
    elif k == "selfdriveState":
      c = m.selfdriveState
      s["personality"] = c.personality.raw
      if c.alertType != alert:
        alert = c.alertType
        if alert:
          notes.append((t, "alert", f"{alert} | {c.alertText1} | {c.alertText2} | {c.alertSound}"))
    elif k == "modelV2":
      finish()
      q = m.modelV2
      s.update(
        t=t,
        frame=q.frameId,
        m_a=q.action.desiredAcceleration,
        m_stop=q.action.shouldStop,
        m_curv=q.action.desiredCurvature,
        conf=q.confidence.raw,
        drop=q.frameDropPerc,
        exec=q.modelExecutionTime,
        lc=q.meta.laneChangeState.raw,
        lc_dir=q.meta.laneChangeDirection.raw,
      )
      for i in range(3):
        L = q.leadsV3[i] if i < len(q.leadsV3) else None
        if L is not None:
          s.update(
            {
              f"m{i + 1}_p": L.prob,
              f"m{i + 1}_x": L.x[0],
              f"m{i + 1}_y": L.y[0],
              f"m{i + 1}_v": L.v[0],
              f"m{i + 1}_a": L.a[0],
              f"m{i + 1}_xs": L.xStd[0],
              f"m{i + 1}_vs": L.vStd[0],
              f"m{i + 1}_x2": L.x[1],
              f"m{i + 1}_v2": L.v[1],
              f"m{i + 1}_x4": L.x[2],
              f"m{i + 1}_v4": L.v[2],
            }
          )
      d = q.meta.disengagePredictions
      if len(d.brake3MetersPerSecondSquaredProbs) > 1:
        s.update(brake3=max(d.brake3MetersPerSecondSquaredProbs), brake5=max(d.brake5MetersPerSecondSquaredProbs))
      if len(q.laneLineProbs) == 4:
        s.update({f"lp{i}": q.laneLineProbs[i] for i in range(4)}, ls1=q.laneLineStds[1], ls2=q.laneLineStds[2], es0=q.roadEdgeStds[0], es1=q.roadEdgeStds[1])
      six = [*q.laneLines, *q.roadEdges]
      row = [
        np.array([np.asarray(p, np.float32) if len(p) == 33 else blank for p in (q.position.x, q.position.y, q.velocity.x)], np.float32),
        np.zeros((2, 17), np.float32),
        np.array([np.asarray(p.y, np.float32)[:21] for p in six], np.float16) if len(six) == 6 else np.zeros((6, 21), np.float16),
      ]
      s["map_age"] = t - told if told else 1e3
    elif k == "radarState":
      lead(s, "r1_", m.radarState.leadOne)
      lead(s, "r2_", m.radarState.leadTwo)
    elif k == "longitudinalPlan":
      c = m.longitudinalPlan
      speeds, accels = np.asarray(c.speeds, np.float32), np.asarray(c.accels, np.float32)
      s.update(plan_a=c.aTarget, plan_src=c.longitudinalPlanSource.raw, plan_stop=c.shouldStop, fcw=c.fcw, mpc_a=mpc_accel(speeds, accels))
      if row is not None and len(speeds) == 17:
        row[1] = np.array([speeds, accels])
    elif k == "whiskersSpeedPlan":
      w, c = m.whiskersSpeedPlan, m.whiskersSpeedPlan.approach
      if wishes is None:
        wishes = {n: False for n, f in w.schema.fields.items() if n not in ("slowedBy", "planned", "accel", "approach")}
        by = w.schema.fields["slowedBy"].schema.enumerants
        info["slowed_names"] = sorted(by, key=by.get)
      for name, was in wishes.items():
        wish = getattr(w, name)
        if wish.active != was:
          wishes[name] = wish.active
          if wish.active:
            notes.append((t, "wish", f"{name}|{wish.why}"))
      s.update(
        slowed=w.slowedBy.raw,
        ap_reason=REASONS.index(c.reason) if c.reason in REASONS else 0,
        ap_hold=c.holding,
        ap_stopping=c.stopping,
        ap_stop_d=c.stopDistance,
        ap_even=c.even,
        ap_curve=c.curve,
        ap_lead=c.lead,
        ap_stop=c.stop,
        ap_push=c.push,
        ap_sign=c.sign,
        ap_junction=c.junction,
        ap_sign_d=c.signDistance,
        ap_curve_v=c.curveSpeed,
      )
    elif k == "whiskersMapInfo":
      told = t
      s.update(map_limit=m.whiskersMapInfo.speedLimit, map_reach=m.whiskersMapInfo.reach)
      notes.append((t, "map", json.dumps(note_map(m.whiskersMapInfo))))
    elif k == "whiskersKeepRight":
      s["kr_wanted"] = m.whiskersKeepRight.wanted
    elif k == "whiskersCarState":
      now_by = getattr(m.whiskersCarState, "setSpeedByLimit", False)
      if now_by and not by_limit:
        notes.append((t, "limit", f"{set_was}|{s['set']}"))
      by_limit = now_by
      if not now_by:
        set_was = s["set"]
    elif k == "whiskersLaneGuard":
      s["lg_wanted"] = m.whiskersLaneGuard.wanted
    elif k == "whiskersModelState":
      s["knav"] = float(str(m.whiskersModelState.activeModel) != "stock")
    elif k == "whiskersMark":
      notes.append((t, "mark", str(m.whiskersMark)[:300]))
    elif k == "vehicleParameters":
      s["roll"] = m.vehicleParameters.roll
    elif k in ("gpsLocation", "gpsLocationExternal"):
      c = getattr(m, k)
      if c.hasFix:
        s.update(gps_lat=c.latitude, gps_lon=c.longitude, gps_acc=c.horizontalAccuracy, gps_brg=c.bearingDeg)
    elif k == "navInstruction":
      s.update(nav_d=m.navInstruction.maneuverDistance, nav_ok=m.valid)
    elif k == "onroadEvents":
      new = {str(e.name) for e in m.onroadEvents}
      notes += [(t, "event", n) for n in new - now] + [(t, "over", n) for n in now - new]
      now = new
    elif k == "logMessage":
      text = m.logMessage
      if any(w in text for w in ('"ERROR"', '"CRITICAL"', '"WARNING"')):
        notes.append((t, "log", text[:600]))
    elif k == "deviceState":
      c = m.deviceState
      notes.append((t, "device", json.dumps({"cpu": max(c.cpuUsagePercent, default=0), "temp": round(c.maxTempC, 1), "state": str(c.thermalStatus)})))
    elif k == "initData":
      c = m.initData
      info.update(commit=c.gitCommit, branch=c.gitBranch, start=t)
      info["params"] = {
        e.key: bytes(e.value)[:120].decode(errors="replace") for e in c.params.entries if not any(p in e.key for p in PRIVATE) and len(e.value) <= 400
      }
    elif k == "carParams":
      c = m.carParams
      info["car"] = {"stopAccel": c.stopAccel, "delay": c.longitudinalActuatorDelay, "radar": not c.radarUnavailable, "long": c.openpilotLongitudinalControl}
    elif k == "clocks":
      info.setdefault("wall", [t, m.clocks.wallTimeNanos * 1e-9])
  finish()
  tmp = f"{dst}.{os.getpid()}.tmp.npz"
  np.savez_compressed(
    tmp,
    R=np.array(R, np.float64),
    C=np.array(C, np.float64),
    plan=np.array(plan, np.float32),
    mpc=np.array(mpc, np.float32),
    lines=np.array(lines, np.float16),
    R_names=R_NAMES,
    C_names=C_NAMES,
    notes=np.array(notes, dtype=object),
    info=np.array([info], dtype=object),
  )
  os.replace(tmp, dst)
  return len(R), len(C)


def main():
  out = sys.argv[1]
  os.makedirs(out, exist_ok=True)
  for path in sys.argv[2:]:
    name = os.path.basename(os.path.dirname(path))
    if path.replace("\\", "/").split("/")[-3:-2] == ["files"]:  # the archive's layout: DRIVE/files/MINUTE/rlog.zst
      name = f"{path.replace(chr(92), '/').split('/')[-4]}--{name}"
    dst = f"{out}/{name}.npz"
    if os.path.exists(dst):
      continue
    t0 = time.monotonic()
    print(name, *one(path, dst), f"{time.monotonic() - t0:.0f} s", flush=True)


if __name__ == "__main__":
  main()
