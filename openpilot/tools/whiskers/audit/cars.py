"""What the car ahead really did, seen afterwards, and how WhiskersPilot answered it.

There is no radar: distance and speed of the car ahead are the camera's. Its distances get right as the car comes closer, its speeds come late. Afterwards
both can be checked: our own way (from the wheels) plus the distance is the place of the other car, and smoothed forwards and backwards that gives the speed
and braking it had in truth. Where the Sonata's own camera sees the same car (second_eye), its steadier distance is used. Nothing in the car can know this
in time. It is the yardstick, not what the car should have known.

slowdowns(): each time the car ahead slows down or stands, when it began, when we answered, how hard it had to be and how hard it was."""

import itertools
import os

import numpy as np

from openpilot.tools.whiskers.audit.drive import MPH, clock, runs

DT = 0.05
GAP = 5.0  # m behind a standing car, bumper to bumper by the camera's measure
JUMP = (3.0, 0.15)  # m, share of the distance: more than this from one picture to the next is another car


def tracks(d):
  """(first, one past the last) of each stretch behind the same car"""
  on = d.on("r1_on")
  step = np.abs(np.diff(d.r1_d, prepend=d.r1_d[0]) + (d.v - d.r1_v) * DT)
  cut = step > np.maximum(JUMP[0], JUMP[1] * d.r1_d)
  # a jump back within a second was one bad picture, not another car
  for a in np.flatnonzero(cut):
    b = min(a + 20, len(cut) - 1)
    back = np.flatnonzero(cut[a + 1 : b])
    if len(back) and abs(d.r1_d[a + 1 + back[-1]] - d.r1_d[a - 1]) < max(JUMP[0], JUMP[1] * d.r1_d[a]):
      cut[a : a + 2 + back[-1]] = False
  out = []
  for a, b in runs(on, 10):
    marks = [a, *(int(i) for i in np.flatnonzero(cut[a + 1 : b]) + a + 1), b]
    out += [(p, q) for p, q in itertools.pairwise(marks) if q - p >= 10]
  return out


def smoother(x, noise, jerk=2.5):
  """Place, speed and acceleration by a Kalman filter forwards and backwards, from places alone"""
  n = len(x)
  F = np.array([[1, DT, DT**2 / 2], [0, 1, DT], [0, 0, 1]])
  G = np.array([DT**3 / 6, DT**2 / 2, DT])
  Q = np.outer(G, G) * (jerk**2 / DT) * DT
  s, P = np.array([x[0], 0.0, 0.0]), np.diag([noise[0] ** 2, 900.0, 4.0])
  S, C, SP, CP = np.zeros((n, 3)), np.zeros((n, 3, 3)), np.zeros((n, 3)), np.zeros((n, 3, 3))
  for i in range(n):
    if i:
      s, P = F @ s, F @ P @ F.T + Q
    SP[i], CP[i] = s, P
    k = P[:, 0] / (P[0, 0] + noise[i] ** 2)
    s, P = s + k * (x[i] - s[0]), P - np.outer(k, P[0])
    S[i], C[i] = s, P
  for i in range(n - 2, -1, -1):
    J = C[i] @ F.T @ np.linalg.inv(CP[i + 1])
    S[i] = S[i] + J @ (S[i + 1] - SP[i + 1])
  return S


