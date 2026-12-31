#!/usr/bin/env python3
"""hands.py OUT RLOG...: the driver's hands on the wheel while WhiskersPilot steers. Every nudge says that it did something wrong, and a shake of the wheel is
the driver's sign for "I didn't like that" (his words, 2026-12-29). Neither shows up as a disengagement.

One .npz per minute at 100 Hz: the torque that the wheel's sensor feels from the driver, whether openpilot counts it as steering, what openpilot steers
with. find() gives the nudges and shakes of a drive. They are a hint where to look: he misses some, and a bump in the road feels a little like a hand."""

import os
import sys

import numpy as np

from openpilot.tools.whiskers.audit.logs import only

NAMES = "t hand pressed steers asked out angle rate v lcs blink".split()
DT = 0.01
SHAKE_TURNS = 3  # changes of side
SHAKE_TURN = 0.06, 0.45  # s for each: faster is the road, slower is steering
SHAKE_PUSH = 140.0  # of the sensor's units, half of the pushes. openpilot counts 150 and more as steering
SHAKE_MOVED = 1.8  # times as far as from one end to the other: back and forth
NUDGE_PUSH = 85.0  # over 0.15 s. Without hands it stays under 45 in 95% of the time
BEFORE = 5.0  # s in which to look for what the car did
STEER_RATIO, WHEELBASE = 13.27, 2.84


def one(path, dst):
  s, rows = dict.fromkeys(NAMES, 0.0), []
  for at, m in only(path, ("carState", "carControl", "carOutput", "modelV2")):
    k = m.which()
    if k == "carState":
      c = m.carState
      s.update(t=at * 1e-9, hand=c.steeringTorque, pressed=c.steeringPressed, angle=c.steeringAngleDeg, rate=c.steeringRateDeg, v=c.vEgo)
      s["blink"] = c.leftBlinker - c.rightBlinker
      rows.append([float(s[n]) for n in NAMES])
    elif k == "carControl":
      s.update(steers=m.carControl.latActive, asked=m.carControl.actuators.torque)
    elif k == "carOutput":
      s["out"] = m.carOutput.actuatorsOutput.torque
    elif k == "modelV2":
      s["lcs"] = float(m.modelV2.meta.laneChangeState.raw)
  tmp = f"{dst}.{os.getpid()}.tmp.npz"
  np.savez_compressed(tmp, rows=np.array(rows, np.float64), names=NAMES)
  os.replace(tmp, dst)
  return len(rows)


def load(folder):
  """Every minute in one table, t in seconds since the start of the recording, as in the video"""
  parts = {int(f[:-4].rsplit("--", 1)[1]): np.load(os.path.join(folder, f))["rows"] for f in os.listdir(folder) if f.endswith(".npz") and ".tmp" not in f}
  return np.concatenate([np.column_stack([60 * n + r[:, 0] - r[0, 0], r[:, 1:]]) for n, r in sorted(parts.items()) if len(r)])


def swings(t, hand, least=60.0):
  """[(t, the strongest push)], a new one each time that the hand pushes the other way"""
  out, side, last = [], 0, -9.0
  for i in np.flatnonzero(np.abs(hand) > least):
    if np.sign(hand[i]) != side or t[i] - last > 0.6:
      side = np.sign(hand[i])
      out.append((t[i], hand[i]))
    elif abs(hand[i]) > abs(out[-1][1]):
      out[-1] = (t[i], hand[i])
    last = t[i]
  return out


def find(rows):
  """[{kind: shake or nudge, t, seconds, push, ...}] while openpilot steers.

  A shake goes back and forth at least twice in quick turns, and moves the wheel. What a bump in the road does looks alike and is over in 0.04 s a turn.
  A nudge is one short push, also one too weak for openpilot to count it. With the turn signal on, or while the lane changes, it is an answer, no complaint."""
  t, hand, _, steers, _, out_, angle, _, v, lcs, blink = rows.T
  found, s = [], swings(t, hand)
  i = 0
  while i < len(s):
    j = i
    while j + 1 < len(s) and s[j + 1][0] - s[j][0] < SHAKE_TURN[1] and s[j + 1][1] * s[j][1] < 0:
      j += 1
    n, seconds = j - i, s[j][0] - s[i][0]
    if n >= SHAKE_TURNS and seconds / n > SHAKE_TURN[0]:
      a, b = np.searchsorted(t, [s[i][0] - 0.1, s[j][0] + 0.1])
      push = float(np.median([abs(q) for _, q in s[i : j + 1]]))
      moved = float(np.abs(np.diff(angle[a:b:5])).sum() / max(np.ptp(angle[a:b]), 1.0))
      if push > SHAKE_PUSH and moved > SHAKE_MOVED and steers[a:b].mean() > 0.5:
        found.append({"kind": "shake", "t": float(s[i][0]), "seconds": round(float(seconds), 1), "push": round(push), "turns": n})
    i = j + 1
  calm = np.convolve(hand, np.ones(15) / 15, "same")
  on = (np.abs(calm) > NUDGE_PUSH) & (steers > 0.5) & (v > 3.0) & (lcs < 0.5) & (blink == 0)
  edges = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(int), [0]])))
  last = -9.0
  for a, b in edges.reshape(-1, 2):
    if t[b - 1] - t[a] < 0.05 or any(f["kind"] == "shake" and -0.5 < t[a] - f["t"] < f["seconds"] + 0.5 for f in found):
      continue
    push = float(calm[a:b][np.abs(calm[a:b]).argmax()])
    if t[a] - last < 1.5 and found and found[-1]["kind"] == "nudge":
      found[-1]["seconds"] = round(float(t[b - 1] - found[-1]["t"]), 1)
      found[-1]["push"] = max(found[-1]["push"], round(push), key=abs)
    else:
      found.append({"kind": "nudge", "t": float(t[a]), "seconds": round(float(t[b - 1] - t[a]), 1), "push": round(push)})
    last = t[b - 1]
  for f in found:
    a, b = np.searchsorted(t, [f["t"] - BEFORE, f["t"]])
    if b == a:  # at the very start of the recording
      a, b = 0, 1
    sideways = np.abs(np.radians(angle[a:b]) / STEER_RATIO / WHEELBASE * v[a:b] ** 2).max()
    f.update(mph=round(float(v[b]) * 2.23694), full=round(float((np.abs(out_[a:b]) > 0.97).mean() * BEFORE), 1))
    f.update(sideways=round(float(sideways), 1), bend=float(np.abs(angle[a:b]).max()) > 12.0)
  return sorted(found, key=lambda f: f["t"])


def main():
  out = sys.argv[1]
  os.makedirs(out, exist_ok=True)
  for path in sys.argv[2:]:
    parts = path.replace("\\", "/").split("/")
    name = f"{parts[-4]}--{parts[-2]}" if parts[-3] == "files" else parts[-2]
    dst = f"{out}/{name}.npz"
    if not os.path.exists(dst):
      print(name, one(path, dst), flush=True)


if __name__ == "__main__":
  main()
