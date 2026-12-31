"""Everything that went wrong in a drive, found without anybody saying what to look for.

Each finder looks at one thing and gives a list of faults: when, what in plain words with numbers, how much it is felt and how dangerous it is (0 to 10
each), and what the log says about the cause: who asked for it, and for late braking what was missing where. That is what happened, not what would mend
it: leadloop.py answers that, by driving the planner again with one thing changed.
The limits here are the auditor's, chosen from how people drive, not WhiskersPilot's own targets. See docs/whiskerspilot/audit/EVERY-DRIVE.md."""

import json
import re

import numpy as np

from openpilot.tools.whiskers.audit import did
from openpilot.tools.whiskers.audit.cars import DT, slowdowns, truth
from openpilot.tools.whiskers.audit.drive import MPH, clock, runs

HALF = 0.93  # m, half the Sonata's width
STOCK_FOLLOW = {0: 1.25, 1: 1.45, 2: 1.75}
MOODS = {0: "Aggressive", 1: "Standard", 2: "Relaxed"}
SOURCES = {0: "the set speed", 1: "the lead planner", 2: "the lead planner", 3: "the lead planner", 4: "the driving model"}
REASONS = ["", "braking early", "a curve", "the car ahead", "a stop", "a stop sign", "a junction"]
QUIET = ("startup", "seatbelt", "engage", "disengage", "enable", "Enable", "Disable", "personality", "Personality", "mode", "Mode")


def set_to(kph: float) -> str:
  """What it was set to. 255 is openpilot's word for nothing yet"""
  return f"set {kph / 1.609:.0f}" if 0 < kph < 200 else "nothing set"


def fault(d, i, j, kind, text, felt, danger, cause="", **numbers):
  clean = {k: (round(float(v), 2) if isinstance(v, (float, np.floating)) else v) for k, v in numbers.items()}
  return {
    "at": clock(d.T[i]),
    "t": round(float(d.T[i]), 1),
    "end": round(float(d.T[min(j, len(d.T) - 1)]), 1),
    "kind": kind,
    "text": text,
    "felt": round(float(np.clip(felt, 0, 10)), 1),
    "danger": round(float(np.clip(danger, 0, 10)), 1),
    "cause": cause,
    **clean,
  }


def wanted_gap(d):
  """What the planner aims for behind a car as fast as we are: seconds by mood, and 6 m"""
  more = 0.35 if d.info.get("params", {}).get("WhiskersLeadRoom") == "1" else 0.0
  follow = np.array([STOCK_FOLLOW[i] + more for i in range(3)])[np.clip(d.personality.astype(int), 0, 2)]
  return follow * d.v + 6.0


def needed(v, gap, other, other_a, room=4.0):
  """The even braking (m/s^2) that is needed now to end `room` behind the car ahead if it goes on as it does"""
  left = np.maximum(gap - room, 0.5)
  braking = other_a < -0.4
  stops = other**2 / (2 * np.maximum(-other_a, 0.4))
  to_stand = v**2 / (2 * (left + stops))
  to_match = np.maximum(v - other, 0.0) ** 2 / (2 * left)
  return np.where(braking, np.maximum(to_stand, to_match), to_match)


def prepare(d):
  truth(d)
  if "need" in d.c:
    return
  there = d.on("r1_on") & np.isfinite(d.true_v)
  d.c["need"] = np.where(there, needed(d.v, np.nan_to_num(d.true_d, nan=200), np.nan_to_num(d.true_v), np.nan_to_num(d.true_a)), 0.0)
  d.c["need_seen"] = np.where(d.on("r1_on"), needed(d.v, d.r1_d, d.r1_v, d.r1_a), 0.0)
  d.c["wanted"] = wanted_gap(d)
  smooth = np.convolve(np.pad(d.accel, 4, mode="edge"), np.ones(9) / 9, "valid")
  d.c["smooth_a"], d.c["jerk"] = smooth, np.gradient(smooth, DT)
  d.c["side"] = np.abs(d.curv) * d.v**2
  left, right = -d.lines[:, 1, 0].astype(float) - HALF, d.lines[:, 2, 0].astype(float) - HALF
  d.c["room_l"], d.c["room_r"] = np.where(d.lp1 > 0.6, left, np.nan), np.where(d.lp2 > 0.6, right, np.nan)
  signal = d.on("blink_l") | d.on("blink_r")
  d.c["signal"] = np.convolve(signal, np.ones(81), "same") > 0  # and 2 s before and after


def ahead(d, i):
  if not d.r1_on[i] > 0.5:
    return "no car ahead"
  s = f"{d.true_d[i] if np.isfinite(d.true_d[i]) else d.r1_d[i]:.0f} m behind a car"
  if d.v[i] > 2:
    s += f" ({d.gap_s[i]:.1f} s)"
  return s + f" that goes {np.nan_to_num(d.true_v[i], nan=d.r1_v[i]) * MPH:.0f} mph"


def asked_by(d, i):
  reason = did.reason(d, i) or (REASONS[int(d.ap_reason[i])] if d.ap_reason[i] else "")
  return SOURCES.get(int(d.plan_src[i]), "?") + (f", held back by {reason}" if reason else "")


# the car ahead


