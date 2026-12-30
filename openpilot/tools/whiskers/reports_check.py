#!/usr/bin/env python3
"""Are the radar's object reports good enough for WhiskersPilot to use them? It says so, or what is missing.

  python openpilot/tools/whiskers/reports_check.py <route or log files>

For drives with "Ignore the Radar's Object Reports" on: the reports are in the car's raw messages. It runs the real radard over the drive twice, with the
camera alone and with the reports as WhiskersPilot would get them, and looks at three things:

  how well     the reports against the lead of the car's own cruise radar (SCC11). Only in drives in which that stayed on: Factory AEB, or by hand with it
  by itself    the speed it reports for the car ahead against how its distance changes, and its distance against the camera's. Any drive counts, also with
               WhiskersPilot's gas and brake, which silences SCC11 but not the reports. It can show that they are wrong. It can't show that they are right
  for nothing  every moment in which the reports call for braking and the camera alone doesn't. Any drive counts. It was for nothing if the driver didn't
               brake, the cruise radar had no car there and the camera didn't come to it within 5 s. Look at every one of these

The limits below were chosen before the first drive. "Good" means that the setting may be turned off, not that WhiskersPilot will stop for everything.
It needs full logs (rlog) and only reads. docs/whiskerspilot/RADAR.md.
"""
import argparse
import sys
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

import numpy as np

from opendbc.can import CANParser
from opendbc.car.structs import car
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.radard import RadarD
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lead_scenarios import Messages, sonata
from openpilot.tools.whiskers.radar_objects import RadarObjects
from openpilot.whiskers.hard_brake import required_decel

DISTANCE = 1.0, 0.05         # m, or the share of the distance if that is more
SPEED = 0.5                  # m/s
SHARE = 0.9                  # of the time within both
NEEDED = 5 * 60, 2 * 3600    # s: behind a car with the cruise radar on, and driving in all
SAME_CAR = 8.0, 0.3          # as in lead_check.py: further apart, the cruise radar means another car
BRAKES = 1.0                 # m/s^2: what counts as braking
LATER = 5.0                  # s, for the driver to brake or the camera to see it
APART = 0.5                  # s without it end a moment
WINDOW = 1.0                 # s over which the distance has to change as fast as the reported speed says
ITSELF = 60.0                # s of that before it can count against the reports


@dataclass
class Moment:
  at: float
  v_ego: float
  distance: float
  speed: float               # over ground
  needs: float
  lasted: float = DT_MDL
  why: str = ""              # what else pointed at it. Empty: nothing, it was for nothing

  def line(self) -> str:
    return f"  {self.at:7.1f} s at {self.v_ego * 3.6:3.0f} km/h: {self.distance:5.1f} m ahead, {self.speed * 3.6:3.0f} km/h, calls for " + \
           f"{self.needs:.1f} m/s^2 for {self.lasted:.1f} s: {self.why or 'FOR NOTHING, look at it'}"


@dataclass
class Report:
  path: str
  driven: float = 0.0        # s with the reports there
  without: float = 0.0       # and without them
  cars: int = 0              # frames in which the cruise radar has a car ahead
  used: int = 0              # of those, WhiskersPilot follows it by the radar
  rows: list[tuple[float, float, float, float, float]] = field(default_factory=list)  # distance, relative speed: cruise radar, reports. Then prob
  camera: list[tuple[float, float]] = field(default_factory=list)                     # the camera's errors in the same frames, where it had the car
  itself: list[tuple[float, float]] = field(default_factory=list)  # relative speed of the car ahead: from the distance, as reported
  beside: list[tuple[float, float]] = field(default_factory=list)  # its distance: the camera's, the reports'
  moments: list[Moment] = field(default_factory=list)


