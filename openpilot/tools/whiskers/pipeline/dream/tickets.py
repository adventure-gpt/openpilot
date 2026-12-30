"""Tickets: one for each kind of problem, opened by the drives themselves, by the audit, or by somebody who marked or rated something.

A ticket is about a kind of problem and not about one place, because that is what a fix is for. Its moments are the evidence, the worst first.
States: open, trying (a trial of a fix runs or lost), won (a fix won, waits for a person), approved, installed, fixed (later drives show it gone),
parked (somebody said to leave it). Nothing here changes the car.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from openpilot.tools.whiskers.pipeline.dream import HOME, book, moments

# key: (kind, title, condition on the facts, the measures of score.py that a fix has to move, whether a replay of the recording can judge it)
SPLIT = {
  "over_line-inside": ("over_line", "Cuts the inside line in curves", lambda f: f.get("road") == "inside of a curve", ("over_line", "near_line"), True),
  "over_line-outside": (
    "over_line",
    "Drifts over the outside line in curves",
    lambda f: f.get("road") == "outside of a curve",
    ("over_line", "near_line"),
    True,
  ),
  "over_line-straight": ("over_line", "Over the line on a straight road", lambda f: f.get("road") == "straight", ("over_line", "near_line"), True),
  "late_brake-car": (
    "late_brake",
    "Brakes too late behind a car that slows or stands",
    lambda f: f.get("stopped_for") == "car",
    ("late_brake", "stops_alone"),
    False,
  ),
  "late_brake-sign": (
    "late_brake",
    "Doesn't brake enough for stop signs and lights",
    lambda f: f.get("stopped_for") != "car",
    ("late_brake", "stops_alone"),
    True,
  ),
  "rolled_stop": ("rolled_stop", "Rolls through stops", None, ("rolled", "stops_alone"), True),
  "ran_stop": ("ran_stop", "Doesn't stop at stop signs", None, ("signs_run",), True),
  "false_brake": ("false_brake", "Slows down with no reason in sight", None, ("false_brake",), True),
  "hard_brake": ("hard_brake", "Brakes hard", None, ("hard_brake", "stop_effort"), True),
  "light_doubt": ("light_doubt", "Passes lights while its model wants to stop", None, ("light_doubt",), True),
  "curve_fast": ("curve_fast", "Takes curves too fast", None, ("curve_side", "curve_fast"), True),
  "under_speed": ("under_speed", "Slower than set on a clear road", None, ("under",), True),
  "slow_go": ("slow_go", "Doesn't start by itself after a stop", None, ("slow_go",), False),
  "abrupt": ("abrupt", "Sudden changes of acceleration", None, ("jerk", "abrupt"), True),
  "swerve": ("swerve", "Abrupt steering", None, ("side_jerk", "swerve"), True),
  "following": ("closing_fast", "Comes up fast on cars ahead", None, ("closing",), False),
  "close": ("close_following", "Too close behind cars", None, ("gap",), False),
  "over_limit": ("over_limit", "Well over the speed limit of the map", None, ("speeding",), False),
  "steer_help": ("steer_help", "The driver has to steer against it", None, ("steer_help",), False),
  "takeover": ("takeover", "The driver takes over, and no detector says why", lambda f: f.get("then") == "drove on", ("takeovers",), False),
  "warning": ("warning", "Collision warnings and emergency braking", None, (), False),
}
# about cars ahead, which a replay leaves where they were. WhiskersSim rebuilds the car ahead, so there an earlier or later braking counts
SIMULATED = ("late_brake-car", "following")
STATES = ("open", "trying", "won", "approved", "installed", "fixed", "parked")
SEEDS = HOME / "seeds"
SEED_KINDS = {
  "false_brake": "false_brake",
  "rolling_stop": "rolled_stop",
  "missed_stop": "ran_stop",
  "under_speed": "under_speed",
  "over_line": "over_line-inside",
  "turn_cut": "over_line-inside",
  "curve_fast": "curve_fast",
  "late_brake": "late_brake-sign",
  "jerk": "abrupt",
  "close_following": "close",
  "closing_fast": "following",
}
GONE_AFTER_KM = 30.0  # engaged, on a version that has the fix


def of(db: sqlite3.Connection, key: str, drive: str | None = None, version: str | None = None) -> list[dict]:
  """A ticket's moments, the worst first."""
  if key not in SPLIT:
    if key.startswith("marked:"):
      drive, t = key[7:].rsplit("@", 1)
      return book.rows(db, "select * from moments where drive=? and t between ? and ? and kind='marked'", drive, float(t) - 0.2, float(t) + 0.2)
    return []
  kind, _, fits, _, _ = SPLIT[key]
  found = book.rows(
    db,
    "select m.*, d.version from moments m join drives d on d.drive=m.drive where kind=? and (? is null or m.drive=?) and (? is null or d.version like ?) "
    + "order by severity desc, m.drive, t",
    kind,
    drive,
    drive,
    version,
    f"{version}%",
  )
  fine = {(r["drive"], round(r["t"])) for r in db.execute("select drive, t from ratings where said='not a problem'")}
  # a sign that the driver themselves rolled past is the driver's, and what somebody called fine is fine
  return [
    m
    for m in found
    if (fits is None or fits(m["facts"])) and (m["who"] != "driver" or kind in ("takeover", "steer_help", "marked")) and (m["drive"], round(m["t"])) not in fine
  ]


