#!/usr/bin/env python3
"""What the short logs alone tell of a drive (WhiskersPilot).

  python openpilot/tools/whiskers/audit/short.py 0000001a

Away from home only these and the small video arrive, the full ones hours later. They have the car 10 times a second, the radar 4 times, the plan and the
driving model twice, and the sign camera once. That is enough to say who drove, what the driver took over for, how hard it braked, what the screen said,
and whether what the sign camera stopped for was real, with a look at the small video at those seconds. The full review still has to follow.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

MPH = 2.23694
KINDS = ("carState", "selfdriveState", "radarState", "drivingModelData", "narrowRoadEncodeIdx", "whiskersRoadSigns", "whiskersSpeedPlan",
         "errorLogMessage")
CAR = ("t", "v", "a", "engaged", "gas", "brake", "steer", "ahead", "their_v")
FAST = 55 / MPH
HARD = -2.0          # m/s^2
EARLY = (-0.5, 3.0)  # m/s^2 of braking with more than so many seconds to the car ahead: what a driver calls holding back
SLOW_MODEL = 42.0    # ms, of 50
NO_VIDEO = 3.0       # s without a picture recorded
OFTEN = 30           # times the same error: that is worth a line


def at(t: float) -> str:
  return f"{int(t // 60)}:{t % 60:04.1f}"


def who_and_what(line: str) -> str:
  """Which program said it, and its first words: numbers and names of files come later in the line"""
  try:
    entry = json.loads(line)
    words = entry.get("msg", "")
    words = str(words.get("event", words)) if isinstance(words, dict) else str(words)
    return f"{entry.get('ctx', {}).get('daemon') or entry.get('filename', '?')}: {words[:60]}"
  except (ValueError, AttributeError):
    return line[:60]


def gather(paths: list[str]) -> dict:
  from openpilot.tools.whiskers.audit import logs

  car, alerts, places, model, lost, slowed = [], [], {}, [], [], {}
  dark, errors = [], {}  # (from, to) without video; an error: [first, last, how often]
  recorded = now = None
  engaged = looking = False
  ahead, said, picture, v = (np.nan, np.nan), "", None, 0.0
  for path in paths:
    folder = os.path.basename(os.path.dirname(path))
    minute, began = int(folder.rsplit("--", 1)[-1]), None
    for t, m in logs.only(path, KINDS):
      began = began or t
      now, what = minute * 60 + (t - began) * 1e-9, m.which()
      if recorded is None:
        recorded = now
      if what == "carState":
        c = m.carState
        v = c.vEgo
        car.append((now, v, c.aEgo, engaged, c.gasPressed, c.brakePressed, c.steeringPressed, *ahead))
      elif what == "selfdriveState":
        engaged, text = m.selfdriveState.enabled, " / ".join(x for x in (m.selfdriveState.alertText1, m.selfdriveState.alertText2) if x)
        if text and text != said:
          alerts.append((now, text))
        said = text
      elif what == "radarState":
        ahead = (m.radarState.leadOne.dRel, m.radarState.leadOne.vLead) if m.radarState.leadOne.present else (np.nan, np.nan)
      elif what == "drivingModelData":
        model.append((now, m.drivingModelData.modelExecutionTime * 1e3, m.drivingModelData.frameDropPerc, looking and v > 2.0))
      elif what == "narrowRoadEncodeIdx":
        if picture is not None and m.narrowRoadEncodeIdx.frameId > picture + 1:
          lost.append((now, m.narrowRoadEncodeIdx.frameId - picture - 1))
        picture = m.narrowRoadEncodeIdx.frameId
        if now - recorded > NO_VIDEO:
          dark.append((recorded, now))
        recorded = now
      elif what == "errorLogMessage":
        known = errors.setdefault(who_and_what(m.errorLogMessage), [now, now, 0])
        known[1], known[2] = now, known[2] + 1
      elif what == "whiskersRoadSigns":
        looking = m.valid and m.whiskersRoadSigns.looking
        for s in m.whiskersRoadSigns.stops:
          if str(s.action) == "stop" and s.camera:
            places.setdefault((s.id, str(s.kind)), []).append((now, s.distance, s.side, s.onMap))
      else:
        reason = str(m.whiskersSpeedPlan.slowedBy)
        if engaged and reason != "nothing":
          slowed.setdefault(reason, []).append(now)
  if recorded is not None and now - recorded > NO_VIDEO:
    dark.append((recorded, now))
  return {"car": np.array(car, float).reshape(-1, len(CAR)), "alerts": alerts, "places": places, "model": np.array(model, float).reshape(-1, 4),
          "lost": lost, "dark": dark, "errors": errors, "slowed": slowed}


def spells(t: np.ndarray, mask: np.ndarray, least: float) -> list[tuple[int, int]]:
  """(first, last) of each time that the mask holds for so many seconds"""
  edges = np.flatnonzero(np.diff(np.concatenate(([False], mask, [False])).astype(int)))
  return [(i, j - 1) for i, j in zip(edges[::2], edges[1::2], strict=True) if t[j - 1] - t[i] >= least]


def story(d: dict) -> list[str]:
  c = dict(zip(CAR, d["car"].T, strict=True))
  t, v, on = c["t"], c["v"], c["engaged"] > 0
  if len(t) < 20:
    return ["too short to say anything"]
  dt = np.clip(np.diff(t, append=t[-1]), 0.0, 0.3)
  a = np.convolve(c["a"], np.ones(5) / 5, "same")
  gap = c["ahead"] / np.maximum(v, 1.0)
  miles, minutes = (lambda k: float((v * dt)[k].sum()) / 1609.344), (lambda k: float(dt[k].sum()) / 60)
  if v.max() < 1.0:
    return [f"{minutes(v >= -1):.0f} min, parked all the time"]
  out = [f"{minutes(v > 0.5):.0f} min of driving, {miles(v > 0):.1f} miles, {miles(on):.1f} of them engaged. " +
         f"Above 55 mph {minutes(v > FAST):.1f} min, {minutes((v > FAST) & on):.1f} engaged"]
  ends = [k for k in np.flatnonzero(on[:-1] & ~on[1:]) if v[k] > 0.5]
  out.append("ended while driving: " + (", ".join(f"{at(t[k])} at {v[k] * MPH:.0f} mph{' (brake)' if c['brake'][max(k - 5, 0):k + 8].any() else ''}"
                                                  for k in ends) or "never"))
  gas = [k + 1 for k in np.flatnonzero((c["gas"][1:] > 0) & (c["gas"][:-1] == 0) & on[1:])]
  out.append(f"gas while engaged: {sum(v[k] < 1.0 for k in gas)} times to start, {sum(v[k] >= 1.0 for k in gas)} while driving: " +
             ", ".join(f"{at(t[k])} at {v[k] * MPH:.0f} mph" for k in gas if v[k] >= 1.0))
  hard = [i + int(np.argmin(a[i:j + 1])) for i, j in spells(t, on & (a < HARD), 0.0)]
  out.append(f"braked harder than {-HARD:.0f} m/s^2 by itself: " + (", ".join(f"{at(t[k])} {a[k]:.1f} at {v[k] * MPH:.0f} mph" for k in hard) or "never"))
  early = spells(t, on & (v > 5.0) & (a < EARLY[0]) & (np.nan_to_num(gap) > EARLY[1]), 1.5)
  out.append(f"braked with more than {EARLY[1]:.0f} s to the car ahead: " + (", ".join(
    f"{at(t[i])} for {t[j] - t[i]:.0f} s, {v[i] * MPH:.0f} to {v[j] * MPH:.0f} mph, {np.nanmin(gap[i:j + 1]):.1f} s or more" for i, j in early) or "never"))
  for (_, kind), seen in d["places"].items():
    first, near = seen[0], min(seen, key=lambda s: abs(s[1]))
    k = (t > near[0] - 5) & (t < near[0] + 8)
    out.append(f"sign camera: {kind} at {at(near[0])}, wanted to stop from {first[1]:.0f} m on, {near[2]:.1f} m to the right, " +
               f"{'on the map' if any(s[3] for s in seen) else 'NOT ON THE MAP'}, the car went down to {v[k].min() * MPH if k.any() else 0:.0f} mph, " +
               f"{'engaged' if on[k].mean() > 0.5 else 'driven by hand'}. Look at the small video")
  out += [f"slowed by {reason}: {len(times)} times, first {at(times[0])}" for reason, times in d["slowed"].items()]
  if len(m := d["model"]):
    for name, k in (("with the sign camera, moving", m[:, 3] > 0), ("otherwise", m[:, 3] == 0)):
      if k.sum() > 20:
        slow = 100 * (m[k, 1] > SLOW_MODEL).mean()
        out.append(f"driving model {name}: {np.median(m[k, 1]):.1f} ms, at most {m[k, 1].max():.1f}, over {SLOW_MODEL:.0f}: {slow:.1f}%")
    jumps = [k + 1 for k in np.flatnonzero(np.diff(m[:, 2]) > 0.2)]
    out.append("driving model lost pictures at: " + (", ".join(at(m[k, 0]) for k in jumps) or "never"))
  # 44 minutes were without video, and this said that no picture was lost: none came, so none was missing
  out += [f"NO VIDEO from {at(first)} to {at(last)}, {(last - first) / 60:.1f} min" for first, last in d["dark"]]
  out += [f"{often} times from {at(first)} to {at(last)}: \"{what}\"" for what, (first, last, often) in d["errors"].items() if often >= OFTEN]
  out.append("video lost pictures at: " + (", ".join(f"{at(s)} ({n})" for s, n in d["lost"]) or "never"))
  return out + [f"{at(s)} \"{text}\"" for s, text in d["alerts"]]


def main() -> int:
  from openpilot.tools.whiskers.audit import review

  if len(sys.argv) != 2:
    print(__doc__)
    return 2
  found = {name: paths for name, paths in review.short_logs().items() if name.startswith(sys.argv[1])}
  for name, paths in found.items():
    print(name, *("  " + line for line in story(gather(paths))), sep="\n")
  return 0 if found else 1


if __name__ == "__main__":
  sys.exit(main())
