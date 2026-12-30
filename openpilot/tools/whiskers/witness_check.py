#!/usr/bin/env python3
"""What would "Trust a Car Two Sensors See" (WhiskersSecondWitness) have done on a recorded drive?

  python openpilot/tools/whiskers/witness_check.py <route or log files>

It runs the real radard twice over WhiskersPilot's own full logs (rlog), with the setting off and on, whatever it was in the drive. Both get the radar's
objects if the radar reported any, also when WhiskersPilot ignored them, and the list of the Sonata's own camera if not. Every moment with a different
car ahead is a line:

  confirm   the model was unsure and a sensor confirmed it. "sure after" is how much later the model would have come to it alone, "never" that it
            didn't within 5 s: look at those, they are either false or gone again
  nearer    a car in the path before the one the model followed
  stays     a sensor's car that radard lets go because the model's distance drifts away from it
  brakes    Stronger Emergency Braking would have stepped in with the setting and not without

"needs" is the braking that the car taken for the one ahead calls for; what counts is whether that was right, and the driver's own braking hints at it.
It only reads. See docs/whiskerspilot/RADAR.md.
"""
import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR, use_camera_objects
from opendbc.car.structs import car
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.radard import RadarD
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lead_scenarios import Messages, sonata
from openpilot.tools.whiskers.radar_objects import RadarObjects
from openpilot.whiskers.hard_brake import HardBrake, required_decel
from openpilot.whiskers.second_witness import witnessed

LATER = 5.0        # s, how long the model gets to come to it alone, and the driver to brake
SLOW = 3.0         # m/s, below this nothing here matters
MATTERS = 0.5      # m/s^2
APART = 0.5        # s without it end a moment


@dataclass
class Moment:
  at: float
  kind: str
  v_ego: float
  distance: float
  speed: float
  prob: float
  needs: float
  lasted: float = DT_MDL
  sure_after: float | None = None
  driver_braked: bool = False

  def line(self) -> str:
    sure = "" if self.kind != "confirm" else ", never sure" if self.sure_after is None else f", sure after {self.sure_after:.1f} s"
    there = f"{self.distance:5.1f} m ahead, {self.speed * 3.6:3.0f} km/h"
    return f"  {self.at:7.1f} s  {self.kind:8s} at {self.v_ego * 3.6:3.0f} km/h: {there}, model {self.prob:.0%}{sure}, " + \
           f"for {self.lasted:.1f} s, needs {self.needs:.1f} m/s^2{', the driver braked' if self.driver_braked else ''}"


@dataclass
class Report:
  path: str
  source: str = "nothing: no sensor saw anything"
  minutes: float = 0.0
  moments: list[Moment] = field(default_factory=list)


def check(path: str) -> Report:
  r = Report(path)
  CP = sonata(strong=True)
  use_camera_objects(CP)
  camera = interfaces[CAR.HYUNDAI_SONATA].RadarInterface(CP)
  ways = {on: (RadarD(CP.radarDelay, second_witness=on, crawl_seen=True), Messages(), HardBrake(CP, -6.0)) for on in (False, True)}
  listed = points = car.RadarData()
  points_at = -1e18
  raw = RadarObjects()
  car_state, t0, open_moments = None, None, []
  last: dict[str, Moment] = {}
  delay = CP.longitudinalActuatorDelay + DT_MDL
  for m in LogReader(path, sort_by_time=True):
    which, now = m.which(), m.logMonoTime * 1e-9
    if which == "can":
      data = camera.update([(m.logMonoTime, [(c.address, bytes(c.dat), c.src) for c in m.can if len(c.dat) <= 8])])
      listed = data if data is not None else listed
      raw.update(m)
    elif which == "radarTracks" and len(m.radarTracks.points):
      points, points_at = m.radarTracks, now
    elif which == "carState":
      car_state = m.carState
    elif which == "modelV2" and car_state is not None and len(m.modelV2.leadsV3) > 1:
      t0 = now if t0 is None else t0
      recorded, ignored = now - points_at < 1.0, raw.there(now)
      seen = points if recorded else raw.current(now) if ignored else listed
      if len(seen.points):
        r.source = "the radar's objects, as recorded" if recorded else "the radar's objects, which WhiskersPilot ignored" if ignored else \
                   "the list of the car's own camera"
      leads, brakes, v = {}, {}, car_state.vEgo
      for on, (radard, sm, law) in ways.items():
        sm.receive(modelV2=m.modelV2, carState=car_state)
        radard.update(sm, seen)
        sm.receive(radarState=radard.radar_state)
        leads[on] = radard.radar_state.leadOne
        brakes[on] = law.update(v, car_state.aEgo, sm["radarState"], witnessed(sm) if on else None) is not None
      if v < SLOW:
        continue
      r.minutes += DT_MDL / 60
      witness = ways[True][0].second_witness
      nearer = witness.nearer is not None
      kinds = {"nearer": nearer, "stays": witness.kept is not None and not nearer, "confirm": witness.confirmed is not None and not nearer,
               "brakes": brakes[True] and not brakes[False]}
      for kind, there in kinds.items():
        if not there:
          continue
        lead = leads[True]
        needs = required_decel(v, car_state.aEgo, lead.dRel, max(lead.vLead, 0.0), lead.aLeadK, delay)
        if kind in last and now - t0 - last[kind].at - last[kind].lasted < APART:
          last[kind].lasted, last[kind].needs = now - t0 - last[kind].at, max(last[kind].needs, needs)
        else:
          last[kind] = Moment(now - t0, kind, v, lead.dRel, lead.vLead, m.modelV2.leadsV3[0].prob, needs)
          r.moments.append(last[kind])
          open_moments.append(last[kind])
      for moment in list(open_moments):
        passed = now - t0 - moment.at
        if passed > LATER:
          open_moments.remove(moment)
          continue
        moment.driver_braked |= bool(car_state.brakePressed)
        if moment.kind == "confirm" and moment.sure_after is None and leads[False].present:
          moment.sure_after = passed
  return r


def text(r: Report, everything: bool = False) -> str:
  shown = [x for x in r.moments if everything or x.needs >= MATTERS]
  head = f"{r.path}: {r.minutes:.1f} min above {SLOW * 3.6:.0f} km/h, from {r.source}. {len(r.moments)} moments, {len(shown)} shown"
  return "\n".join([head, *(x.line() for x in shown)])


def totals(reports: list[Report]) -> str:
  lines = [f"All together, {sum(r.minutes for r in reports):.0f} min:"]
  for kind in ("confirm", "nearer", "stays", "brakes"):
    some = [x for r in reports for x in r.moments if x.kind == kind]
    alone = [x for x in some if x.needs >= MATTERS and not x.driver_braked]
    lines.append(f"  {kind:8s} {len(some)} times; {sum(x.needs >= MATTERS for x in some)} that call for more than {MATTERS} m/s^2, " +
                 f"{len(alone)} of them without the driver braking")
  return "\n".join(lines)


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("logs", nargs="+")
  p.add_argument("--all", action="store_true", help=f"also the moments that call for less than {MATTERS} m/s^2")
  p.add_argument("--jobs", type=int, default=4)
  args = p.parse_args()
  with ProcessPoolExecutor(args.jobs) as pool:
    reports = list(pool.map(check, args.logs))
  for r in reports:
    print(text(r, args.all))
  print(totals(reports))
  return 0


if __name__ == "__main__":
  sys.exit(main())