def check(path: str) -> Report:
  r, CP, objects = Report(path), sonata(), RadarObjects()
  cruise = [CANParser("hyundai_can_generated", [("SCC11", 50)], bus) for bus in (0, 2)]  # 2: moved to the camera side of the harness
  radards = {on: (RadarD(CP.radarDelay, crawl_seen=True), Messages()) for on in (False, True)}
  delay = CP.longitudinalActuatorDelay + DT_MDL
  state, t0, last, waiting = None, None, None, []
  followed: deque[tuple[float, float, float]] = deque()  # the one object that it follows now: time, distance, relative speed
  track = None
  for m in LogReader(path, sort_by_time=True):
    which, now = m.which(), m.logMonoTime * 1e-9
    if which == "can":
      objects.update(m)
      frames = [(m.logMonoTime, [(c.address, bytes(c.dat), c.src) for c in m.can if c.address == 0x420])]
      for parser in cruise:
        parser.update(frames)
    elif which == "carState":
      state = m.carState
    elif which == "modelV2" and state is not None and len(m.modelV2.leadsV3) > 1:
      t0 = now if t0 is None else t0
      v = state.vEgo
      leads = {}
      for on, (radard, sm) in radards.items():
        sm.receive(modelV2=m.modelV2, carState=state)
        radard.update(sm, objects.current(now) if on else car.RadarData())
        leads[on] = radard.radar_state.leadOne
      if v < 0.5:
        continue
      if not objects.there(now):
        r.without += DT_MDL
        continue
      r.driven += DT_MDL

      parser = max(cruise, key=lambda p: p.ts_nanos["SCC11"]["ACC_ObjDist"])
      scc = parser.vl["SCC11"]
      fresh = m.logMonoTime - parser.ts_nanos["SCC11"]["ACC_ObjDist"] < 0.1e9 and scc["ObjValid"] and scc["ACC_ObjStatus"] == 1

      def same(d: float, scc=scc, fresh=fresh) -> bool:
        return bool(fresh) and abs(d - scc["ACC_ObjDist"]) < max(SAME_CAR[0], SAME_CAR[1] * scc["ACC_ObjDist"])
      with_reports, alone = leads[True], leads[False]
      if not (with_reports.present and with_reports.radar) or with_reports.radarTrackId != track:
        followed.clear()
      track = with_reports.radarTrackId if with_reports.present and with_reports.radar else None
      if track is not None and (not followed or objects.at > followed[-1][0]):
        followed.append((objects.at, with_reports.dRel, with_reports.vRel))
        if followed[-1][0] - followed[0][0] >= WINDOW:
          first, end = followed[0], followed[-1]
          r.itself.append(((end[1] - first[1]) / (end[0] - first[0]), float(np.mean([x[2] for x in followed]))))
          followed.popleft()
        if alone.present and alone.modelProb > 0.9:
          r.beside.append((alone.dRel, with_reports.dRel))
      if fresh:
        r.cars += 1
        if with_reports.present and with_reports.radar and same(with_reports.dRel):
          r.used += 1
          r.rows.append((scc["ACC_ObjDist"], scc["ACC_ObjRelSpd"], with_reports.dRel, with_reports.vRel, with_reports.modelProb))
          if alone.present and same(alone.dRel):
            r.camera.append((alone.dRel - scc["ACC_ObjDist"], alone.vRel - scc["ACC_ObjRelSpd"]))

      needs = {on: required_decel(v, state.aEgo, lead.dRel, max(lead.vLead, 0.0), lead.aLeadK, delay) if lead.present else 0.0 for on, lead in leads.items()}
      for moment in list(waiting):
        if now - t0 - moment.at > LATER:
          waiting.remove(moment)
        elif state.brakePressed:
          moment.why = "the driver braked"
        elif needs[False] >= BRAKES and not moment.why:
          moment.why = "the camera called for it later"
      if with_reports.present and with_reports.radar and needs[True] >= BRAKES > needs[False]:
        if last is not None and now - t0 - last.at - last.lasted < APART:
          last.lasted, last.needs = now - t0 - last.at, max(last.needs, needs[True])
        else:
          last = Moment(now - t0, v, with_reports.dRel, with_reports.vLead, needs[True])
          r.moments.append(last)
          waiting.append(last)
        if not last.why and same(with_reports.dRel):
          last.why = "the cruise radar had a car there"
  return r


def within(rows: list[tuple[float, float, float, float, float]]) -> tuple[float, float]:
  """How much of the time the distance is right, and the speed"""
  a = np.array(rows)
  return float(np.mean(np.abs(a[:, 2] - a[:, 0]) <= np.maximum(DISTANCE[0], DISTANCE[1] * a[:, 0]))), float(np.mean(np.abs(a[:, 3] - a[:, 1]) <= SPEED))


