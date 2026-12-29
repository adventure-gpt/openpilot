#!/usr/bin/env python3
"""What the approach rule (openpilot/whiskers/approach.py) would have asked for on a recorded drive, next to what the car and the driver did.

  python openpilot/tools/whiskers/approach_check.py <the drive's rlog files>
  python openpilot/tools/whiskers/approach_check.py /data/media/0/realdata/00000007--*/rlog.zst      # on the 3X, parked
  python openpilot/tools/whiskers/approach_check.py --speed <...>     # with Keep Up Speed too

It gives the recorded messages to the real planner twice, without the rule and with it, both with the drive's own settings otherwise. Then it lists:

- each time the rule brakes, or brakes harder than the plan, and what the car did after it. "Nothing came of it" is a false alarm to look at.
- each time the car came to a stop with nobody ahead that the rule didn't take for a stop. Often the driver braked before it was sure; then it says how far
  that was from the line. Where it saw nothing at all until then, it would have been late, or gone through.

Without the rule the plan has to be the recorded one, or something else differs from the version that drove: the share of equal frames says so.
The recorded car doesn't obey. So this shows when the rule starts and how hard it begins, not how a stop ends. Nothing here is evidence of a drive with it.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import groupby, pairwise
from typing import Any

import numpy as np

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.tools.whiskers.drive_files import SEGMENT
from openpilot.whiskers import approach, features
from openpilot.whiskers.features import FEATURES

MPH = 0.44704
SERVICES = ('carControl', 'carState', 'controlsState', 'radarState', 'modelV2', 'selfdriveState', 'vehicleParameters', *approach.SERVICES)
SLOWER = 0.1        # m/s^2 less than the plan is a moment to list
APART = 2.0         # s between two moments
AFTER = 6.0         # s to see what came of it
SLOWED = 0.85       # share of the speed: slower than that, or...
CORNERED = 1.8      # m/s^2 sideways, and there was a reason
STOOD = 1.0         # m/s, a stop, rolled or not...
MOVED = 8.0         # m/s ...if the car was this fast in the 15 s before


class Recording:
  """What a SubMaster is for the planner, out of a recording"""

  def __init__(self):
    self.data: dict[str, Any] = {s: getattr(messaging.new_message(s), s) for s in SERVICES}
    self.alive, self.valid, self.updated = (dict.fromkeys(SERVICES, False) for _ in range(3))
    self.logMonoTime = dict.fromkeys(SERVICES, 0)

  def __getitem__(self, service: str) -> Any:
    return self.data[service]

  def all_checks(self, *_) -> bool:
    return True

  def update(self, messages: list) -> None:
    self.updated = dict.fromkeys(SERVICES, False)
    for m in messages:
      s = m.which()
      self.data[s], self.valid[s], self.logMonoTime[s] = getattr(m, s), m.valid, m.logMonoTime
      self.alive[s] = self.updated[s] = True


@dataclass
class Frame:
  t: float
  v: float
  engaged: bool
  gas: bool
  brake: bool
  lead: bool
  sideways: float
  without: float           # m/s^2, the plan without the rule
  asked: float             # and with it
  reason: str = "nothing"
  stopping: bool = False
  holding: bool = False
  recorded: float | None = None


@dataclass
class Moment:
  start: float
  v: float
  reasons: list[str]
  hardest: float
  without: float           # what the plan asked for at that point
  lowest: float            # m/s, the car's own, until AFTER
  sideways: float
  driver: bool             # braked

  @property
  def needless(self) -> bool:
    return self.lowest > SLOWED * self.v and self.sideways < CORNERED and "lead" not in self.reasons

  def __str__(self) -> str:
    came = f"the car slowed to {self.lowest / MPH:.0f} mph{', the driver braked' if self.driver else ''}, {self.sideways:.1f} m/s^2 sideways"
    return f"{self.start:7.1f} s, {self.v / MPH:3.0f} mph, {'+'.join(self.reasons):16s} up to {self.hardest:+.1f} m/s^2, the plan {self.without:+.1f}: " + \
           ("NOTHING CAME OF IT: " if self.needless else "") + came


def use_settings(entries: Iterable, speed: bool) -> None:
  """The drive's own switches, where it recorded them. The rule's are its defaults: the drive may be older than they are."""
  params = Params()
  ours = set(approach.Settings.PARAMS.values())
  recorded = {e.key: bytes(e.value) for e in entries}
  for feature in FEATURES:
    if feature.param in recorded and feature.param not in ours and isinstance(feature.default, bool):
      params.put_bool(feature.param, recorded[feature.param] == b"1", block=True)
  params.put_bool(approach.Settings.PARAMS["floor"], speed, block=True)


def planners(CP) -> tuple[LongitudinalPlanner, LongitudinalPlanner]:
  params, ours = Params(), list(approach.Settings.PARAMS.values())
  chosen = {param: features.on(params, param) for param in ours}
  for param in ours:
    params.put_bool(param, False, block=True)
  without = LongitudinalPlanner(CP)
  for param, on in chosen.items():
    params.put_bool(param, on, block=True)
  return without, LongitudinalPlanner(CP)


def replay(messages: Iterable, speed: bool = False) -> list[Frame]:
  """One frame for each one of the driving model's, from the drive's first carParams on"""
  sources = Recording(), Recording()
  both: tuple[LongitudinalPlanner, LongitudinalPlanner] | None = None
  frames: dict[int, Frame] = {}
  batch: list = []
  for m in messages:
    kind = m.which()
    if kind == "initData":
      use_settings(m.initData.params.entries, speed)
    elif kind == "carParams" and both is None:
      both = planners(m.carParams)
    elif kind == "longitudinalPlan" and (frame := frames.get(m.longitudinalPlan.modelMonoTime)):
      frame.recorded = m.longitudinalPlan.aTarget
    elif kind in SERVICES:
      batch.append(m)
      if kind != "modelV2":
        continue
      if both is not None:
        for source, planner in zip(sources, both, strict=True):
          source.update(batch)
          planner.update(source)
        CS, radar, state = (sources[0][s] for s in ("carState", "radarState", "controlsState"))
        rule = both[1].approach.rule
        frames[m.logMonoTime] = Frame(m.logMonoTime * 1e-9, CS.vEgo, str(state.longControlState) != "off", CS.gasPressed, CS.brakePressed,
                                      radar.leadOne.present, abs(state.curvature) * CS.vEgo ** 2, float(both[0].output_a_target),
                                      float(both[1].output_a_target))
        if rule is not None:
          frame = frames[m.logMonoTime]
          frame.reason, frame.stopping, frame.holding = rule.reason, rule.stop_at is not None, rule.holding
      batch = []
  return list(frames.values())


def moments(frames: list[Frame]) -> list[Moment]:
  times = [i for i, f in enumerate(frames) if f.engaged and f.reason != "nothing" and f.asked < f.without - SLOWER]
  out: list[Moment] = []
  while times:
    here = [times.pop(0)]
    while times and frames[times[0]].t - frames[here[-1]].t < APART:
      here.append(times.pop(0))
    first, end = frames[here[0]], frames[here[-1]].t + AFTER
    after = [f for f in frames[here[0]:] if f.t <= end]
    reasons = [reason for reason, _ in groupby(frames[i].reason for i in here)]
    out.append(Moment(first.t - frames[0].t, first.v, sorted(set(reasons), key=reasons.index), min(frames[i].asked for i in here), first.without,
                      min(f.v for f in after), max(f.sideways for f in after), any(f.brake for f in after)))
  return out


@dataclass
class Missed:
  """A stop with nobody ahead, engaged shortly before, that the rule had not taken for one"""
  start: float
  left: float              # m to the stop when WhiskersPilot last had the speed
  v: float                 # at that point
  slowing: str             # what the rule was slowing down for in the second before that, or nothing. A bend says nothing about a stop

  def __str__(self) -> str:
    where = f"{self.start:7.1f} s: "
    if self.left < 1.0:
      return where + "A STOP IT DIDN'T SEE, all the way to it"
    if self.slowing:
      return where + f"the driver took over {self.left:.0f} m before a stop, at {self.v / MPH:.0f} mph. " + \
                     f"It was slowing down ({self.slowing}), not yet for a stop"
    return where + f"A STOP IT DIDN'T SEE until the driver took over {self.left:.0f} m before it, at {self.v / MPH:.0f} mph"


def missed_stops(frames: list[Frame]) -> list[Missed]:
  out, slow = [], False
  before = round(15.0 / DT_MDL)
  for i, f in enumerate(frames):
    was, slow = slow, f.v < STOOD if not slow else f.v < 2 * STOOD
    if was or not slow:
      continue
    past = frames[max(i - before, 0):i + 1]
    if max(p.v for p in past) > MOVED and any(p.engaged for p in past) and not any(p.lead or p.stopping or p.holding for p in past):
      last = max(k for k, p in enumerate(past) if p.engaged)
      reasons = [p.reason for p in past[max(last - round(1.0 / DT_MDL), 0):last + 1] if p.reason not in ("nothing", "curve")]
      out.append(Missed(f.t - frames[0].t, sum(p.v for p in past[last + 1:]) * DT_MDL, past[last].v, reasons[-1] if reasons else ""))
  return out


def report(name: str, frames: list[Frame]) -> list[str]:
  compared = [f for f in frames if f.recorded is not None and f.engaged]
  if not compared:
    return [f"{name}: nothing to compare. It takes full logs (rlog) of a drive with WhiskersPilot's own gas and brake"]
  same = np.mean([abs(f.without - (f.recorded or 0.0)) < 0.02 for f in compared])
  found, missed = moments(frames), missed_stops(frames)
  lines = [f"{name}: {len(frames) * DT_MDL / 60:.0f} min, {sum(f.engaged for f in frames) * DT_MDL / 60:.0f} engaged. Without the rule the plan is the " +
           f"recorded one in {same:.1%} of the frames"]
  lines += [f"  {m}" for m in found]
  lines += [f"  {m}" for m in missed]
  held = sum(b.holding and not a.holding for a, b in pairwise(frames))
  return [*lines, f"  {len(found)} times slower, {sum(m.needless for m in found)} of them for nothing; {held} stops held for the gas; " +
                  f"{sum(m.left < 1.0 or not m.slowing for m in missed)} stops not seen"]


def drives(paths: list[str]) -> dict[str, list[str]]:
  """The files of each drive, its minutes in order"""
  out: dict[str, list[tuple[int, str]]] = {}
  for path in paths:
    found = SEGMENT.search(re.sub(r"[\\/]", "/", path))
    name, minute = (found[1], int(found[2])) if found else (path, 0)
    out.setdefault(name, []).append((minute, path))
  return {name: [path for _, path in sorted(files)] for name, files in out.items()}


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("logs", nargs="+", help="rlog files, of one drive or several")
  p.add_argument("--speed", action="store_true", help="with Keep Up Speed on")
  args = p.parse_args()
  from openpilot.tools.lib.logreader import LogReader
  for name, files in drives(args.logs).items():
    with OpenpilotPrefix():
      frames = replay((m for path in files for m in LogReader(path, sort_by_time=True)), args.speed)
    print(*report(name, frames), sep="\n", flush=True)
  return 0


if __name__ == "__main__":
  sys.exit(main())
