"""TEMPORARY, removed after one CI run: the numbers for the guides."""
import dataclasses
import json
import time
import unittest
import urllib.parse
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from types import SimpleNamespace

import numpy as np

from opendbc.car.can_definitions import CanData
from opendbc.car.car_helpers import interfaces
from opendbc.car.hyundai.values import CAR
from openpilot.common.realtime import DT_MDL
from openpilot.tools.lib.logreader import LogReader
from openpilot.tools.whiskers.lead_scenarios import CARD_KPH, CARD_SURE, TYPICAL, card_scenario, simulate, sonata, ncap_points, MPH
from openpilot.whiskers import early_slowdown as es

HF = "https://huggingface.co/datasets/commaai/commaCarSegments/resolve/main"


def card(job):
  kph, sure, strong, ramp, early = job
  r = simulate(card_scenario(kph, sure), sonata(strong), points=True, camera=dataclasses.replace(TYPICAL, ramp=ramp),
               early=es.EarlySlowdownSource(sonata(), DT_MDL) if early else None)
  return job, r.impact_mph


def segment(path):
  try:
    CI = interfaces[CAR.HYUNDAI_SONATA]
    CP = CI.get_params(CAR.HYUNDAI_SONATA, {i: ({0x500: 8} if i == 1 else {}) for i in range(8)}, [], alpha_long=True, is_release=False, docs=False)
    RI = CI.RadarInterface(CP)
    v, yaw, frames = 0.0, 0.0, []
    for m in LogReader(f"{HF}/segments/{urllib.parse.quote(path)}/rlog.zst", sort_by_time=True):
      if m.which() != "can":
        continue
      for c in m.can:
        if c.src == 0 and c.address == 0x386:
          raw = int.from_bytes(bytes(c.dat), "little")
          v = sum((raw >> s) & 0x3FFF for s in (0, 16, 32, 48)) / 4 * 0.03125 / 3.6
        elif c.src == 0 and c.address == 0x220:
          yaw = np.radians(((int.from_bytes(bytes(c.dat), "little") >> 40) & 0x1FFF) * 0.01 - 40.95)
      rd = RI.update([(m.logMonoTime, [CanData(c.address, bytes(c.dat), c.src) for c in m.can])])
      if rd is not None and len(rd.points):
        frames.append((m.logMonoTime * 1e-9, v, yaw, [(p.trackId, p.dRel, p.yRel, p.vRel) for p in rd.points]))
    return frames
  except Exception as e:
    print(f"{type(e).__name__}: {e}")
    return None


def replay(frames, cooldown):
  """Worst case: the camera hints (40%) at every standing object in the path and takes it for standing still"""
  es.COOLDOWN = cooldown
  logic = es.EarlySlowdown(DT_MDL)
  events, objects, above, last_t, active = [], {}, 0.0, None, None
  for t, v, yaw, points in frames:
    dt = DT_MDL if last_t is None else t - last_t
    last_t = t
    if dt > 0.5:
      logic.pause()
    kappa = yaw / max(v, 3.0)
    xs = np.arange(0.0, 200.0, 5.0)
    path = SimpleNamespace(x=xs.tolist(), y=(-kappa * xs ** 2 / 2).tolist())
    tracks = [es.Track(i, d, y, rel + v) for i, d, y, rel in points]
    standing = [p for p in tracks if abs(p.vLead) < es.STANDING and abs(p.yRel - kappa * (p.dRel + 1.52) ** 2 / 2) < es.HALF_WIDTH]
    near = min(standing, key=lambda p: p.dRel, default=None)
    lead = SimpleNamespace(prob=0.4 if near else 0.0, x=[near.dRel + 1.52 if near else 0.0], v=[0.0])
    out = logic.update(v, tracks, SimpleNamespace(leadsV3=[lead], position=path))
    if v > es.MIN_SPEED:
      above += DT_MDL
      for i, stood in logic.standing.items():
        if stood >= es.TRACKED:
          objects.setdefault(i, False)
    elif v < 0.3:
      for p in tracks:
        if p.identifier in objects and p.dRel < 30.0:
          objects[p.identifier] = True
    if out is not None and logic.track is not None:
      if active != logic.track:
        events.append({"track": logic.track, "t": t, "lost": 0.0})
        active = logic.track
      events[-1]["lost"] -= out * DT_MDL
    else:
      active = None
  for e in events:
    e["stopped"] = objects.get(e["track"], False) or any(v < 0.3 and e["t"] < t < e["t"] + 20 for t, v, *_ in frames)
    e["braked"] = min((v for t, v, *_ in frames if e["t"] < t < e["t"] + 8), default=99) < frames[0][1] * 0 + next(v for t, v, *_ in frames if t >= e["t"]) - 5
  return above, len(objects), sum(objects.values()), events