def fits(itself: list[tuple[float, float]]) -> float:
  a = np.array(itself)
  return float(np.mean(np.abs(a[:, 0] - a[:, 1]) <= SPEED))


def verdict(reports: list[Report]) -> tuple[str, list[str]]:
  """good, not good, or not enough, and why"""
  rows = [row for r in reports for row in r.rows]
  driven, behind = sum(r.driven for r in reports), len(rows) * DT_MDL
  itself = [x for r in reports for x in r.itself]
  nothing = sum(not x.why for r in reports for x in r.moments)
  wrong, missing = [], []
  if not driven:
    return "not enough", ["the radar reported no objects in these logs"]
  if rows:
    for name, share in zip(("distance", "closing speed"), within(rows), strict=True):
      if share < SHARE:
        wrong.append(f"the {name} is right only {share:.0%} of the time, and {SHARE:.0%} is needed")
  if len(itself) * DT_MDL >= ITSELF and (share := fits(itself)) < SHARE:
    wrong.append(f"the speed that it reports fits how the distance changes only {share:.0%} of the time, and {SHARE:.0%} is needed")
  if nothing:
    wrong.append(f"{nothing} times it would have braked for nothing, as far as this can tell")
  if behind < NEEDED[0]:
    missing.append(f"{behind / 60:.1f} of {NEEDED[0] / 60:.0f} min behind a car with the car's own cruise radar on")
  if driven < NEEDED[1]:
    missing.append(f"{driven / 3600:.1f} of {NEEDED[1] / 3600:.0f} h of driving")
  return ("not good", wrong + missing) if wrong else ("not enough", missing) if missing else ("good", [])


def text(reports: list[Report]) -> str:
  lines = []
  for r in reports:
    lines.append(f"{r.path}: {r.driven / 60:.1f} min with the radar's reports{f', {r.without / 60:.1f} min without' if r.without > 1 else ''}")
    lines += [x.line() for x in r.moments]
  rows, camera = [row for r in reports for row in r.rows], np.array([row for r in reports for row in r.camera])
  cars = sum(r.cars for r in reports)
  if rows:
    a, (distance, speed) = np.array(rows), within(rows)
    lines += [f"The cruise radar had a car ahead for {cars * DT_MDL:.0f} s, {len(rows) / cars:.0%} of it followed by the reports",
              f"  distance right {distance:.0%} of the time, middle error {np.median(np.abs(a[:, 2] - a[:, 0])):.1f} m",
              f"  closing speed right {speed:.0%} of the time, middle error {np.median(np.abs(a[:, 3] - a[:, 1])):.2f} m/s"]
    if len(camera):
      off = np.median(np.abs(camera), axis=0)
      lines.append(f"  the camera alone at the same moments: middle errors {off[0]:.1f} m and {off[1]:.2f} m/s")
  elif cars:
    lines.append(f"The cruise radar had a car ahead for {cars * DT_MDL:.0f} s, and the reports never had it")
  else:
    lines.append("The car's own cruise radar never had a car ahead, or was off, so the reports can't be compared with it")
  itself, beside = [x for r in reports for x in r.itself], np.array([x for r in reports for x in r.beside])
  if itself:
    lines.append(f"By itself: for {len(itself) * DT_MDL:.0f} s behind a car the reported speed fits how the distance changes {fits(itself):.0%} of the time")
  if len(beside):
    far = beside[:, 1] - beside[:, 0]
    lines.append(f"  its distance is {np.median(far):+.1f} m from the camera's in the middle, and within {np.percentile(np.abs(far), 90):.1f} m for 90%")
  result, why = verdict(reports)
  return "\n".join([*lines, f"THE REPORTS ARE {result.upper()}" + "".join(f"\n  {x}" for x in why)])


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("logs", nargs="+")
  p.add_argument("--jobs", type=int, default=4)
  args = p.parse_args()
  with ProcessPoolExecutor(args.jobs) as pool:
    reports = list(pool.map(check, args.logs))
  print(text(reports))
  return 0


if __name__ == "__main__":
  sys.exit(main())