def behind_cars(d):
  """Each slowdown behind a car that WhiskersPilot made or that the driver took over"""
  out, table, lows = [], [], []
  for s, a, _, e in slowdowns(d):
    first = s + int(d.v[s : a + 20].argmax())
    low = first + int(d.v[first : e + 1].argmin())
    if table and low - lows[-1] < 20:
      continue
    if low - first < 20 or not d.on("long_on")[s : low + 1].any():
      continue
    foot = np.flatnonzero(d.on("brake")[s : low + 1])
    took = bool(len(foot)) and d.on("long_on")[max(s + foot[0] - 10, 0)]
    if not took and d.auto[first : low + 1].mean() < 0.8:
      continue
    until = s + foot[0] if took else low
    # an attentive driver: one second after the car ahead began, then evenly to where we really were slowest
    k = min(first + 20, low - 1)
    fair = (d.v[k] ** 2 - d.v[low] ** 2) / (2 * max(d.dist[low] - d.dist[k], 1.0))
    hardest = -d.smooth_a[first : low + 1].min()
    at = first + int(d.smooth_a[first : low + 1].argmin())
    rel = d.v - np.nan_to_num(d.true_v, nan=1e3)
    ttc = np.where(rel > 0.5, d.true_d / np.maximum(rel, 0.01), 99.0)[s : low + 1]
    ttc = float(np.nanmin(ttc)) if np.isfinite(ttc).any() else 99.0
    # who was late: what was needed by the truth, by what the 3X saw, what was asked, what the brakes did. In m/s that were missing until the hardest moment
    w = slice(first, max(min(at, until), first + 1))
    full = d.need[w] > 0.4
    unseen = float((np.clip(d.need[w] - d.need_seen[w], 0, 3) * full).sum() * DT)
    unasked = float((np.clip(np.minimum(d.need_seen[w], d.need[w]) + d.cmd_a[w], 0, 3) * full).sum() * DT)
    undone = float((np.clip(np.minimum(-d.cmd_a[w], d.need[w]) + d.smooth_a[w], 0, 3) * full).sum() * DT)
    ask = np.flatnonzero(d.cmd_a[first : low + 1] < -0.5)
    row = {
      "at": clock(d.T[first]),
      "from": d.v[first] * MPH,
      "to": d.v[low] * MPH,
      "gap": d.true_d[first],
      "gap_s": d.gap_s[first],
      "end_gap": d.true_d[low],
      "hardest": hardest,
      "fair": fair,
      "ttc": ttc,
      "asked_after": ask[0] * DT if len(ask) else 99.0,
      "took_over": bool(took),
      "unseen": unseen,
      "unasked": unasked,
      "undone": undone,
      "mood": MOODS[int(np.clip(d.personality[first], 0, 2))],
    }
    table.append({k: (round(float(v), 2) if isinstance(v, (float, np.floating)) else v) for k, v in row.items()})
    lows.append(low)
    parts = sorted(
      (
        (unasked, "the planner asked for less than what it saw required"),
        (unseen, "what the 3X said about the car ahead (speed, braking) asked for less than its real motion, known afterwards"),
        (undone, "the brakes gave less than was asked, as they need half a second"),
      ),
      reverse=True,
    )
    cause = "missing until the hardest moment: " + "; ".join(f"{x:.1f} m/s, as {text}" for x, text in parts if x > 0.4) if parts[0][0] > 0.4 else ""
    stop = "stop" if d.v[low] < 0.3 else "slowdown"
    if took and d.need[max(until - 5, 0)] > 0.5:
      j = max(until - 2, 0)
      out.append(
        fault(
          d,
          until,
          low,
          "took over behind a car",
          f"the driver braked, up to {hardest:.1f} m/s²: {ahead(d, j)}, we {d.v[j] * MPH:.0f} mph; {d.need[j]:.1f} m/s² needed, {-d.cmd_a[j]:.1f} asked, done "
          + f"{-d.smooth_a[j]:.1f}",
          6 + 2 * min(d.need[j], 2),
          3 + 2.0 * d.need[j] + max(0, 3 - ttc),
          cause,
          ttc=ttc,
          need=d.need[j],
        )
      )
    elif not took and ((hardest > 1.6 and hardest > 1.5 * fair) or ttc < 2.4 or hardest > 2.4):
      out.append(
        fault(
          d,
          first,
          low,
          f"late, hard {stop} behind a car",
          f"{d.v[first] * MPH:.0f} to {d.v[low] * MPH:.0f} mph with up to {hardest:.1f} m/s² (even braking from 1 s after the other car began: {fair:.1f}), "
          + f"hardest at {clock(d.T[at])} at {d.v[at] * MPH:.0f} mph; as little as {ttc:.1f} s from touching; {row['mood']}",
          2 + 3 * (hardest - 1.5) + 1.5 * (hardest / max(fair, 0.3) - 1.3),
          2 + 4 * max(0, 3.0 - ttc) + 1.0 * max(hardest - 2, 0),
          cause,
          hardest=hardest,
          fair=fair,
          ttc=ttc,
        )
      )
  d.slow_table = table
  return out


def surges(d):
  """Speeding up toward a car that then has to be braked for"""
  out = []
  push = (d.auto > 0.5) & (d.smooth_a > 0.35) & d.on("r1_on") & (d.v > 4) & (np.nan_to_num(d.true_v, nan=99) < d.v + 0.3) & (d.true_d < 1.6 * d.wanted)
  for a, b in runs(push, 12, gap=10):
    then = d.smooth_a[b : b + 100].min(initial=0)
    if then < -0.6:
      out.append(
        fault(
          d,
          a,
          b + 60,
          "speeds up, then brakes for the same car",
          f"+{d.smooth_a[a:b].max():.1f} then {then:.1f} m/s² within {5:.0f} s, {ahead(d, b - 1)}, we {d.v[b - 1] * MPH:.0f} mph",
          2 + 2 * (d.smooth_a[a:b].max() - then - 1),
          2,
          "by " + asked_by(d, a),
        )
      )
  return out


