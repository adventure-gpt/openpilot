#!/usr/bin/env python3
"""Is the Sonata's own emergency braking (AEB) on in a recorded drive, and is anything in its way?

  python openpilot/tools/whiskers/aeb_check.py <route or log files>

It reads the car's messages in WhiskersPilot's logs. "On" means the radar says so and nothing on the bus contradicts it. Only an
event in which the car really brakes shows that the brakes obey; those are listed. See docs/whiskerspilot/AEB.md.
"""
import argparse
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

from opendbc.car.hyundai.values import HyundaiFlags, HyundaiSafetyFlags
from openpilot.tools.lib.logreader import LogReader
from openpilot.whiskers.factory_aeb import CAMERA, CAR, FCA11, FCA12, SCC12, SENT, TCS13, value

INTERCEPTOR = 0x2AB
RADAR_POINTS, RADAR_BUS = 0x500, 1  # the first of the 32 objects that some radars report
RADAR_LINK = 0x5ED  # on the same wires, 20 times a second. In public logs it is there exactly on the Sonatas whose radar doesn't report objects
SOURCE = {CAR: "the car", CAMERA: "the camera side", SENT: "WhiskersPilot"}
STATUS = {0: "nothing", 1: "off", 2: "on", 3: "3"}
ACC_ENABLE = {0: "ready", 1: "temporary fault", 2: "permanent fault", 3: "permanent fault, no communication"}


@dataclass
class Report:
  path: str
  car: str = "unknown"
  radar_fw: str = "not in the log"
  openpilot_speed: bool | None = None
  wiring: str = ""
  seconds: float = 0.0
  frames: Counter = field(default_factory=Counter)                                   # (address, bus)
  values: dict[str, Counter] = field(default_factory=lambda: defaultdict(Counter))   # signal: how often each value
  events: list[tuple[float, str]] = field(default_factory=list)
  faults: set[str] = field(default_factory=set)
  garbled: int = 0
  points: int = 0  # radar messages with objects
  link: int = 0    # and messages from a radar that reports none

  def verdict(self) -> str:
    from_radar = self.frames[FCA11, CAR] + self.frames[FCA11, CAMERA]
    if not from_radar:
      if self.frames[FCA11, SENT]:
        return "OFF: WhiskersPilot turned the radar off and tells the car so. This is normal with WhiskersPilot's gas and brake on the usual wiring."
      return "UNKNOWN: no FCA11 message in this log"
    problems = []
    if self.frames[FCA11, SENT]:
      problems.append("WhiskersPilot sends FCA11 too, against the radar's")
    if self.values["FCA_Status"].most_common(1)[0][0] != 2:
      problems.append("the radar doesn't say it is on. Is it switched on in the car's settings?")
    if any(self.values["FCA_Failinfo"][v] for v in range(1, 8)):
      problems.append("the radar reports a fault")
    if from_radar < 0.95 * 50 * self.seconds:
      problems.append(f"the radar's FCA11 comes {from_radar / max(self.seconds, 1):.0f} times a second instead of 50")
    if self.frames[SCC12, SENT] and self.frames[SCC12, CAR] > 25:
      problems.append("the radar's cruise messages reach the car while WhiskersPilot sends its own")
    if any(self.values["ACCEnable"][v] for v in (1, 2, 3)):
      problems.append("the brake controller reports a cruise fault")
    return "PROBLEM: " + "; ".join(problems) if problems else "ON, as far as the messages show"


