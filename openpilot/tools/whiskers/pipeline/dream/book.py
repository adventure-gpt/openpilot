"""What the flywheel knows, in ~/whiskers-lab/dream/dream.db: scored drives, their moments, tickets, ratings, trials and who approved what.

Separate from the pipeline's drives.db: that one is made anew from the logs whenever its detectors change, and this one has what people said and
what was tried. Drives and moments are made anew here too. Tickets, ratings, trials and approvals never are.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from openpilot.tools.whiskers.pipeline import hosts
from openpilot.tools.whiskers.pipeline.dream import HOME, moments, places, score
from openpilot.tools.whiskers.pipeline.facts import DT

SCHEMA = """
create table if not exists drives(drive text primary key, started real, km real, engaged_km real, version text, branch text, total int, card text, base text,
  numbers text, map text, driver text, source text);
create table if not exists moments(id integer primary key, drive text, minute int, second real, t real, length real, kind text, part text, severity real,
  who text, facts text, near text);
create index if not exists moments_drive on moments(drive, t);
create index if not exists moments_kind on moments(kind, severity);
create table if not exists tickets(id integer primary key, key text unique, kind text, part text, title text, state text, priority real, opened real,
  changed real, source text, facts text, note text);
create table if not exists ratings(id integer primary key, at real, drive text, t real, about text, said text, by text, note text);
create table if not exists trials(id integer primary key, at real, name text, state text, before text, after text, windows text, result text, verdict text,
  tickets text, folder text);
create table if not exists approvals(id integer primary key, at real, trial int, commit_ text, params text, by text, said text, note text);
create table if not exists runs(id integer primary key, at real, what text, seconds real, ok int, note text);
"""


def now() -> float:
  return time.time()  # noqa: TID251 - a date


def connect(path: Path | None = None) -> sqlite3.Connection:
  path = path or HOME / "dream.db"
  path.parent.mkdir(parents=True, exist_ok=True)
  db = sqlite3.connect(path, timeout=30, check_same_thread=False)
  db.executescript(SCHEMA)
  db.row_factory = sqlite3.Row
  return db


def rows(db: sqlite3.Connection, sql: str, *values) -> list[dict]:
  """With every column of JSON read."""
  out = []
  for r in db.execute(sql, values):
    row = dict(r)
    for k in ("card", "base", "numbers", "facts", "before", "after", "windows", "result", "tickets", "params"):
      if isinstance(row.get(k), str):
        row[k] = json.loads(row[k])
    out.append(row)
  return out


def note_run(db: sqlite3.Connection, what: str, start: float, ok: bool, note: str = "") -> None:
  with db:
    db.execute("insert into runs(at,what,seconds,ok,note) values(?,?,?,?,?)", (start, what, round(now() - start, 1), int(ok), note[:2000]))


def drivers(pipeline_db: Path | None = None) -> dict[str, str]:
  """Who drove, as somebody said with `pipeline label`. Never guessed."""
  path = pipeline_db or hosts.HOME / "drives.db"
  try:
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
      return dict(db.execute("select drive, driver from labels"))
    finally:
      db.close()
  except sqlite3.Error:
    return {}


def look(db: sqlite3.Connection, signals: Path | None = None, everything: bool = False, say=print) -> list[str]:
  """Scores the drives that are new or changed. Returns their names."""
  signals = signals or hosts.HOME / "signals"
  done, seen = [], places.truth()
  for folder in sorted(p for p in signals.iterdir() if p.is_dir()) if signals.is_dir() else []:
    source = json.dumps(
      [
        score.VERSION,
        moments.VERSION,
        places.VERSION,
        sum(1 for _ in folder.glob("*.npz")),
        max((p.stat().st_mtime_ns for p in folder.glob("*.npz")), default=0),
      ]
    )
    source += json.dumps(seen.get(folder.name[:8], []))
    old = db.execute("select source from drives where drive=?", (folder.name,)).fetchone()
    if old and old["source"] == source and not everything:
      continue
    if (made := score.prepare(folder, folder.name)) is None:
      continue
    s, known, changes, abouts = made
    found = moments.find(s, known["crossings"], changes)
    numbers, base = score.measure(s, found, known["crossings"])
    card = score.card(numbers, base)
    first = int(s.slot[0])
    starts = sorted((about["first"] // 100_000_000 - first, about["minute"]) for about in abouts)
    info = {k: x for about in abouts for k, x in about["info"].items()}
    clock = s.gps_time - score.np.arange(s.n) * DT
    started = float(score.np.nanmedian(clock)) if score.np.isfinite(clock).any() else None
    v = score.np.nan_to_num(s.v)
    with db:
      db.execute("delete from drives where drive=?", (folder.name,))
      db.execute("delete from moments where drive=?", (folder.name,))
      db.execute(
        "insert into drives values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
          folder.name,
          started,
          round(float(v.sum() * DT / 1000), 2),
          round(float((v * s.on("enabled")).sum() * DT / 1000), 2),
          info.get("commit", ""),
          info.get("branch", ""),
          card["total"],
          json.dumps(card),
          json.dumps(base),
          json.dumps(numbers),
          known["source"],
          None,
          source,
        ),
      )
      for e in found:
        at, minute = max((x for x in starts if x[0] <= e["a"]), default=starts[0])
        near = moments.what_was_there(s, e["a"], min(e["b"], s.n - 1)) if e["kind"] in ("rolled_stop", "takeover") else None
        db.execute(
          "insert into moments(drive,minute,second,t,length,kind,part,severity,who,facts,near) values(?,?,?,?,?,?,?,?,?,?,?)",
          (
            folder.name,
            minute,
            round((e["a"] - at) * DT, 1),
            round(e["a"] * DT, 1),
            round((e["b"] - e["a"]) * DT, 1),
            e["kind"],
            moments.KINDS[e["kind"]][0],
            e["severity"],
            e["who"],
            json.dumps(e["facts"]),
            near,
          ),
        )
    done.append(folder.name)
    say(f"{folder.name}: {'score ' + str(card['total']) if card['total'] is not None else 'too short for a score'}, {len(found)} moments")
  for drive, who in drivers().items():
    with db:
      db.execute("update drives set driver=? where drive=?", (who, drive))
  return done


def together(db: sqlite3.Connection, version: str | None = None) -> dict:
  """One card for all drives, or for those with one version of the software."""
  found = rows(db, "select numbers, base from drives where engaged_km>0" + (" and version like ?" if version else ""), *([f"{version}%"] if version else []))
  return score.pooled([(r["numbers"], r["base"]) for r in found])