def gaps(d):
  """Following distance while both go equally fast"""
  steady = (d.auto > 0.5) & d.on("r1_on") & (d.v > 7) & (np.abs(d.v - np.nan_to_num(d.true_v, nan=99)) < 1.5) & np.isfinite(d.true_d)
  out, sec = [], np.where(steady, d.true_d / np.maximum(d.v, 1), np.nan)
  for a, b in runs(steady & (d.true_d < 0.82 * d.wanted), 60, gap=20):
    s = float(np.nanmedian(sec[a:b]))
    out.append(
      fault(
        d,
        a,
        b,
        "too close",
        f"{(b - a) * DT:.0f} s at {s:.1f} s, {np.nanmedian(d.true_d[a:b]):.0f} m at {np.median(d.v[a:b]) * MPH:.0f} mph; {MOODS[int(d.personality[a])]} "
        + f"should keep {np.median(d.wanted[a:b]):.0f} m",
        2 + 5 * max(0, 1.7 - s) + 0.1 * (b - a) * DT,
        1 + 7 * max(0, 1.7 - s),
        "the gap is only won back slowly after the start or after a car moved in" if d.v[max(a - 300, 0) : a].min(initial=99) < 3 else "",
        gap=s,
      )
    )
  wide = (d.auto > 0.5) & d.on("r1_on") & (d.v > 4) & (d.true_d > 1.35 * d.wanted + 3) & (d.v < d.c["set"] / 3.6 - 1.5) & (d.true_d < 90) & (d.smooth_a < 0.4)
  wide &= np.nan_to_num(d.true_v) > d.v - 0.5
  for a, b in runs(wide, 60, gap=20):
    over = float(np.nanmedian(d.true_d[a:b] - d.wanted[a:b]))
    out.append(
      fault(
        d,
        a,
        b,
        "falls behind",
        f"{(b - a) * DT:.0f} s, {np.nanmedian(d.true_d[a:b]):.0f} m where {np.median(d.wanted[a:b]):.0f} m are due, at {np.median(d.v[a:b]) * MPH:.0f} mph, "
        + f"set to {np.median(d.c['set'][a:b]) / 1.609:.0f}",
        2 + 0.12 * over + 0.1 * (b - a) * DT,
        0,
        "by " + asked_by(d, (a + b) // 2),
        over=over,
      )
    )
  d.sec = sec
  return out


def stands(d):
  """How a stop ends, where we stand, and how we get going again"""
  out, d.stand_table = [], []
  for a, b in runs(d.v < 0.15, 20, gap=6):
    ours = d.auto[max(a - 40, 0) : max(a, 1)].mean() > 0.8
    before = slice(max(a - 8, 0), max(a - 1, 1))
    nod = -float(np.interp(d.T[before], d.C["T"], d.C["a"]).min()) if a > 8 else 0.0
    # only a car that the Sonata's own camera has too: at a junction the 3X takes houses and crossing cars for one
    car = d.on("r1_on")[a:b].mean() > 0.6 and ("eye_d" not in d.c or np.isfinite(d.eye_d[a:b]).mean() > 0.6)
    gap = float(np.nanmedian(d.true_d[a:b])) if car and np.isfinite(d.true_d[a:b]).any() else np.nan
    row = {"at": clock(d.T[a]), "for": (b - a) * DT, "ours": bool(ours), "nod": nod, "gap": gap}
    if ours:
      if nod > 1.25:  # the driver's own stops from over 9 mph end with 0.9 (median) and 1.7 (one in ten)
        out.append(
          fault(
            d,
            max(a - 20, 0),
            a + 10,
            "jolt at the end of a stop",
            f"still {nod:.1f} m/s² in the last half second before standing",
            1 + 4 * (nod - 0.6),
            0,
            "the request at 2 mph was " + f"{d.cmd_a[max(a - 14, 0)]:.1f} m/s²",
          )
        )
      if car and gap < 4.2:
        out.append(fault(d, a, b, "stands very close", f"{gap:.1f} m behind the car ahead", 3 + 2 * (4.2 - gap), 1 + (4.2 - gap)))
      if car and gap > 9:
        out.append(fault(d, a, b, "stands far back", f"{gap:.1f} m behind the car ahead", 2 + 0.3 * (gap - 9), 0))
    if car and b < len(d.T) - 1 and d.on("enabled")[max(b - 20, a) : b].mean() > 0.5 and not d.on("brake")[max(b - 20, a) : b].any():
      # when the car ahead went: 0.5 m farther than it stood, for good
      base = np.nanmedian(d.true_d[a : max(b - 40, a + 5)])
      away = np.flatnonzero(~(d.true_d[a : b + 60] + d.dist[a : b + 60] - d.dist[a] > base + 0.5))
      went = a + int(away[-1]) + 1 if len(away) else a
      foot = np.flatnonzero(d.on("gas")[a : b + 10])
      ten = [next((k for k in range(x, min(x + 400, len(d.T))) if speed[k] > 4.5), None) for x, speed in ((went, np.nan_to_num(d.true_v)), (b, d.v))]
      row.update(wait=(b - went) * DT, foot=(a + foot[0] - went) * DT if len(foot) else np.nan, lag10=(ten[1] - ten[0]) * DT if None not in ten else np.nan)
      if len(foot):
        out.append(
          fault(
            d,
            a + foot[0],
            b + 20,
            "the driver started the car",
            f"gas {abs(row['foot']):.1f} s {'after' if row['foot'] > 0 else 'before'} the car ahead had moved half a meter; the car had asked for "
            + f"{d.cmd_a[max(a + foot[0] - 1, 0)]:+.1f} m/s²",
            5,
            0,
            "still held, or hardly any push yet" if d.cmd_a[max(a + foot[0] - 1, 0)] < 0.5 else "the push was asked, the car had not answered yet",
            foot=row["foot"],
          )
        )
      elif row["wait"] > 1.2 or (np.isfinite(row["lag10"]) and row["lag10"] > 2.0):
        w = slice(went, went + 40)
        out.append(
          fault(
            d,
            went,
            b + 40,
            "slow to start behind a car",
            f"rolls {row['wait']:.1f} s after the car ahead, reaches 10 mph {row['lag10']:.1f} s after it",
            3 + row["wait"] + 0.5 * max(row["lag10"] - 2, 0) if np.isfinite(row["lag10"]) else 3 + row["wait"],
            0,
            f"in the first 2 s the car asked for {np.mean(d.cmd_a[w]):+.1f} m/s² on average and did {np.mean(d.smooth_a[w]):+.1f}",
          )
        )
    # the brakes let go for a moment while nothing moves
    let = [r for r in runs(d.cmd_a[a + 40 : b - 30] > -0.6, 2) if d.plan_stop[a + 40 : b - 30][r[0] : r[1]].min() < 0.5] if b - a > 100 and ours else []
    if len(let) > 1:
      out.append(
        fault(
          d,
          a + 40,
          b,
          "brakes let go while standing",
          f"{len(let)} times in {(b - a) * DT:.0f} s the hold was dropped to nothing and built up again",
          2,
          2,
          "the plan flips between standing and going, on tiny changes of the car ahead's speed",
          times=len(let),
        )
      )
    d.stand_table.append({k: (round(float(v), 2) if isinstance(v, (float, np.floating)) else v) for k, v in row.items()})
  return out


# our own speed


def pedals(d):
  """Every time the driver stepped in, and what was going on. What the other finders explain better is dropped later"""
  out = []
  for a, b in runs(d.on("brake") & (np.convolve(d.on("long_on"), np.ones(21), "same") > 0), 2, gap=20):
    j = max(a - 2, 0)
    if d.long_on[max(a - 6, 0) : a + 1].max(initial=0) < 0.5 or d.v[j] < 0.3:
      continue
    turn = d.signal[j]
    out.append(
      fault(
        d,
        a,
        b,
        "the driver braked to turn" if turn else "the driver braked",
        f"at {d.v[j] * MPH:.0f} mph ({set_to(d.c['set'][j])}), {-d.smooth_a[a : b + 1].min():.1f} m/s²; {ahead(d, j)}; asked {d.cmd_a[j]:+.1f} by "
        + asked_by(d, j),
        2 if turn else 6,
        (0 if turn else 3) + max(0, -d.smooth_a[a : b + 1].min() - 1.5) * 2,
        need=d.need[j],
      )
    )
  for a, b in runs(d.on("gas") & d.on("enabled"), 2, gap=40):
    j = max(a - 2, 0)
    if d.v[j] < 0.3:
      continue
    out.append(
      fault(
        d,
        a,
        b,
        "the driver gave gas",
        f"at {d.v[j] * MPH:.0f} mph ({set_to(d.c['set'][j])}) for {(b - a) * DT:.1f} s; {ahead(d, j)}; asked {d.cmd_a[j]:+.1f} by {asked_by(d, j)}",
        4 + min((b - a) * DT / 4, 2),
        0,
      )
    )
  return out


def reasons(d):
  """Where slower is right: bends, stops to come, the map's stop, a car near enough"""
  n = len(d.T)
  bend, stop = np.zeros(n, bool), np.zeros(n, bool)
  for a, b in runs(d.side > 1.2, 6):
    bend[max(a - 160, 0) : b + 20] = True
  for a, b in runs(d.v < 1.5, 6):
    stop[max(a - 300, 0) : b + 100] = True
  slower = d.v - np.nan_to_num(d.true_v, nan=99) > 2.0
  car = d.on("r1_on") & ((np.nan_to_num(d.true_d, nan=999) < 1.3 * d.wanted + 5) | (d.need > 0.2) | (slower & (d.r1_d < 90)))
  return bend, stop, car


def braking_for_nothing(d):
  bend, stop, car = reasons(d)
  limit = d.c["set"] / 3.6
  low = (d.auto > 0.5) & (d.smooth_a < -0.6) & (d.v > 4) & (d.v < limit + 0.8) & ~bend & ~stop & ~car
  out = []
  for a, b in runs(low, 12, gap=10):
    lost = (d.v[a] - d.v[a:b].min()) * MPH
    out.append(
      fault(
        d,
        a,
        b,
        "brakes for nothing",
        f"up to {-d.smooth_a[a:b].min():.1f} m/s², {lost:.0f} mph lost, at {d.v[a] * MPH:.0f} mph; {ahead(d, a)}; no bend, stop or slower car within reach",
        2 + 3 * -d.smooth_a[a:b].min(),
        2 + -d.smooth_a[a:b].min(),
        "by " + asked_by(d, (a + b) // 2),
      )
    )
  # for a car, but far more than it takes
  much = (d.auto > 0.5) & (d.smooth_a < -1.0) & (d.v > 4) & car & (d.need < 0.35) & ~bend & ~stop
  for a, b in runs(much, 14, gap=6):
    out.append(
      fault(
        d,
        a,
        b,
        "brakes too hard for the car ahead",
        f"{-d.smooth_a[a:b].min():.1f} m/s² where {d.need[a:b].max():.1f} was enough; {ahead(d, a)}, we {d.v[a] * MPH:.0f} mph",
        1 + 3 * (-d.smooth_a[a:b].min() - 0.5),
        1,
        "by " + asked_by(d, (a + b) // 2),
      )
    )
  return out


def too_slow(d):
  bend, stop, car = reasons(d)
  limit = d.c["set"] / 3.6
  slow = (d.auto > 0.5) & (d.v < limit - 2.2) & (d.v > 3) & (d.smooth_a < 0.35) & ~bend & ~stop & ~car
  out = []
  for a, b in runs(slow, 80, gap=20):
    under = float(np.median(limit[a:b] - d.v[a:b]) * MPH)
    out.append(
      fault(
        d,
        a,
        b,
        "slower than set for no reason",
        f"{(b - a) * DT:.0f} s at {np.median(d.v[a:b]) * MPH:.0f} mph with {np.median(limit[a:b]) * MPH:.0f} set; {ahead(d, (a + b) // 2)}",
        2 + 0.3 * under + 0.08 * (b - a) * DT,
        1,
        "by " + asked_by(d, (a + b) // 2),
        under=under,
      )
    )
  fast = (d.auto > 0.5) & (d.v > limit + 2.2) & (limit > 3)
  for a, b in runs(fast, 60, gap=20):
    out.append(
      fault(d, a, b, "faster than set", f"{(b - a) * DT:.0f} s, up to {((d.v - limit)[a:b]).max() * MPH:.0f} mph over the {limit[a] * MPH:.0f} set", 2, 3)
    )
  return out


def jerks(d):
  out = []
  bad = (d.auto > 0.5) & (np.convolve(d.auto < 0.5, np.ones(21), "same") == 0) & (np.abs(d.jerk) > 2.6) & (d.v > 1.0)
  for a, b in runs(bad, 2, gap=10):
    k = a + int(np.abs(d.jerk[a:b]).argmax())
    out.append(
      fault(
        d,
        a,
        b,
        "jerk",
        f"{d.jerk[k]:+.1f} m/s³ at {d.v[k] * MPH:.0f} mph, from {d.smooth_a[max(k - 6, 0)]:+.1f} to {d.smooth_a[min(k + 6, len(d.T) - 1)]:+.1f} m/s²",
        1 + 1.2 * abs(d.jerk[k]),
        1,
        "by " + asked_by(d, k),
      )
    )
  return out


def signs(d):
  """Stop signs that the map knew: did we stop there, and who did it"""
  seen, out = {}, []
  for t, m in d.map_notes():
    i = d.at(t)
    for s in m["stops"]:
      if s["kind"] == "stopSign" and s["us"] and s["d"] < 60:
        where = d.dist[i] + s["d"]
        key = next((k for k in seen if abs(k - where) < 30), None)
        if key is None:
          seen[where] = [where]
        else:
          seen[key].append(where)
  d.sign_table = []
  for places in seen.values():
    where = float(np.median(places[-5:]))
    near = np.flatnonzero((d.dist > where - 25) & (d.dist < where + 12))
    if len(near) < 3 or d.dist[-1] < where + 5 or d.dist[near[0]] > where - 15:
      continue
    k = near[int(d.v[near].argmin())]
    came = np.flatnonzero((d.dist > where - 60) & (d.dist < where))
    foot = d.on("brake")[came[0] : k + 1].any()
    engaged = d.on("long_on")[came[0] : k + 1].mean()
    row = {
      "at": clock(d.T[k]),
      "mph": round(float(d.v[k] * MPH), 1),
      "m": round(float(d.dist[k] - where), 1),
      "engaged": round(float(engaged), 2),
      "foot": bool(foot),
      "gas": bool(d.on("gas")[came].any()),
    }
    d.sign_table.append(row)
    press = came[0] + int(d.on("brake")[came[0] : near[-1]].argmax()) if d.on("brake")[came[0] : near[-1]].any() else None
    j = press - 2 if press else 0
    if press and d.enabled[max(j - 4, 0)] > 0.5 and d.v[j] > 1.0 and d.dist[j] > where - 6 and d.cmd_a[j] > -0.1:
      # it hadn't stopped yet, was at the line and didn't want to stop
      stood = d.v[came[0] : press].min() < 0.3
      out.append(
        fault(
          d,
          press,
          press + 40,
          "driving off at a stop sign" if stood else "was rolling through a stop sign",
          f"the driver braked at {d.v[j] * MPH:.0f} mph, {d.dist[j] - where:+.0f} m from the "
          + f"map's place, the car asked for {d.cmd_a[j]:+.1f} m/s²; before {d.v[came[0] : press].min() * MPH:.0f} mph; 3 s earlier {ahead(d, max(j - 60, 0))}",
          4 if stood else 7,
          5 if stood else 9,
          "by " + asked_by(d, j),
        )
      )
    elif engaged > 0.8 and not foot and d.v[k] > 0.5:
      out.append(
        fault(
          d,
          k,
          k + 20,
          "did not stop at a stop sign",
          f"slowest {d.v[k] * MPH:.0f} mph, {d.dist[k] - where:+.0f} m from the map's place",
          5,
          5 + d.v[k],
          "by " + asked_by(d, k),
        )
      )
  return out


# steering


def lane(d):
  prepare(d)
  steering = d.on("lat_on") & ~d.signal & ~d.on("steer_pressed") & (d.v > 8) & (d.lc < 0.5)
  out = []
  for room, side in ((d.room_l, "left"), (d.room_r, "right")):
    for a, b in runs(steering & (np.nan_to_num(room, nan=9) < 0.05), 8, gap=10):
      least = float(np.nanmin(room[a:b]))
      out.append(
        fault(
          d,
          a,
          b,
          f"{'over' if least < -0.05 else 'on'} the {side} line",
          f"{(b - a) * DT:.1f} s, {-least * 100:.0f} cm over at {np.median(d.v[a:b]) * MPH:.0f} mph, " + f"{d.side[a:b].max():.1f} m/s² sideways",
          3 + 8 * max(-least, 0),
          3 + 12 * max(-least, 0) + (2 if side == "left" else 0),
          "",
          least=least,
        )
      )
  # swinging from side to side on a straight road
  middle = np.where(np.isfinite(d.room_l) & np.isfinite(d.room_r) & steering & (d.side < 0.6), (d.room_l - d.room_r) / 2, np.nan)
  for a, b in runs(np.isfinite(middle), 300, gap=6):
    m = np.interp(np.arange(b - a), np.flatnonzero(np.isfinite(middle[a:b])), middle[a:b][np.isfinite(middle[a:b])])
    m = np.convolve(np.pad(m, 10, mode="edge"), np.ones(21) / 21, "valid")
    turn, last, sign = [], m[0], 0
    for k, x in enumerate(m):
      if sign >= 0 and x < last - 0.22:
        turn.append(k)
        sign, last = -1, x
      elif sign <= 0 and x > last + 0.22:
        turn.append(k)
        sign, last = 1, x
      last = max(last, x) if sign >= 0 else min(last, x)
    for q in range(len(turn) - 4):
      if turn[q + 4] - turn[q] < 400:
        out.append(
          fault(
            d,
            a + turn[q],
            a + turn[q + 4],
            "swings in the lane",
            f"5 turns of over 22 cm in {(turn[q + 4] - turn[q]) * DT:.0f} s, {np.ptp(m[turn[q] : turn[q + 4]]) * 100:.0f} cm in all, at "
            + f"{d.v[a + turn[q]] * MPH:.0f} mph",
            5,
            3,
          )
        )
        break
  pushed = d.on("lat_on") & d.on("steer_pressed") & ~d.signal & (d.v > 3)
  for a, b in runs(pushed, 8, gap=20):
    j = max(a - 4, 0)
    out.append(
      fault(
        d,
        a,
        b,
        "the driver steered",
        f"{(b - a) * DT:.1f} s at {d.v[j] * MPH:.0f} mph, {d.side[a:b].max():.1f} m/s² sideways; room to the lines before: "
        + f"left {d.room_l[j]:.1f} m, right {d.room_r[j]:.1f} m",
        3 + min((b - a) * DT / 2, 2) + 2 * (d.side[j] > 1.5),
        2 + 2 * (d.side[j] > 1.5),
      )
    )
  for a, b in runs(d.on("sat") & d.on("lat_on") & (d.v > 5), 10, gap=20):
    out.append(
      fault(
        d,
        a,
        b,
        "the steering is at its limit",
        f"{(b - a) * DT:.1f} s at {d.v[a] * MPH:.0f} mph, asked {np.abs(d.curv_want[a:b]).max() * 1000:.1f} per km, got {np.abs(d.curv[a:b]).max() * 1000:.1f}",
        4,
        5,
      )
    )
  return out


# the device


def turn_warnings(d):
  """Chimes for a tight turn that then never came: within the distance they gave, and 50 m"""
  wrong, all_ = [], 0
  radius = 1 / np.maximum(np.abs(d.curv), 1e-5)
  for t, kind, text in d.notes:
    if kind != "alert" or not text.startswith("tightTurn"):
      continue
    all_ += 1
    i = d.at(t)
    said = re.search(r"in (\d+) ft", text)
    reach = (float(said[1]) if said else 100.0) * 0.3048 + 50.0
    near = (d.dist[i:] - d.dist[i] < reach) & (d.v[i:] > 1.0)
    if near.any() and d.dist[-1] - d.dist[i] > reach and radius[i:][near].min() > 60.0:
      wrong.append((t, float(radius[i:][near].min())))
  if not wrong:
    return []
  i = d.at(wrong[0][0])
  where = ", ".join(f"{clock(t)} (tightest bend after it: {min(r, 9999):.0f} m radius)" for t, r in wrong[:12])
  return [fault(d, i, i, "tight turn warning for nothing", f"{len(wrong)} of {all_}: {where}", 2 + 0.6 * len(wrong), 1, times=len(wrong), of=all_)]


def messages(d):
  """Warnings on the screen, errors in the log, heat and missed pictures"""
  out, seen = [], {}
  for t, kind, text in d.notes:
    if kind == "alert" and text.split(" | ")[1].strip() and not any(q in text.split("|")[0] for q in QUIET):
      seen.setdefault(text.split(" | ")[0], []).append((t, text))
    if kind == "mark":
      what = re.search(r"kind = (\w+)", text)
      detail = re.search(r'detail = "([^"]*)"', text)
      if what and what[1] == "modeChanged":
        out.append(fault(d, d.at(t), d.at(t), "the driver changed the mode", detail[1] if detail else "", 4, 0))
      elif what and what[1] == "recordingIncomplete":  # the 3X writes that itself, once a minute: silent.py tells it
        continue
      elif what and what[1] != "bookmark":  # nobody pressed anything: the 3X saw it
        weight = 5 if what[1] == "hardBraking" else 8
        out.append(fault(d, d.at(t), d.at(t), "the 3X marked", f"{what[1]} {detail[1] if detail else ''}".strip(), weight, weight))
      elif what:
        out.append(fault(d, d.at(t), d.at(t), "marked by the driver", f"{what[1]} {detail[1] if detail else ''}", 9, 3))
  for name, all_ in seen.items():
    i = d.at(all_[0][0])
    say = " / ".join(x for x in all_[0][1].split(" | ")[1:3] if x)
    bad = any(w in name for w in ("mmediate", "oft", "steerSat", "canError", "commIssue", "Malfunction", "fcw", "ldw", "noEntry"))
    out.append(
      fault(
        d,
        i,
        i,
        "message",
        f"{len(all_)} times “{say}” ({name}) at " + ", ".join(clock(t) for t, _ in all_[:12]),
        1.5 + 0.35 * len(all_) + 2 * bad,
        4 * bad,
        times=len(all_),
      )
    )
  errors = {}
  for t, kind, text in d.notes:
    if kind == "log" and ('"ERROR"' in text or '"CRITICAL"' in text or '"error": true' in text):
      # what it says without numbers: they can be places or the car's own
      words = re.search(r'"msg(?:\$s)?": (?:"|\{"event": ")([^"]*)', text)
      errors.setdefault(re.sub(r"[-0-9.]{3,}|[0-9A-HJ-NPR-Z]{17}", "#", words[1] if words else "?")[:70], []).append(t)
  d.log_errors = {k: len(v) for k, v in sorted(errors.items(), key=lambda x: -len(x[1]))}
  heat = [json.loads(x) for _, k, x in d.notes if k == "device"]
  d.device = {
    "hottest": max((h["temp"] for h in heat), default=0),
    "states": sorted({h["state"] for h in heat}),
    "drop": float(d.drop.max()),
    "slow": float(np.percentile(d.exec, 99) * 1e3),
  }
  if d.device["drop"] > 3 or d.device["hottest"] > 95:
    out.append(
      fault(
        d,
        int(d.drop.argmax()),
        int(d.drop.argmax()),
        "the device is at its limit",
        f"{d.device['drop']:.0f}% of the pictures missed, {d.device['hottest']:.0f} °C",
        3,
        5,
      )
    )
  return out


def rolled(d):
  """Down to walking speed and on again without having stood, with nothing in the log that explains it: often a stop sign that the map lacks"""
  out = []
  for a, b in runs((d.v > 0.3) & (d.v < ROLL), 4, gap=10):
    i = a + int(d.v[a:b].argmin())
    before, after = slice(max(i - 200, 0), i), slice(i, i + 200)
    if (
      d.v[before].max(initial=0) < 6.0
      or d.v[after].max(initial=0) < 5.0
      or d.v[max(i - 100, 0) : i + 100].min() < 0.3
      or d.auto[max(i - 20, 0) : i + 1].mean() < 0.8
    ):
      continue
    if d.signal[i] or np.abs(d.curv[max(i - 40, 0) : i + 40]).max() > 1 / 25:  # a turn is taken that slowly
      continue
    if any(f["kind"] in ("was rolling through a stop sign", "did not stop at a stop sign") and abs(f["t"] - d.T[i]) < 6 for f in signs(d)):
      continue
    near = d.r1_on[i] > 0.5 and d.r1_d[i] < 15
    text = f"{d.v[i] * MPH:.1f} mph at the slowest, from {d.v[before].max() * MPH:.0f}; {ahead(d, i)}; the map had no sign there. Look at the pictures for one"
    out.append(fault(d, a, b, "slowed to a crawl and drove on", text, 4, 3 if near else 6, asked_by(d, i)))
  return out


def wheel(d):
  """The driver's own signs: a shake of the wheel means "I didn't like that", a nudge that the car wasn't where it belongs. d.hands comes from hands.py"""
  out = []
  for f in getattr(d, "hands", ()):
    i = d.at(f["t"])
    before = f"; {HANDS_BEFORE:.0f} s before it up to {f['sideways']:.1f} m/s² sideways"
    before += f", the steering at its limit for {f['full']:.1f} s" if f["full"] >= 0.3 else ""
    if f["kind"] == "shake":
      text = f"at {f['mph']} mph, back and forth {f['turns']} times within {f['seconds']:.1f} s{before}"
      out.append(fault(d, i, d.at(f["t"] + f["seconds"]), SHOOK, text, 10, 3, push=f["push"]))
    else:
      side = "left" if f["push"] > 0 else "right"
      felt = 3 + min(abs(f["push"]) / 150, 2) + (f["full"] >= 0.3)
      text = f"to the {side} at {f['mph']} mph for {f['seconds']:.1f} s{', in a bend' if f['bend'] else ''}{before}"
      out.append(fault(d, i, d.at(f["t"] + f["seconds"]), "the driver nudged the wheel", text, felt, 1 + 2 * (f["full"] >= 0.3), push=f["push"]))
  return out


def brake_ignored(d):
  """The brake has the last word (foot.py). Bryan, 2026-12-31: pressing it switches everything off, and nothing comes back by itself"""
  out = []
  for p in getattr(d, "feet", ()):
    i, j = d.at(p["t"]), d.at(p["end"])
    if p["push_s"] > 0.1:
      faster = f", and the car got {p['faster'] * MPH:.1f} mph faster" if p["faster"] > 0.1 else ""
      text = f"at {p['v'] * MPH:.0f} mph, for {p['push_s']:.1f} s: up to {p['push']:.0f}% torque for the cruise control, throttle {p['throttle']:.0f}%{faster}"
      out.append(fault(d, i, j, PUSHED, text, 9, 10, "the car was told 'cruise on'" if p["cruise_s"] > 0.1 else "not from our cruise messages"))
    if max(p["on_s"], p["cruise_s"], p["steers_s"]) > 0.5 or p["back"] is not None:
      did = [f"{what} for {p[k]:.1f} s" for k, what in (("on_s", "on"), ("cruise_s", "saying 'cruise on' to the car"), ("steers_s", "steering")) if p[k] > 0.5]
      did += [f"on or steering again {max(p['back'] - p['end'], 0):.1f} s after it, without a button"] if p["back"] is not None else []
      out.append(fault(d, i, j, "the brake didn't switch it off", f"at {p['v'] * MPH:.0f} mph: " + ", ".join(did), 5, 5))
  return out


PUSHED = "THE ENGINE PUSHED AGAINST THE BRAKE"
FINDERS = (brake_ignored, behind_cars, surges, gaps, stands, pedals, braking_for_nothing, too_slow, jerks, signs, rolled, lane, turn_warnings, wheel, messages)
ROLL = 2.7  # m/s, 6 mph
SHOOK = "the driver shook the wheel"
HANDS_BEFORE = 5.0  # s, as in hands.py
SHOOK_AT = 10.0  # s before a shake in which a fault is probably what the driver didn't like
# the left one says it better: the others within its time are the same event
SAME = {
  "took over behind a car": ("the driver braked", "too close", "jerk", "jolt at the end of a stop"),
  "late, hard stop behind a car": ("jerk", "brakes too hard for the car ahead"),
  "late, hard slowdown behind a car": ("jerk", "brakes too hard for the car ahead"),
  "brakes too hard for the car ahead": ("brakes for nothing",),
  "the driver started the car": ("the driver gave gas",),
  "was rolling through a stop sign": ("the driver braked", "the driver braked to turn"),
  "driving off at a stop sign": ("the driver braked", "the driver braked to turn"),
  "the driver steered": ("the driver nudged the wheel",),
}
OWN = ("the driver", "message")  # what the driver did is no cause of what the driver felt


def find(d):
  prepare(d)
  out = [f for finder in FINDERS for f in finder(d)]
  gone = set()
  for f in out:
    for g in out:
      before = 4.0 if g["kind"] == "brakes for nothing" else 1.5  # one braking for a car can begin before the car counts as slower
      if g["kind"] in SAME.get(f["kind"], ()) and f["t"] - before <= g["t"] <= f["end"] + 1:
        gone.add(id(g))
  out = sorted((f for f in out if id(f) not in gone), key=lambda f: f["t"])
  for shake in [f for f in out if f["kind"] == SHOOK]:
    blamed = [f for f in out if f is not shake and not f["kind"].startswith(OWN) and f["t"] <= shake["t"] and f["end"] > shake["t"] - SHOOK_AT]
    for f in blamed:
      f["felt"] = min(f["felt"] + 3.0, 10.0)
      f["text"] += f" (the driver shook the wheel {shake['t'] - f['t']:.0f} s later)"
    shake["cause"] = "just before: " + "; ".join(f"{f['at']} {f['kind']}" for f in blamed) if blamed else "nothing else found before it: see the pictures"
  return out


def gas_by_cause(d, found):
  """{what the car was doing: how often the driver pressed the gas then}. A press while it brakes says "too early" or "for nothing" """
  out = dict.fromkeys(
    ("while it braked for a stop or sign", "while it braked for a car", "while it braked on free road", "free road, no braking", "behind a car", "to start"), 0
  )
  for f in found:
    if f["kind"] == "the driver started the car":
      out["to start"] += 1
    elif f["kind"] == "the driver gave gas":
      j = max(d.at(f["t"]) - 2, 0)
      brakes, near = d.cmd_a[j] < -0.2, d.r1_on[j] > 0.5 and np.nan_to_num(d.gap_s[j], nan=0.0) < 3.5
      stop = REASONS[int(d.ap_reason[j])] in ("a stop", "a stop sign", "a junction")
      where = "a stop or sign" if stop else "a car" if near else ""
      out[
        f"while it braked for {where}"
        if brakes and where
        else "while it braked on free road"
        if brakes
        else "behind a car"
        if near
        else "free road, no braking"
      ] += 1
  return out


def score(d, found):
  """The drive in numbers that can be compared with other drives"""
  engaged = float(d.on("enabled").sum()) * DT / 60
  behind = float(((d.auto > 0.5) & d.on("r1_on") & (np.nan_to_num(d.true_d, nan=999) < 2 * d.wanted)).sum()) * DT / 60
  own = [r for r in d.slow_table if not r["took_over"]]
  full = [r for r in own if r["to"] < 0.5]
  starts = [r for r in d.stand_table if "wait" in r]
  count = lambda *kinds: sum(f["kind"].startswith(kinds) for f in found)  # noqa: E731
  median = lambda rows, k: round(float(np.median([r[k] for r in rows])), 2) if rows else None  # noqa: E731
  sec = d.sec[np.isfinite(d.sec)]
  return {
    "commit": d.info.get("commit", "")[:9],
    "minutes": round(len(d.T) * DT / 60, 1),
    "engaged_min": round(engaged, 1),
    "behind_car_min": round(behind, 1),
    "driver_brakes": count("the driver braked", "took over"),
    "driver_gas": count("the driver gave gas", "the driver started"),
    "gas_by_cause": gas_by_cause(d, found),
    "driver_steers": count("the driver steered"),
    "driver_shakes": count(SHOOK),
    "engine_against_brake": count(PUSHED) if hasattr(d, "feet") else None,
    "brake_not_off": count("the brake didn't switch it off") if hasattr(d, "feet") else None,
    "driver_nudges": sum(f["kind"] == "nudge" for f in getattr(d, "hands", ())),
    "stops_behind_cars": len(full),
    "stop_hardest_median": median(full, "hardest"),
    "stop_hardest_worst": max((r["hardest"] for r in full), default=None),
    "stop_fair_median": median(full, "fair"),
    "stop_ttc_least": min((r["ttc"] for r in own), default=None),
    "end_jolt_median": median([r for r in d.stand_table if r["ours"]], "nod"),
    "starts_behind_cars": len(starts),
    "starts_by_foot_pct": round(100 * float(np.mean([np.isfinite(r["foot"]) for r in starts]))) if starts else None,
    "gap_median_s": round(float(np.median(sec)), 2) if len(sec) else None,
    "gap_p10_s": round(float(np.percentile(sec, 10)), 2) if len(sec) else None,
    "brakes_for_nothing": count("brakes for nothing", "brakes too hard"),
    "too_slow_s": round(sum(f["end"] - f["t"] for f in found if f["kind"] == "slower than set for no reason")),
    "jerks": count("jerk"),
    "line_touches": count("over the", "on the"),
    "swings": count("swings"),
    "signs_missed": count("did not stop", "was rolling"),
    "hottest_c": d.device["hottest"],
    "drop_pct": round(d.device["drop"], 1),
  }