class TestNumbers(unittest.TestCase):
  def test_scorecard(self):
    jobs = [(k, s, strong, ramp, early) for k in CARD_KPH for s in CARD_SURE for strong in (False, True) for ramp in (0.0, 1.0, 2.0, 3.5)
            for early in (False, True)]
    with ProcessPoolExecutor() as pool:
      out = dict(pool.map(card, jobs))
    for ramp in (0.0, 1.0, 2.0, 3.5):
      for strong in (False, True):
        row = []
        for early in (False, True):
          r = [(k, out[(k, s, strong, ramp, early)]) for k in CARD_KPH for s in CARD_SURE]
          row.append(f"hits {sum(i > 0 for _, i in r)}, mean {np.mean([i for _, i in r]):.1f} mph, ncap {np.mean([ncap_points(k, i) for k, i in r]):.0%}")
        worse = sum(out[(k, s, strong, ramp, True)] > out[(k, s, strong, ramp, False)] + 0.15 for k in CARD_KPH for s in CARD_SURE)
        print(f"CARD ramp {ramp} {'stronger' if strong else 'usual'}: off [{row[0]}] on [{row[1]}] worse in {worse}", flush=True)

  def test_false_slowdowns(self):
    database = json.loads(urllib.request.urlopen(f"{HF}/database.json", timeout=60).read())
    paths = sorted("/".join(p.replace("|", "/").split("/")[:3]) for p in database["HYUNDAI_SONATA"])
    start = time.monotonic()
    totals = {c: [0.0, 0, 0, []] for c in (20.0, 0.0)}
    read = with_points = 0
    with ProcessPoolExecutor(6) as pool:
      for i in range(4):  # every fourth segment, then the next quarter, while there is time
        if time.monotonic() - start > 420:
          break
        for frames in pool.map(segment, paths[i::4]):
          if frames is None:
            continue
          read += 1
          if not frames:
            continue
          with_points += 1
          for c, tot in totals.items():
            above, objects, stopped, events = replay(frames, c)
            tot[0] += above
            tot[1] += objects
            tot[2] += stopped
            tot[3] += events
        print(f"FALSE after quarter {i + 1}: read {read}, with points {with_points}", flush=True)
        for c, (above, objects, stopped, events) in totals.items():
          hours = above / 3600
          drove = [e for e in events if not e["stopped"] and not e["braked"]]
          print(f"FALSE cooldown {c:.0f}: {hours:.2f} h above 8 m/s, {objects} standing objects ({stopped} stopped behind), {len(events)} slowdowns " +
                f"({len(events) / max(hours, 1e-9):.1f}/h), of which the car drove on without braking {len(drove)} ({len(drove) / max(hours, 1e-9):.1f}/h), " +
                f"mean speed lost {np.mean([e['lost'] for e in events]) if events else 0:.2f} m/s, most {max((e['lost'] for e in events), default=0):.2f}",
                flush=True)
    self.assertGreater(read, 0)
    self.assertLess(MPH, 1.0)


if __name__ == "__main__":
  unittest.main()
