#!/usr/bin/env python3
"""When would Stronger Emergency Braking have stepped in on a recorded drive, and how hard did the car really brake?

  python openpilot/tools/whiskers/hard_brake_check.py <route or log files>

It runs the same code as the car (openpilot/whiskers/hard_brake.py) over WhiskersPilot's own logs. On logs of a Hyundai that
drove with its factory cruise it uses the factory radar's target instead. Nothing here says the car would have obeyed.
Every line where the car did not have to brake hard is a false alarm to look at before turning the setting on.

Where WhiskersPilot really asked for firm braking, as in the brake test of docs/whiskerspilot/BRAKING.md, it also shows what the car
did with it.
"""
import argparse
import sys
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np

from opendbc.can.dbc import DBC
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.radard import KalmanParams, Track
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lead_scenarios import sonata
from openpilot.whiskers.hard_brake import HardBrake

SCC11, SCC12, WHL_SPD11, TCS13 = 0x420, 0x421, 0x386, 0x394
FIRM = -3.0  # m/s^2
NO_LEAD = SimpleNamespace(present=False, modelProb=0.0, dRel=0.0, vLead=0.0, aLeadK=0.0)


@dataclass
class Frame:
  t: float
  v_ego: float
  a_ego: float
  engaged: bool
  radar_state: object


def signal(can: list[tuple[float, int, bytes]], addr: int, name: str) -> tuple[np.ndarray, np.ndarray]:
  s = next(m for m in DBC("hyundai_can_generated").msgs.values() if m.address == addr).sigs[name]
  rows = [(t, ((int.from_bytes(dat, "little") >> s.lsb) & ((1 << s.size) - 1)) * s.factor + s.offset) for t, a, dat in can if a == addr]
  return tuple(np.array(rows).T) if rows else (np.zeros(0), np.zeros(0))


def wheel_speed(can: list[tuple[float, int, bytes]]) -> tuple[np.ndarray, np.ndarray]:
  wheels = [signal(can, WHL_SPD11, f"WHL_SPD_{w}") for w in ("FL", "FR", "RL", "RR")]
  return wheels[0][0], np.mean([w[1] for w in wheels], axis=0) / 3.6


def factory_frames(can: list[tuple[float, int, bytes]]) -> Iterator[Frame]:
  """20 Hz frames from a Hyundai's factory cruise messages, through radard's own lead filter"""
  speed = wheel_speed(can)
  distance, relative, status, mode = (signal(can, *x) for x in ((SCC11, "ACC_ObjDist"), (SCC11, "ACC_ObjRelSpd"), (SCC11, "ACC_ObjStatus"), (SCC12, "ACCMode")))
  if min(len(speed[0]), len(distance[0]), len(mode[0])) < 100:
    return
  t = np.arange(max(speed[0][0], distance[0][0], mode[0][0]), min(speed[0][-1], distance[0][-1], mode[0][-1]), DT_MDL)
  v = np.interp(t, *speed)
  a = np.gradient(np.convolve(v, np.ones(5) / 5, "same"), DT_MDL)
  a[:5] = a[-5:] = 0.0
  d, rel, seen, engaged = (x[1][np.searchsorted(x[0], t, side="right") - 1] for x in (distance, relative, status, mode))
  params, track, last = KalmanParams(DT_MDL), None, 0.0
  for i in range(len(t)):
    lead = NO_LEAD
    if seen[i] and d[i] > 0.1:
      if track is None or abs(d[i] - last) > 5 + abs(rel[i]) * 0.2:  # another car
        track = Track(i, v[i] + rel[i], params)
      track.update(d[i], 0.0, rel[i], v[i] + rel[i])
      last, lead = d[i], SimpleNamespace(**track.get_RadarState(1.0))
    else:
      track = None
    yield Frame(t[i], v[i], a[i], engaged[i] == 1, SimpleNamespace(leadOne=lead, leadTwo=NO_LEAD))


def frames(path: str) -> list[Frame]:
  out, can, v, a, engaged = [], [], None, 0.0, False
  for m in LogReader(path, sort_by_time=True):
    which, t = m.which(), m.logMonoTime * 1e-9
    if which == "carState":
      v, a = m.carState.vEgo, m.carState.aEgo
    elif which == "carControl":
      engaged = m.carControl.longActive
    elif which == "radarState" and v is not None:
      out.append(Frame(t, v, a, engaged, m.radarState))
    elif which == "can":
      can += [(t, c.address, bytes(c.dat)) for c in m.can if c.src == 0 and c.address in (SCC11, SCC12, WHL_SPD11)]
  return out or list(factory_frames(can))