def who_judges(ticket: dict) -> str:
  if ticket["facts"].get("replay_can_judge"):
    return "A replay of the drives can judge a fix."
  if ticket["key"] in SIMULATED:
    return "A replay can't judge a fix, because the car ahead drives as it did. WhiskersSim can try one: see DREAM-DRIVE.md. New drives have the last word."
  return "Only new drives can show whether a fix works."


def update(db: sqlite3.Connection) -> list[str]:
  """Opens tickets for what the drives show, and says how things stand on those that exist. Returns the new ones."""
  km = db.execute("select sum(engaged_km) from drives").fetchone()[0] or 0.0
  opened = []
  for key, (_kind, title, _fits, measures, closed) in SPLIT.items():
    found = of(db, key)
    old = db.execute("select * from tickets where key=?", (key,)).fetchone()
    if not found and (old is None or _forget(db, old)):
      continue
    if old is None and sum(m["severity"] for m in found) < 3 and _kind not in ("warning", "ran_stop", "light_doubt"):
      continue  # one mild moment isn't a problem yet
    facts = {
      "moments": len(found),
      "drives": len({m["drive"] for m in found}),
      "worst": max((m["severity"] for m in found), default=0),
      "per_10_km": round(10 * len(found) / km, 2) if km else None,
      "measures": list(measures),
      "replay_can_judge": closed,
      "versions": sorted({m["version"][:9] for m in found if m["version"]}),
    }
    priority = round(sum(m["severity"] ** 1.5 for m in found) / max(km, 10) * 10, 2)
    _write(db, key, _kind, moments.KINDS[_kind][0], title, priority, "drives", facts, old, opened)
  marked = book.rows(db, "select * from moments where kind='marked'")
  still = {f"marked:{m['drive']}@{m['t']}" for m in marked}
  for old in db.execute("select * from tickets where kind='marked'").fetchall():
    if old["key"] not in still:
      _forget(db, old)
  for m in marked:
    key = f"marked:{m['drive']}@{m['t']}"
    if db.execute("select 1 from tickets where key=?", (key,)).fetchone() is None:
      others = book.rows(
        db,
        "select kind, severity, t from moments where drive=? and t between ? and ? and kind!='marked' order by severity desc",
        m["drive"],
        m["t"] - 15,
        m["t"] + 3,
      )
      title = f"Marked in the car, {moments.KINDS[others[0]['kind']][1].lower()}" if others else "Marked in the car, nothing found there"
      facts = {"moments": 1, "drives": 1, "worst": 3, "near": others[:5], "measures": [], "replay_can_judge": False, "text": m["facts"].get("text", "")}
      _write(db, key, "marked", "marked", title, 1.0 + (0.5 if not others else 0), "driver", facts, None, opened)
  settle(db)
  return opened


def _forget(db: sqlite3.Connection, ticket: sqlite3.Row) -> bool:
  """A ticket that nobody touched, and that no drive shows any more since the detectors learned better."""
  if ticket["state"] != "open" or ticket["note"] or json.loads(ticket["facts"]).keys() & {"audit", "trial", "fix"}:
    return False
  with db:
    db.execute("delete from tickets where key=?", (ticket["key"],))
  return True


