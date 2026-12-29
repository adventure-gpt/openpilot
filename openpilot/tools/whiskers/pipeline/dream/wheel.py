"""One turn of the flywheel, every night by itself or when somebody asks: new drives in, scored, tickets opened, candidates tried, a report written.

What it never does: change the 3X, approve, install, push, or begin work with Claude that costs money, unless somebody gave it a budget for that
(`pipeline dream watch --fix-budget`). It waits while the game runs, and every part that fails is in the report, and doesn't keep the others from running.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import subprocess
import time
import traceback
from datetime import datetime
from pathlib import Path

from openpilot.tools.whiskers.pipeline import gate, hosts
from openpilot.tools.whiskers.pipeline.dream import HOME, book, evidence, moments, places, profile, runner, score, tickets, trial

REPORTS = HOME / "reports"
CHOICES = HOME / "candidates.json"
LOCK = HOME / "running.lock"
CLIPS_PER_TICKET = 6
MOST_TRIALS = 4  # in one turn


def candidates() -> dict:
  """{"watch": [{"ref", "params", "tickets"}], "fix_budget": dollars, "audit": branch}: what somebody wants to have tried on every new drive."""
  try:
    known = json.loads(CHOICES.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    known = {}
  return {"watch": [], "fix_budget": 0.0, "audit": "whiskerspilot-premium-audit"} | known


def keep(known: dict) -> None:
  CHOICES.parent.mkdir(parents=True, exist_ok=True)
  partial = CHOICES.with_suffix(".partial")
  partial.write_text(json.dumps(known, indent=1), encoding="utf-8")
  partial.replace(CHOICES)


class Busy(Exception):
  pass


class Lock:
  """One turn or trial at a time. The system holds it, so it ends with its process, also when that was killed."""

  def __enter__(self):
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    self.file = open(LOCK, "a+")
    try:
      if sys.platform == "win32":
        import msvcrt

        self.file.seek(0)
        msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
      else:
        import fcntl

        fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
      self.file.close()
      raise Busy("another turn or trial is running") from None
    return self

  def __exit__(self, *_):
    self.file.close()


def wait_for_game(until: float, say=print) -> bool:
  """False if it still runs at that time."""
  told = False
  while gate.gaming():
    if time.monotonic() > until:
      return False
    if not told:
      say("the game is running, so this waits")
      told = True
    time.sleep(60)
  return True


def tried(db: sqlite3.Connection, before: str, after: str, params: dict, with_map: bool = False) -> bool:
  """Whether this was tried on all the drives that there are now, and with the map that this version has in the car."""
  newest = db.execute("select max(drive) from drives where engaged_km > 0.5").fetchone()[0]
  for t in book.rows(db, "select * from trials order by id desc"):
    if t["before"]["commit"] == before and t["after"]["commit"] == after and t["after"]["params"] == params:
      knew = not with_map or t["result"].get("map", [False, False])[1]
      return knew and (t["result"].get("newest") or "") >= (newest or "")
  return False


def turn(
  db: sqlite3.Connection, use_3x: bool = True, collect_first: bool = True, trials: bool = True, minutes: float = 300, where: str | None = None, say=print
) -> Path:
  """Everything, once. Returns the report."""
  start, end = book.now(), time.monotonic() + minutes * 60
  done: dict = {"new": [], "opened": [], "trials": [], "problems": [], "clips": 0}

  def part(name: str, do):
    try:
      return do()
    except (Exception, SystemExit) as e:
      done["problems"].append(f"{name}: {type(e).__name__}: {str(e)[:300]}")
      say(done["problems"][-1])
      (HOME / "last-problem.txt").write_text(traceback.format_exc(), encoding="utf-8")
      return None

  with Lock():
    if collect_first:
      part("getting new drives", lambda: _collect(use_3x, say))
    part("getting the newest branches", fetch)
    part("what the audit saw", lambda: places.fetch_truth(candidates()["audit"]))
    before = {row["drive"] for row in db.execute("select drive from drives")}
    done["new"] = [d for d in part("scoring", lambda: book.look(db, say=say)) or [] if d not in before]
    done["seeds"] = part("the audit's findings", lambda: tickets.import_seeds(db)) or 0
    done["opened"] = part("tickets", lambda: tickets.update(db)) or []
    done["clips"] = part("video", lambda: clips(db, end)) or 0
    done["profile"] = part("comfort profile", lambda: profile.learn(db)) or {}
    if trials:
      known = candidates()
      for c in known["watch"][:MOST_TRIALS]:
        left = (end - time.monotonic()) / 60
        if left < 10:
          done["problems"].append(f"no time left to try {c['ref']}")
          continue
        made = part(f"trying {c['ref']}", lambda c=c, left=left: try_one(db, c, left, where, say))
        if made is not None:
          done["trials"].append(made)
      if known["fix_budget"] > 0:
        made = part("a fix by Claude", lambda: fix_next(db, known["fix_budget"], say))
        if made:
          done["trials"].append(made)
    path = part("the report", lambda: write_report(db, start, done))
    book.note_run(db, "turn", start, not done["problems"], "; ".join(done["problems"]))
  say(f"report: {path}")
  return path


def fetch() -> None:
  subprocess.run(["git", "fetch", "-q", "origin"], cwd=hosts.REPO, check=True, timeout=300, capture_output=True, creationflags=hosts.NO_WINDOW)


def _collect(use_3x: bool, say) -> None:
  from openpilot.tools.whiskers.pipeline import collect

  collect.collect(use_3x=use_3x, jobs=2, say=say)


def try_one(db: sqlite3.Connection, c: dict, minutes: float, where: str | None, say) -> dict | None:
  after, before = runner.commit_of(c["ref"]), trial.installed(db)
  if after == before and not c.get("params"):
    say(f"{c['ref']} is what the car has")
    return None
  if tried(db, before, after, c.get("params") or {}, any(p.map_for(after) for p in runner.places(where))):
    say(f"{c['ref']} was tried on these drives already")
    return None
  return trial.run(db, c["ref"], c.get("tickets") or None, c.get("params") or None, where=where, minutes=minutes, say=say)


def clips(db: sqlite3.Connection, end: float) -> int:
  """Video of the worst moments of every open ticket, so that the page has them at once."""
  count = 0
  for t in tickets.listing(db):
    for m in tickets.of(db, t["key"])[:CLIPS_PER_TICKET]:
      if time.monotonic() > end:
        return count
      count += evidence.clip(m["drive"], m["minute"], m["second"]) is not None
  return count


# *** Claude works on a ticket ***
def goal_of(db: sqlite3.Connection, ticket: dict) -> tuple[str, list[str], str]:
  """(what to do, how one can tell that it is done, the evidence) for pipeline/agents.py. No places in it."""
  kind = ticket["key"]
  measures = [score.MEASURES[n].words for n in tickets.SPLIT[kind][3]]
  goal = (
    f"Fix this problem of WhiskersPilot's driving, seen on real drives: {ticket['title']}.\n"
    + "Find the cause in what decides about speed or steering, and fix that for every road, not for these places. Put new behavior behind a setting of its own "
    + "(openpilot/whiskers/features.py) when somebody could want to do without it. Don't touch panda, driver monitoring or anything about comma's servers."
  )
  accept = [
    f"`python -m openpilot.tools.whiskers.pipeline dream trial HEAD --ticket {kind}` from your worktree says win. "
    + "It replays the recorded drives with your version",
    f"these don't get worse in that trial, beyond its noise: anything but {', '.join(measures) or 'the ticket itself'}",
    "unit tests with real cereal messages for what you changed",
  ]
  lines = []
  for m in tickets.of(db, kind)[:10]:
    lines.append(f"- {m['drive']} minute {m['minute']} second {m['second']}: {moments.KINDS[m['kind']][1]}, {json.dumps(m['facts'])}")
  for a in ticket["facts"].get("audit", [])[:5]:
    lines.append(f"- audit {a['id']}: {a['what']}")
  return goal, accept, "\n".join(lines)


def fix(db: sqlite3.Connection, ident: int, budget: float, say=print) -> dict:
  """A branch from Claude for one ticket, then a trial of it. It costs up to the budget, in dollars."""
  from openpilot.tools.whiskers.pipeline import agents

  found = book.rows(db, "select * from tickets where id=?", ident)
  if not found or found[0]["key"] not in tickets.SPLIT:
    raise ValueError(f"no ticket {ident} that Claude can work on")
  ticket = found[0]
  name = re.sub(r"[^a-z0-9]+", "-", f"fix-{ticket['key']}".lower()).strip("-")[:30]
  goal, accept, lines = goal_of(db, ticket)
  if not agents.path(name).exists():
    agents.new(name, goal, accept, lines, base=trial.installed(db))
  tickets.set_state(db, ident, "trying", branch=f"whiskerspilot-{name}")
  agents.run(name, budget, say)
  return trial.run(db, f"whiskerspilot-{name}", [ticket["key"]], say=say)


def fix_next(db: sqlite3.Connection, budget: float, say) -> dict | None:
  """The most important ticket that a replay can judge and that nobody works on."""
  for t in tickets.listing(db):
    if t["state"] == "open" and t["key"] in tickets.SPLIT and tickets.SPLIT[t["key"]][4]:
      return fix(db, t["id"], budget, say)
  return None


# *** the report ***
def points(total: int | None) -> str:
  return "too short" if total is None else str(total)


def write_report(db: sqlite3.Connection, start: float, done: dict) -> Path:
  when = datetime.fromtimestamp(start)
  out = [f"# Dream Drive, {when:%Y-%m-%d %H:%M}", ""]
  out += [f"- **Problem**: {p}" for p in done["problems"]]
  new = book.rows(db, "select * from drives order by drive desc")
  scored = [d for d in new if d["total"] is not None]
  if scored:
    out += [f"Last scored drive {scored[0]['drive'][:8]}: **{scored[0]['total']}** of 100. All drives together: **{book.together(db)['total']}**.", ""]
  out += ["## Drives", "", "| drive | km with WhiskersPilot | version | score |", "|---|---:|---|---:|"]
  out += [f"| {d['drive'][:8]}{' (new)' if d['drive'] in done['new'] else ''} | {d['engaged_km']} | {d['version'][:9]} | {points(d['total'])} |" for d in new]
  out += ["", "## All drives together", ""] + [f"    {line}" for line in score.lines(book.together(db))]
  out += ["", "## Open tickets, the most important first", ""]
  for t in tickets.listing(db):
    f = t["facts"]
    out.append(f"- **#{t['id']} {t['title']}** ({t['state']}): {f['moments']} moments on {f['drives']} drives{', new' if t['key'] in done['opened'] else ''}")
    for m in tickets.of(db, t["key"])[:3]:
      out.append(f"  - {m['drive'][:8]} {m['minute']}:{m['second']:04.1f}, severity {m['severity']}: {moments.say(m['facts'])}")
  out += ["", "## Trials", ""]
  for t in done["trials"]:
    out += ["", *("#" + line if line.startswith("#") else line for line in trial.report(db, t["id"]))]
  if not done["trials"]:
    out.append("None in this turn.")
  out += ["", "## Comfort profile", ""] + [f"    {line}" for line in profile.lines(done.get("profile") or {})]
  out += ["", "Everything here comes from recordings and replays on a computer. Nothing was changed in the car."]
  REPORTS.mkdir(parents=True, exist_ok=True)
  path = REPORTS / f"{when:%Y-%m-%d-%H%M}.md"
  path.write_text("\n".join(out), encoding="utf-8")
  return path