def firm_requests(path: str) -> list[str]:
  """Each time WhiskersPilot asked a Hyundai for firm braking: what it asked for, and what the wheels did"""
  sent, can = [], []
  for m in LogReader(path, sort_by_time=True):
    if m.which() == "can":
      t = m.logMonoTime * 1e-9
      sent += [(t, c.address, bytes(c.dat)) for c in m.can if c.src == 128 and c.address == SCC12]
      can += [(t, c.address, bytes(c.dat)) for c in m.can if c.src == 0 and c.address in (WHL_SPD11, TCS13)]
  when, asked = signal(sent, SCC12, "aReqRaw")
  speed, (fault_t, fault) = wheel_speed(can), signal(can, TCS13, "ACCEnable")
  if not len(when) or len(speed[0]) < 100:
    return []
  t = np.arange(speed[0][0], speed[0][-1], 0.02)
  v = np.interp(t, *speed)
  a = np.gradient(np.convolve(np.pad(v, 5, "edge"), np.ones(11) / 11, "valid"), 0.02)  # 0.2 s average, the wheel speeds are coarse
  lines = []
  edges = np.flatnonzero(np.diff(np.concatenate([[0], asked <= FIRM, [0]])))
  for first, last in zip(edges[::2], edges[1::2] - 1, strict=True):
    start, end, hardest = when[first], when[last], asked[first:last + 1].min()
    during = (t >= start) & (t <= end + 0.5) & (v > 0.5)
    if end - start < 0.3 or not during.any():
      continue
    half = t[during & (a <= hardest / 2)]
    lines.append(f"  {start - t[0]:6.1f} s, {v[during][0] * 2.237:3.0f} mph: asked for {hardest:.1f} m/s^2, the car did {a[during].min():.1f}, " +
                 (f"half of it after {half[0] - start:.2f} s" if len(half) else "never half of it") +
                 (". CRUISE FAULT from the brake controller" if np.any(fault[(fault_t > start) & (fault_t < end + 5)]) else ""))
  return lines


def check(path: str) -> tuple[str, float, float, list[str], list[str]]:
  drive = frames(path)
  law, asked, moments = HardBrake(sonata(strong=True), -6.0), [], []
  for f in drive:
    accel = law.update(f.v_ego, f.a_ego, f.radar_state)
    if accel is not None:
      asked.append((f, accel))
  for f, accel in asked:
    if moments and f.t - moments[-1][-1][0].t < 2.0:
      moments[-1].append((f, accel))
    else:
      moments.append([(f, accel)])
  lines = []
  for m in moments:
    f, lead = m[0][0], m[0][0].radar_state.leadOne
    braked = min(x.a_ego for x in drive if f.t - 1.0 < x.t < m[-1][0].t + 4.0)
    who, hardest = 'engaged' if f.engaged else 'driver ', min(accel for _, accel in m)
    lines.append(f"  {f.t - drive[0].t:6.1f} s, {f.v_ego * 2.237:3.0f} mph, {who}: would have asked for {hardest:.1f} m/s^2, car ahead at " +
                 f"{lead.dRel:.0f} m doing {max(lead.vLead, 0.0) * 2.237:.0f} mph. The car really braked at {braked:.1f}")
  moving = sum(f.v_ego > 3 for f in drive) * DT_MDL / 3600
  return path, moving, sum(f.engaged for f in drive) * DT_MDL / 3600, lines, firm_requests(path)


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("logs", nargs="+")
  p.add_argument("--jobs", type=int, default=4)
  args = p.parse_args()
  moving = engaged = 0.0
  moments = 0
  with ProcessPoolExecutor(args.jobs) as pool:
    for path, m, e, lines, firm in pool.map(check, args.logs):
      moving, engaged, moments = moving + m, engaged + e, moments + len(lines)
      if lines or firm:
        print(path, *lines, *(["  firm braking by WhiskersPilot:", *firm] if firm else []), sep="\n", flush=True)
  print(f"{moments} moments for the stronger braking in {moving:.1f} hours of driving, {engaged:.1f} of them engaged")
  return 0


if __name__ == "__main__":
  sys.exit(main())
