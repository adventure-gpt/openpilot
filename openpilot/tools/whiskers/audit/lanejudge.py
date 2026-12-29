#!/usr/bin/env python3
"""lanejudge.py RUN.npz...: how close to the lines a virtual car came in loopall.py's or lane_replay.py's closed loop, by the audit's own rules.

Measured against the lines that the real car's camera saw, moved by where the virtual car is: not against what the virtual car's model believes."""

import json
import sys

import numpy as np

from measure import DT, HALF, MPH, runs


# lane_replay.py names its columns in the code, not in the file
REPLAY = ("f v y psi model add asked rec L R pl pr rL rR rpl rpr hands kap seg i signal").split()


def one(rows, cols, drive, show, who):
  c = {n: rows[:, k].astype(float) for k, n in enumerate(cols)}
  c["y"] = c["y"] if who != "recorded" else np.zeros(len(rows))
  hands = (c["hands"] > 0) & (c["signal"] == 0 if "signal" in c else True)
  # the first second and a half after the driver let go belongs to the driver
  since = np.zeros(len(hands))
  for i in range(1, len(hands)):
    since[i] = since[i - 1] + DT if hands[i] else 0
  st = (since > 1.5) & (c["v"] > 5)
  out = {"minutes": st.sum() * DT / 60}
  for name, gap, sure in (("yellow", -c["rL"] - HALF + c["y"], c["rpl"] > 0.6), ("white", c["rR"] - HALF - c["y"], c["rpr"] > 0.6)):
    m = st & sure
    R = [r for r in runs(m & (gap < 0), 20) if (r[1] - r[0]) * DT >= 0.2]
    H = [r for r in runs(m & (gap < 0.3), 20) if (r[1] - r[0]) * DT > 2]
    out[name] = {
      "over": (m & (gap < 0)).sum() * DT,
      "n": len(R),
      "sure": m.sum() * DT,
      "close": len(H),
      "gaps": gap[m],
      "worst": float(gap[m].min()) if m.any() else np.nan,
    }
    if show:
      for a, b in R:
        q = a + int(np.argmin(gap[a:b]))
        print(
          f"      {who}: over {name} {drive} {int(c['seg'][q])}:{c['i'][q] * DT:04.1f} for "
          + f"{(b - a) * DT:.1f} s by {-gap[q] * 100:.0f} cm at {c['v'][q] * MPH:.0f} mph, bend {c['kap'][q] * 1000:+.1f}/km"
        )
  both = st & (c["rpl"] > 0.6) & (c["rpr"] > 0.6)
  out["mid"] = ((-c["rL"] - c["rR"]) / 2 + c["y"])[both]
  asked = np.convolve(c["asked"] if who != "recorded" else c["rec"], np.ones(5) / 5, "same") * c["v"] ** 2
  jerk = np.abs(np.gradient(asked, DT))
  ok = np.convolve(~hands, np.ones(41), "same") < 0.5
  out["jerk"] = jerk[st & ok]
  out["add"] = np.abs(c["add"][st])
  return out


def main():
  show = "--events" in sys.argv
  arms = {}
  for path in [a for a in sys.argv[1:] if not a.startswith("--")]:
    try:
      z = np.load(path, allow_pickle=True)
      rows, cols = z["rows"], list(z["cols"]) if "cols" in z.files else REPLAY
      assert rows.shape[2] == len(cols), rows.shape
      variants = json.loads(str(z["variants" if "variants" in z.files else "cars"]))
    except Exception as e:
      print("skipped", path, repr(e)[:80])
      continue
    drive = str(z["route" if "route" in z.files else "drive"])[:8]
    for k in range(-1, len(variants)):
      if k > 5:
        break
      who = "recorded" if k < 0 else json.dumps(variants[k])[:110]
      arms.setdefault(who, []).append(one(rows[max(k, 0)], cols, drive, show and k < 2, who if k < 1 else "guard"))
  for who, parts in arms.items():
    line = f"{who}\n   {sum(p['minutes'] for p in parts):.1f} min hands off |"
    for side in ("yellow", "white"):
      over, sure = sum(p[side]["over"] for p in parts), sum(p[side]["sure"] for p in parts)
      gaps = np.concatenate([p[side]["gaps"] for p in parts])
      line += (
        f" {side}: over {over:.1f} s = {over / sure * 100:.2f}% in {sum(p[side]['n'] for p in parts)}, "
        + f"worst {np.nanmin([p[side]['worst'] for p in parts]) * 100:+.0f} cm, p1 {np.percentile(gaps, 1) * 100:+.0f} cm, "
        + f"<30 cm for >2 s {sum(p[side]['close'] for p in parts)} times |"
      )
    mid, jerk, add = (np.concatenate([p[k] for p in parts]) for k in ("mid", "jerk", "add"))
    print(
      line
      + f" off the middle median {np.median(mid) * 100:+.0f}, |p95| {np.percentile(np.abs(mid), 95) * 100:.0f} cm | "
      + f"sideways jerk p99 {np.percentile(jerk, 99):.2f} | guard adds >0.05 {np.mean(add > 0.05) * 100:.0f}% of the time"
    )


if __name__ == "__main__":
  main()
