#!/usr/bin/env python3
"""How well does WhiskersPilot judge the car ahead, with its own camera alone, and with the Sonata's own camera next to it?

  python openpilot/tools/whiskers/lead_check.py <route or log files>

It runs the real radard over a recorded drive twice, with the setting "Follow Cars with the Car's Own Camera" off and on, whatever was set in the drive,
and compares both with the lead of the car's own cruise radar (SCC11). So it needs full logs (rlog) of drives in which that radar stayed on: with the
car's own cruise control, or driven by hand with it. With WhiskersPilot's own gas and brake the radar is off, unless it was rewired (AEB.md).
It only reads. See docs/whiskerspilot/RADAR.md.
"""
import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

import numpy as np

from opendbc.can import CANParser
from opendbc.car.car_helpers import interfaces
from opendbc.car.fingerprints import MIGRATION
from opendbc.car.hyundai.values import CAR, use_camera_objects
from opendbc.car.structs import car
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.radard import RadarD
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lead_scenarios import Messages

RANGES = ((2, 20), (20, 40), (40, 60), (60, 90), (90, 150))  # m
SAME_CAR = 8.0, 0.3    # m, or the share of the distance if that is more. Further apart, the radar means another car
BRAKES = -1.5          # m/s^2
SMOOTH = 10            # frames on each side, for the radar's acceleration
COLUMNS = ("t", "d", "v", "d_alone", "v_alone", "a_alone", "d_with", "v_with", "a_with", "used")


@dataclass
class Report:
  path: str
  car: str = "unknown"
  lists: int = 0                 # frames with something in the car's list
  frames: int = 0
  radar_leads: int = 0           # frames in which the cruise radar has a car ahead
  missed: tuple[int, int] = (0, 0)  # of those, how often WhiskersPilot had none at that distance: alone, with the car's camera
  rows: list[tuple[float, ...]] = field(default_factory=list)  # COLUMNS, where both had it


def check(path: str) -> Report:
  r = Report(path)
  CP = interfaces[CAR.HYUNDAI_SONATA].get_non_essential_params(CAR.HYUNDAI_SONATA)
  use_camera_objects(CP)
  objects = interfaces[CAR.HYUNDAI_SONATA].RadarInterface(CP)
  radars = [CANParser("hyundai_can_generated", [("SCC11", 50)], bus) for bus in (0, 2)]  # 2: on the camera side of the harness
  alone, together, sm = RadarD(CP.radarDelay), RadarD(CP.radarDelay), Messages()
  empty = seen = car.RadarData()
  car_state, missed = None, [0, 0]
  for m in LogReader(path, sort_by_time=True):
    which = m.which()
    if which == "carParams":
      r.car = str(MIGRATION.get(m.carParams.carFingerprint, m.carParams.carFingerprint))
    elif which == "can":
      frames = [(m.logMonoTime, [(c.address, bytes(c.dat), c.src) for c in m.can if len(c.dat) <= 8])]
      for radar in radars:
        radar.update(frames)
      if (data := objects.update(frames)) is not None:
        seen = data
    elif which == "carState":
      car_state = m.carState
    elif which == "modelV2" and car_state is not None and len(m.modelV2.leadsV3) > 1:
      sm.receive(modelV2=m.modelV2, carState=car_state)
      alone.update(sm, empty)
      together.update(sm, seen)
      r.frames += 1
      r.lists += len(seen.points) > 0
      radar = max(radars, key=lambda p: p.ts_nanos["SCC11"]["ACC_ObjDist"])
      lead = radar.vl["SCC11"]
      if m.logMonoTime - radar.ts_nanos["SCC11"]["ACC_ObjDist"] > 0.1e9 or not (lead["ObjValid"] and lead["ACC_ObjStatus"] == 1):
        continue
      d, v = lead["ACC_ObjDist"], lead["ACC_ObjRelSpd"] + car_state.vEgo
      if not RANGES[0][0] <= d < RANGES[-1][1]:
        continue
      r.radar_leads += 1
      leads = [radard.radar_state.leadOne for radard in (alone, together)]
      fits = [x.present and abs(x.dRel - d) < max(SAME_CAR[0], SAME_CAR[1] * d) for x in leads]
      missed = [n + (not fit) for n, fit in zip(missed, fits, strict=True)]
      if all(fits):
        r.rows.append((m.logMonoTime * 1e-9, d, v, *(value for x in leads for value in (x.dRel, x.vLead, x.aLeadK)), float(leads[1].radar)))
  r.missed = missed[0], missed[1]
  return r