def _write(db, key, kind, part, title, priority, source, facts, old, opened) -> None:
  with db:
    if old is None:
      db.execute(
        "insert into tickets(key,kind,part,title,state,priority,opened,changed,source,facts,note) values(?,?,?,?,'open',?,?,?,?,?,'')",
        (key, kind, part, title, priority, book.now(), book.now(), source, json.dumps(facts)),
      )
      opened.append(key)
    else:
      facts = {k: x for k, x in json.loads(old["facts"]).items() if k in ("audit", "since_km", "since", "fix", "trial")} | facts
      db.execute("update tickets set priority=?, facts=?, title=? where key=?", (priority, json.dumps(facts), title, key))


def settle(db: sqlite3.Connection) -> None:
  """For what was installed: do later drives still show it?"""
  for ticket in book.rows(db, "select * from tickets where state in ('installed','fixed')"):
    fix = ticket["facts"].get("fix")
    if not fix or ticket["key"] not in SPLIT:
      continue
    since = db.execute("select sum(engaged_km) from drives where version like ?", (f"{fix[:9]}%",)).fetchone()[0] or 0.0
    left = len(of(db, ticket["key"], version=fix[:9]))
    before = ticket["facts"].get("per_10_km_before") or ticket["facts"].get("per_10_km") or 0
    state = ticket["state"]
    if since >= GONE_AFTER_KM:
      state = "fixed" if 10 * left / since < 0.3 * before else "open"
    facts = ticket["facts"] | {"since_km": round(since, 1), "since": left}
    with db:
      db.execute("update tickets set state=?, facts=? where id=?", (state, json.dumps(facts), ticket["id"]))


def set_state(db: sqlite3.Connection, ident: int, state: str, note: str = "", **facts) -> None:
  if state not in STATES:
    raise ValueError(f"a ticket is one of {', '.join(STATES)}")
  row = db.execute("select facts, note from tickets where id=?", (ident,)).fetchone()
  if row is None:
    raise ValueError(f"no ticket {ident}")
  with db:
    db.execute(
      "update tickets set state=?, changed=?, facts=?, note=? where id=?",
      (state, book.now(), json.dumps(json.loads(row["facts"]) | facts), note or row["note"], ident),
    )


def import_seeds(db: sqlite3.Connection, folder: Path | None = None) -> int:
  """The independent audit's findings, from audit.json. They join the ticket of their kind, or open one of their own. Returns how many are new."""
  path = (folder or SEEDS) / "audit.json"
  try:
    findings = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    return 0
  count = 0
  for f in findings if isinstance(findings, list) else []:
    if not isinstance(f, dict) or not f.get("id") or not f.get("what") or f.get("verdict", "fail") == "pass":
      continue
    key = SEED_KINDS.get(str(f.get("kind")), f"audit:{f['id']}")
    entry = {k: f[k] for k in ("id", "kind", "drive", "at", "severity", "what", "verdict", "requirement", "commit") if f.get(k) is not None}
    old = db.execute("select * from tickets where key=?", (key,)).fetchone()
    known = json.loads(old["facts"]).get("audit", []) if old else []
    if any(k["id"] == f["id"] for k in known):
      continue
    count += 1
    severity = float(f.get("severity") or 3)
    with db:
      if old:
        facts = json.loads(old["facts"]) | {"audit": [*known, entry]}
        db.execute("update tickets set facts=?, changed=? where key=?", (json.dumps(facts), book.now(), key))
      else:
        kind, title, _, measures, closed = SPLIT.get(key, (str(f.get("kind") or "other"), str(f["what"])[:120], None, (), False))
        facts = {"moments": 0, "drives": 0, "worst": severity, "measures": list(measures), "replay_can_judge": closed, "audit": [entry]}
        db.execute(
          "insert into tickets(key,kind,part,title,state,priority,opened,changed,source,facts,note) values(?,?,?,?,'open',?,?,?,'audit',?,'')",
          (key, kind, moments.KINDS.get(kind, ("audit",))[0], title, severity, book.now(), book.now(), json.dumps(facts)),
        )
  return count


def listing(db: sqlite3.Connection, everything: bool = False) -> list[dict]:
  return book.rows(db, f"select * from tickets {'' if everything else "where state not in ('fixed','parked')"} order by kind='marked', priority desc, id")