def steadier(d, p, q):
  """Distance in p:q by the Sonata's camera, moved to the 3X's measure by what lies between them, and how far off each may be (m)"""
  mine, noise = d.r1_d[p:q], 3.0 * (0.25 + 0.03 * d.r1_d[p:q])
  if "eye_d" not in d.c:
    return mine, noise
  between = mine - d.eye_d[p:q]
  has = np.flatnonzero(np.isfinite(between))
  if len(has) < 20:
    return mine, noise
  # a picture where it took another car for this one
  usual = np.array([np.median(between[has[max(i - 30, 0) : i + 31]]) for i in range(len(has))])
  good = has[np.abs(between[has] - usual) < np.maximum(2.0, 0.05 * mine[has])]
  if len(good) < 20:
    return mine, noise
  # what lies between them drifts slowly: averaged over 6 s, so that the 3X's jumps stay out
  level = np.interp(np.arange(q - p), good, between[good])
  width = min(121, len(level))
  level = np.convolve(np.pad(level, width // 2, mode="edge"), np.ones(width) / width, "same")[width // 2 :][: q - p]
  place = np.where(np.isin(np.arange(q - p), good), d.eye_d[p:q] + level, mine)
  return place, np.where(np.isin(np.arange(q - p), good), 0.8 + 0.02 * mine, noise)


def truth(d):
  """The car ahead as it was: speed and acceleration at each picture, NaN without one"""
  if "true_v" in d.c:
    return
  v, a, x = (np.full(len(d.T), np.nan) for _ in range(3))
  for p, q in tracks(d):
    far, noise = steadier(d, p, q)
    # neighbouring pictures are wrong together, so each counts for less than its own error says
    s = smoother(d.dist[p:q] + far, noise)
    x[p:q], v[p:q], a[p:q] = s[:, 0] - d.dist[p:q], np.maximum(s[:, 1], 0.0), s[:, 2]
  bad = doubted(d, v)
  v[bad], a[bad], x[bad] = np.where(np.isfinite(d.eye_v[bad]), d.eye_v[bad], d.r1_v[bad]) if "eye_v" in d.c else d.r1_v[bad], d.r1_a[bad], d.r1_d[bad]
  d.c.update(true_v=v, true_a=a, true_d=x, unsure=bad.astype(float))


def doubted(d, v, off=3.5, alone=6.0):
  """Where the places say another speed than both cameras do. There the 3X went over from one car to another, bit by bit, and nothing stood still.
  Without the Sonata's camera only near and far off: the 3X alone is slow to see a change of speed, and far away it takes cars for faster"""
  there = d.on("r1_on") & np.isfinite(v)
  bad = there & (np.abs(v - d.r1_v) > alone) & (d.r1_d < 60)
  if "eye_v" in d.c:
    seen = np.flatnonzero(np.isfinite(d.eye_v))
    if len(seen):
      near = seen[np.clip(np.searchsorted(seen, np.arange(len(v))), 0, len(seen) - 1)]
      before = seen[np.clip(np.searchsorted(seen, np.arange(len(v)), side="right") - 1, 0, len(seen) - 1)]
      near = np.where(np.abs(near - np.arange(len(v))) < np.abs(before - np.arange(len(v))), near, before)
      fresh = np.abs(near - np.arange(len(v))) < 60  # 3 s
      bad |= there & fresh & (np.abs(v - d.r1_v) > off) & (np.abs(v - d.eye_v[near]) > off)
  return (np.convolve(bad, np.ones(21), "same") > 0) & there


def slowdowns(d, least=3.0):
  """Each time the car ahead got slower than we were by `least` m/s in all, or was already"""
  truth(d)
  out = []
  slower = d.on("r1_on") & (d.v - d.true_v > 0.6) & (d.v > 1.0)
  for a, b in runs(slower, 20, gap=20):
    # our own slowing that belongs to it
    e = b
    while e < len(d.T) - 1 and d.v[e] > 0.15 and d.accel[e] < -0.3:
      e += 1
    s = a
    while s > 0 and d.r1_on[s - 1] > 0.5 and d.true_a[s - 1] < -0.3 and a - s < 160:
      s -= 1
    lost = d.v[s : a + 20].max() - d.v[s : e + 1].min()
    if lost < least:
      continue
    out.append((s, a, b, e))
  return out


def judge(d, s, a, b, e):
  """One of them in numbers"""
  v0 = d.v[s : a + 20].max()
  first = s + int(d.v[s : a + 20].argmax())
  low = first + int(d.v[first : e + 1].argmin())
  hard = first + int(d.accel[first : low + 1].argmin()) if low > first else first
  answer = np.flatnonzero(d.accel[s : low + 1] < -0.5)
  asked = np.flatnonzero(d.plan_a[s : low + 1] < -0.5)
  way = d.dist[low] - d.dist[s]
  # evenly from where the other car began to slow down, to where we were slowest
  even = (v0**2 - d.v[low] ** 2) / (2 * max(way, 1.0))
  rel = d.v - np.nan_to_num(d.true_v, nan=1e3)
  ttc = np.where(rel > 0.5, d.r1_d / np.maximum(rel, 0.01), 99.0)[s : low + 1].min()
  jerk = np.diff(np.convolve(d.accel, np.ones(7) / 7, "same")) / DT
  return {
    "at": clock(d.T[s]),
    "t": float(d.T[s]),
    "end": float(d.T[low]),
    "from": v0 * MPH,
    "to": d.v[low] * MPH,
    "gap0": d.r1_d[s],
    "gap_s0": d.r1_d[s] / max(v0, 1.0),
    "gap1": d.r1_d[low],
    "other_hardest": float(np.nanmin(d.true_a[s : b + 1])),
    "answer": (float(d.T[s + answer[0]] - d.T[s]) if len(answer) else np.nan),
    "asked": (float(d.T[s + asked[0]] - d.T[s]) if len(asked) else np.nan),
    "even": even,
    "hardest": -float(d.accel[hard]),
    "hard_at": clock(d.T[hard]),
    "hard_v": d.v[hard] * MPH,
    "ttc": float(ttc),
    "jerk": float(-jerk[s : low + 1].min()),
    "ours": float(d.auto[s : low + 1].mean()),
    "driver": bool(d.on("brake")[s : low + 1].any()),
    "gas": bool(d.on("gas")[s : low + 1].any()),
    "mood": int(d.personality[s]),
  }


def second_eye(d, folder):
  """The same car by the Sonata's own camera: eye_d and eye_v at each picture, NaN where it has none that fits"""
  t, things = [], []
  for f in d.files:
    p = np.load(os.path.join(folder, os.path.basename(f)))
    t.append(p["t"])
    things.append(p["things"])
  t, things = np.concatenate(t), np.concatenate(things)
  i = np.clip(np.searchsorted(t, d.t) - 1, 0, len(t) - 1)
  fresh = np.abs(d.t - t[i]) < 0.2
  now = things[i]
  number, _, x, y, v = (now[:, :, k] for k in range(5))
  ok = (number > 0) & (np.abs(v) < 70) & fresh[:, None] & (d.r1_on > 0.5)[:, None]
  # the bearing of both has to fit, and the distance roughly
  off = np.abs(y - d.r1_y[:, None])
  far = np.abs(x - d.r1_d[:, None])
  ok &= (off < np.maximum(1.5, 0.05 * x)) & (far < np.maximum(5.0, 0.25 * d.r1_d[:, None]))
  score = np.where(ok, far + 2 * off, 1e9)
  best = score.argmin(1)
  row = np.arange(len(best))
  good = score[row, best] < 1e8
  d.c.update(eye_d=np.where(good, x[row, best], np.nan), eye_v=np.where(good, v[row, best], np.nan), eye_n=np.where(good, number[row, best], 0))
  d.eye = (t, things)