def braking(rows: np.ndarray) -> np.ndarray:
  """The rows in which the car ahead brakes, with the radar's acceleration as another column"""
  t, v = rows[:, 0], rows[:, 2]
  first, last = np.arange(len(t) - 2 * SMOOTH), np.arange(2 * SMOOTH, len(t))
  whole = t[last] - t[first] < 1.5 * 2 * SMOOTH * DT_MDL  # the same car all along
  jumps = np.concatenate(([0], np.cumsum(np.abs(np.diff(v)) > 2.0)))
  a = (v[last] - v[first]) / np.maximum(t[last] - t[first], 1e-3)
  brakes = whole & (jumps[last] == jumps[first]) & (a < BRAKES)
  return np.column_stack((rows[SMOOTH:len(t) - SMOOTH][brakes], a[brakes]))


def summary(rows: list[tuple[float, ...]]) -> list[str]:
  if not rows:
    return []
  data = np.array(rows)
  column = {name: i for i, name in enumerate(COLUMNS)}

  def errors(some: np.ndarray, value: str) -> str:
    out = []
    for way in ("alone", "with"):
      e = np.abs(some[:, column[f"{value}_{way}"]] - some[:, column[value]])
      out.append(f"{np.median(e):4.1f} ({np.percentile(e, 90):4.1f})")
    return " -> ".join(out)
  lines = ["  errors against the cruise radar, middle one (and one in ten is larger than): WhiskersPilot's camera alone -> with the car's camera"]
  for low, high in RANGES:
    some = data[(data[:, 1] >= low) & (data[:, 1] < high)]
    if len(some) >= 1 / DT_MDL:
      lines.append(f"    {low:3d} to {high:3d} m, {len(some) * DT_MDL:5.0f} s: distance {errors(some, 'd')} m, speed {errors(some, 'v')} m/s, " +
                   f"the car's camera used {some[:, column['used']].mean():.0%}")
  if len(data) > 2 * SMOOTH and len(hard := braking(data)):
    shares = [np.median(hard[:, column[f"a_{way}"]] / hard[:, -1]) for way in ("alone", "with")]
    lines.append(f"    while the car ahead brakes harder than {-BRAKES} m/s^2, {len(hard) * DT_MDL:.0f} s: " +
                 f"sees {shares[0]:.0%} -> {shares[1]:.0%} of the braking")
  return lines


def text(r: Report) -> str:
  lines = [f"{r.path}, {r.car}"]
  if r.car != CAR.HYUNDAI_SONATA:
    lines.append("  not a 2020 to 2023 Sonata: the car's list may mean something else")
  lines.append(f"  the car's own list: {'there' if r.lists else 'nothing in it'}, {r.lists / max(r.frames, 1):.0%} of the time with something in it")
  if not r.radar_leads:
    return "\n".join([*lines, "  no car ahead from the cruise radar, so there is nothing to compare with"])
  lines.append(f"  the cruise radar had a car ahead for {r.radar_leads * DT_MDL:.0f} s; WhiskersPilot had none there for " +
               f"{r.missed[0] * DT_MDL:.0f} s -> {r.missed[1] * DT_MDL:.0f} s")
  return "\n".join(lines + summary(r.rows))


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("logs", nargs="+")
  p.add_argument("--jobs", type=int, default=4)
  args = p.parse_args()
  with ProcessPoolExecutor(args.jobs) as pool:
    reports = list(pool.map(check, args.logs))
  for r in reports:
    print(text(r))
  if len(reports) > 1:
    print("\n".join(["\nAll together:", *summary([row for r in reports for row in r.rows])]))
  return 0


if __name__ == "__main__":
  sys.exit(main())