def check(path: str) -> Report:
  r, t0, last_warning, fca11, now = Report(path), None, None, bytes(8), 0.0
  for m in LogReader(path, sort_by_time=True):
    which = m.which()
    if which == "carParams":
      CP = m.carParams
      r.car, r.openpilot_speed = CP.carFingerprint, CP.openpilotLongitudinalControl
      r.radar_fw = ", ".join(sorted({repr(bytes(fw.fwVersion))[2:-1] for fw in CP.carFw if fw.ecu == "fwdRadar"})) or r.radar_fw
      if CP.brand == "hyundai" and CP.safetyConfigs:
        param = CP.safetyConfigs[-1].safetyParam
        r.wiring = "camera side of the harness" if CP.flags & HyundaiFlags.CAMERA_SCC else \
                   "behind a gateway" if param & HyundaiSafetyFlags.RADAR_INTERCEPTOR else "as built"
    elif which == "pandaStates":
      r.faults |= {str(f) for s in m.pandaStates for f in s.faults}
    elif which == "can":
      now = m.logMonoTime * 1e-9
      t0 = now if t0 is None else t0
      for c in m.can:
        r.points += c.address == RADAR_POINTS and c.src == RADAR_BUS
        r.link += c.address == RADAR_LINK and c.src == RADAR_BUS
        if c.address not in (FCA11, FCA12, SCC12, TCS13, INTERCEPTOR) or c.src not in (CAR, CAMERA, SENT):
          continue
        if c.src == CAMERA and (c.address, CAR) in r.frames:
          continue  # the same message, on the other side of the harness
        dat = bytes(c.dat)
        r.frames[c.address, c.src] += 1
        if c.src == SENT:
          continue
        for addr, names in ((FCA11, ("FCA_Status", "FCA_DrvSetStatus", "FCA_Failinfo")), (FCA12, ("FCA_USM", "FCA_DrvSetState")),
                            (TCS13, ("ACCEnable", "AEB_EQUIP"))):
          if c.address == addr:
            for name in names:
              r.values[name][value(addr, name, dat)] += 1
        if c.address == FCA11:
          fca11 = dat
          braking = value(FCA11, "FCA_CmdAct", dat) or value(FCA11, "CF_VSM_DecCmdAct", dat)
          warning = "BRAKES" if braking else "warns" if value(FCA11, "CF_VSM_Warn", dat) else None
          if warning is not None and warning != last_warning:
            r.events.append((now - t0, warning))
          last_warning = warning
        elif c.address == INTERCEPTOR and any(dat[:1] + dat[7:]) and not (value(FCA11, "FCA_CmdAct", fca11) or value(FCA11, "CF_VSM_Warn", fca11)):
          r.garbled += 1
  r.seconds = now - t0 if t0 is not None else 0.0
  return r


def text(r: Report) -> str:
  def seen(name: str, names: dict[int, str] | None = None) -> str:
    return ", ".join(f"{(names or {}).get(v, v)}{'' if len(r.values[name]) == 1 else f' {n / sum(r.values[name].values()):.0%}'}"
                     for v, n in r.values[name].most_common()) or "not seen"
  points = f"yes, {r.points / max(r.seconds, 1):.0f} times a second" if r.points else "no, that setting is off in the radar" if r.link else "no"
  lines = [r.path, f"  AEB {r.verdict()}",
           f"  car {r.car}, radar {r.radar_fw}" + (f", radar wired {r.wiring}" if r.wiring else ""),
           f"  radar reports objects: {points}",
           f"  gas and brake by {'WhiskersPilot' if r.openpilot_speed else 'the car or the driver'}, {r.seconds:.0f} s",
           f"  FCA11: status {seen('FCA_Status', STATUS)}, driver's setting {seen('FCA_DrvSetStatus')}, fault {seen('FCA_Failinfo')}",
           f"  FCA12: setting {seen('FCA_USM')}, state {seen('FCA_DrvSetState')}",
           f"  TCS13: cruise {seen('ACCEnable', ACC_ENABLE)}, AEB equipped {seen('AEB_EQUIP')}",
           "  messages: " + ", ".join(f"{hex(a)} from {SOURCE[b]} {n}" for (a, b), n in sorted(r.frames.items()))]
  if r.garbled:
    lines.append(f"  {r.garbled} interceptor messages claim an emergency the radar didn't report. Nothing here acts on them")
  if r.faults:
    lines.append(f"  panda faults: {', '.join(sorted(r.faults))}")
  return "\n".join(lines + [f"  {t:7.1f} s: the car {what}" for t, what in r.events])


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("logs", nargs="+")
  p.add_argument("--jobs", type=int, default=4)
  args = p.parse_args()
  with ProcessPoolExecutor(args.jobs) as pool:
    for report in pool.map(check, args.logs):
      print(text(report), flush=True)
  return 0


if __name__ == "__main__":
  sys.exit(main())
