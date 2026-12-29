"""The one door between a trial and the car: a person says yes to one exact commit, and a person installs it while the car is parked.

Nothing in the flywheel calls install(). The nightly job, the page and Claude can't: it needs a terminal with somebody at it, who types the commit.
approve() is for people too. It is bound to the commit and the settings that were tried, so a branch that has moved on since needs a new trial.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys

from openpilot.tools.whiskers.pipeline import collect, gate, hosts
from openpilot.tools.whiskers.pipeline.dream import book, tickets

# Claude Code sets these for everything that it starts, and so do the flywheel's own jobs
AGENTS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_JOB_DIR", "DREAM_UNATTENDED")


class Refused(Exception):
  pass


def person_here() -> None:
  if any(os.environ.get(name) for name in AGENTS):
    raise Refused("only a person can do this, in a terminal of their own")
  if not (sys.stdin and sys.stdin.isatty() and sys.stdout.isatty()):
    raise Refused("this needs a terminal with somebody at it")


def trial_of(db: sqlite3.Connection, ident: int) -> dict:
  found = book.rows(db, "select * from trials where id=?", ident)
  if not found:
    raise Refused(f"no trial {ident}")
  return found[0]


def approve(db: sqlite3.Connection, ident: int, typed: str, by: str, note: str = "") -> dict:
  """typed: the first seven letters of the commit, or more. Whoever calls this has made sure that a person typed it."""
  trial = trial_of(db, ident)
  commit = trial["after"]["commit"]
  if trial["verdict"] not in ("win", "mixed"):
    raise Refused(f"trial {ident} is no win: {trial['verdict']}")
  if len(typed) < 7 or not commit.startswith(typed.strip().lower()):
    raise Refused(f"type the commit that was tried: {commit[:9]}")
  if not by.strip():
    raise Refused("say who approves it")
  if trial["verdict"] == "mixed" and len(note.strip()) < 5:
    raise Refused("it makes something else worse. Say in a few words why it is wanted anyway")
  with db:
    db.execute(
      "insert into approvals(at,trial,commit_,params,by,said,note) values(?,?,?,?,?,'yes',?)",
      (book.now(), ident, commit, json.dumps(trial["after"]["params"]), by.strip()[:60], note.strip()[:500]),
    )
  for key, t in trial["result"]["tickets"].items():
    row = db.execute("select id, state from tickets where key=?", (key,)).fetchone()
    if row and t["verdict"] in ("win", "mixed") and row["state"] in ("open", "trying", "won"):
      tickets.set_state(db, row["id"], "approved", trial=ident)
  return trial


def withdraw(db: sqlite3.Connection, ident: int, by: str) -> None:
  trial = trial_of(db, ident)
  with db:
    db.execute(
      "insert into approvals(at,trial,commit_,params,by,said,note) values(?,?,?,?,?,'no','')",
      (book.now(), ident, trial["after"]["commit"], json.dumps(trial["after"]["params"]), by.strip()[:60] or "?"),
    )
  for key in trial["result"]["tickets"]:
    row = db.execute("select id, state from tickets where key=?", (key,)).fetchone()
    if row and row["state"] == "approved":
      tickets.set_state(db, row["id"], "won")


def approved(db: sqlite3.Connection, ident: int) -> bool:
  row = db.execute("select said from approvals where trial=? order by id desc limit 1", (ident,)).fetchone()
  return row is not None and row["said"] == "yes"


def gate_of(commit: str) -> str:
  """What the gate said about this commit: '' if everything that could run passed."""
  for path in gate.EVIDENCE.glob(f"*/{commit[:9]}*/result.json"):
    try:
      r = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
      continue
    failed = [n for n, c in r["checks"].items() if c["state"] == "failed"]
    return f"the gate says failed: {', '.join(failed)}" if failed else ""
  return "no gate ran for this commit: check it out and run `pipeline gate`"


def on_github(commit: str, ref: str) -> str:
  """The branch on GitHub whose newest commit this is. The 3X follows a branch, so a commit in its middle won't do."""
  heads = dict(reversed(line.split("\t")) for line in gate.git("ls-remote", "origin", "refs/heads/*").splitlines())
  mine = f"refs/heads/{ref}"
  if heads.get(mine) == commit:
    return ref
  for name, head in heads.items():
    if head == commit:
      return name.removeprefix("refs/heads/")
  raise Refused(f"no branch on GitHub ends with {commit[:9]}: it moved on since the trial, or was never pushed")


def parked(device: hosts.Host) -> str:
  """'' if the 3X can take an update now: parked, enough battery, nobody else at work on it."""
  try:
    return collect.threex_free(device)
  except (hosts.Unreachable, RuntimeError, ValueError, IndexError) as e:
    return f"it doesn't answer: {e}"


def ready(db: sqlite3.Connection, ident: int, device: hosts.Host | None) -> tuple[list[str], str, dict]:
  """(what is in the way, the branch, the trial)."""
  trial, problems, branch = trial_of(db, ident), [], ""
  commit = trial["after"]["commit"]
  if not approved(db, ident):
    problems.append(f"nobody approved trial {ident}")
  try:
    branch = on_github(commit, re.sub(r"^origin/", "", trial["after"]["ref"]))
  except (Refused, subprocess.CalledProcessError) as e:
    problems.append(str(e))
  if why := gate_of(commit):
    problems.append(why)
  if device is None:
    problems.append("this computer doesn't know the 3X's address")
  elif why := parked(device):
    problems.append(f"the 3X can't be updated now: {why}")
  return problems, branch, trial


def install(db: sqlite3.Connection, ident: int, ask=input, device: hosts.Host | None = None, deploy=None, say=print) -> bool:
  """For a person at a terminal. Everything is looked at again right before it, and it runs device.py, whose rollback is the way back."""
  person_here()
  device = device or hosts.threex()
  problems, branch, trial = ready(db, ident, device)
  if problems:
    raise Refused("not installed:\n  " + "\n  ".join(problems))
  commit = trial["after"]["commit"]
  say(f"This puts {branch} at {commit[:9]} on the 3X, and the 3X then follows that branch. Nobody has driven it: it won in a replay.")
  say("Way back: python openpilot/tools/whiskers/device.py rollback")
  if params := trial["after"]["params"]:
    say(f"It was tried with these settings, which you set yourself in Settings afterwards: {params}")
  if ask(f"Type {commit[:7]} to install it: ").strip().lower() != commit[:7]:
    say("Nothing was changed.")
    return False
  if (why := parked(device)) or (problems := ready(db, ident, device)[0]):
    raise Refused(f"not installed: {why or problems}")
  command = [sys.executable, str(hosts.REPO / "openpilot" / "tools" / "whiskers" / "device.py"), "deploy", "--ref", branch]
  done = (deploy or (lambda c: subprocess.run(c, cwd=hosts.REPO).returncode))(command)
  if done:
    raise Refused("device.py said that it didn't work. Look at device.py status")
  for key in trial["result"]["tickets"]:
    row = db.execute("select id, state, facts from tickets where key=?", (key,)).fetchone()
    if row and row["state"] == "approved":
      before = json.loads(row["facts"]).get("per_10_km")
      tickets.set_state(db, row["id"], "installed", fix=commit, per_10_km_before=before)
  return True
