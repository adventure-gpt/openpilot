#!/usr/bin/env python3
"""What the radar and the camera made of standing objects in recorded drives, and what the EarlySlowdown prototype would have done.

  python openpilot/tools/whiskers/radar_check.py <route or log files>

For each log: whether the radar reports objects, how many standing ones were in the car's path for a second or more, how many of those the car
drove past, and every time the prototype would have slowed the car: did the camera become sure soon after, or was it a false alarm?
Needs full logs (rlog). It only reads. While WhiskersPilot ignores the radar's object reports, they are taken from the car's raw messages.
See docs/whiskerspilot/RADAR.md.
"""
import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.radard import KalmanParams, Track
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.radar_objects import RadarObjects
from openpilot.whiskers.early_slowdown import MIN_SPEED, TRACKED, EarlySlowdown

STOPPED_BEHIND = 30.0  # m


@dataclass
class Report:
  path: str
  seconds: float = 0.0          # above MIN_SPEED
  camera_frames: int = 0
  point_frames: int = 0
  objects: int = 0              # standing in the path for TRACKED
  stopped: int = 0              # of those, how many the car stopped behind
  slowdowns: list[tuple[float, float, float, str]] = field(default_factory=list)  # when, distance, for how long, how it ended


def check(path: str) -> Report:
  r, early, params = Report(path), EarlySlowdown(), KalmanParams(DT_MDL)
  tracks: dict[int, Track] = {}
  seen: dict[int, bool] = {}  # objects in the path: whether the car stopped behind it
  v, t0, started = 0.0, None, None
  raw = RadarObjects()
  for m in LogReader(path, sort_by_time=True):
    which = m.which()
    if which == "carState":
      v = m.carState.vEgo
    elif which == "can":
      raw.update(m)
    elif which in ("radarTracks", "liveTracksDEPRECATED"):  # as radard keeps them; the old name is for old public drives
      logged = m.radarTracks.points if which == "radarTracks" else m.liveTracksDEPRECATED
      points = {p.trackId: p for p in (logged if len(logged) else raw.current(m.logMonoTime * 1e-9).points)}
      r.point_frames += bool(points)
      tracks = {i: tracks.get(i) or Track(i, p.vRel + v, params) for i, p in points.items()}
      for i, p in points.items():
        tracks[i].update(p.dRel, p.yRel, p.vRel, p.vRel + v)
    elif which == "modelV2" and len(m.modelV2.leadsV3) > 0 and len(m.modelV2.leadsV3[0].x) > 0:
      now = m.logMonoTime * 1e-9
      t0 = t0 or now
      r.camera_frames += 1
      r.seconds += DT_MDL * (v > MIN_SPEED)
      out = early.update(v, tracks.values(), m.modelV2)
      if v > MIN_SPEED:
        for i, stood in early.standing.items():
          if stood >= TRACKED:
            seen.setdefault(i, False)
      elif v < 0.3:
        for i in seen.keys() & tracks.keys():
          seen[i] |= tracks[i].dRel < STOPPED_BEHIND
      if out is not None and started is None and early.track is not None:
        started = now, tracks[early.track].dRel
      elif out is None and started is not None:
        r.slowdowns.append((started[0] - t0, started[1], now - started[0], early.ended or "?"))
        started = None
  r.objects, r.stopped = len(seen), sum(seen.values())
  return r


def text(r: Report) -> str:
  lines = [r.path, f"  radar reports objects: {'yes' if r.point_frames else 'no'}, {r.seconds:.0f} s above {MIN_SPEED:.0f} m/s"]
  if r.point_frames:
    lines.append(f"  standing objects in the path: {r.objects}, of which the car stopped behind {r.stopped}")
  if not r.camera_frames:
    lines.append("  no camera estimates in this log")
  return "\n".join(lines + [f"  {t:7.1f} s: would have slowed down slightly for something {d:.0f} m ahead, for {length:.2f} s; the camera " +
                             ("became sure" if why == "sure" else f"never confirmed it ({why})") for t, d, length, why in r.slowdowns])


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("logs", nargs="+")
  p.add_argument("--jobs", type=int, default=4)
  args = p.parse_args()
  with ProcessPoolExecutor(args.jobs) as pool:
    reports = list(pool.map(check, args.logs))
  for r in reports:
    print(text(r))
  slow = [s for r in reports for s in r.slowdowns]
  sure = [s for s in slow if s[3] == "sure"]
  print(f"\nAll: {sum(r.seconds for r in reports) / 60:.0f} min above {MIN_SPEED:.0f} m/s, {sum(r.objects for r in reports)} standing objects in the path, " +
        f"{sum(r.stopped for r in reports)} stopped behind. The prototype: {len(slow)} slowdowns, {len(slow) - len(sure)} false alarms" +
        (f", {sum(s[2] for s in sure) / len(sure):.2f} s earlier on average when right" if sure else ""))
  return 0


if __name__ == "__main__":
  sys.exit(main())
