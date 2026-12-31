#!/usr/bin/env python3
"""foot.py OUT RLOG...: what did the car do while the driver's foot was on the brake? The brake has the last word: the engine must not push against it, nobody
may tell the car that cruise goes on, and WhiskersPilot is off until it is switched on again.

Read from the car's own messages, not from our plan. On 0x3a (2026-12-31) the plan asked for nothing, and the throttle went to 100% under his brake three times:
WhiskersPilot had said "cruise on, the driver overrides" with 0 m/s2, and the brake computer tried to hold that against his foot. No review had looked."""

import os
import sys

import numpy as np

from openpilot.tools.whiskers.audit.logs import only

NAMES = "t brake torque throttle gas pressure mode steers v on button".split()
TCS13, SCC12, EMS12, ESP12, LKAS11 = 916, 1057, 809, 544, 832  # of the 2020 Sonata, hyundai_can.dbc
JUST_BEFORE = 1.0  # s: WhiskersPilot was on when he pressed, or had been until then
LATE = 0.3  # s after the press: before that the messages were on their way
PUSH = 10.0  # % torque that the brake computer asks of the engine for the cruise control. Without a fault it was 0 under every brake of 16 drives
AFTER = 5.0  # s after he let go, in which it must not come on by itself


def bits(data, at, count):
  return int.from_bytes(data, "little") >> at & ((1 << count) - 1)


def held(rows):
  """[(first, last)] for every press of the brake while WhiskersPilot was on, or until just before"""
  t, brake, on = rows[:, NAMES.index("t")], rows[:, NAMES.index("brake")] > 0.5, rows[:, NAMES.index("on")] > 0.5
  edges = np.flatnonzero(np.diff(np.concatenate(([0], brake.astype(int), [0]))))
  return [(a, b - 1) for a, b in zip(edges[::2], edges[1::2], strict=True) if on[np.searchsorted(t, t[a] - JUST_BEFORE) : a + 1].any()]


def one(path, dst):
  """One .npz per minute, 50 Hz, only around the presses: reading every message of the car takes seconds"""
  s, brief, start = dict.fromkeys(NAMES, 0.0) | {"button": -1e9}, [], None
  for at, m in only(path, ("carState", "selfdriveState")):
    if m.which() == "selfdriveState":
      s["on"] = m.selfdriveState.enabled
      continue
    start = at if start is None else start
    # the gas pedal from here, not from EMS12: that one moves with the throttle, whoever opens it
    s.update(t=(at - start) * 1e-9, brake=m.carState.brakePressed, v=m.carState.vEgo, gas=m.carState.gasPressed)
    if any(b.pressed for b in m.carState.buttonEvents):
      s["button"] = s["t"]
    brief.append([float(s[n]) for n in NAMES])
  brief = np.array(brief, np.float64).reshape(-1, len(NAMES))
  near = [(brief[a, 0] - 2.0, brief[b, 0] + AFTER + 1.0) for a, b in held(brief)] if len(brief) else []
  rows = []
  if near:
    known = {n: brief[:, NAMES.index(n)] for n in ("v", "on", "button", "gas")}
    for at, m in only(path, ("can", "sendcan")):
      t = (at - start) * 1e-9
      if not any(a <= t <= b for a, b in near):
        continue
      if m.which() == "sendcan":
        for c in m.sendcan:
          if c.address == SCC12:
            s["mode"] = bits(c.dat, 13, 2)
          elif c.address == LKAS11:
            s["steers"] = bits(c.dat, 27, 1)
        continue
      for c in m.can:
        if c.src != 0:
          continue
        if c.address == EMS12:
          s["throttle"] = max(c.dat[5] * 0.4694836 - 15.0234742, 0.0)
        elif c.address == ESP12:
          s["pressure"] = bits(c.dat, 26, 12) * 0.1
        elif c.address == TCS13:
          i = max(int(np.searchsorted(brief[:, 0], t, "right")) - 1, 0)
          s.update(t=t, brake=bits(c.dat, 55, 1), torque=bits(c.dat, 24, 8) * 0.390625, **{n: x[i] for n, x in known.items()})
          rows.append([float(s[n]) for n in NAMES])
  tmp = f"{dst}.{os.getpid()}.tmp.npz"
  np.savez_compressed(tmp, rows=np.array(rows, np.float64).reshape(-1, len(NAMES)), names=NAMES)
  os.replace(tmp, dst)
  return len(rows)


def load(folder):
  """Every minute in one table, t in seconds since the start of the recording, as in the video"""
  parts = {int(f[:-4].rsplit("--", 1)[1]): np.load(os.path.join(folder, f))["rows"] for f in os.listdir(folder) if f.endswith(".npz") and ".tmp" not in f}
  shift = lambda n: np.eye(1, len(NAMES))[0] * 60 * n + np.eye(1, len(NAMES), NAMES.index("button"))[0] * 60 * n  # noqa: E731
  return np.concatenate([np.zeros((0, len(NAMES)))] + [r + shift(n) for n, r in sorted(parts.items()) if len(r)])


def find(rows):
  """[{t, end, v, ...}] for every press of the brake with WhiskersPilot on: how long the engine was asked to push, the most, how much faster the car got under
  the brake, how long the car was told that cruise is on, how long WhiskersPilot still steered and was on, and when it was on or steered again without a
  button"""
  out = []
  c = {n: rows[:, i] for i, n in enumerate(NAMES)}
  for a, b in held(rows):
    t, end = c["t"][a], c["t"][b]
    late = np.arange(a, b + 1)[c["t"][a : b + 1] > t + LATE]
    step = np.clip(np.gradient(c["t"]), 0, 0.05) if len(rows) > 1 else np.zeros(len(rows))
    lasts = lambda which, step=step: float(step[which].sum())  # noqa: E731
    pushed = late[(c["torque"][late] > PUSH) & (c["gas"][late] < 0.5)]
    lowest = np.minimum.accumulate(c["v"][a : b + 1])
    after = np.flatnonzero((c["t"] > end) & (c["t"] < end + AFTER) & ((c["on"] > 0.5) | (c["steers"] > 0)) & (c["button"] < t))
    out.append(
      {
        "t": float(t),
        "end": float(end),
        "v": float(c["v"][a]),
        "push_s": lasts(pushed),
        "push": float(c["torque"][pushed].max(initial=0)),
        "throttle": float(c["throttle"][pushed].max(initial=0)),
        "faster": float((c["v"][a : b + 1] - lowest).max(initial=0)) if len(pushed) else 0.0,
        "cruise_s": lasts(late[(c["mode"][late] > 0) & (c["gas"][late] < 0.5)]),
        "steers_s": lasts(late[c["steers"][late] > 0]),
        "on_s": lasts(late[c["on"][late] > 0.5]),
        "back": float(c["t"][after[0]]) if len(after) else None,
      }
    )
  return out


def main():
  out = sys.argv[1]
  os.makedirs(out, exist_ok=True)
  for path in sys.argv[2:]:
    parts = path.replace("\\", "/").split("/")
    print(parts[-2], one(path, os.path.join(out, f"{parts[-4]}--{parts[-2]}.npz")), flush=True)
  for p in find(load(out)):
    print(f"{int(p['t'] // 60)}:{p['t'] % 60:04.1f}", {k: round(v, 1) if v is not None else None for k, v in p.items()})


if __name__ == "__main__":
  main()
