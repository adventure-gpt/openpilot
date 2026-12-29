"""Everything known about the drives, in one SQLite file on this computer: ~/whiskers-lab/pipeline/drives.db.

  drives   one row a drive          minutes  one row a minute, "facts" is JSON      events   one row for each thing that happened, "facts" is JSON
  settings what each drive ran with     trips, names: habits.py          labels   who drove, as somebody said. Never guessed
  private  drivers whose drives stay on this computer, and out of every list that isn't about them

drives, minutes, events and settings are made anew from the signals whenever the detectors change. Labels, names and private are people's, and are never
overwritten.
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from pathlib import Path

from openpilot.tools.whiskers.pipeline import hosts

SCHEMA = """
create table if not exists drives(drive text primary key, started real, minutes int, km real, engaged_km real, log text, version text, branch text, op_long int,
  facts text, detectors int, source text);
create table if not exists minutes(drive text, minute int, log text, whole int, facts text, primary key(drive, minute));
create table if not exists events(id integer primary key, drive text, minute int, second real, t real, length real, kind text, severity real, who text,
  facts text, lat real, lon real);
create index if not exists events_kind on events(kind, severity);
create index if not exists events_drive on events(drive, t);
create table if not exists settings(drive text, name text, value text, primary key(drive, name));
create table if not exists labels(drive text primary key, driver text, note text);
create table if not exists private(driver text primary key);
create table if not exists trips(id text primary key, drive text, start real, stop real, km real, line text, partial int, source text);
create table if not exists names(name text primary key, lat real, lon real);
"""
VERSION = 2  # of the tables that are made anew from the signals
PRIVATE = {("trips", "line"), ("names", "lat"), ("names", "lon"), ("events", "lat"), ("events", "lon")}


def connect(path: Path | None = None, read_only: bool = False) -> sqlite3.Connection:
  path = path or hosts.HOME / "drives.db"
  if read_only:
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
  else:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    if db.execute("pragma user_version").fetchone()[0] != VERSION:
      db.executescript("".join(f"drop table if exists {t};" for t in ("drives", "minutes", "events", "settings")) + f"pragma user_version={VERSION}")
    db.executescript(SCHEMA)
  db.row_factory = sqlite3.Row
  return db


def _hide(action, table, column, *_):
  return sqlite3.SQLITE_IGNORE if action == sqlite3.SQLITE_READ and (table, column) in PRIVATE else sqlite3.SQLITE_OK


def query(db: sqlite3.Connection, sql: str, places: bool = False, values=()) -> list[dict]:
  """Without places, SQLite itself answers null for every column that says where, whatever the query calls it: agents' words may leave this computer."""
  db.set_authorizer(None if places else _hide)
  try:
    return [dict(r) for r in db.execute(sql, values).fetchall()]
  finally:
    db.set_authorizer(None)


def as_text(rows: list[dict], form: str) -> str:
  if form == "json":
    return json.dumps(rows, indent=1)
  flat = [{k: json.dumps(v) if isinstance(v, dict) else v for k, v in row.items()} for row in rows]
  if not flat:
    return "nothing"
  if form == "csv":
    out = io.StringIO()
    writer = csv.DictWriter(out, flat[0].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(flat)
    return out.getvalue().rstrip()
  return "\n".join("  ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in row.items()) for row in flat)
