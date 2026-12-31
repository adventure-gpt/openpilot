"""What each of WhiskersPilot's functions did in a drive, also when nothing was wrong: when, from what speed to what, how firmly, and whether the driver acted
against it. Every drive tries new ones, and one that never came up hasn't been tried."""

import numpy as np

from openpilot.tools.whiskers.audit.drive import MPH, clock, runs

NAMES = {
  "mapCurve": "a curve on the map",
  "earlySlowdown": "slowing down early",
  "unansweredStop": "Stop if Nobody Answers",
  "learnedCurve": "a learned curve",
  "learnedStop": "a learned stop",
  "seenStop": "a stop that the camera saw",
  "cameraSlowdown": "the camera's slowdown",
  "routeTurn": "a turn of the route",
  "tightBend": "a tight bend",
  "laneEnds": "Make Room Where Your Lane Ends",
  "mergeRoom": "Make Room for Cars from a Ramp",
}
AGAIN = 20  # rows, 1 s: a gap that short is still the same time
AFTER = 40  # rows that the driver's foot may come late and still be about this
CHANGED = 20.0  # s, a set speed that the driver changes within that wasn't the right one


def reason(d, i):
  """What held the car back in this row, in plain words, "" if nothing"""
  k, names = int(d.slowed[i]), d.info.get("slowed_names") or ["nothing", *NAMES]
  return "" if k == 0 else NAMES.get(names[k], names[k]) if k < len(names) else f"number {k}"


def foot(d, a, b):
  """What the driver did about it"""
  said = []
  for name, what in (("gas", "gas"), ("brake", "brake")):
    down = np.flatnonzero(d.on(name)[a : b + AFTER])
    if len(down):
      said.append(what if down[0] == 0 else f"{what} after {down[0] * 0.05:.0f} s")
  return ", ".join(said)


def slowed(d):
  """Each time that one of them decided the acceleration"""
  why = [(t, *text.split("|", 1)) for t, kind, text in d.notes if kind == "wish"]
  out = []
  for k in sorted(set(d.slowed.astype(int)) - {0}):
    for a, b in runs((d.slowed.astype(int) == k) & d.on("enabled"), 2, gap=AGAIN):
      names = d.info.get("slowed_names") or ["nothing", *NAMES]
      said = [w for t, name, w in why if k < len(names) and name == names[k] and d.T[a] - 1.5 <= t <= d.T[b - 1]]
      out.append(
        {
          "what": reason(d, a),
          "at": clock(d.T[a]),
          "t": float(d.T[a]),
          "s": (b - a) * 0.05,
          "from": d.v[a] * MPH,
          "to": d.v[a : b + 1].min() * MPH,
          "hardest": max(-d.smooth_a[a : b + 1].min(), 0.0),
          "driver": foot(d, a, b),
          "why": said[0] if said else "",
        }
      )
  return sorted(out, key=lambda r: r["t"])


def set_speeds(d):
  """Each time that the set speed changed by itself for a new limit, and what the driver made of it"""
  pressed = [t for t, kind, text in d.notes if kind == "button" and text.split(":")[0] in ("accelCruise", "decelCruise") and text.endswith(":1")]
  out = []
  for t, kind, text in d.notes:
    if kind != "limit":
      continue
    before, after = (float(x) / 1.609344 for x in text.split("|"))
    soon = next((p for p in pressed if t < p < t + CHANGED), None)
    later = d.c["set"][d.at((soon or t) + 3.0)] / 1.609344
    by_hand = f"{later:.0f} after {soon - t:.0f} s" if soon else ""
    out.append({"at": clock(t), "t": t, "from": before, "to": after, "mph": d.v[d.at(t)] * MPH, "driver": by_hand})
  return out


def said(d):
  """{(words, sound): [times]}, the most frequent first"""
  out = {}
  for t, kind, text in d.notes:
    if kind == "alert":
      parts = [p.strip() for p in text.split("|")]
      words = " ".join(p for p in parts[1:3] if p)
      if words:
        out.setdefault((words, parts[3] if len(parts) > 3 else ""), []).append(t)
  return dict(sorted(out.items(), key=lambda x: -len(x[1])))


def times(what):
  return f"{len(what)} time{'s' * (len(what) != 1)}"


def report(d):
  out = ["## What each function did", ""]
  slow, limits = slowed(d), set_speeds(d)
  for what in sorted({r["what"] for r in slow}):
    these = [r for r in slow if r["what"] == what]
    out += [f"**{what[0].upper()}{what[1:]}**: {times(these)}, the driver's foot in {sum(r['driver'] != '' for r in these)}", ""]
    for r in these:
      line = f"- {r['at']}: {r['from']:.0f} to {r['to']:.0f} mph in {r['s']:.0f} s, at most {r['hardest']:.1f} m/s²"
      out.append(line + (f"; **{r['driver']}**" if r["driver"] else "") + (f" ({r['why']})" if r["why"] else ""))
    out.append("")
  if limits:
    out += [f"**Set Speed Follows the Limit**: {times(limits)}, changed by hand soon after in {sum(r['driver'] != '' for r in limits)}", ""]
    for r in limits:
      out.append(f"- {r['at']}: {r['from']:.0f} to {r['to']:.0f} mph, at {r['mph']:.0f}" + (f"; **set to {r['driver']}**" if r["driver"] else ""))
    out.append("")
  never = [name for key, name in NAMES.items() if key != "unansweredStop" and name not in {r["what"] for r in slow}]
  never += [] if limits else ["Set Speed Follows the Limit"]
  out += ["Never came up: " + ", ".join(never) + ".", ""] if never else []
  if words := said(d):
    out += ["**What it said**", ""]
    for (text, sound), at in list(words.items())[:25]:
      out.append(f"- {times(at)}: {text}" + (f" ({sound})" if sound not in ("", "none") else "") + ", " + ", ".join(clock(t) for t in at[:5]))
    out.append("")
  return out
